"""Bridge between the window (JavaScript) and the core. Every method returns JSON-able data.

pywebview exposes public methods to JS; internal state uses _underscore names
so it is not exposed.
"""
import base64
import io
import json
import os
import shutil
import threading

from PIL import Image, ImageOps

from .core import match, upgrade
from .core.mirror import free_bytes, plan_mirror, run_mirror
from .core.phone import Adb, device_name, find_adb, list_devices, list_media
from .core.pipeline import ScanError, cache_dir, run_scan
from .core.progress import Cancelled, Progress
from .core.scan import list_media_files

DEFAULT_SETTINGS = {"window_before": 1, "window_after": 14, "mirror_folder": ""}
KINDS = ("image", "video")
THUMB_PX = 220


def _app_data():
    return os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "HDUpgrader")


class Api:
    def __init__(self, adb_path=None, cache_root=None, settings_path=None):
        self._adb_path = adb_path
        self._cache_root = cache_root
        self._settings_path = settings_path or os.path.join(_app_data(), "settings.json")
        self._window = None
        self._folder = None
        self._serial = None
        self._report = None
        self._run = None
        self._job = "idle"
        self._thread = None
        self._progress = Progress()
        self._error = None
        self._thumbs = {}
        self._names = {}
        self._source = ("phone", None)
        self._mirror_plan = None
        self._mirror_files = None
        self._mirror_result = None
        self._lock = threading.Lock()

    # ---- folder -------------------------------------------------------
    def choose_folder(self):
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER) if self._window else None
        if not picked:
            return None
        return self.set_folder(picked[0] if isinstance(picked, (list, tuple)) else picked)

    def set_folder(self, path):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            return None
        files = list_media_files(path)
        self._folder, self._report, self._run = path, None, None
        self._thumbs.clear()
        return {"path": path,
                "photos": sum(match.kind_of(f) == "image" for f in files),
                "videos": sum(match.kind_of(f) == "video" for f in files)}

    # ---- phone --------------------------------------------------------
    def _adb(self):
        if not self._adb_path:
            self._adb_path = find_adb()
        return self._adb_path

    def phone_status(self):
        adb = self._adb()
        if not adb:
            return {"state": "no_adb", "model": "", "serial": None, "devices": []}
        try:
            devices = list_devices(adb)
        except Exception:
            devices = []
        ready = [d for d in devices if d.state == "device"]
        info = [{"serial": d.serial, "model": d.model or d.serial, "state": d.state} for d in devices]
        if not ready:
            state = "unauthorized" if any(d.state == "unauthorized" for d in devices) else "none"
            self._serial = None
            return {"state": state, "model": "", "serial": None, "devices": info}
        chosen = next((d for d in ready if d.serial == self._serial), None)
        if chosen is None and len(ready) > 1:
            return {"state": "several", "model": "", "serial": None, "devices": info}
        chosen = chosen or ready[0]
        self._serial = chosen.serial
        if chosen.serial not in self._names:
            self._names[chosen.serial] = device_name(Adb(adb, chosen.serial), chosen.model or chosen.serial)
        return {"state": "ready", "model": self._names[chosen.serial], "serial": chosen.serial,
                "devices": info}

    def select_device(self, serial):
        self._serial = serial
        return self.phone_status()

    # ---- jobs ---------------------------------------------------------
    def _start(self, job, fn):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return {"ok": False, "error": "Already working - wait or cancel first."}
            self._job, self._error, self._progress = job, None, Progress()
            progress = self._progress

            def worker():
                try:
                    fn(progress)
                except Cancelled:
                    self._error = "cancelled"
                except ScanError as e:
                    self._error = str(e)
                except Exception as e:  # unexpected - still tell the user something useful
                    self._error = "Something went wrong: %s" % e
            self._thread = threading.Thread(target=worker, daemon=True)
            self._thread.start()
        return {"ok": True}

    # ---- where to look: phone (default) or a folder on this PC ----------
    def set_source(self, kind, path=None):
        if kind == "folder":
            if not path or not os.path.isdir(path):
                return None
            path = os.path.abspath(path)
            files = list_media_files(path)
            self._source = ("folder", path)
            self._report = None
            return {"kind": "folder", "path": path,
                    "photos": sum(match.kind_of(f) == "image" for f in files),
                    "videos": sum(match.kind_of(f) == "video" for f in files)}
        self._source = ("phone", None)
        self._report = None
        return {"kind": "phone", "path": None, "photos": 0, "videos": 0}

    def choose_source_folder(self):
        picked = self._pick_folder()
        return self.set_source("folder", picked) if picked else None

    def _pick_folder(self):
        import webview
        picked = self._window.create_file_dialog(webview.FileDialog.FOLDER) if self._window else None
        if not picked:
            return None
        return picked[0] if isinstance(picked, (list, tuple)) else picked

    def start_scan(self):
        if not self._folder:
            return {"ok": False, "error": "Choose a folder first."}
        s = self.settings()
        window = (-int(s["window_before"]), int(s["window_after"]))
        kind, source = self._source
        if kind == "folder":
            if os.path.normcase(source) == os.path.normcase(self._folder):
                return {"ok": False, "error": "Pick a different folder to look in - that is the folder you are upgrading."}

            def job(progress):
                self._report = None
                self._report = run_scan(self._folder, None, progress, window=window, source_folder=source)
            return self._start("scan", job)

        status = self.phone_status()
        if status["state"] != "ready":
            return {"ok": False, "error": "Connect the phone first."}
        adb = Adb(self._adb(), self._serial)
        cache = os.path.join(self._cache_root, self._serial) if self._cache_root else cache_dir(self._serial)
        mirror = s["mirror_folder"] if s["mirror_folder"] and os.path.isdir(s["mirror_folder"]) else None

        def job(progress):
            self._report = None
            self._report = run_scan(self._folder, adb, progress, window=window, cache_root=cache,
                                    mirror_folder=mirror)
        return self._start("scan", job)

    # ---- copy phone media to this PC (only new files) ------------------
    def choose_mirror_folder(self):
        picked = self._pick_folder()
        if not picked:
            return None
        self.save_settings({"mirror_folder": os.path.abspath(picked)})
        self._mirror_plan = None
        return os.path.abspath(picked)

    def mirror_status_start(self):
        """Background job: list the phone and work out what is new (takes a few seconds)."""
        if self.phone_status()["state"] != "ready":
            return {"ok": False, "error": "Connect the phone first."}
        dest = self.settings()["mirror_folder"]
        if not dest:
            return {"ok": False, "error": "Choose where to keep the copy first."}
        adb = Adb(self._adb(), self._serial)

        def job(progress):
            self._mirror_plan = None
            files = list_media(adb, progress)
            self._mirror_files = files
            self._mirror_plan = {k: plan_mirror(files, dest, kinds=(k,)) for k in KINDS}
        return self._start("mirror_status", job)

    def mirror_status(self):
        dest = self.settings()["mirror_folder"]
        out = {"folder": dest, "ready": self._mirror_plan is not None,
               "free_bytes": free_bytes(dest) if dest else 0}
        if self._mirror_plan:
            plans = list(self._mirror_plan.values())
            out.update({"total": sum(p.total for p in plans), "have": sum(p.have for p in plans),
                        "todo": sum(len(p.todo) for p in plans),
                        "total_bytes": sum(p.total_bytes for p in plans),
                        "todo_bytes": sum(p.todo_bytes for p in plans),
                        "by_kind": {k: {"total": p.total, "have": p.have, "todo": len(p.todo),
                                        "todo_bytes": p.todo_bytes, "total_bytes": p.total_bytes}
                                    for k, p in self._mirror_plan.items()}})
        return out

    def start_mirror(self, kinds):
        kinds = tuple(k for k in kinds if k in KINDS)
        dest = self.settings()["mirror_folder"]
        if not dest or not kinds:
            return {"ok": False, "error": "Choose where to keep the copy, and photos or videos."}
        if self.phone_status()["state"] != "ready":
            return {"ok": False, "error": "Connect the phone first."}
        adb = Adb(self._adb(), self._serial)
        files = self._mirror_files

        def job(progress):
            self._mirror_result = None
            self._mirror_result = run_mirror(adb, dest, progress, kinds=kinds, files=files)
            self._mirror_plan = None  # out of date now
        return self._start("mirror", job)

    def mirror_summary(self):
        r = self._mirror_result
        return {"copied": r.copied if r else 0, "skipped": r.skipped if r else 0,
                "failed": r.failed if r else 0, "bytes": r.bytes if r else 0,
                "folder": self.settings()["mirror_folder"],
                "cancelled": self._error == "cancelled"}

    def open_mirror_folder(self):
        dest = self.settings()["mirror_folder"]
        if dest and os.path.isdir(dest):
            os.startfile(dest)
            return True
        return False

    def start_upgrade(self, rels):
        if not self._report:
            return {"ok": False, "error": "Scan first."}
        wanted = set(rels)
        chosen = [r for r in self._report.results if r.bucket == "upgrade" and r.item.rel in wanted]

        def job(progress):
            self._run = upgrade.upgrade(self._folder, chosen, progress)
        return self._start("upgrade", job)

    def cancel(self):
        self._progress.cancel()
        return True

    def progress(self):
        snap = self._progress.snapshot()
        running = bool(self._thread and self._thread.is_alive())
        snap.update({"job": self._job, "finished": not running and self._job != "idle",
                     "error": self._error})
        return snap

    # ---- results ------------------------------------------------------
    def _row(self, r):
        return {"rel": r.item.rel, "kind": r.item.kind,
                "old_dims": list(r.item.dims) if r.item.dims else None,
                "new_dims": list(r.hd_dims) if r.hd_dims else None,
                "old_size": r.item.size, "new_size": r.hd_size, "reason": r.reason}

    def results(self):
        out = {"upgrade": [], "already": [], "none": []}
        if self._report:
            for r in self._report.results:
                out[r.bucket].append(self._row(r))
        if self._report:
            out["phone_files"] = self._report.phone_files
            out["candidates"] = self._report.candidates
        out["source"] = self._source[0]
        out["source_path"] = self._source[1]
        return out

    def thumb(self, which, rel, size=THUMB_PX):
        size = max(64, min(1600, int(size)))
        key = (which, rel, size)
        if key in self._thumbs:
            return self._thumbs[key]
        r = next((r for r in (self._report.results if self._report else []) if r.item.rel == rel), None)
        path = None if r is None else (r.item.path if which == "local" else r.hd_path)
        if not path or match.kind_of(path) != "image" or not os.path.isfile(path):
            return ""
        try:
            with Image.open(path) as im:
                im.draft("RGB", (size * 2, size * 2))
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((size, size))
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=82)
        except Exception:
            return ""
        url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        self._thumbs[key] = url
        return url

    def done_summary(self):
        above, total = upgrade.resolution_summary(self._folder) if self._folder else (0, 0)
        run = self._run
        return {"upgraded": len(run.upgraded) if run else 0,
                "errors": [list(e) for e in run.errors] if run else [],
                "above": above, "total": total,
                "backup_dir": run.backup_dir if run and run.upgraded else None,
                "cancelled": self._error == "cancelled" or self._progress.cancelled}

    # ---- after the upgrade --------------------------------------------
    def open_path(self, which):
        target = self._folder if which == "folder" else (self._run.backup_dir if self._run else None)
        if target and os.path.isdir(target):
            os.startfile(target)
            return True
        return False

    def restore_last(self):
        if not (self._run and self._run.upgraded and os.path.isdir(self._run.backup_dir)):
            return 0
        n = upgrade.restore(self._folder, self._run.backup_dir)
        self._run, self._report = None, None
        self._thumbs.clear()
        return n

    def delete_last_backup(self):
        if not (self._run and os.path.isdir(self._run.backup_dir)):
            return False
        upgrade.delete_backup(self._run.backup_dir)
        return True

    # ---- settings -----------------------------------------------------
    def settings(self):
        try:
            with open(self._settings_path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        out = {}
        for k, v in DEFAULT_SETTINGS.items():
            try:
                out[k] = int(data.get(k, v)) if isinstance(v, int) else str(data.get(k, v) or "")
            except (TypeError, ValueError):
                out[k] = v
        return out

    def save_settings(self, values):
        data = self.settings()
        for k, default in DEFAULT_SETTINGS.items():
            if k in values:
                data[k] = (max(0, min(365, int(values[k]))) if isinstance(default, int)
                           else str(values[k] or ""))
        os.makedirs(os.path.dirname(self._settings_path), exist_ok=True)
        with open(self._settings_path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        return data

    def cache_size(self):
        root = self._cache_root or os.path.dirname(cache_dir("x"))
        return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(root) for f in fs)

    def clear_cache(self):
        root = self._cache_root or os.path.dirname(cache_dir("x"))
        freed = self.cache_size()
        shutil.rmtree(root, ignore_errors=True)
        self._report = None
        return freed

    def is_busy(self):
        return bool(self._thread and self._thread.is_alive())
