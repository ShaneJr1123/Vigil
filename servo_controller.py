"""Optional pan/tilt control for VIGIL. No hardware is opened on import."""
import math
import os
from dataclasses import dataclass


def clamp(value, low, high):
    return max(low, min(high, value))


@dataclass(frozen=True)
class Axis:
    channel: int
    minimum: float = 45
    maximum: float = 135
    center: float = 90
    direction: int = 1

    def __post_init__(self):
        if not (0 <= self.minimum < self.center < self.maximum <= 180):
            raise ValueError("Axis limits must bracket center within 0–180 degrees")
        if self.direction not in (-1, 1):
            raise ValueError("Axis direction must be +1 or -1")


def axis_from_env(name, channel, direction):
    prefix = "VIGIL_" + name.upper() + "_"
    return Axis(
        int(os.getenv(prefix + "CHANNEL", str(channel))),
        float(os.getenv(prefix + "MIN", "45")),
        float(os.getenv(prefix + "MAX", "135")),
        float(os.getenv(prefix + "CENTER", "90")),
        int(os.getenv(prefix + "DIRECTION", str(direction))),
    )


def next_angle(angle, error, axis, gain, deadzone=0.12, max_step=3.0):
    """One bounded proportional step from a normalized image error [-1, 1]."""
    if not math.isfinite(error):
        return angle
    error = clamp(error, -1.0, 1.0)
    if abs(error) <= deadzone:
        return angle
    effective = math.copysign((abs(error) - deadzone) / (1 - deadzone), error)
    delta = clamp(effective * gain, -max_step, max_step) * axis.direction
    return clamp(angle + delta, axis.minimum, axis.maximum)


def choose_target(boxes, previous=None):
    """Return one (normalized x, y) center; prefer continuity over size."""
    if not boxes:
        return None
    if previous is None:
        box = max(boxes, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))
    else:
        box = min(boxes, key=lambda b: (
            ((b[0] + b[2]) / 2 - previous[0]) ** 2 +
            ((b[1] + b[3]) / 2 - previous[1]) ** 2))
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


class GPIOBackend:
    def __init__(self, pan, tilt):
        from gpiozero import AngularServo
        from gpiozero.pins.lgpio import LGPIOFactory
        self.factory = LGPIOFactory()
        self.servos = []
        try:
            for axis in (pan, tilt):
                self.servos.append(AngularServo(
                    axis.channel, min_angle=0, max_angle=180,
                    initial_angle=None, min_pulse_width=0.001,
                    max_pulse_width=0.002, frame_width=0.020,
                    pin_factory=self.factory,
                ))
        except Exception:
            self.close()
            raise

    def write(self, pan, tilt):
        for servo, angle in zip(self.servos, (pan, tilt)):
            servo.angle = angle

    def close(self):
        for servo in self.servos:
            try:
                servo.close()
            except Exception:
                pass
        self.factory.close()


class PCA9685Backend:
    def __init__(self, pan, tilt):
        from adafruit_servokit import ServoKit
        self.kit = ServoKit(channels=16, address=int(
            os.getenv("VIGIL_PCA_ADDRESS", "0x40"), 0), frequency=50)
        self.channels = (pan.channel, tilt.channel)
        try:
            for channel in self.channels:
                servo = self.kit.servo[channel]
                servo.actuation_range = 180
                servo.set_pulse_width_range(1000, 2000)
        except Exception:
            self.close()
            raise

    def write(self, pan, tilt):
        for channel, angle in zip(self.channels, (pan, tilt)):
            self.kit.servo[channel].angle = angle

    def close(self):
        for channel in self.channels:
            try:
                self.kit.servo[channel].angle = None
            except Exception:
                pass


class PanTiltController:
    def __init__(self, pan, tilt, backend):
        self.pan_axis, self.tilt_axis = pan, tilt
        self.backend = backend
        self.pan, self.tilt = pan.center, tilt.center
        self.closed = False
        try:
            self.backend.write(self.pan, self.tilt)
        except Exception:
            self.close()
            raise

    @classmethod
    def from_env(cls):
        mode = os.getenv("VIGIL_SERVO_BACKEND", "gpio").lower()
        if mode not in ("gpio", "pca9685"):
            raise ValueError("VIGIL_SERVO_BACKEND must be gpio or pca9685")
        pan = axis_from_env("pan", 18 if mode == "gpio" else 0, 1)
        tilt = axis_from_env("tilt", 19 if mode == "gpio" else 1, -1)
        if pan.channel == tilt.channel:
            raise ValueError("Pan and tilt must use different channels")
        if mode == "pca9685" and not all(0 <= a.channel < 16 for a in (pan, tilt)):
            raise ValueError("PCA9685 channels must be 0–15")
        if mode == "gpio" and not all(2 <= a.channel <= 27 for a in (pan, tilt)):
            raise ValueError("GPIO channels must be BCM 2–27")
        backend = GPIOBackend(pan, tilt) if mode == "gpio" else PCA9685Backend(pan, tilt)
        return cls(pan, tilt, backend)

    def update(self, target, gain):
        if self.closed:
            raise RuntimeError("Servo controller is closed")
        if target is None:
            return self.pan, self.tilt
        x, y = target
        pan = next_angle(self.pan, 2 * x - 1, self.pan_axis, gain)
        tilt = next_angle(self.tilt, 2 * y - 1, self.tilt_axis, gain)
        if (pan, tilt) != (self.pan, self.tilt):
            self.backend.write(pan, tilt)
            self.pan, self.tilt = pan, tilt
        return self.pan, self.tilt

    def close(self):
        if not self.closed:
            self.closed = True
            self.backend.close()
