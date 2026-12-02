# Face Guard

A small app for **Windows and macOS** that locks your computer when you're not at it, using your webcam.

Every 15 minutes it switches the camera on for 1–3 seconds to check that you're at the screen:

- **You're there:** the camera switches off again and nothing happens.
- **Someone else is clearly there:** it saves a photo of them, locks the screen immediately and plays an alarm sound.
- **Nobody is there:** it watches silently for 15 seconds. If you come back, nothing happens; otherwise it locks, with no sound.

There are no warnings or pop-ups before it locks. Face recognition runs entirely on your computer with OpenCV's
[YuNet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) and
[SFace](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface) models. No images
or face data leave your machine.

## Install on Windows

1. Download `FaceGuard.exe` from the [latest release](../../releases/latest).
2. Put it in a folder of its own, for example `Documents\FaceGuard`. It keeps its settings and your saved face in that folder.
3. Double-click it. If Windows shows "Windows protected your PC", click **More info → Run anyway** (the app isn't code-signed).
4. On the first run it:
   - downloads the face models (about 40 MB),
   - asks you to look at the camera so it can save your face (move your head slowly until it reaches 20/20),
   - sets itself to start with Windows.

After that, it runs as an eye icon in the system tray. If you don't see it, click the `^` arrow next to the clock.

## Install on Mac (Apple Silicon: M1 and newer)

1. Download `FaceGuard-macOS.zip` from the [latest release](../../releases/latest) and double-click it to unzip.
2. Drag **FaceGuard.app** into your **Applications** folder.
3. The app isn't notarised by Apple, so the first time:
   - **Right-click** (or Control-click) FaceGuard.app, choose **Open**, then click **Open** again.
   - On macOS 15 and newer, if that doesn't offer Open, go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.
4. Allow camera access when macOS asks.
5. On the first run it downloads the face models, asks you to look at the camera to save your face, and sets itself to start when you log in.

After that it runs as an eye icon in the **menu bar** at the top-right of the screen (it has no Dock icon).
On a Mac, your settings, saved face, photos and sounds are kept in `~/Library/Application Support/FaceGuard`.

## Dashboard

Click the tray / menu-bar icon and choose **Open dashboard**. It has four tabs:

| Tab | What's there |
|---|---|
| **Settings** | How often to check (1–240 min), how long to look, how long to wait before locking, face-match strictness, start at login, Re-scan my face |
| **Alarm sounds** | Turn the intruder alarm on or off, choose which sound plays, add your own sounds (**max 500 KB each**; MP3, WAV or M4A, plus WMA on Windows), play or remove a sound |
| **Intruder photos** | Thumbnails of every unknown face it locked for; click to open a photo, or delete one or all |
| **Activity log** | Every check, lock and unlock |

Pause and Check now are at the top of the dashboard. The icon's menu also has Open dashboard, Check now,
Pause and Quit. The icon is green while idle, blue while the camera is on, and grey while paused.

The alarm only sounds for a clear, front-facing face that is definitely not yours. A face at the edge of the
picture, turned away or in the dark (for example you walking off) counts as "nobody", so it locks silently.

Settings are saved in `settings.json` and your sounds in `sounds/` (next to the .exe on Windows; in
`~/Library/Application Support/FaceGuard` on a Mac).

## Limitations

- **Not a replacement for your password.** It only *locks* the screen; you still unlock it the normal way.
- **No liveness check.** A photo of your face held up to the camera could pass as you.
- **Snapshots are private.** Photos in `intruders/` and your face samples in `data/` stay on your computer. Don't share that folder.
- **Mac builds are for Apple Silicon** (M1 and newer). Intel Macs can run it from source.

## Run from source

Requires Windows or macOS and Python 3.10+.

```powershell
pip install -r requirements.txt
python face_guard.py setup          # download models
python face_guard_app.py            # tray app (add --test to never actually lock)
```

`face_guard.py` also has command-line modes: `enroll`, `run --preview --dry-run` (continuous watching with a live
camera window), and `autostart on|off`.

### Build

Windows:

```powershell
python -m PyInstaller --onefile --windowed --name FaceGuard --hidden-import pystray._win32 face_guard_app.py
```

macOS: the Mac app is built automatically by [GitHub Actions](.github/workflows/build-macos.yml) on a Mac
runner whenever a release is published, and attached to the release as `FaceGuard-macOS.zip`.

## License

MIT. See [LICENSE](LICENSE). The face models are from OpenCV Zoo and are licensed under Apache 2.0.
