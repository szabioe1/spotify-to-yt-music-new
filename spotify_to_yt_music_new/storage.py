"""Where files are kept, and how logins are encrypted.

Logins are never written to disk unencrypted:
  Windows       encrypted with DPAPI, so only this Windows account on this PC can read them
  macOS, Linux  kept in the system keychain (Keychain, GNOME Keyring, KWallet)
  no keychain   kept in memory only, so they are gone when the app closes
"""
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

APP = "spotify-to-yt-music-new"
TEMP_PREFIX = "spotify-to-yt-music-new-login-"
_memory = {}            # logins on systems without a keychain


def data_dir():
    """The app's own folder. SPOTIFY_TO_YT_MUSIC_NEW_DATA overrides the usual place."""
    if os.environ.get("SPOTIFY_TO_YT_MUSIC_NEW_DATA"):
        folder = Path(os.environ["SPOTIFY_TO_YT_MUSIC_NEW_DATA"]).expanduser()
    elif sys.platform == "win32":
        folder = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "spotify-to-yt-music-new"
    elif sys.platform == "darwin":
        folder = Path.home() / "Library/Application Support/spotify-to-yt-music-new"
    else:
        folder = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "spotify-to-yt-music-new"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def write_file(path, data):
    """Replaces the file in one step, so a crash can't leave half of it. Only this user can read it."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
        f.write(data)
    tmp.replace(path)


def read_json(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default


def write_json(path, data, indent=None):
    write_file(path, json.dumps(data, ensure_ascii=False, indent=indent).encode())


def lock_copying():
    """An open file that keeps other windows and commands from copying until it's closed. Two at
    once would overwrite each other's progress. The system releases it after a crash.
    """
    file = open(data_dir() / "copying.lock", "a")
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        raise RuntimeError("Another window or command is copying. Wait until it's finished.") from None
    return file


# --- logins

def _dpapi(function, data):
    """Encrypts or decrypts with the key Windows keeps for the signed-in user."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

    def blob(raw):
        return Blob(len(raw), ctypes.cast(ctypes.create_string_buffer(raw, len(raw)), ctypes.POINTER(ctypes.c_char)))
    source, extra, out = blob(data), blob(APP.encode()), Blob()
    ui_forbidden = 1
    if not getattr(ctypes.WinDLL("crypt32", use_last_error=True), function)(
            ctypes.byref(source), None, ctypes.byref(extra), None, None, ui_forbidden, ctypes.byref(out)):
        raise OSError(f"Windows couldn't encrypt or decrypt the login (error {ctypes.get_last_error()})")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        free = ctypes.WinDLL("kernel32").LocalFree
        free.argtypes = [ctypes.c_void_p]
        free(ctypes.cast(out.data, ctypes.c_void_p))


def _keychain():
    try:
        import keyring
        keyring.get_password(APP, "test")
        return keyring
    except Exception:
        return None


def _login_file(name):
    return data_dir() / f"{name}.login"


def save_login(name, data):
    text = json.dumps(data)
    if sys.platform == "win32":
        write_file(_login_file(name), _dpapi("CryptProtectData", text.encode()))
        return
    _memory[name] = text
    keychain = _keychain()
    if keychain:
        keychain.set_password(APP, name, text)


def load_login(name):
    """The saved login, or {} without one. One copied from another PC or user can't be read."""
    if sys.platform == "win32":
        try:
            return json.loads(_dpapi("CryptUnprotectData", _login_file(name).read_bytes()))
        except (OSError, ValueError):
            return {}
    keychain = _keychain()
    return json.loads(_memory.get(name) or (keychain and keychain.get_password(APP, name)) or "{}")


def forget_login(name):
    if sys.platform == "win32":
        _login_file(name).unlink(missing_ok=True)
        return
    _memory.pop(name, None)
    keychain = _keychain()
    if keychain and keychain.get_password(APP, name) is not None:
        keychain.delete_password(APP, name)


def remove_leftovers():
    """Deletes temporary login folders that a crash or power cut left behind."""
    for folder in Path(tempfile.gettempdir()).glob(TEMP_PREFIX + "*"):
        try:
            if time.time() - folder.stat().st_mtime > 3600:
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass
