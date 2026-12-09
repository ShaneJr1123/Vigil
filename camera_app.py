from datetime import datetime
from pathlib import Path
from queue import Queue, Empty
from threading import Thread
from time import perf_counter
from urllib.parse import urlparse
import os
import tkinter as tk
from tkinter import ttk, messagebox

import cv2
import requests
from PIL import Image, ImageTk
from servo_controller import PanTiltController, choose_target


class CameraApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Vigil Camera")
        self.root.geometry("920x720")

        self.camera = None
        self.frame = None
        self.uploading = False
        self.events = Queue()

        self.output_folder = (
            Path.home() / "Documents" / "Vigil" / "snapshots"
        )
        self.output_folder.mkdir(parents=True, exist_ok=True)

        self.camera_number = tk.StringVar(value="0")
        self.webhook = tk.StringVar(
            value=os.environ.get("DISCORD_WEBHOOK_URL", "")
        )
        self.status = tk.StringVar(value="Ready. Start the camera.")

        controls = ttk.Frame(root, padding=10)
        controls.pack(fill="x")

        ttk.Label(controls, text="Camera number:").pack(side="left")

        ttk.Spinbox(
            controls,
            from_=0,
            to=10,
            textvariable=self.camera_number,
            width=4,
        ).pack(side="left", padx=8)

        ttk.Button(
            controls, text="Start Camera", command=self.start_camera
        ).pack(side="left", padx=4)

        ttk.Button(
            controls, text="Stop Camera", command=self.stop_camera
        ).pack(side="left", padx=4)

        settings = ttk.Frame(root, padding=(10, 0, 10, 10))
        settings.pack(fill="x")

        ttk.Label(settings, text="Webhook (optional):").pack(side="left")

        ttk.Entry(
            settings, textvariable=self.webhook, show="*"
        ).pack(side="left", fill="x", expand=True, padx=8)

        self.preview = tk.Label(
            root,
            text="Camera preview",
            bg="#202020",
            fg="white",
        )
        self.preview.pack(fill="both", expand=True, padx=10)

        self.capture_button = ttk.Button(
            root,
            text="Capture snapshot",
            command=self.capture,
            state="disabled",
        )
        self.capture_button.pack(pady=10)

        ttk.Label(
            root,
            textvariable=self.status,
            wraplength=880,
            padding=10,
        ).pack(fill="x")

        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(30, self.update_preview)
        self.root.after(100, self.check_events)

    def start_camera(self):
        if self.camera is not None:
            return

        try:
            index = int(self.camera_number.get())
        except ValueError:
            messagebox.showerror("Camera", "Enter a camera number.")
            return

        self.status.set("Opening camera...")
        self.root.update_idletasks()

        if os.name == "nt":
            camera = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        else:
            camera = cv2.VideoCapture(index)

        if not camera.isOpened():
            camera.release()
            self.status.set(
                "Could not open camera. Try 0, 1, or 2, "
                "and close other camera applications."
            )
            return

        self.camera = camera
        self.status.set(f"Camera {index} started.")

    def stop_camera(self):
        if self.camera is not None:
            self.camera.release()
            self.camera = None

        self.frame = None
        self.preview.configure(image="", text="Camera stopped")
        self.preview.image = None
        self.capture_button.configure(state="disabled")
        self.status.set("Camera stopped.")

    def update_preview(self):
        if self.camera is not None:
            success, frame = self.camera.read()

            if success and frame is not None:
                self.frame = frame
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                image = Image.fromarray(rgb)

                # Resize the preview only; save the original frame.
                image.thumbnail((880, 500))
                photo = ImageTk.PhotoImage(image)

                self.preview.configure(image=photo, text="")
                self.preview.image = photo

                if not self.uploading:
                    self.capture_button.configure(state="normal")
            else:
                self.stop_camera()
                self.status.set(
                    "Camera frame failed. Check the connection, then restart."
                )

        self.root.after(30, self.update_preview)

    def capture(self):
        if self.frame is None or self.uploading:
            return

        url = self.webhook.get().strip()
        try:
            parsed = urlparse(url)
            valid_url = parsed.scheme == "https" and bool(parsed.hostname)
        except ValueError:
            valid_url = False
        if url and not valid_url:
            messagebox.showerror("Webhook", "Enter an HTTPS URL or leave the field empty.")
            return

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        filename = self.output_folder / f"snapshot_{timestamp}.jpg"

        try:
            saved = cv2.imwrite(str(filename), self.frame.copy())
            if not saved:
                raise OSError("Image could not be saved.")
        except (OSError, cv2.error):
            self.status.set("Could not save the snapshot.")
            return

        if not url:
            self.status.set(f"Saved {filename}")
            return

        self.uploading = True
        self.capture_button.configure(state="disabled")
        self.status.set(f"Saved {filename.name}. Uploading...")

        Thread(
            target=self.upload,
            args=(filename, url),
            daemon=True,
        ).start()

    def upload(self, filename, url):
        # Worker threads report through a queue; only the main
        # thread updates Tkinter widgets.
        try:
            parsed = urlparse(url)
            discord = parsed.hostname == "discord.com" and parsed.path.startswith("/api/webhooks/")
            with filename.open("rb") as image:
                response = requests.post(
                    url,
                    params={"wait": "true"} if discord else None,
                    data={
                        "content": f"Camera snapshot: {filename.name}"
                    },
                    files={
                        ("files[0]" if discord else "file"): (
                            filename.name,
                            image,
                            "image/jpeg",
                        )
                    },
                    timeout=(10, 20),
                )

            if 200 <= response.status_code < 300:
                result = "Snapshot delivered."
            elif response.status_code == 429:
                result = "Webhook rate limit reached. Wait before retrying."
            else:
                result = (
                    f"Upload failed: HTTP {response.status_code}. "
                    "Snapshot remains saved locally."
                )

        except requests.Timeout:
            result = (
                "Upload timed out; delivery is unconfirmed. "
                "Check the receiver before retrying."
            )
        except requests.RequestException:
            result = "Network error. Snapshot remains saved locally."
        except OSError:
            result = "Could not open the saved snapshot."

        self.events.put(result)

    def check_events(self):
        try:
            while True:
                result = self.events.get_nowait()
                self.uploading = False
                self.status.set(result)
        except Empty:
            pass

        self.root.after(100, self.check_events)

    def close(self):
        if self.uploading:
            leave = messagebox.askyesno(
                "Upload in progress",
                "An upload is still running. Exit anyway? "
                "Delivery may be interrupted.",
            )
            if not leave:
                return

        if self.camera is not None:
            self.camera.release()

        self.root.destroy()


class PersonDetectionApp(CameraApp):
    def __init__(self, root):
        super().__init__(root)
        self.model = None
        self.busy = False
        self.generation = 0
        self.last_frame = None
        self.results = Queue()
        self.enabled = tk.BooleanVar(value=False)
        panel = ttk.Frame(root, padding=5)
        panel.pack(fill="x", before=self.preview)
        ttk.Checkbutton(panel, text="Detect people", variable=self.enabled,
                        command=self.reset_detection).pack(side="left")
        self.detection_status = ttk.Label(panel, text="Detection off.")
        self.detection_status.pack(side="left", padx=10)
        self.detection_image = ttk.Label(panel)
        self.detection_image.pack(side="right")
        self.controller = None
        self.target = None
        self.tracking = tk.BooleanVar(value=False)
        self.gain = tk.DoubleVar(value=5.0)
        tracking_panel = ttk.Frame(root, padding=5)
        tracking_panel.pack(fill="x", before=self.preview)
        ttk.Checkbutton(tracking_panel, text="Enable pan/tilt", variable=self.tracking,
                        command=self.toggle_tracking).pack(side="left")
        ttk.Label(tracking_panel, text="Sensitivity").pack(side="left", padx=6)
        ttk.Scale(tracking_panel, from_=1, to=10, variable=self.gain,
                  orient="horizontal").pack(side="left")
        self.tracking_status = ttk.Label(tracking_panel, text="Motors off")
        self.tracking_status.pack(side="left", padx=8)
        root.after(150, self.poll_detection)

    def toggle_tracking(self):
        if not self.tracking.get():
            self.disable_tracking()
            return
        if self.camera is None or not self.enabled.get():
            self.disable_tracking("Start camera and enable detection first")
            return
        try:
            self.controller = PanTiltController.from_env()
            self.target = None
            self.generation += 1
            self.tracking_status.configure(text="Tracking enabled")
        except Exception as exc:
            self.disable_tracking(f"Motor error: {exc}")

    def disable_tracking(self, message="Motors off"):
        self.tracking.set(False)
        self.target = None
        if self.controller is not None:
            controller, self.controller = self.controller, None
            try:
                controller.close()
            except Exception as exc:
                message = f"Motor shutdown error: {exc}"
        self.tracking_status.configure(text=message)

    def close(self):
        self.disable_tracking()
        super().close()

    def reset_detection(self):
        self.generation += 1
        self.target = None
        if not self.enabled.get() or self.camera is None:
            self.disable_tracking()
        self.last_frame = None
        self.detection_image.configure(image="")
        self.detection_image.image = None
        message = "Waiting for a camera frame." if self.enabled.get() else "Detection off."
        self.detection_status.configure(text=message)

    def stop_camera(self):
        super().stop_camera()
        self.reset_detection()

    def detect(self, frame, generation):
        try:
            if self.model is None:
                from ultralytics import YOLO
                self.model = YOLO(str(Path(__file__).with_name("yolo26n.pt")))
            started = perf_counter()
            result = self.model.predict(frame, classes=[0], conf=0.5, imgsz=320,
                                        device="cpu", verbose=False)[0]
            elapsed = 1000 * (perf_counter() - started)
            small = cv2.resize(result.plot(), (240, max(1, round(240 * frame.shape[0] / frame.shape[1]))))
            rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
            status = f"Last analyzed frame: {len(result.boxes)} people | {elapsed:.0f} ms"
            height, width = frame.shape[:2]
            boxes = [(float(x1) / width, float(y1) / height,
                      float(x2) / width, float(y2) / height)
                     for x1, y1, x2, y2 in result.boxes.xyxy.cpu().tolist()]
            self.results.put((generation, status, rgb, boxes))
        except Exception as exc:
            self.results.put((generation, f"Detection stopped: {exc}", None, []))

    def poll_detection(self):
        try:
            generation, status, rgb, boxes = self.results.get_nowait()
        except Empty:
            pass
        else:
            self.busy = False
            if generation == self.generation:
                if rgb is None:
                    self.enabled.set(False)
                    self.reset_detection()
                else:
                    photo = ImageTk.PhotoImage(Image.fromarray(rgb))
                    self.detection_image.configure(image=photo)
                    self.detection_image.image = photo
                    if self.controller is not None and self.tracking.get():
                        self.target = choose_target(boxes, self.target)
                        try:
                            pan, tilt = self.controller.update(self.target, self.gain.get())
                            label = 'Tracking' if self.target is not None else 'No target; holding'
                            self.tracking_status.configure(text=f'{label} | Pan {pan:.0f}° Tilt {tilt:.0f}°')
                        except Exception as exc:
                            self.disable_tracking(f'Motor error: {exc}')
                self.detection_status.configure(text=status)

        frame = self.frame
        if self.enabled.get() and not self.busy and frame is not None and frame is not self.last_frame:
            self.last_frame = frame
            self.busy = True
            if self.model is None:
                self.detection_status.configure(text="Loading YOLO model...")
            Thread(target=self.detect, args=(frame.copy(), self.generation), daemon=True).start()
        self.root.after(150, self.poll_detection)


if __name__ == "__main__":
    window = tk.Tk()
    app = PersonDetectionApp(window)
    window.mainloop()
