"""Decide whether one file is a higher-quality copy of the same picture/clip."""
import json
import os
import shutil
import subprocess
import threading

from PIL import Image, ImageOps

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
VIDEO_EXT = {".mp4", ".3gp", ".mov", ".mkv"}
SAME_PICTURE_MAX_DIFF = 3.0   # same photo 0-1.5; different/burst shots >= 5
ASPECT_TOL = 0.02
DURATION_TOL = 0.5            # seconds
VIDEO_MIN_GAIN = 1.05         # HD video must be at least 5 % larger
LOWRES_LONG_SIDE = 1600

_lock = threading.Lock()
_sig_cache = {}
_dur_cache = {}


def kind_of(name):
    ext = os.path.splitext(name)[1].lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    return None


def image_size(path):
    """(width, height) as stored in the file (EXIF rotation not applied), or None."""
    try:
        with Image.open(path) as im:
            return im.size
    except Exception:
        return None


def _key(path):
    try:
        st = os.stat(path)
        return (os.path.abspath(path), st.st_size, st.st_mtime_ns)
    except OSError:
        return None


def signature(path):
    """16x16 grayscale thumbnail bytes (EXIF rotation applied), cached; None if unreadable."""
    key = _key(path)
    if key is None:
        return None
    with _lock:
        if key in _sig_cache:
            return _sig_cache[key]
    try:
        with Image.open(path) as im:
            im.draft("L", (128, 128))  # fast JPEG decode at reduced size
            im = ImageOps.exif_transpose(im).convert("L")
            sig = im.resize((16, 16), Image.LANCZOS).tobytes()
    except Exception:
        sig = None
    with _lock:
        _sig_cache[key] = sig
    return sig


def picture_diff(a, b):
    sa, sb = signature(a), signature(b)
    if sa is None or sb is None:
        return None
    return sum(abs(x - y) for x, y in zip(sa, sb)) / len(sa)


def video_duration(path):
    ffprobe = shutil.which("ffprobe")
    key = _key(path)
    if not ffprobe or key is None:
        return None
    if key in _dur_cache:
        return _dur_cache[key]
    try:
        r = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "json", path], capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        dur = float(json.loads(r.stdout)["format"]["duration"])
    except Exception:
        dur = None
    _dur_cache[key] = dur
    return dur


def compare_image(low, hd):
    """Return (verdict, reason); verdict in {"upgrade", "already", "different"}."""
    ld, hdim = image_size(low), image_size(hd)
    if not ld or not hdim:
        return ("different", "could not read image")
    diff = picture_diff(low, hd)
    if diff is None:
        return ("different", "could not read image")
    same_aspect = abs(ld[0] / ld[1] - hdim[0] / hdim[1]) <= ASPECT_TOL
    rotated = abs(ld[0] / ld[1] - hdim[1] / hdim[0]) <= ASPECT_TOL
    if not (same_aspect or rotated) or diff > SAME_PICTURE_MAX_DIFF:
        return ("different", "different picture (score %.1f)" % diff)
    if hdim[0] * hdim[1] <= ld[0] * ld[1]:
        return ("already", "phone copy is not higher resolution")
    return ("upgrade", "%dx%d -> %dx%d (score %.1f)" % (ld + hdim + (diff,)))


def compare_video(low, hd):
    """Return (verdict, reason); length must match when ffprobe is available."""
    dl, dh = video_duration(low), video_duration(hd)
    if dl is not None and dh is not None and abs(dl - dh) > DURATION_TOL:
        return ("different", "different clip (%.1fs vs %.1fs)" % (dl, dh))
    ls, hs = os.path.getsize(low), os.path.getsize(hd)
    if hs < ls * VIDEO_MIN_GAIN:
        return ("already", "phone copy is not larger")
    how = "same length %.1fs" % dh if dh is not None else "length not checked (no ffprobe)"
    return ("upgrade", "%d KB -> %d KB, %s" % (ls // 1024, hs // 1024, how))
