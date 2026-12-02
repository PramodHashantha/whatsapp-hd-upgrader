#!/usr/bin/env python3
"""
hd_replace.py - replace low-quality WhatsApp downloads with the HD copies
copied from the phone (e.g. ...\\WhatsApp Images\\Private).

Matching is by file name (IMG-20261127-WA0005.jpg). A file is replaced only if
the HD copy is clearly better AND is the same picture/clip:
  * images: HD has more pixels, the same aspect ratio, and (when Pillow is
    installed) the same picture content - so a name clash with a different
    photo (another chat, WhatsApp Business, a burst shot) is never written over
  * videos / other files: HD copy is at least 5% larger, and (when ffprobe is
    available) has the same duration
Names like "IMG-...-WA0005(1).jpg" are matched to "IMG-...-WA0005.jpg".
If several different HD files share a name and none can be confirmed as the
same picture, the file is skipped as "ambiguous" instead of guessing.

DRY RUN by default. Nothing changes unless you pass --apply.
Originals are backed up before replacing (default: "<target>_lowres_backup").
At the end it prints a resolution check (how many images are above 1600 px).

Examples:
  python hd_replace.py --hd "D:\\PhoneCopy" --target "C:\\Users\\me\\Downloads\\WhatsApp"
  python hd_replace.py --hd "D:\\PhoneCopy\\Images" --hd "D:\\PhoneCopy\\Video" ^
         --target "C:\\Users\\me\\Downloads\\WhatsApp" --apply
  python hd_replace.py --verify --target "C:\\Users\\me\\Downloads\\WhatsApp"
"""
import argparse
import csv
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:  # shared with the HD Upgrader app; needs Pillow
    from app.core import match as _match
    from app.core.match import ASPECT_TOL, DURATION_TOL, LOWRES_LONG_SIDE, SAME_PICTURE_MAX_DIFF
    Image = True  # content check available
except ImportError:  # Pillow missing - content check off
    _match = Image = None
    LOWRES_LONG_SIDE, SAME_PICTURE_MAX_DIFF, ASPECT_TOL, DURATION_TOL = 1600, 3.0, 0.02, 0.5

IMAGE_EXT = {".jpg", ".jpeg"}
OTHER_EXT = {".png", ".webp", ".mp4", ".3gp", ".mov", ".mkv", ".gif", ".opus"}
VIDEO_EXT = {".mp4", ".3gp", ".mov", ".mkv"}
DUP_SUFFIX = re.compile(r"\s*\(\d+\)$")
ALREADY_HD = "already HD (upgraded earlier)"


def jpeg_size(path):
    """Return (width, height) of a JPEG without external libraries, or None."""
    try:
        with open(path, "rb") as f:
            if f.read(2) != b"\xff\xd8":
                return None
            while True:
                b = f.read(1)
                while b and b != b"\xff":
                    b = f.read(1)
                while b == b"\xff":
                    b = f.read(1)
                if not b:
                    return None
                marker = b[0]
                if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                    continue
                if marker == 0xD9:
                    return None
                seg = f.read(2)
                if len(seg) < 2:
                    return None
                length = struct.unpack(">H", seg)[0]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                              0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    data = f.read(5)
                    if len(data) < 5:
                        return None
                    h, w = struct.unpack(">xHH", data)[0:2]
                    return (w, h)
                f.seek(length - 2, 1)
    except OSError:
        return None


def canon(name):
    """'IMG-1-WA0005(1).JPG' -> 'img-1-wa0005.jpg' (lowercase, dup suffix removed)."""
    stem, ext = os.path.splitext(name)
    stem = DUP_SUFFIX.sub("", stem.strip())
    return (stem + ext).lower()


def is_media(name):
    ext = os.path.splitext(name)[1].lower()
    return ext in IMAGE_EXT or ext in OTHER_EXT


def walk(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if is_media(fn):
                yield os.path.join(dirpath, fn)


def picture_signature(path):
    """16x16 grayscale thumbnail (EXIF rotation applied), or None without Pillow."""
    return _match.signature(path) if _match else None


def picture_diff(a, b):
    return _match.picture_diff(a, b) if _match else None


_ffprobe = shutil.which("ffprobe")


def duration(path):
    if not _ffprobe:
        return None
    try:
        r = subprocess.run([_ffprobe, "-v", "error", "-show_entries", "format=duration",
                            "-of", "json", path], capture_output=True, text=True, timeout=30)
        return float(json.loads(r.stdout)["format"]["duration"])
    except Exception:
        return None


def build_hd_index(hd_dirs):
    """canonical name -> list of (path, size); identical copies kept once."""
    index = {}
    for root in hd_dirs:
        for p in walk(root):
            key = canon(os.path.basename(p))
            size = os.path.getsize(p)
            lst = index.setdefault(key, [])
            if not any(s == size for _, s in lst):
                lst.append((p, size))
    return index


def build_content_index(hd_dirs):
    """For --by-content: every HD image, matched later by picture, not name."""
    paths = []
    for root in hd_dirs:
        paths += [p for p in walk(root) if os.path.splitext(p)[1].lower() in IMAGE_EXT]
    return [(p, os.path.getsize(p)) for p in paths if picture_signature(p) is not None]


def content_candidates(target, hd_list):
    """HD images that show the same picture as target (diff <= threshold)."""
    out = []
    for p, size in hd_list:
        d = picture_diff(target, p)
        if d is not None and d <= SAME_PICTURE_MAX_DIFF:
            out.append((p, size))
    return out


def check_image(target, hd_path, t_dim):
    """Return (ok, reason, hd_dim, pixels)."""
    h_dim = jpeg_size(hd_path)
    if not t_dim or not h_dim:
        return (False, "could not read image dimensions", h_dim, 0)
    t_px, h_px = t_dim[0] * t_dim[1], h_dim[0] * h_dim[1]
    if h_px <= t_px:
        if max(t_dim) > LOWRES_LONG_SIDE:
            return (False, ALREADY_HD, h_dim, h_px)
        return (False, "HD copy is not higher resolution (%dx%d)" % h_dim, h_dim, h_px)
    same_aspect = abs(t_dim[0] / t_dim[1] - h_dim[0] / h_dim[1]) <= ASPECT_TOL
    rotated = abs(t_dim[0] / t_dim[1] - h_dim[1] / h_dim[0]) <= ASPECT_TOL
    d = picture_diff(target, hd_path)
    if d is not None:
        # Pillow available: content decides (it also handles EXIF-rotated copies)
        if (same_aspect or rotated) and d <= SAME_PICTURE_MAX_DIFF:
            return (True, "%dx%d -> %dx%d (content match %.1f)" % (t_dim + h_dim + (d,)), h_dim, h_px)
        return (False, "different picture with the same name (diff %.1f)" % d, h_dim, h_px)
    if same_aspect:
        return (True, "%dx%d -> %dx%d" % (t_dim + h_dim), h_dim, h_px)
    if rotated:
        return (False, "HD copy is rotated - install Pillow to verify it", h_dim, h_px)
    return (False, "different aspect ratio - name clash", h_dim, h_px)


def check_other(target, hd_path, hd_size):
    t_size = os.path.getsize(target)
    if hd_size == t_size:
        return (False, ALREADY_HD)
    if hd_size <= t_size * 1.05:
        return (False, "HD copy not larger")
    if os.path.splitext(target)[1].lower() in VIDEO_EXT:
        dt, dh = duration(target), duration(hd_path)
        if dt is not None and dh is not None:
            if abs(dt - dh) > DURATION_TOL:
                return (False, "different clip with the same name (%.1fs vs %.1fs)" % (dt, dh))
            return (True, "%d KB -> %d KB, same length %.1fs" % (t_size // 1024, hd_size // 1024, dh))
    return (True, "%d KB -> %d KB" % (t_size // 1024, hd_size // 1024))


def decide(target, candidates):
    """Return (hd_path or None, reason, new_dim)."""
    ext = os.path.splitext(target)[1].lower()
    if ext in IMAGE_EXT:
        t_dim = jpeg_size(target)
        good, reasons = [], []
        for path, _ in candidates:
            ok, reason, h_dim, px = check_image(target, path, t_dim)
            (good if ok else reasons).append((path, reason, h_dim, px))
        if not good:
            return (None, "; ".join(sorted({r[1] for r in reasons})), None)
        content_checked = Image is not None
        if len(good) > 1 and not content_checked:
            return (None, "ambiguous: %d different HD files share this name" % len(good), None)
        best = max(good, key=lambda g: g[3])
        return (best[0], best[1], best[2])

    good, reasons = [], []
    for path, size in candidates:
        ok, reason = check_other(target, path, size)
        (good if ok else reasons).append((path, size, reason))
    if not good:
        return (None, "; ".join(sorted({r[2] for r in reasons})), None)
    if len(good) > 1 and not (_ffprobe and "same length" in good[0][2]):
        return (None, "ambiguous: %d different HD files share this name" % len(good), None)
    best = max(good, key=lambda g: g[1])
    return (best[0], best[2], None)


def resolution_report(target, planned=None):
    """Print how many images are above the 1600 px 'standard quality' size."""
    planned = planned or {}
    hi, low = 0, []
    for p in walk(target):
        if os.path.splitext(p)[1].lower() not in IMAGE_EXT:
            continue
        dim = planned.get(p) or jpeg_size(p)
        if dim and max(dim) > LOWRES_LONG_SIDE:
            hi += 1
        else:
            low.append((os.path.basename(p), dim))
    total = hi + len(low)
    label = "after --apply" if planned else "now"
    print("\nResolution check (%s): %d of %d images are above %d px."
          % (label, hi, total, LOWRES_LONG_SIDE))
    for name, dim in sorted(low)[:20]:
        print("   still low-res: %s %s" % (name, "%dx%d" % dim if dim else "(unreadable)"))
    if len(low) > 20:
        print("   ... and %d more" % (len(low) - 20))
    return hi, total


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hd", action="append", default=[],
                    help="folder with HD copies from the phone (repeatable)")
    ap.add_argument("--target", required=True,
                    help="folder with the low-quality downloads (searched recursively)")
    ap.add_argument("--backup", help="where to keep replaced originals")
    ap.add_argument("--apply", action="store_true",
                    help="actually replace files (default is a dry run)")
    ap.add_argument("--by-content", action="store_true",
                    help="match images by picture content instead of file name "
                         "(for HD copies saved under different names; needs Pillow)")
    ap.add_argument("--verify", action="store_true",
                    help="only print the resolution check for --target")
    args = ap.parse_args()

    if not os.path.isdir(args.target):
        sys.exit("Folder not found: " + args.target)
    target = os.path.abspath(args.target)
    if args.verify:
        resolution_report(target)
        return
    if not args.hd:
        ap.error("--hd is required (unless --verify)")
    for d in args.hd:
        if not os.path.isdir(d):
            sys.exit("Folder not found: " + d)
        if os.path.commonpath([os.path.abspath(d), target]) in (os.path.abspath(d), target):
            sys.exit("--hd and --target must not be inside each other: " + d)

    backup = os.path.abspath(args.backup or (target.rstrip("\\/") + "_lowres_backup"))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if Image is None:
        print("Note: Pillow not installed - content check off, name clashes are skipped as ambiguous.")

    print("Indexing HD folders...")
    if args.by_content:
        if Image is None:
            sys.exit("--by-content needs Pillow:  python -m pip install Pillow")
        content = build_content_index(args.hd)
        index = None
        print("  %d HD images indexed (matching by picture content)" % len(content))
    else:
        index = build_hd_index(args.hd)
        print("  %d HD file names indexed" % len(index))

    rows, planned = [], {}
    counts = {"replace": 0, "already": 0, "skip": 0, "nomatch": 0, "error": 0}
    for p in walk(target):
        name = os.path.basename(p)
        if index is None:
            is_img = os.path.splitext(name)[1].lower() in IMAGE_EXT
            cands = content_candidates(p, content) if is_img else None
        else:
            cands = index.get(canon(name))
        if not cands:
            counts["nomatch"] += 1
            rows.append((name, "no-match", "", ""))
            continue
        hd_path, reason, new_dim = decide(p, cands)
        if not hd_path:
            kind = "already" if reason == ALREADY_HD else "skip"
            counts[kind] += 1
            rows.append((name, "already-hd" if kind == "already" else "skip", reason, ""))
            continue
        if args.apply:
            try:
                rel = os.path.relpath(p, target)
                bpath = os.path.join(backup, stamp, rel)
                os.makedirs(os.path.dirname(bpath), exist_ok=True)
                shutil.copy2(p, bpath)
                tmp = p + ".hdtmp"
                shutil.copy2(hd_path, tmp)
                os.replace(tmp, p)
            except OSError as e:
                counts["error"] += 1
                rows.append((name, "error", str(e), hd_path))
                continue
        elif new_dim:
            planned[p] = new_dim
        counts["replace"] += 1
        rows.append((name, "replaced" if args.apply else "would-replace", reason, hd_path))

    log = os.path.join(os.getcwd(), "hd_replace_log_%s.csv" % stamp)
    with open(log, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["file", "result", "detail", "hd_source"])
        w.writerows(sorted(rows))

    for r in sorted(rows):
        if r[1] in ("skip", "error"):
            print("   %s: %s - %s" % (r[1], r[0], r[2]))
    verb = "Replaced" if args.apply else "Would replace"
    print("\n%s: %d | Already HD: %d | Skipped: %d | No HD match: %d | Errors: %d"
          % (verb, counts["replace"], counts["already"], counts["skip"], counts["nomatch"],
             counts["error"]))
    if args.apply:
        if counts["replace"]:
            print("Originals backed up in: " + os.path.join(backup, stamp))
    else:
        print("Dry run only. Re-run with --apply to make the changes.")
    print("Log: " + log)
    resolution_report(target, None if args.apply else planned)


if __name__ == "__main__":
    main()
