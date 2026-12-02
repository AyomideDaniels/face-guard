# Face Guard

A small Windows tray app that locks your PC when you're not at it, using your webcam.

Every 15 minutes it switches the camera on for 1–3 seconds to check that you're at the screen:

- **You're there:** the camera switches off again and nothing happens.
- **Someone else is there:** it saves a photo of them and locks Windows immediately.
- **Nobody is there:** it watches silently for 15 seconds. If you come back, nothing happens; otherwise it locks.

There are no warnings or pop-ups before it locks. Face recognition runs entirely on your PC with OpenCV's
[YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) and
[SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface) models. No images
or face data leave your machine.

## Install

1. Download `FaceGuard.exe` from the [latest release](../../releases/latest).
2. Put it in a folder of its own, for example `Documents\FaceGuard`. It keeps its settings and your saved face in that folder.
3. Double-click it. On the first run it:
   - downloads the face models (about 40 MB),
   - asks you to look at the camera so it can save your face (move your head slowly until it reaches 20/20),
   - sets itself to start with Windows.

After that, it runs as an eye icon in the system tray. If you don't see it, click the `^` arrow next to the clock.

## Tray menu (right-click the icon)

| Item | What it does |
|---|---|
| Check now | Run a check right away (handy for testing) |
| Pause | Stop checking until you turn it back on |
| Check every | 1, 5, 10, 15, 30 or 60 minutes |
| Re-scan my face | Save your face again (e.g. new glasses, new lighting) |
| Open intruder photos | Photos of unknown faces it locked for |
| Start with Windows | Turn auto-start on/off |
| Quit | Close Face Guard |

The icon is green while idle, blue while the camera is on, and grey while paused.

## Settings

`settings.json` (next to the .exe) is created on first run. Quit the app, edit the file, and start the app again:

| Key | Default | Meaning |
|---|---|---|
| `interval_minutes` | 15 | Time between checks |
| `check_seconds` | 3 | How long the camera looks for you |
| `countdown_seconds` | 15 | How long it waits for you to come back before locking |
| `threshold` | 0.40 | How closely a face must match yours. Higher is stricter; try 0.36 if it often doesn't recognise you |
| `camera` | 0 | Which webcam to use |

## Limitations

- **Not a replacement for your password.** It only *locks* Windows; you still unlock it the normal way.
- **No liveness check.** A photo of your face held up to the camera could pass as you.
- **Snapshots are private.** Photos in `intruders/` and your face samples in `data/` stay on your PC. Don't share that folder.

## Run from source

Requires Windows and Python 3.10+.

```powershell
pip install -r requirements.txt
python face_guard.py setup          # download models
python face_guard_app.py            # tray app (add --test to never actually lock)
```

`face_guard.py` also has command-line modes: `enroll`, `run --preview --dry-run` (continuous watching with a live
camera window), and `autostart on|off`.

### Build the .exe

```powershell
python -m PyInstaller --onefile --windowed --name FaceGuard --hidden-import pystray._win32 face_guard_app.py
```

## License

MIT. See [LICENSE](LICENSE). The face models are from OpenCV Zoo and are licensed under Apache 2.0.
