# VIGIL pan/tilt setup

Tracking is opt-in. The camera works without motor libraries or hardware.

## Raspberry Pi 5, direct GPIO (default)

Use positional hobby servos, an external regulated servo power supply sized for both motors' stall current, and a common ground. Do not power the motors from the Pi GPIO or its 5 V rail. Check the exact motor's voltage rating and signal compatibility before connecting.

| Signal | BCM GPIO | Physical pin |
|---|---:|---:|
| Pan | 18 | 12 |
| Tilt | 19 | 35 |
| Common ground | — | 6 |

Install the optional backend (Raspberry Pi OS):
```sh
sudo apt install python3-gpiozero python3-lgpio
git pull
./launch_vigil.sh
```

## Optional PCA9685

Enable I2C on the Pi, connect SDA/SCL to BCM 2/3, power controller logic at 3.3 V and power servo V+ separately at the servo-rated voltage; join grounds. Pan channel 0, tilt channel 1, default I2C address 0x40.

After the launcher has created its virtual environment:
```sh
.venv/bin/python -m pip install adafruit-circuitpython-servokit
VIGIL_SERVO_BACKEND=pca9685 ./launch_vigil.sh
```

## First run

1. Keep the camera mount unloaded or supported and verify that 90-degree commands are mechanically safe. The checkbox immediately commands both axes to center.
2. Start Camera, select Detect people, then Enable pan/tilt.
3. Start with low sensitivity. Verify one axis at a time and reverse direction if the camera moves away from the target.
4. Default travel is 45–135 degrees, with a 3-degree maximum change per detection. Verify these limits for your actual mount.
5. No detection means no new movement command; the last position is held. Disabling tracking, stopping detection, or stopping the camera releases the servo signal (the mount may fall if unsupported). Do not rely on software limits as physical stops.

## Configuration

Environment variables before running the launcher: VIGIL_SERVO_BACKEND (gpio or pca9685), VIGIL_PAN_CHANNEL, VIGIL_TILT_CHANNEL, VIGIL_PAN_DIRECTION, VIGIL_TILT_DIRECTION (+1 or -1), and VIGIL_PAN_MIN/MAX/CENTER and VIGIL_TILT_MIN/MAX/CENTER. Use full variable names, e.g. VIGIL_TILT_MIN=60. Default directions are pan +1 and tilt -1. The default PWM pulse range is 1000–2000 microseconds; actual motor travel depends on calibration.

Example:
```sh
VIGIL_PAN_DIRECTION=-1 VIGIL_TILT_MIN=60 VIGIL_TILT_MAX=120 ./launch_vigil.sh
```

The controller initially selects the largest detection, then the detection closest to its previous target center. This is not persistent person identification. Tracking is based on YOLO frame updates, so speed depends on inference performance.
