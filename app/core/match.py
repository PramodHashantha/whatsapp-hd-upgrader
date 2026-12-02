"""Decide whether one file is a higher-quality copy of the same picture/clip."""
import io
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


def size_from_bytes(data):
    """(width, height) from the first bytes of an image file, or None if not in there."""
    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None


def could_be_upgrade(dims, shapes):
    """The same two conditions compare_image() needs for "upgrade": more pixels than,
    and the same shape (either orientation) as, at least one PC photo.
    `shapes` is a list of (width, height) of the PC photos."""
    w, h = dims
    for pw, ph in shapes:
        if w * h <= pw * ph:
            continue
        if abs(pw / ph - w / h) <= ASPECT_TOL or abs(pw / ph - h / w) <= ASPECT_TOL:
            return True
    return False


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


VIDEO_FRAME_POINTS = (0.2, 0.5, 0.8)   # compare frames at 20 %, 50 % and 80 % of the clip
_frame_cache = {}


def video_frame_signature(path, at_seconds):
    """Signature of one video frame (same 16x16 fingerprint as photos), or None."""
    ffmpeg = shutil.which("ffmpeg")
    key = _key(path)
    if not ffmpeg or key is None:
        return None
    ck = (key, round(at_seconds, 2))
    if ck in _frame_cache:
        return _frame_cache[ck]
    sig = None
    try:
        r = subprocess.run([ffmpeg, "-loglevel", "error", "-ss", "%.2f" % at_seconds, "-i", path,
                            "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                           capture_output=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.stdout:
            with Image.open(io.BytesIO(r.stdout)) as im:
                sig = im.convert("L").resize((16, 16), Image.LANCZOS).tobytes()
    except Exception:
        sig = None
    _frame_cache[ck] = sig
    return sig


def video_diff(low, hd, dl, dh):
    """Largest frame difference between two clips at the same relative points, or None."""
    worst = 0.0
    for frac in VIDEO_FRAME_POINTS:
        a, b = video_frame_signature(low, dl * frac), video_frame_signature(hd, dh * frac)
        if a is None or b is None:
            return None
        worst = max(worst, sum(abs(x - y) for x, y in zip(a, b)) / len(a))
    return worst


def compare_video(low, hd):
    """Return (verdict, reason). Needs ffmpeg: same length AND the same frames.

    Length alone is not enough - different clips often have the same length.
    """
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return ("different", "videos need ffmpeg to compare - not checked")
    dl, dh = video_duration(low), video_duration(hd)
    if dl is None or dh is None:
        return ("different", "could not read video")
    if abs(dl - dh) > DURATION_TOL:
        return ("different", "different clip (%.1fs vs %.1fs)" % (dl, dh))
    diff = video_diff(low, hd, dl, dh)
    if diff is None:
        return ("different", "could not read video frames")
    if diff > SAME_PICTURE_MAX_DIFF:
        return ("different", "different clip (frame score %.1f)" % diff)
    ls, hs = os.path.getsize(low), os.path.getsize(hd)
    if hs < ls * VIDEO_MIN_GAIN:
        return ("already", "phone copy is not larger")
    return ("upgrade", "%d KB -> %d KB, same clip (%.1fs, frame score %.1f)"
            % (ls // 1024, hs // 1024, dh, diff))
