"""Read-only access to the phone's WhatsApp media through adb.

Only `adb devices`, `adb shell find/stat` and `adb pull` are used - nothing on
the phone is ever changed.
"""
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass

from .match import kind_of

ROOTS = [
    "/sdcard/Android/media/com.whatsapp/WhatsApp/Media",
    "/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media",
    "/sdcard/WhatsApp/Media",
    "/sdcard/WhatsApp Business/Media",
]
MEDIA_DIRS = ("WhatsApp Images", "WhatsApp Video")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class PullError(Exception):
    pass


@dataclass
class Device:
    serial: str
    state: str   # "device" | "unauthorized" | "offline" | ...
    model: str


@dataclass
class PhoneFile:
    path: str
    size: int
    mtime: int
    kind: str


def find_adb():
    here = os.path.dirname(os.path.abspath(sys.argv[0] or __file__))
    candidates = []
    if getattr(sys, "_MEIPASS", None):
        candidates.append(os.path.join(sys._MEIPASS, "platform-tools", "adb.exe"))
    candidates.append(os.path.join(here, "platform-tools", "adb.exe"))
    for c in candidates:
        if os.path.isfile(c):
            return c
    found = shutil.which("adb")
    if found:
        return found
    pk = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    if os.path.isdir(pk):
        for d in os.listdir(pk):
            exe = os.path.join(pk, d, "platform-tools", "adb.exe")
            if d.startswith("Google.PlatformTools") and os.path.isfile(exe):
                return exe
    return None


class Adb:
    def __init__(self, path, serial=None):
        self.path, self.serial = path, serial
        self.base = [path] + (["-s", serial] if serial else [])

    def run(self, *args, timeout=600):
        return subprocess.run(self.base + list(args), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              creationflags=_NO_WINDOW)

    def run_raw(self, *args, timeout=600):
        """Like run(), but stdout is raw bytes (for `exec-out`)."""
        return subprocess.run(self.base + list(args), capture_output=True, timeout=timeout,
                              creationflags=_NO_WINDOW)

    def shell(self, *words, timeout=600):
        # adb joins shell arguments with spaces and hands them to the phone's
        # shell, so each word must be quoted for paths with spaces to survive.
        return self.run("shell", " ".join(shlex.quote(w) for w in words), timeout=timeout)


def list_devices(adb_path):
    r = subprocess.run([adb_path, "devices", "-l"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=30, creationflags=_NO_WINDOW)
    devices = []
    for line in r.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        devices.append(Device(parts[0], parts[1], model.replace("_", " ")))
    return devices


def device_name(adb, fallback=""):
    """Friendly phone name ("Redmi 12C"), else the model code."""
    for prop in ("ro.product.marketname", "ro.product.vendor.marketname"):
        try:
            name = adb.shell("getprop", prop, timeout=10).stdout.strip()
        except Exception:
            name = ""
        if name:
            return name
    return fallback


def _parse_listing(root, text):
    files = []
    for line in text.splitlines():
        try:
            size, mtime, path = line.strip().split("|", 2)
            size, mtime = int(size), int(mtime)
        except ValueError:
            continue
        path = path.replace("//", "/")
        if not path.startswith(root + "/"):
            continue
        parts = path[len(root) + 1:].split("/")
        if parts[0] not in MEDIA_DIRS or any(p.startswith(".") for p in parts):
            continue
        kind = kind_of(parts[-1])
        if kind:
            files.append(PhoneFile(path, size, mtime, kind))
    return files


def list_media(adb, progress):
    progress.stage("Listing phone", total=len(ROOTS))
    files = []
    for root in ROOTS:
        progress.check()
        # `find -exec stat {} +` aborts with "Argument list too long" on big
        # folders (toybox), so stream names through xargs instead.
        dirs = " ".join(shlex.quote(root + "/" + d + "/") for d in MEDIA_DIRS)
        cmd = "find %s -type f -print0 2>/dev/null | xargs -0 stat -c %s 2>/dev/null" % (
            dirs, shlex.quote("%s|%Y|%n"))
        r = adb.run("shell", cmd)
        files += _parse_listing(root, r.stdout)
        progress.advance(1, message="%d files found" % len(files))
    return files


def peek_headers(adb, paths, nbytes=16384, batch=80, progress=None):
    """First `nbytes` of each phone file, streamed without copying the files.

    A photo's width and height live near the start of the file, so this tells
    the resolution of hundreds of files for the cost of a few MB.
    Returns {path: bytes}; files that could not be read are missing or empty.
    """
    out = {}
    for start in range(0, len(paths), batch):
        if progress:
            progress.check()
        chunk = paths[start:start + batch]
        token = secrets.token_hex(8)
        parts = ["printf '\\n%s:%d\\n'; head -c %d %s 2>/dev/null" % (token, i, nbytes, shlex.quote(p))
                 for i, p in enumerate(chunk)]
        try:
            r = adb.run_raw("exec-out", "; ".join(parts), timeout=300)
            data = r.stdout
        except subprocess.TimeoutExpired:
            data = b""
        pieces = re.split(b"\n" + token.encode() + rb":(\d+)\n", data)
        for idx, body in zip(pieces[1::2], pieces[2::2]):
            out[chunk[int(idx)]] = body
        if progress:
            progress.advance(len(chunk))
    return out


def pull(adb, remote, local):
    """Copy one file from the phone; a half-finished copy never gets the real name."""
    os.makedirs(os.path.dirname(local), exist_ok=True)
    part = local + ".part"
    try:
        r = adb.run("pull", "-a", remote, part)
    except subprocess.TimeoutExpired:
        r = None
    if r is None or r.returncode != 0 or not os.path.isfile(part):
        if os.path.exists(part):
            os.remove(part)
        msg = (r.stderr or r.stdout).strip() if r else "timed out"
        raise PullError(msg or "copy failed")
    os.replace(part, local)
