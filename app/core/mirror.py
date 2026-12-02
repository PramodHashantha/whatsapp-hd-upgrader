"""Keep a full copy of the phone's WhatsApp media on the PC, copying only what is new.

Layout mirrors the phone:  <dest>\\WhatsApp\\WhatsApp Images\\Private\\IMG-....jpg
                           <dest>\\WhatsApp Business\\WhatsApp Images\\...
A file counts as already copied when the same path exists with the same size.
Nothing is ever deleted - from the phone or from the copy.
"""
import os
import posixpath
import shutil
from dataclasses import dataclass

from .errors import ScanError
from .phone import ROOTS, PullError, list_media, pull

SPACE_MARGIN = 200 * 1024 * 1024   # keep 200 MB free on the destination drive
MAX_CONSECUTIVE_FAILURES = 3


@dataclass
class MirrorPlan:
    todo: list           # PhoneFile still to copy
    have: int            # already copied
    total: int           # phone files of the chosen kinds
    total_bytes: int
    todo_bytes: int


@dataclass
class MirrorResult:
    copied: int
    skipped: int
    failed: int
    bytes: int


def _root_of(path):
    for root in ROOTS:
        if path.startswith(root + "/"):
            return root
    return None


def mirror_path(dest, f):
    """Where a phone file lives inside the PC copy, or None if outside WhatsApp media."""
    root = _root_of(f.path)
    if root is None:
        return None
    app = "WhatsApp Business" if ("w4b" in root or "Business" in root) else "WhatsApp"
    rel = f.path[len(root) + 1:]
    return os.path.join(dest, app, *rel.split("/"))


def free_bytes(path):
    p = os.path.abspath(path)
    while not os.path.isdir(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return shutil.disk_usage(p).free


def plan_mirror(files, dest, kinds=("image", "video")):
    chosen = [f for f in files if f.kind in kinds and mirror_path(dest, f)]
    todo = []
    for f in chosen:
        local = mirror_path(dest, f)
        if not (os.path.isfile(local) and os.path.getsize(local) == f.size):
            todo.append(f)
    return MirrorPlan(todo, len(chosen) - len(todo), len(chosen),
                      sum(f.size for f in chosen), sum(f.size for f in todo))


def run_mirror(adb, dest, progress, kinds=("image", "video"), files=None):
    if files is None:
        files = list_media(adb, progress)
    plan = plan_mirror(files, dest, kinds)
    if plan.todo_bytes and free_bytes(dest) < plan.todo_bytes + SPACE_MARGIN:
        raise ScanError("Not enough space: %.1f GB still to copy, but only %.1f GB free on that drive. "
                        "Pick a folder on another drive, or free up space."
                        % (plan.todo_bytes / 1e9, free_bytes(dest) / 1e9))
    progress.stage("Copying phone media", total=len(plan.todo), total_bytes=plan.todo_bytes)
    copied = failed = streak = 0
    done_bytes = 0
    for f in plan.todo:
        progress.check()
        try:
            pull(adb, f.path, mirror_path(dest, f))
            copied += 1
            done_bytes += f.size
            streak = 0
        except PullError:
            failed += 1
            streak += 1
            if streak >= MAX_CONSECUTIVE_FAILURES:
                raise ScanError("Lost the connection to the phone while copying. Reconnect it and "
                                "start again - files copied so far are kept (%d this time)." % copied)
        progress.advance(1, nbytes=f.size, message=posixpath.basename(f.path))
    return MirrorResult(copied, plan.have, failed, done_bytes)
