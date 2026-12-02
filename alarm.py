"""
Intruder alarm sound for Face Guard.

Plays an audio file (MP3, WAV, WMA or M4A) through Windows' built-in media
player engine (MCI), so no extra libraries are needed. Custom sounds are
limited to 500 KB so the alarm stays short.
"""

import ctypes
import math
import shutil
import struct
import threading
import wave
from pathlib import Path

import face_guard as fg

SOUNDS = fg.HERE / "sounds"
DEFAULT_SOUND = SOUNDS / "default_alarm.wav"
MAX_BYTES = 500 * 1024
ALLOWED = {".mp3", ".wav", ".wma", ".m4a"}

_winmm = ctypes.windll.winmm
_play_lock = threading.Lock()


class AlarmError(Exception):
    pass


def _mci(cmd):
    buf = ctypes.create_unicode_buffer(256)
    err = _winmm.mciSendStringW(cmd, buf, 255, None)
    if err:
        msg = ctypes.create_unicode_buffer(256)
        _winmm.mciGetErrorStringW(err, msg, 255)
        raise AlarmError(msg.value or f"MCI error {err}")
    return buf.value


def make_default_sound():
    """A 2.4 s two-tone siren, generated once (about 75 KB)."""
    if DEFAULT_SOUND.exists():
        return DEFAULT_SOUND
    SOUNDS.mkdir(exist_ok=True)
    rate, frames = 16000, []
    for i in range(int(rate * 2.4)):
        t = i / rate
        freq = 1400 if int(t * 4) % 2 == 0 else 950
        frames.append(struct.pack("<h", int(0.6 * 32767 * math.sin(2 * math.pi * freq * t))))
    with wave.open(str(DEFAULT_SOUND), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(frames))
    return DEFAULT_SOUND


def check_file(path):
    """Raise AlarmError if the file can't be used as an alarm."""
    path = Path(path)
    if not path.is_file():
        raise AlarmError("File not found.")
    if path.suffix.lower() not in ALLOWED:
        raise AlarmError("Use an MP3, WAV, WMA or M4A file.")
    size = path.stat().st_size
    if size > MAX_BYTES:
        raise AlarmError(f"That file is {size / 1024:.0f} KB. The limit is "
                         f"{MAX_BYTES // 1024} KB - pick a shorter sound.")
    # Make sure Windows can actually open it.
    alias = "fg_check"
    try:
        _mci(f'open "{path}" type mpegvideo alias {alias}')
    except AlarmError:
        raise AlarmError("Windows can't play that file - it may be damaged "
                         "or not really an audio file.") from None
    _mci(f"close {alias}")


# ----- sound library (every file in the sounds folder) -----

def list_sounds():
    """All usable sounds, built-in siren first."""
    make_default_sound()
    others = sorted((p for p in SOUNDS.iterdir()
                     if p.is_file() and p.suffix.lower() in ALLOWED and p != DEFAULT_SOUND),
                    key=lambda p: p.name.lower())
    return [DEFAULT_SOUND] + others


def resolve(name):
    """Turn a saved sound name (or old full path) into a playable file."""
    if name:
        p = SOUNDS / Path(name).name
        if p.exists():
            return p
    return make_default_sound()


def add_sound(src):
    """Validate `src` and copy it into the library. Returns the new path."""
    check_file(src)
    src = Path(src)
    SOUNDS.mkdir(exist_ok=True)
    dest, n = SOUNDS / src.name, 2
    while dest.exists():
        dest = SOUNDS / f"{src.stem} ({n}){src.suffix}"
        n += 1
    shutil.copyfile(src, dest)
    return dest


def remove_sound(name):
    p = SOUNDS / Path(name).name
    if p == DEFAULT_SOUND:
        raise AlarmError("The built-in siren can't be removed.")
    if p.exists():
        p.unlink()


def play_blocking(path):
    path = resolve(path) if not (path and Path(path).is_absolute()) else Path(path)
    if not path.exists():
        path = make_default_sound()
    with _play_lock:  # never two alarms on top of each other
        alias = "fg_alarm"
        try:
            _mci(f"close {alias}")
        except AlarmError:
            pass
        _mci(f'open "{path}" type mpegvideo alias {alias}')
        try:
            _mci(f"setaudio {alias} volume to 1000")
        except AlarmError:
            pass
        try:
            _mci(f"play {alias} wait")
        finally:
            _mci(f"close {alias}")


def stop():
    try:
        _mci("stop fg_alarm")
    except AlarmError:
        pass


def play(path=None):
    """Play the alarm in the background (returns immediately)."""
    def run():
        try:
            play_blocking(path)
        except Exception as e:
            fg.log(f"alarm sound failed: {e}")
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t
