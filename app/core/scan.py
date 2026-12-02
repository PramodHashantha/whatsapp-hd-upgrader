"""Read the PC folder: which photos/videos are there, their size, dimensions and date."""
import datetime as dt
import os
import re
from dataclasses import dataclass

from .match import image_size, kind_of

_DATE_PATTERNS = [
    re.compile(r"(?:IMG|VID|PTT|AUD|STK|DOC)-(\d{4})(\d{2})(\d{2})-WA", re.I),
    re.compile(r"WhatsApp (?:Image|Video) (\d{4})-(\d{2})-(\d{2}) at", re.I),
]


@dataclass
class LocalItem:
    path: str
    rel: str
    kind: str            # "image" | "video"
    size: int
    dims: tuple | None
    date: dt.date | None


def date_from_name(name):
    for pat in _DATE_PATTERNS:
        m = pat.search(name)
        if m:
            try:
                return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                return None
    return None


BACKUP_SUFFIX = "_lowres_backup"  # HD Upgrader's own backup folders - never rescan them


def _norm(p):
    return os.path.normcase(os.path.abspath(p))


def list_media_files(folder, exclude=()):
    """All photo/video paths under folder, skipping hidden folders (e.g. .sync),
    earlier HD Upgrader backups (a parent folder like Downloads may contain them)
    and any folder in `exclude` (e.g. the phone copy inside the chosen folder)."""
    skip = {_norm(e) for e in exclude if e}
    out = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames
                             if not d.startswith(".") and not d.endswith(BACKUP_SUFFIX)
                             and _norm(os.path.join(dirpath, d)) not in skip)
        for fn in sorted(filenames):
            if kind_of(fn) and not fn.endswith((".part", ".hdtmp")):
                out.append(os.path.join(dirpath, fn))
    return out


def read_folder(folder, progress, exclude=()):
    paths = list_media_files(folder, exclude)
    progress.stage("Reading your folder", total=len(paths))
    items = []
    for p in paths:
        progress.check()
        name = os.path.basename(p)
        kind = kind_of(name)
        st = os.stat(p)
        date = date_from_name(name) or dt.date.fromtimestamp(st.st_mtime)
        dims = image_size(p) if kind == "image" else None
        items.append(LocalItem(p, os.path.relpath(p, folder), kind, st.st_size, dims, date))
        progress.advance(1, message=name)
    return items
