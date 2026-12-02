"""
Windows / macOS differences in one place: where data lives, locking the
screen, start-at-login, opening files, dialogs and single-instance checks.
"""

import ctypes
import os
import subprocess
import sys
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
FROZEN = getattr(sys, "frozen", False)
APP_ID = "io.github.ayomidedaniels.faceguard"


def data_dir():
    """Where settings, your face, photos and sounds are kept."""
    if IS_MAC and FROZEN:
        # Inside a .app bundle the program folder is read-only.
        d = Path.home() / "Library" / "Application Support" / "FaceGuard"
    elif FROZEN:
        d = Path(sys.executable).resolve().parent
    else:
        d = Path(__file__).resolve().parent
    d.mkdir(parents=True, exist_ok=True)
    return d


def self_command(*args):
    """Command line that starts this program again (for helper windows / login)."""
    if FROZEN:
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve().parent / "face_guard_app.py"), *args]


# --------------------------------------------------------------------------- screen lock

def lock_screen():
    if IS_WIN:
        ctypes.windll.user32.LockWorkStation()
    elif IS_MAC:
        try:
            login = ctypes.CDLL("/System/Library/PrivateFrameworks/login.framework/"
                                "Versions/Current/login")
            login.SACLockScreenImmediate()
        except OSError:
            subprocess.run(["pmset", "displaysleepnow"])
    else:
        subprocess.run(["loginctl", "lock-session"])


def screen_locked():
    if IS_WIN:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq LogonUI.exe", "/NH"],
                             capture_output=True, text=True,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return "LogonUI.exe" in out
    if IS_MAC:
        try:
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
            cg.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p
            cf.CFStringCreateWithCString.restype = ctypes.c_void_p
            cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p,
                                                     ctypes.c_uint32]
            cf.CFDictionaryGetValue.restype = ctypes.c_void_p
            cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            cf.CFBooleanGetValue.restype = ctypes.c_bool
            cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
            cf.CFRelease.argtypes = [ctypes.c_void_p]
            d = cg.CGSessionCopyCurrentDictionary()
            if not d:
                return False
            key = cf.CFStringCreateWithCString(None, b"CGSSessionScreenIsLocked", 0x08000100)
            v = cf.CFDictionaryGetValue(d, key)
            locked = bool(v) and cf.CFBooleanGetValue(v)
            cf.CFRelease(key)
            cf.CFRelease(d)
            return locked
        except OSError:
            return False
    return False


# --------------------------------------------------------------------------- start at login

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / f"{APP_ID}.plist"


def _mac_login_args():
    if FROZEN:
        app = Path(sys.executable).resolve().parents[2]  # .../FaceGuard.app
        if app.suffix == ".app":
            return ["/usr/bin/open", "-a", str(app)]
    return self_command()


def startup_enabled():
    if IS_WIN:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
                winreg.QueryValueEx(k, "FaceGuard")
                return True
        except OSError:
            return False
    if IS_MAC:
        return LAUNCH_AGENT.exists()
    return False


def set_startup(on):
    if IS_WIN:
        import winreg
        if FROZEN:
            cmd = f'"{sys.executable}"'
        else:
            pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
            cmd = f'"{pyw}" "{self_command()[1]}"'
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, "FaceGuard", 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, "FaceGuard")
                except FileNotFoundError:
                    pass
    elif IS_MAC:
        if on:
            import plistlib
            LAUNCH_AGENT.parent.mkdir(parents=True, exist_ok=True)
            with open(LAUNCH_AGENT, "wb") as f:
                plistlib.dump({"Label": APP_ID, "ProgramArguments": _mac_login_args(),
                               "RunAtLoad": True}, f)
        elif LAUNCH_AGENT.exists():
            LAUNCH_AGENT.unlink()


def startup_label():
    return "Start Face Guard when Windows starts" if IS_WIN else "Start Face Guard when I log in"


# --------------------------------------------------------------------------- misc

def open_path(path):
    if IS_WIN:
        os.startfile(path)
    elif IS_MAC:
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def message_box(text, title="Face Guard"):
    if IS_WIN:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)
    elif IS_MAC:
        esc = text.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(["osascript", "-e",
                        f'display dialog "{esc}" with title "{title}" '
                        f'buttons {{"OK"}} default button 1'], capture_output=True)
    else:
        print(f"{title}: {text}")


_lock_handle = None


def single_instance():
    """True if no other copy of Face Guard is running."""
    global _lock_handle
    if IS_WIN:
        ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\FaceGuardSingleInstance")
        return ctypes.windll.kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    import fcntl
    _lock_handle = open(data_dir() / ".lock", "w")
    try:
        fcntl.flock(_lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False
