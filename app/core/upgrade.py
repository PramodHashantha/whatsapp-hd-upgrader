"""Upgrade in place: low-res original moves to a sibling backup folder, HD copy takes its name."""
import csv
import os
import re
import shutil
from dataclasses import dataclass
from datetime import datetime

from . import match
from .scan import list_media_files

from .scan import BACKUP_SUFFIX  # noqa: E402  (shared with scan)
LOG_NAME = "upgrade_log.csv"
_RUN_RE = re.compile(r"^\d{8}-\d{6}(-\d+)?$")


@dataclass
class UpgradeRun:
    backup_dir: str
    upgraded: list
    errors: list


def backup_root(folder):
    return os.path.abspath(folder).rstrip("\\/") + BACKUP_SUFFIX


def _new_run_dir(folder):
    base = os.path.join(backup_root(folder), datetime.now().strftime("%Y%m%d-%H%M%S"))
    path, n = base, 1
    while os.path.exists(path):
        n += 1
        path = "%s-%d" % (base, n)
    return path


def _dims(path):
    d = match.image_size(path)
    return "%dx%d" % d if d else ""


def upgrade(folder, results, progress):
    folder = os.path.abspath(folder)
    todo = [r for r in results if r.bucket == "upgrade" and r.hd_path]
    run_dir = _new_run_dir(folder)
    progress.stage("Upgrading", total=len(todo))
    upgraded, errors, log = [], [], []
    for r in todo:
        if progress.cancelled:
            break  # stop between files - the folder is never half-written
        target = os.path.join(folder, r.item.rel)
        bpath = os.path.join(run_dir, r.item.rel)
        tmp = target + ".hdtmp"
        old_dims, old_size = _dims(target), os.path.getsize(target)
        moved = False
        try:
            os.makedirs(os.path.dirname(bpath), exist_ok=True)
            shutil.move(target, bpath)
            moved = True
            shutil.copy2(r.hd_path, tmp)
            os.replace(tmp, target)
            upgraded.append(r.item.rel)
            log.append([r.item.rel, old_dims, _dims(target), old_size, os.path.getsize(target), r.hd_path])
        except OSError as e:
            if os.path.exists(tmp):
                os.remove(tmp)
            if moved and not os.path.exists(target):
                shutil.move(bpath, target)
            errors.append((r.item.rel, str(e)))
        progress.advance(1, message=r.item.rel)
    if upgraded:
        with open(os.path.join(run_dir, LOG_NAME), "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["file", "old_dims", "new_dims", "old_size", "new_size", "hd_source"])
            w.writerows(log)
    else:
        _remove_empty_dirs(run_dir)
    return UpgradeRun(run_dir, upgraded, errors)


def list_backups(folder):
    root = backup_root(folder)
    if not os.path.isdir(root):
        return []
    runs = [os.path.join(root, d) for d in os.listdir(root)
            if _RUN_RE.match(d) and os.path.isdir(os.path.join(root, d))]
    return sorted(runs, reverse=True)


def _check_run_dir(backup_dir):
    backup_dir = os.path.abspath(backup_dir)
    parent = os.path.dirname(backup_dir)
    if not (_RUN_RE.match(os.path.basename(backup_dir)) and parent.endswith(BACKUP_SUFFIX)
            and os.path.isdir(backup_dir)):
        raise ValueError("Not an HD Upgrader backup folder: " + backup_dir)
    return backup_dir


def _remove_empty_dirs(path):
    """Remove path's empty folders bottom-up, then its parent backup root if empty."""
    if os.path.isdir(path):
        for d, _, _ in sorted(os.walk(path), key=lambda t: -len(t[0])):
            if not os.listdir(d):
                os.rmdir(d)
    parent = os.path.dirname(path)
    if parent.endswith(BACKUP_SUFFIX) and os.path.isdir(parent) and not os.listdir(parent):
        os.rmdir(parent)


def restore(folder, backup_dir):
    """Move a run's originals back over the HD versions. Returns how many were restored."""
    backup_dir = _check_run_dir(backup_dir)
    folder = os.path.abspath(folder)
    count = 0
    for d, _, files in os.walk(backup_dir):
        for fn in files:
            src = os.path.join(d, fn)
            rel = os.path.relpath(src, backup_dir)
            if rel == LOG_NAME:
                continue
            dest = os.path.join(folder, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            os.replace(src, dest)
            count += 1
    log = os.path.join(backup_dir, LOG_NAME)
    if os.path.exists(log):
        os.remove(log)
    _remove_empty_dirs(backup_dir)
    return count


def delete_backup(backup_dir):
    backup_dir = _check_run_dir(backup_dir)
    shutil.rmtree(backup_dir)
    _remove_empty_dirs(backup_dir)


def resolution_summary(folder):
    """(images above 1600 px on the long side, total images) in folder."""
    above = total = 0
    for p in list_media_files(folder):
        if match.kind_of(p) != "image":
            continue
        total += 1
        d = match.image_size(p)
        if d and max(d) > match.LOWRES_LONG_SIDE:
            above += 1
    return above, total
