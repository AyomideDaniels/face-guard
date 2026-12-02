"""
Face Guard - Windows tray app.

Every N minutes (default 15) it turns the webcam on for 1-3 seconds to see if
you are at the screen. If you are, the camera goes straight off again. If not,
it warns you and counts down 15 seconds (camera stays on so it can see you come
back). If you still aren't there when the countdown ends, Windows is locked.
"""

import argparse
import ctypes
import json
import os
import sys
import threading
import time
import winreg
from datetime import datetime

import pystray
from PIL import Image, ImageDraw

import alarm
import face_guard as fg

APP_NAME = "Face Guard"
CONFIG_FILE = fg.HERE / "settings.json"
LOG_FILE = fg.HERE / "FaceGuard.log"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DEFAULTS = {
    "interval_minutes": 15,
    "check_seconds": 3,
    "countdown_seconds": 15,
    "threshold": fg.DEFAULT_MATCH,
    "camera": 0,
    "paused": False,
    "startup_configured": False,
    "alarm_enabled": True,
    "alarm_sound": "",  # empty = built-in siren
}
COLORS = {"idle": (46, 160, 67), "checking": (31, 111, 235),
          "alert": (218, 54, 51), "paused": (120, 120, 120)}


# --------------------------------------------------------------------------- helpers

def make_icon(state, size=64):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = size / 64
    d.ellipse((2 * s, 2 * s, 62 * s, 62 * s), fill=COLORS[state])
    # simple eye
    d.ellipse((12 * s, 22 * s, 52 * s, 42 * s), fill="white")
    d.ellipse((25 * s, 25 * s, 39 * s, 39 * s), fill=(30, 30, 30))
    return img


def startup_command():
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return f'"{pyw}" "{os.path.abspath(__file__)}"'


def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, "FaceGuard")
            return True
    except OSError:
        return False


def set_startup(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, "FaceGuard", 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(k, "FaceGuard")
            except FileNotFoundError:
                pass


def message_box(text, title=APP_NAME):
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)


def single_instance():
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\FaceGuardSingleInstance")
    return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS


# --------------------------------------------------------------------------- intruder rules

STRANGER_MAX_SCORE = 0.25  # match score must be at most this to be "definitely not you"
STRANGER_MIN_CONF = 0.90   # detector must be very sure it's a face
STRANGER_FRAMES = 4        # ...in this many frames, before the alarm sounds
EDGE_MARGIN = 6            # face must not touch the edge of the picture (px)
MIN_FACE = 60              # face must be at least this wide (px)


def classify_face(frame, f, owner, recognizer, threshold):
    """Returns ('owner'|'stranger'|'unsure', match score) for one detected face."""
    score = fg.best_score(owner, fg.embed(recognizer, frame, f))
    if score >= threshold:
        return "owner", score
    h_img, w_img = frame.shape[:2]
    x, y, w, h = (float(v) for v in f[:4])
    eye_a, eye_b, nose = float(f[4]), float(f[6]), float(f[8])
    clear = (
        float(f[14]) >= STRANGER_MIN_CONF
        and w >= MIN_FACE
        and x >= EDGE_MARGIN and y >= EDGE_MARGIN
        and x + w <= w_img - EDGE_MARGIN and y + h <= h_img - EDGE_MARGIN
        and min(eye_a, eye_b) < nose < max(eye_a, eye_b)   # facing the camera
    )
    if clear and score <= STRANGER_MAX_SCORE:
        return "stranger", score
    return "unsure", score


# --------------------------------------------------------------------------- app

class FaceGuardApp:
    def __init__(self, test_mode=False):
        self.cfg = dict(DEFAULTS)
        if CONFIG_FILE.exists():
            try:
                self.cfg.update(json.loads(CONFIG_FILE.read_text()))
            except ValueError:
                pass
        self.test_mode = test_mode  # never actually locks
        self.cam_lock = threading.Lock()
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.state = "paused" if self.cfg["paused"] else "idle"
        self.detail = ""
        self.next_check = time.time() + self.interval()
        self.detector = self.recognizer = self.owner = None
        self.stranger_hits, self.stranger_frame = 0, None
        self.dashboard = None
        self.dash_open = False
        self.dash_lock = threading.Lock()
        # older versions stored a full path for the custom alarm; keep just the name
        self.cfg["alarm_sound"] = os.path.basename(self.cfg.get("alarm_sound") or "")

        self.icon = pystray.Icon("FaceGuard", make_icon(self.state), APP_NAME, self.build_menu())

    # ----- config
    def save(self):
        CONFIG_FILE.write_text(json.dumps(self.cfg, indent=2))

    def interval(self):
        return self.cfg["interval_minutes"] * 60

    # ----- menu
    def status_text(self, _=None):
        if self.cfg["paused"]:
            return "Status: paused"
        if self.detail:
            return f"Status: {self.detail}"
        mins = max(0, int((self.next_check - time.time() + 59) // 60))
        return f"Status: next check in {mins} min"

    def build_menu(self):
        return pystray.Menu(
            pystray.MenuItem(self.status_text, None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Open dashboard", lambda *_: self.open_dashboard(), default=True),
            pystray.MenuItem("Check now", lambda *_: self.check_now()),
            pystray.MenuItem("Pause", lambda *_: self.toggle_pause(),
                             checked=lambda _: self.cfg["paused"]),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda *_: self.quit()),
        )

    # ----- dashboard
    def open_dashboard(self):
        with self.dash_lock:
            if self.dash_open:
                if self.dashboard is not None:
                    self.dashboard.focus_request.set()
                return
            self.dash_open = True
        threading.Thread(target=self._run_dashboard, daemon=True).start()

    def _run_dashboard(self):
        import dashboard
        try:
            self.dashboard = dashboard.Dashboard(self)
            self.dashboard.run()
        except Exception as e:
            fg.log(f"dashboard error: {e!r}")
        finally:
            with self.dash_lock:
                self.dashboard = None
                self.dash_open = False

    # helpers used by the dashboard
    icon_image = staticmethod(make_icon)
    log_file = LOG_FILE
    startup_enabled = staticmethod(startup_enabled)

    def set_startup(self, on):
        set_startup(on)
        self.refresh()

    def update_settings(self, changes):
        interval_changed = ("interval_minutes" in changes and
                            changes["interval_minutes"] != self.cfg["interval_minutes"])
        self.cfg.update(changes)
        self.save()
        if interval_changed:
            self.next_check = time.time() + self.interval()
        self.refresh()

    def clear_log(self):
        try:
            if getattr(sys.stdout, "name", None) == str(LOG_FILE):
                sys.stdout.seek(0)
                sys.stdout.truncate()
            else:
                open(LOG_FILE, "w").close()
        except OSError:
            pass
        fg.log("log cleared")

    def refresh(self):
        state = "paused" if self.cfg["paused"] and self.state == "idle" else self.state
        self.icon.icon = make_icon(state)
        self.icon.title = f"{APP_NAME} - {self.status_text()[8:]}"
        self.icon.update_menu()

    def toggle_pause(self):
        self.cfg["paused"] = not self.cfg["paused"]
        self.save()
        self.next_check = time.time() + self.interval()
        self.refresh()

    def check_now(self):
        self.next_check = time.time()
        self.wake.set()

    def quit(self):
        self.stopping.set()
        self.wake.set()
        self.icon.stop()

    def notify(self, text):
        try:
            self.icon.remove_notification()
            self.icon.notify(text, APP_NAME)
        except Exception:
            pass

    # ----- enroll
    def start_enroll(self):
        threading.Thread(target=self.enroll, daemon=True).start()

    def enroll(self):
        with self.cam_lock:
            self.detail = "scanning your face"
            self.refresh()
            try:
                fg.cmd_enroll(argparse.Namespace(samples=20, camera=self.cfg["camera"], add=False))
                self.owner = None  # reload next check
                self.notify("Your face is saved. Face Guard is watching.")
            except SystemExit as e:
                if e.code:
                    self.notify(str(e.code))
            finally:
                self.detail = ""
                self.next_check = time.time() + self.interval()
                self.refresh()

    # ----- the check
    def load(self):
        import numpy as np
        if self.detector is None:
            self.detector, self.recognizer = fg.load_models()
        if self.owner is None:
            self.owner = np.load(fg.OWNER_FILE) if fg.OWNER_FILE.exists() else None

    def look(self, cap, seconds):
        """Watch for up to `seconds`. Returns ('owner'|'stranger'|'none', frame).

        'stranger' needs STRANGER_FRAMES frames (counted across calls in one
        check) of a clear, front-facing, fully visible face that is clearly not
        you. Anything less certain (you at the edge of the frame, turned away,
        in the dark) counts as 'none', so it locks silently instead.
        """
        end = time.time() + seconds
        last = None
        while time.time() < end and not self.stopping.is_set():
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            last = frame
            stranger_here = False
            for f in fg.detect(self.detector, frame):
                kind, _ = classify_face(frame, f, self.owner, self.recognizer,
                                        self.cfg["threshold"])
                if kind == "owner":
                    self.stranger_hits = 0
                    return "owner", frame
                stranger_here |= kind == "stranger"
            if stranger_here:
                self.stranger_hits += 1
                self.stranger_frame = frame
                if self.stranger_hits >= STRANGER_FRAMES:
                    return "stranger", frame
        return "none", last

    def save_intruder(self, frame):
        fg.log("unknown face - locking")
        if self.cfg["alarm_enabled"]:
            alarm.play(self.cfg["alarm_sound"])
        if frame is None:
            return
        import cv2
        fg.INTRUDERS.mkdir(exist_ok=True)
        cv2.imwrite(str(fg.INTRUDERS / f"{datetime.now():%Y%m%d_%H%M%S}.jpg"), frame)

    def run_check(self):
        self.load()
        if self.owner is None:
            self.notify("No face saved yet. Open the dashboard > Settings > Re-scan my face.")
            return
        with self.cam_lock:
            cap = fg.open_camera(self.cfg["camera"])
            if cap is None:
                fg.log("camera unavailable, skipping this check")
                return
            try:
                self.state, self.detail = "checking", "checking..."
                self.refresh()
                for _ in range(5):          # let the camera adjust its exposure
                    cap.read()
                self.stranger_hits, self.stranger_frame = 0, None
                result, frame = self.look(cap, self.cfg["check_seconds"])
                fg.log(f"check: {result}")
                if result == "owner":
                    return

                if result == "stranger":
                    # Someone else is at the screen: save a photo and lock immediately.
                    self.save_intruder(frame)
                else:
                    # Nobody there: silently keep watching for the countdown (no
                    # notification, icon stays the same). Lock if you don't come back.
                    deadline = time.time() + self.cfg["countdown_seconds"]
                    while time.time() < deadline:
                        if self.stopping.is_set():
                            return
                        result, frame = self.look(cap, min(1.0, max(0.1, deadline - time.time())))
                        if result == "owner":
                            fg.log("owner came back, lock cancelled")
                            return
                        if result == "stranger":
                            self.save_intruder(frame)
                            break
            finally:
                cap.release()
                self.state, self.detail = "idle", ""
                self.refresh()

        # still not there -> lock (camera is already off)
        if self.test_mode:
            fg.log("TEST MODE: would lock now")
            return
        fg.log("locking (intruder)" if self.stranger_hits >= STRANGER_FRAMES
               else "locking (nobody there - no sound)")
        fg.lock_pc()
        time.sleep(3)
        while fg.pc_is_locked() and not self.stopping.is_set():
            time.sleep(2)
        fg.log("unlocked")

    # ----- main loop
    def worker(self):
        if not fg.OWNER_FILE.exists():
            self.notify("Welcome! Let's save your face first.")
            self.enroll()
        while not self.stopping.is_set():
            self.wake.wait(timeout=max(0.0, min(30.0, self.next_check - time.time())))
            self.wake.clear()
            if self.stopping.is_set():
                break
            if time.time() < self.next_check:
                self.refresh()  # keeps the "next check in" text fresh
                continue
            try:
                if not self.cfg["paused"] and not fg.pc_is_locked():
                    self.run_check()
            except Exception as e:
                fg.log(f"error during check: {e!r}")
            self.next_check = time.time() + self.interval()
            self.refresh()

    def run(self):
        if not self.cfg["startup_configured"]:
            set_startup(True)
            self.cfg["startup_configured"] = True
            self.save()

        def setup(icon):
            icon.visible = True
            self.notify(f"Face Guard is running. It checks every "
                        f"{self.cfg['interval_minutes']} minutes. "
                        f"Click the eye icon in the tray to open the dashboard.")
            threading.Thread(target=self.worker, daemon=True).start()

        self.icon.run(setup)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--test", action="store_true", help="never actually lock")
    args = p.parse_args()

    # No console in the .exe: send log output to a file.
    try:
        sys.stdout = sys.stderr = open(LOG_FILE, "a", buffering=1, encoding="utf-8")
    except OSError:
        pass

    if not single_instance():
        message_box("Face Guard is already running.\nLook for the eye icon in the "
                    "system tray (bottom-right, maybe under the ^ arrow).")
        return
    if not (fg.DETECTOR_PATH.exists() and fg.RECOGNIZER_PATH.exists()):
        message_box("First run: Face Guard will now download its face models "
                    "(about 40 MB) from OpenCV's GitHub. Click OK to continue.")
        try:
            fg.cmd_setup(None)
        except Exception as e:
            message_box(f"Could not download the face models:\n{e}\n\n"
                        "Check your internet connection and start Face Guard again.")
            return
    fg.log("Face Guard started")
    FaceGuardApp(test_mode=args.test).run()


if __name__ == "__main__":
    main()
