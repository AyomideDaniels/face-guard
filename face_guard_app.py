"""
Face Guard - tray / menu-bar app for Windows and macOS.

Every N minutes (default 15) it turns the webcam on for 1-3 seconds to see if
you are at the screen. If you are, the camera goes straight off again. If a
clear, unknown face is there, it locks immediately and plays the alarm. If
nobody is there, it silently waits (default 15 s) for you to come back, then
locks without a sound.

On macOS only one part of a program may draw windows, and the menu-bar icon
already uses it, so the dashboard and face scan run as separate helper
processes there. They talk to the main app through small files in the data
folder (settings.json, .command, .status.json).
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime

import pystray
from PIL import Image, ImageDraw

import alarm
import face_guard as fg
import osutil

APP_NAME = "Face Guard"
CONFIG_FILE = fg.HERE / "settings.json"
LOG_FILE = fg.HERE / "FaceGuard.log"
COMMAND_FILE = fg.HERE / ".command"
STATUS_FILE = fg.HERE / ".status.json"
HELPER_PROCESSES = osutil.IS_MAC  # dashboard / face scan in their own process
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


def load_settings():
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text()))
        except ValueError:
            pass
    # older versions stored a full path for the custom alarm; keep just the name
    cfg["alarm_sound"] = os.path.basename(cfg.get("alarm_sound") or "")
    return cfg


def save_settings(cfg):
    tmp = CONFIG_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    tmp.replace(CONFIG_FILE)


def truncate_log():
    try:
        if getattr(sys.stdout, "name", None) == str(LOG_FILE):
            sys.stdout.seek(0)
            sys.stdout.truncate()
        else:
            open(LOG_FILE, "w").close()
    except OSError:
        pass
    fg.log("log cleared")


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
        self.cfg = load_settings()
        self.cfg_mtime = CONFIG_FILE.stat().st_mtime if CONFIG_FILE.exists() else 0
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
        self.dash_proc = None

        self.icon = pystray.Icon("FaceGuard", make_icon(self.state), APP_NAME, self.build_menu())

    # ----- config
    def save(self):
        save_settings(self.cfg)
        self.cfg_mtime = CONFIG_FILE.stat().st_mtime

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
        if HELPER_PROCESSES:
            if self.dash_proc is None or self.dash_proc.poll() is not None:
                self.dash_proc = subprocess.Popen(osutil.self_command("--dashboard"))
            return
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
    startup_enabled = staticmethod(osutil.startup_enabled)

    def set_startup(self, on):
        osutil.set_startup(on)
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
        truncate_log()

    def refresh(self):
        state = "paused" if self.cfg["paused"] and self.state == "idle" else self.state
        self.icon.icon = make_icon(state)
        self.icon.title = f"{APP_NAME} - {self.status_text()[8:]}"
        self.icon.update_menu()
        if HELPER_PROCESSES:
            self.write_status()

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
        if self.dash_proc and self.dash_proc.poll() is None:
            self.dash_proc.terminate()
        self.icon.stop()

    def notify(self, text):
        try:
            self.icon.remove_notification()
            self.icon.notify(text, APP_NAME)
        except Exception:
            pass

    # ----- talking to the helper dashboard process (macOS)
    def write_status(self):
        try:
            STATUS_FILE.write_text(json.dumps({"status": self.status_text(),
                                               "paused": self.cfg["paused"]}))
        except OSError:
            pass

    def sync_from_files(self):
        try:
            mtime = CONFIG_FILE.stat().st_mtime
        except OSError:
            mtime = 0
        if mtime and mtime != self.cfg_mtime:
            self.cfg_mtime = mtime
            old_interval = self.cfg["interval_minutes"]
            self.cfg = load_settings()
            if self.cfg["interval_minutes"] != old_interval:
                self.next_check = time.time() + self.interval()
            self.refresh()
        if COMMAND_FILE.exists():
            try:
                commands = COMMAND_FILE.read_text().split()
                COMMAND_FILE.unlink()
            except OSError:
                commands = []
            for c in commands:
                if c == "check_now":
                    self.next_check = time.time()
                elif c == "enroll":
                    self.start_enroll()
        self.write_status()

    # ----- enroll
    def start_enroll(self):
        threading.Thread(target=self.enroll, daemon=True).start()

    def enroll(self):
        with self.cam_lock:
            self.detail = "scanning your face"
            self.refresh()
            try:
                if HELPER_PROCESSES:
                    code = subprocess.call(osutil.self_command("--enroll"))
                    if code == 0:
                        self.owner = None
                else:
                    fg.cmd_enroll(argparse.Namespace(samples=20, camera=self.cfg["camera"],
                                                     add=False))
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
        tick = 1.0 if HELPER_PROCESSES else 30.0
        while not self.stopping.is_set():
            self.wake.wait(timeout=max(0.0, min(tick, self.next_check - time.time())))
            self.wake.clear()
            if self.stopping.is_set():
                break
            if HELPER_PROCESSES:
                self.sync_from_files()
            if time.time() < self.next_check:
                if not HELPER_PROCESSES:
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
            osutil.set_startup(True)
            self.cfg["startup_configured"] = True
            self.save()

        def setup(icon):
            icon.visible = True
            where = "tray" if osutil.IS_WIN else "menu bar"
            self.notify(f"Face Guard is running. It checks every "
                        f"{self.cfg['interval_minutes']} minutes. "
                        f"Click the eye icon in the {where} to open the dashboard.")
            threading.Thread(target=self.worker, daemon=True).start()

        self.icon.run(setup)


# --------------------------------------------------------------------------- helper-process side

class RemoteApp:
    """What the dashboard needs, when it runs in its own process (macOS)."""
    icon_image = staticmethod(make_icon)
    log_file = LOG_FILE
    startup_enabled = staticmethod(osutil.startup_enabled)

    def __init__(self):
        self.cfg = load_settings()

    def _send(self, command):
        with open(COMMAND_FILE, "a") as f:
            f.write(command + "\n")

    def status_text(self, _=None):
        self.cfg = load_settings()
        try:
            return json.loads(STATUS_FILE.read_text())["status"]
        except (OSError, ValueError, KeyError):
            return "Status: Face Guard isn't running"

    def update_settings(self, changes):
        self.cfg = load_settings()
        self.cfg.update(changes)
        save_settings(self.cfg)

    def toggle_pause(self):
        self.update_settings({"paused": not load_settings()["paused"]})

    def check_now(self):
        self._send("check_now")

    def start_enroll(self):
        self._send("enroll")

    def set_startup(self, on):
        osutil.set_startup(on)

    def clear_log(self):
        truncate_log()


# --------------------------------------------------------------------------- entry points

def selftest():
    """Quick non-interactive check used by the build pipeline."""
    import numpy as np
    print("data folder:", fg.HERE)
    fg.cmd_setup(None)
    detector, recognizer = fg.load_models()
    blank = np.zeros((480, 640, 3), np.uint8)
    print("faces in blank image:", len(fg.detect(detector, blank)))
    face = np.array([220, 120, 200, 240, 270, 210, 370, 210, 320, 270, 280, 330, 360, 330, 0.97],
                    np.float32)
    print("embedding size:", fg.embed(recognizer, blank, face).shape[0])
    print("default alarm:", alarm.make_default_sound().stat().st_size, "bytes;",
          "formats:", alarm.FORMATS_TEXT)
    import tkinter  # noqa: F401  (dashboard needs it)
    import dashboard  # noqa: F401
    print("screen locked now:", fg.pc_is_locked())
    print("SELFTEST OK")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--test", action="store_true", help="never actually lock")
    p.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--dashboard", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--enroll", action="store_true", help=argparse.SUPPRESS)
    args, _ = p.parse_known_args()  # macOS may add its own -psn_ argument

    if args.selftest:
        selftest()
        return

    # No console in the app: send log output to a file.
    try:
        sys.stdout = sys.stderr = open(LOG_FILE, "a", buffering=1, encoding="utf-8")
    except OSError:
        pass

    if args.dashboard:
        import dashboard
        dashboard.Dashboard(RemoteApp()).run()
        return
    if args.enroll:
        cfg = load_settings()
        fg.cmd_enroll(argparse.Namespace(samples=20, camera=cfg["camera"], add=False))
        return

    if not osutil.single_instance():
        where = ("system tray (bottom-right, maybe under the ^ arrow)" if osutil.IS_WIN
                 else "menu bar (top-right of the screen)")
        osutil.message_box(f"Face Guard is already running.\nLook for the eye icon in the {where}.")
        return
    if not (fg.DETECTOR_PATH.exists() and fg.RECOGNIZER_PATH.exists()):
        osutil.message_box("First run: Face Guard will now download its face models "
                           "(about 40 MB) from OpenCV's GitHub. Click OK to continue.")
        try:
            fg.cmd_setup(None)
        except Exception as e:
            osutil.message_box(f"Could not download the face models:\n{e}\n\n"
                               "Check your internet connection and start Face Guard again.")
            return
    fg.log("Face Guard started")
    FaceGuardApp(test_mode=args.test).run()


if __name__ == "__main__":
    main()
