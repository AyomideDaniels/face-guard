"""
Face Guard - locks your Windows PC or Mac when you walk away or a stranger sits down.

Uses OpenCV's YuNet face detector and SFace face recognizer (both run locally,
nothing leaves your machine).

Commands:
    python face_guard.py setup        download the two face models (~38 MB)
    python face_guard.py enroll       look at the webcam to register your face
    python face_guard.py run          start guarding (add --preview to see the camera)
    python face_guard.py autostart on|off   start the guard hidden when you log in
"""

import argparse
import os
import shutil
import ssl
import sys
import time
import urllib.request
from datetime import datetime

import osutil

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")

# Windows .exe: next to the .exe.  Mac .app: ~/Library/Application Support/FaceGuard.
HERE = osutil.data_dir()
MODELS = HERE / "models"
DATA = HERE / "data"
INTRUDERS = HERE / "intruders"
OWNER_FILE = DATA / "owner.npy"

DETECTOR_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
                "face_detection_yunet/face_detection_yunet_2023mar.onnx")
RECOGNIZER_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
                  "face_recognition_sface/face_recognition_sface_2021dec.onnx")
DETECTOR_PATH = MODELS / "face_detection_yunet_2023mar.onnx"
RECOGNIZER_PATH = MODELS / "face_recognition_sface_2021dec.onnx"

# SFace cosine similarity: >= 0.363 is OpenCV's recommended "same person" cutoff.
DEFAULT_MATCH = 0.40


def log(msg):
    print(f"[{datetime.now():%d %b %Y %H:%M:%S}] {msg}", flush=True)


# --------------------------------------------------------------------------- setup

def cmd_setup(_args):
    MODELS.mkdir(exist_ok=True)
    try:  # bundled apps (esp. on Mac) may not see the system's certificates
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    for url, path in ((DETECTOR_URL, DETECTOR_PATH), (RECOGNIZER_URL, RECOGNIZER_PATH)):
        if path.exists() and path.stat().st_size > 100_000:
            log(f"already have {path.name}")
            continue
        log(f"downloading {path.name} ...")
        tmp = path.with_suffix(".part")
        with urllib.request.urlopen(url, context=ctx, timeout=60) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        tmp.replace(path)
        log(f"saved {path.name} ({path.stat().st_size / 1e6:.1f} MB)")
    log("models ready. Next: python face_guard.py enroll")


# --------------------------------------------------------------------------- vision

def load_models():
    import cv2
    if not (DETECTOR_PATH.exists() and RECOGNIZER_PATH.exists()):
        sys.exit("Models missing - run:  python face_guard.py setup")
    detector = cv2.FaceDetectorYN.create(str(DETECTOR_PATH), "", (320, 320), 0.85, 0.3, 5000)
    recognizer = cv2.FaceRecognizerSF.create(str(RECOGNIZER_PATH), "")
    return detector, recognizer


def open_camera(index):
    import cv2
    backend = cv2.CAP_DSHOW if osutil.IS_WIN else (
        cv2.CAP_AVFOUNDATION if osutil.IS_MAC else cv2.CAP_ANY)
    cap = cv2.VideoCapture(index, backend)
    if not cap.isOpened():
        cap = cv2.VideoCapture(index)
    if not cap.isOpened():
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    return cap


def detect(detector, frame):
    h, w = frame.shape[:2]
    detector.setInputSize((w, h))
    _, faces = detector.detect(frame)
    return [] if faces is None else list(faces)


def embed(recognizer, frame, face):
    aligned = recognizer.alignCrop(frame, face)
    return recognizer.feature(aligned).flatten()


def best_score(owner, feat):
    import numpy as np
    feat = feat / (np.linalg.norm(feat) + 1e-9)
    return float(np.max(owner @ feat))


# --------------------------------------------------------------------------- enroll

def cmd_enroll(args):
    import cv2
    import numpy as np
    detector, recognizer = load_models()
    cap = open_camera(args.camera)
    if cap is None:
        sys.exit(f"Could not open camera {args.camera}")

    feats, last = [], 0.0
    log(f"Look at the camera. Slowly turn your head a little left/right/up/down. "
        f"Capturing {args.samples} samples... (press Q to cancel)")
    while len(feats) < args.samples:
        ok, frame = cap.read()
        if not ok:
            continue
        faces = detect(detector, frame)
        msg = "No face" if not faces else ("Move closer / only one face please"
                                           if len(faces) > 1 else "")
        if len(faces) == 1:
            x, y, w, h = faces[0][:4].astype(int)
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 200, 0), 2)
            if time.time() - last > 0.35:
                feats.append(embed(recognizer, frame, faces[0]))
                last = time.time()
        cv2.putText(frame, f"{len(feats)}/{args.samples} {msg}", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        cv2.imshow("Face Guard - enroll", frame)
        if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
            cap.release(); cv2.destroyAllWindows()
            sys.exit("Cancelled.")
    cap.release()
    cv2.destroyAllWindows()

    feats = np.array(feats, dtype=np.float32)
    feats /= np.linalg.norm(feats, axis=1, keepdims=True) + 1e-9
    DATA.mkdir(exist_ok=True)
    if args.add and OWNER_FILE.exists():
        feats = np.vstack([np.load(OWNER_FILE), feats])
    np.save(OWNER_FILE, feats)
    log(f"Saved {len(feats)} face samples to {OWNER_FILE.relative_to(HERE)}")
    log("Next: python face_guard.py run --preview")


# --------------------------------------------------------------------------- guard

def lock_pc():
    osutil.lock_screen()


def pc_is_locked():
    return osutil.screen_locked()


def cmd_run(args):
    import cv2
    import numpy as np
    if not OWNER_FILE.exists():
        sys.exit("No face enrolled - run:  python face_guard.py enroll")
    owner = np.load(OWNER_FILE)
    detector, recognizer = load_models()
    INTRUDERS.mkdir(exist_ok=True)

    log(f"Guarding. Lock after {args.away}s with nobody present, or "
        f"{args.stranger}s of an unknown face without you. Ctrl+C to stop.")
    if args.dry_run:
        log("DRY RUN: will only print 'WOULD LOCK', not actually lock.")

    cap = open_camera(args.camera)
    last_owner = time.time()
    stranger_since = None

    try:
        while True:
            if cap is None:
                cap = open_camera(args.camera)
                if cap is None:
                    log("camera unavailable, retrying in 5s")
                    time.sleep(5)
                    continue

            ok, frame = cap.read()
            if not ok:
                cap.release(); cap = None
                continue

            now = time.time()
            faces = detect(detector, frame)
            owner_here, stranger_here = False, False
            for f in faces:
                score = best_score(owner, embed(recognizer, frame, f))
                is_owner = score >= args.threshold
                owner_here |= is_owner
                stranger_here |= not is_owner
                if args.preview:
                    x, y, w, h = f[:4].astype(int)
                    color = (0, 200, 0) if is_owner else (0, 0, 255)
                    cv2.rectangle(frame, (x, y), (x + w, y + h), color, 2)
                    cv2.putText(frame, f"{'YOU' if is_owner else 'UNKNOWN'} {score:.2f}",
                                (x, y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)

            if owner_here:
                last_owner = now
                stranger_since = None
            elif stranger_here:
                stranger_since = stranger_since or now
            else:
                stranger_since = None

            reason = None
            if stranger_since and now - stranger_since >= args.stranger:
                reason = "unknown face"
                cv2.imwrite(str(INTRUDERS / f"{datetime.now():%Y%m%d_%H%M%S}.jpg"), frame)
            elif now - last_owner >= args.away:
                reason = "you left"

            if args.preview:
                status = f"away {now - last_owner:4.1f}s"
                cv2.putText(frame, status, (10, 25), cv2.FONT_HERSHEY_SIMPLEX,
                            0.7, (255, 255, 0), 2)
                cv2.imshow("Face Guard (Q to quit)", frame)
                if cv2.waitKey(1) & 0xFF in (ord("q"), 27):
                    break

            if reason:
                if args.dry_run:
                    log(f"WOULD LOCK ({reason})")
                    last_owner, stranger_since = time.time(), None
                    continue
                log(f"Locking: {reason}")
                lock_pc()
                # Release the camera while locked, wait for you to unlock.
                cap.release(); cap = None
                if args.preview:
                    cv2.destroyAllWindows()
                time.sleep(3)
                while pc_is_locked():
                    time.sleep(2)
                log("Unlocked - guarding again")
                time.sleep(args.grace)
                last_owner, stranger_since = time.time(), None
                continue

            time.sleep(args.interval)
    except KeyboardInterrupt:
        pass
    finally:
        if cap is not None:
            cap.release()
        cv2.destroyAllWindows()
        log("Stopped.")


# --------------------------------------------------------------------------- autostart

def cmd_autostart(args):
    # Starts the tray app (face_guard_app.py) when you log in.
    osutil.set_startup(args.state == "on")
    log(f"Autostart {args.state}.")


# --------------------------------------------------------------------------- main

def main():
    p = argparse.ArgumentParser(description="Lock your computer when you leave or a stranger appears.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("setup", help="download face models").set_defaults(func=cmd_setup)

    e = sub.add_parser("enroll", help="register your face")
    e.add_argument("--samples", type=int, default=20)
    e.add_argument("--camera", type=int, default=0)
    e.add_argument("--add", action="store_true",
                   help="add to existing samples (e.g. with glasses / different lighting)")
    e.set_defaults(func=cmd_enroll)

    r = sub.add_parser("run", help="start guarding")
    r.add_argument("--away", type=float, default=15, help="seconds without you before locking")
    r.add_argument("--stranger", type=float, default=3,
                   help="seconds an unknown face may be present without you")
    r.add_argument("--threshold", type=float, default=DEFAULT_MATCH,
                   help="match score needed to count as you (higher = stricter)")
    r.add_argument("--interval", type=float, default=0.4, help="seconds between checks")
    r.add_argument("--grace", type=float, default=5, help="seconds of grace after unlocking")
    r.add_argument("--camera", type=int, default=0)
    r.add_argument("--preview", action="store_true", help="show the camera window")
    r.add_argument("--dry-run", action="store_true", help="don't actually lock, just print")
    r.set_defaults(func=cmd_run)

    a = sub.add_parser("autostart", help="start guard at login")
    a.add_argument("state", choices=["on", "off"])
    a.set_defaults(func=cmd_autostart)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
