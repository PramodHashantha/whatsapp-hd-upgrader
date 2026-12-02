"""Scan: PC folder + phone listing -> copy likely HD copies -> one bucket per PC file."""
import datetime as dt
import os
import posixpath
from dataclasses import dataclass

from . import match
from .phone import PullError, list_media, peek_headers, pull
from .scan import date_from_name, read_folder

MAX_CONSECUTIVE_PULL_FAILURES = 3


class ScanError(Exception):
    """A problem the user can fix (shown as-is in the app)."""


@dataclass
class Result:
    item: object            # LocalItem
    bucket: str             # "upgrade" | "already" | "none"
    hd_path: str | None
    hd_dims: tuple | None
    hd_size: int | None
    reason: str


@dataclass
class ScanReport:
    results: list
    phone_files: int
    candidates: int
    cached_bytes: int


def cache_dir(serial):
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "HDUpgrader", "cache", serial or "default")


def _phone_date(f):
    return date_from_name(posixpath.basename(f.path)) or dt.date.fromtimestamp(f.mtime)


def select_candidates(items, files, window=(-1, 14)):
    """Phone files worth copying: same kind, near the PC dates, bigger than the PC copies."""
    out = []
    for kind in ("image", "video"):
        mine = [i for i in items if i.kind == kind]
        if not mine:
            continue
        # Only dates in file names limit the range. A file's modified date is usually
        # when it was saved to the PC, which can be after the phone's HD copy.
        dates = [d for d in (date_from_name(os.path.basename(i.path)) for i in mine) if d]
        lo = min(dates) + dt.timedelta(days=window[0]) if dates else None
        hi = max(dates) + dt.timedelta(days=window[1]) if dates else None
        min_size = min(i.size for i in mine)
        # Skip phone files that are byte-twins of the PC's *low-res* copies. A twin
        # of a PC file that is already HD stays: it may be the HD of another photo.
        sizes = {i.size for i in mine
                 if kind == "video" or not i.dims or max(i.dims) <= match.LOWRES_LONG_SIDE}
        for f in files:
            if f.kind != kind or f.size <= min_size or f.size in sizes:
                continue
            if lo is not None and not (lo <= _phone_date(f) <= hi):
                continue
            out.append(f)
    return out


def _local_path(root, f):
    return os.path.join(root, *f.path.lstrip("/").split("/"))


def drop_impossible(candidates, items, adb, root, progress):
    """Skip phone photos that could never be chosen as an upgrade, without copying
    them: their resolution is read from the first bytes of the file. Uses the same
    conditions as compare_image(), so the final results are unchanged."""
    shapes = [i.dims for i in items if i.kind == "image" and i.dims]
    photos = [f for f in candidates if f.kind == "image"]
    to_peek = [f for f in photos if not os.path.exists(_local_path(root, f))]
    progress.stage("Checking photo sizes on the phone", total=len(to_peek))
    headers = peek_headers(adb, [f.path for f in to_peek], progress=progress) if to_peek else {}
    keep = []
    for f in candidates:
        if f.kind == "image":
            local = _local_path(root, f)
            dims = (match.image_size(local) if os.path.exists(local)
                    else match.size_from_bytes(headers.get(f.path)))
            if dims is not None and not match.could_be_upgrade(dims, shapes):
                continue  # known resolution that can't beat any PC photo of its shape
        keep.append(f)
    return keep


def _fetch(adb, candidates, root, progress):
    local = {}
    todo = []
    for f in candidates:
        dest = _local_path(root, f)
        local[f.path] = dest
        if not os.path.exists(dest):
            todo.append((f, dest))
    progress.stage("Copying likely HD copies", total=len(todo),
                   total_bytes=sum(f.size for f, _ in todo))
    failures = 0
    for f, dest in todo:
        progress.check()
        try:
            pull(adb, f.path, dest)
            failures = 0
        except PullError:
            failures += 1
            local.pop(f.path, None)
            if failures >= MAX_CONSECUTIVE_PULL_FAILURES:
                raise ScanError("Lost the connection to the phone while copying. Reconnect it and "
                                "scan again - files copied so far are kept.")
        progress.advance(1, nbytes=f.size, message=posixpath.basename(f.path))
    return [(f, local[f.path]) for f in candidates if f.path in local]


def _bucket(item, cached):
    if item.kind == "image":
        best = None
        saw_same = False
        for f, path in cached:
            if f.kind != "image":
                continue
            d = match.picture_diff(item.path, path)
            if d is None or d > match.SAME_PICTURE_MAX_DIFF:
                continue  # cheap pre-filter; compare_image re-checks
            verdict, reason = match.compare_image(item.path, path)
            if verdict == "upgrade":
                dims = match.image_size(path)
                if best is None or dims[0] * dims[1] > best[2][0] * best[2][1]:
                    best = (path, reason, dims, f.size)
            elif verdict == "already":
                saw_same = True
        if best:
            return Result(item, "upgrade", best[0], best[2], best[3], best[1])
        if saw_same:
            return Result(item, "already", None, None, None, "phone copy is not higher resolution")
        if item.dims and max(item.dims) > match.LOWRES_LONG_SIDE:
            return Result(item, "already", None, None, None, "already high resolution")
        return Result(item, "none", None, None, None, "no HD copy on the phone")

    best = None
    saw_same = False
    for f, path in cached:
        if f.kind != "video":
            continue
        verdict, reason = match.compare_video(item.path, path)
        if verdict == "upgrade" and (best is None or f.size > best[3]):
            best = (path, reason, None, f.size)
        elif verdict == "already":
            saw_same = True
    if best:
        return Result(item, "upgrade", best[0], None, best[3], best[1])
    if saw_same:
        return Result(item, "already", None, None, None, "phone copy is not larger")
    return Result(item, "none", None, None, None, "no HD copy on the phone")


def run_scan(folder, adb, progress, window=(-1, 14), cache_root=None):
    items = read_folder(folder, progress)
    if not items:
        raise ScanError("This folder has no photos or videos.")
    files = list_media(adb, progress)
    if not files:
        raise ScanError("No WhatsApp photos or videos found on the phone.")
    candidates = select_candidates(items, files, window)
    root = cache_root or cache_dir(adb.serial)
    candidates = drop_impossible(candidates, items, adb, root, progress)
    cached = _fetch(adb, candidates, root, progress)

    progress.stage("Matching pictures", total=len(cached) + len(items))
    for f, path in cached:  # build signatures once (the slow part)
        progress.check()
        if f.kind == "image":
            match.signature(path)
        progress.advance(1, message=posixpath.basename(f.path))
    results = []
    for item in items:
        progress.check()
        results.append(_bucket(item, cached))
        progress.advance(1, message=item.rel)
    return ScanReport(results, len(files), len(candidates), sum(f.size for f, _ in cached))
