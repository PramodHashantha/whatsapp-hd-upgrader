# HD Upgrader Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Windows desktop app that finds HD copies of a PC folder's WhatsApp photos/videos on the connected phone and upgrades them in place, with progress UI.

**Architecture:** Pure-Python core (`app/core`) does scanning, adb access, matching and upgrading, reporting progress through a small `Progress` object and honouring cancel. A pywebview window (`app/main.py` + `app/ui/*`) exposes a JS API; long jobs run on a worker thread and the page polls `progress()`. PyInstaller bundles everything plus platform-tools into one folder.

**Tech Stack:** Python 3.14, Pillow, pywebview (Edge WebView2), pytest, PyInstaller, Android platform-tools (adb).

**Spec:** `docs/specs/2026-12-02-hd-upgrader-design.md`

## Global Constraints

- Phone is read-only: only `adb devices`, `adb shell find/stat/ls`, `adb pull`. Never `rm`, `mv`, `push`.
- Every adb shell argument quoted with `shlex.quote` (paths contain spaces).
- Content match threshold `SAME_PICTURE_MAX_DIFF = 3.0`; aspect tolerance `0.02`; video duration tolerance `0.5` s, video must be ≥ 5 % larger.
- Low-res long side `1600` px (used for "Already HD" and the final resolution check).
- Backup folder: `<folder>_lowres_backup\<YYYYMMDD-HHMMSS>\<relative path>`, sibling of the folder, never inside it. Originals are **moved** there; HD copy takes the original file name.
- Cache: `%LOCALAPPDATA%\HDUpgrader\cache\<serial>\<path under /sdcard>`; pulls via `<name>.part` then rename.
- Hidden folders (name starts with `.`) skipped on PC and phone.
- Candidate date window default `(-1, +14)` days, editable.
- Phone roots: `/sdcard/Android/media/com.whatsapp/WhatsApp/Media`, `/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media`, `/sdcard/WhatsApp/Media`, `/sdcard/WhatsApp Business/Media`; only `WhatsApp Images` and `WhatsApp Video` subtrees.
- `hd_replace.py` and `pull_hd.py` must keep working.

## Review Focus

1. Phone unplugged mid-copy → pull fails with a clear message, no `.part` left as a real file, rescan resumes from cache.
2. Upgrade fails after the original was moved (disk full, file locked) → original is moved back; folder never loses a photo.
3. Two PC files with the same picture (`x.jpg` and `x(1).jpg`) → both upgraded from the same HD copy.
4. Several HD candidates match one photo (duplicate saves) → highest resolution wins; burst shots (diff ≥ 5.1) never match.
5. Folder path with spaces/non-ASCII, and a folder that is itself synced (`.sync` inside) → works; `.sync` ignored; backup outside.

---

### Task 1: Core matching module

**Files:**
- Create: `app/__init__.py`, `app/core/__init__.py`, `app/core/match.py`
- Modify: `hd_replace.py` (import shared helpers from `app.core.match` instead of defining them)
- Test: `tests/test_match.py`, `tests/conftest.py` (fixture `make_jpeg(path, size, seed, quality)` drawing a seeded random-shapes picture with Pillow)

**Interfaces:**
- Produces (in `app/core/match.py`): constants above; `IMAGE_EXT={".jpg",".jpeg",".png",".webp"}`, `VIDEO_EXT={".mp4",".3gp",".mov",".mkv"}`;
  `image_size(path) -> tuple[int,int] | None` (EXIF-rotation not applied; Pillow);
  `signature(path) -> bytes | None` (16x16 L, EXIF transpose, cached);
  `picture_diff(a, b) -> float | None`;
  `video_duration(path) -> float | None` (ffprobe if on PATH);
  `compare_image(low, hd) -> tuple[str, str]` returning `(verdict, reason)` with verdict in `{"upgrade","already","different"}`;
  `compare_video(low, hd) -> tuple[str, str]` same verdicts.

- [ ] **Step 1: Write failing tests** — `test_same_picture_upscaled_is_upgrade` (1200x1600 vs 2400x3200 same seed → `"upgrade"`), `test_different_picture_same_aspect_is_different` (different seeds → `"different"`), `test_burst_like_pictures_rejected` (seed picture vs same picture with a shape shifted 15 % → diff > 3.0 → `"different"`), `test_same_size_copy_is_already` (identical file → `"already"`), `test_rotated_exif_hd_matches` (HD saved landscape with EXIF orientation 6 → `"upgrade"`), `test_video_longer_is_different` (ffmpeg testsrc 3 s vs 6 s; skip if no ffprobe).
- [ ] **Step 2: Run** `python -m pytest tests/test_match.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `app/core/match.py` porting logic from `hd_replace.py` (`check_image`, `check_other`, signature). `compare_image`: no dims → different; HD pixels ≤ low pixels → `"already"`; aspect equal or rotated within 0.02 and diff ≤ 3.0 → `"upgrade"`; else `"different"`.
- [ ] **Step 4: Point `hd_replace.py` at the shared helpers** (keep its CLI flags and output identical) and run `python -m pytest -q` plus `python hd_replace.py --verify --target "%USERPROFILE%\Downloads\New folder"` → `68 of 68 images are above 1600 px`.

### Task 2: Progress + PC folder scan

**Files:**
- Create: `app/core/progress.py`, `app/core/scan.py`
- Test: `tests/test_scan.py`

**Interfaces:**
- Produces: `class Cancelled(Exception)`; `class Progress` with `stage(name: str, total: int, total_bytes: int = 0)`, `advance(n: int = 1, nbytes: int = 0, message: str = "")`, `cancel()`, `check()` (raises `Cancelled`), `snapshot() -> dict` with keys `stage, done, total, bytes_done, bytes_total, message, eta_seconds, stages_done: list[str]`; thread-safe.
- Produces: `@dataclass LocalItem(path: str, rel: str, kind: str, size: int, dims: tuple|None, date: datetime.date|None)`; `date_from_name(name: str) -> date|None`; `read_folder(folder: str, progress: Progress) -> list[LocalItem]`.

- [ ] **Step 1: Failing tests** — `test_date_from_name` for `IMG-20261127-WA0005.jpg`→2026-11-27, `VID-20261128-WA0127.mp4`→2026-11-28, `WhatsApp Image 2026-11-27 at 8.21.10 PM (1).jpeg`→2026-11-27, `photo.jpg`→None; `test_read_folder_skips_hidden_and_non_media` (`.sync/a.jpg`, `notes.txt` ignored); `test_read_folder_falls_back_to_mtime_date`; `test_progress_eta_and_cancel` (after `cancel()`, `check()` raises `Cancelled`; snapshot counts correct).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.** ETA = elapsed/done × remaining once `done ≥ 3`, else `None`.
- [ ] **Step 4: Run** `python -m pytest tests/test_scan.py -q` → PASS.

### Task 3: Phone access (adb)

**Files:**
- Create: `app/core/phone.py`
- Create: `tests/fake_adb.py`, `tests/fake_adb.cmd` (port of today's scratchpad fake: `shell` args joined with spaces and run by Git bash with `/sdcard` mapped to a fixture dir; supports `devices`, `-s`, `pull [-a]`; env `FAKE_ADB_PHONE`, `FAKE_ADB_STATE` = `device|unauthorized|none`)
- Test: `tests/test_phone.py`

**Interfaces:**
- Produces: `find_adb() -> str | None` (order: `sys._MEIPASS/platform-tools/adb.exe`, `<app dir>/platform-tools/adb.exe`, PATH, winget package dir);
  `class Adb(path: str, serial: str|None = None)` with `run(*args) -> CompletedProcess`, `shell(*words) -> CompletedProcess`;
  `@dataclass Device(serial: str, state: str, model: str)`; `list_devices(adb_path) -> list[Device]`;
  `@dataclass PhoneFile(path: str, size: int, mtime: int, kind: str)`;
  `list_media(adb: Adb, progress: Progress) -> list[PhoneFile]` (one `find <root>/ -type f -exec stat -c '%s|%Y|%n' {} +` per existing root; keep only image/video ext under `WhatsApp Images`/`WhatsApp Video`, skip hidden dirs);
  `pull(adb: Adb, remote: str, local: str) -> None` (raises `PullError(message)`; `.part` then `os.replace`; removes `.part` on failure).

- [ ] **Step 1: Failing tests** — `test_list_devices_states` (device/unauthorized/none via `FAKE_ADB_STATE`); `test_list_media_handles_spaces_and_business_root` (fixture has files under `WhatsApp Business/Media/WhatsApp Images` and `.Statuses` → business included, statuses excluded, sizes correct); `test_pull_failure_leaves_no_file` (missing remote → `PullError`, neither file nor `.part` exists); `test_pull_success_resumable` (second call on existing file is skipped by caller — assert file bytes equal).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests/test_phone.py -q` → PASS. Then live smoke check with the real phone: `python -c "from app.core.phone import *; ..."` prints device model `22120RN86G` and > 19,000 files in < 10 s.

### Task 4: Scan pipeline (candidates → cache → buckets)

**Files:**
- Create: `app/core/pipeline.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces: `@dataclass Result(item: LocalItem, bucket: str, hd_path: str|None, hd_dims: tuple|None, hd_size: int|None, reason: str)` with bucket in `{"upgrade","already","none"}`;
  `select_candidates(items: list[LocalItem], files: list[PhoneFile], window: tuple[int,int] = (-1, 14)) -> list[PhoneFile]`;
  `cache_dir(serial: str) -> str`;
  `run_scan(folder: str, adb: Adb, progress: Progress, window=(-1, 14)) -> ScanReport` where `ScanReport(results: list[Result], phone_files: int, candidates: int, cached_bytes: int)`.

Candidate rule: same kind; date (from name, else phone mtime) within `[min(item dates)+window[0], max(item dates)+window[1]]` (items with no date don't constrain); `size > min(size of local items of that kind)`; and size not equal to any local item's size of that kind (identical SD copies). Stages reported: `"Reading your folder"`, `"Listing phone"`, `"Copying likely HD copies"` (bytes), `"Matching pictures"`.

Bucketing per item: run `compare_*` against every cached candidate of its kind; any `"upgrade"` → pick largest pixel count (images) / size (videos); else any `"already"` → `"already"`; else if image long side > 1600 → `"already"` (reason "already high resolution"); else `"none"`.

- [ ] **Step 1: Failing tests** (fake phone built in a tmp dir with `make_jpeg`): `test_hd_under_different_name_is_found` (local `IMG-20261127-WA0005.jpg` 1200x1600; phone `IMG-20261128-WA0140.jpg` 2400x3200 same picture → bucket `upgrade`, hd_path in cache); `test_identical_sd_copy_not_downloaded` (phone has same-size SD copy → not in candidates); `test_out_of_window_ignored` (HD dated 30 days later → `none`); `test_duplicate_pc_files_share_hd` (`x.jpg`, `x(1).jpg` both `upgrade`); `test_best_of_several_matches` (two HD copies 1800x2400 and 2400x3200 → larger chosen); `test_cancel_during_copy` (cancel after first pull → raises `Cancelled`, cache keeps completed files only); `test_rescan_uses_cache` (second run pulls 0 files).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests/test_pipeline.py -q` → PASS.

### Task 5: Upgrade, restore, delete backups

**Files:**
- Create: `app/core/upgrade.py`
- Test: `tests/test_upgrade.py`

**Interfaces:**
- Produces: `@dataclass UpgradeRun(backup_dir: str, upgraded: list[str], errors: list[tuple[str,str]])`;
  `upgrade(folder: str, results: list[Result], progress: Progress) -> UpgradeRun` (only `bucket=="upgrade"`; per item: move original → backup path, copy HD to `<target>.hdtmp`, `os.replace` to target; on any error move original back and record error; write `upgrade_log.csv` with `file,old_dims,new_dims,old_size,new_size,hd_source`; cancel checked between files);
  `list_backups(folder: str) -> list[str]` (run dirs, newest first);
  `restore(folder: str, backup_dir: str) -> int` (moves each backed-up file back over the HD version; removes empty run dir; returns count);
  `delete_backup(backup_dir: str) -> None` (refuses paths not matching `*_lowres_backup\<timestamp>`).
  `resolution_summary(folder: str) -> tuple[int,int]` (images above 1600 px, total images).

- [ ] **Step 1: Failing tests** — `test_upgrade_moves_original_out_of_folder` (after run: folder file = HD bytes; backup has original; no other files added to folder); `test_failure_restores_original` (monkeypatch `shutil.copy2` to raise on HD copy → original back in folder, error recorded, backup empty for it); `test_restore_puts_originals_back`; `test_delete_backup_refuses_other_paths`; `test_folder_with_spaces_and_unicode` (`"New folder ñ"`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest -q` → all PASS.

### Task 6: Desktop UI

**Files:**
- Create: `app/main.py`, `app/api.py`, `app/ui/index.html`, `app/ui/app.css`, `app/ui/app.js`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: Tasks 2–5.
- Produces: `class Api` (exposed to JS as `window.pywebview.api`), all returning JSON-able dicts:
  `choose_folder() -> {"path", "photos", "videos"} | None`; `set_folder(path)` (same shape);
  `phone_status() -> {"state": "ready|none|unauthorized|several|no_adb", "model", "serial", "devices"}`; `select_device(serial)`;
  `start_scan() -> {"ok": bool}`; `start_upgrade(rels: list[str])`; `progress() -> Progress.snapshot() + {"job": "scan|upgrade|idle", "finished": bool, "error": str|None}`; `cancel()`;
  `results() -> {"upgrade": [...], "already": [...], "none": [...]}` each item `{rel, old_dims, new_dims, old_size, new_size, reason}`;
  `thumb(path_kind: "local|hd", rel: str) -> str` (data URL, 220 px JPEG, cached in memory);
  `done_summary() -> {"upgraded", "errors", "above", "total", "backup_dir"}`;
  `open_path(which: "folder|backup")`; `restore_last() -> int`; `delete_last_backup() -> bool`;
  `settings() / save_settings({"window_before", "window_after"})`; `clear_cache() -> int` (bytes freed).
  Settings persisted to `%LOCALAPPDATA%\HDUpgrader\settings.json`.

UI: five screens from the spec (Start, Scanning, Review, Upgrading, Done) in one page; JS polls `progress()` every 250 ms while a job runs; step list with ✓/▸/○, progress bar, "x / y", MB for copy stage, ETA text ("about 1 min left"), Cancel. Review: tabs with counts, before/after thumbnails (lazy, IntersectionObserver), dims "960×1280 → 3120×4160", checkbox per item, Select all/none, primary button "Upgrade N photos" (N live). Phone card states: ready (green dot + model), none (connect cable), unauthorized ("Tap Allow on the phone"), no USB debugging help with MIUI steps (About phone → tap MIUI version 7× → Additional settings → Developer options → USB debugging). Window close during job: `confirm()` via pywebview `closing` event. Light + dark (`prefers-color-scheme`), system font (Segoe UI Variable), 8 px spacing grid, one accent colour.

- [ ] **Step 1: Failing tests** for `Api` without a window: `test_api_scan_flow_with_fake_phone` (set_folder → start_scan → poll until finished → results counts match fixture); `test_api_upgrade_and_restore` (start_upgrade all → done_summary upgraded == n → restore_last == n).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement `app/api.py`**, then `app/main.py` (`webview.create_window("HD Upgrader", "ui/index.html", js_api=Api(), width=1100, height=760, min_size=(900, 620))`), then the UI files.
- [ ] **Step 4: Run** `python -m pytest -q` → PASS; launch `python -m app.main`, walk through with the real phone on a scratch copy of `Downloads\WhatsApp` (expect 0 upgradable, 48 unique in "No HD on phone"), screenshot each screen and check layout in light mode.

### Task 7: Package as an .exe

**Files:**
- Create: `build.ps1`, `app/assets/icon.ico`, `README.md` (how to use, USB debugging steps, where backups go)

**Interfaces:**
- Consumes: `app/main.py`; platform-tools dir from winget install (`%LOCALAPPDATA%\Microsoft\WinGet\Packages\Google.PlatformTools_*\platform-tools`).

- [ ] **Step 1:** `build.ps1` runs `python -m PyInstaller --noconfirm --windowed --name "HD Upgrader" --icon app/assets/icon.ico --add-data "app/ui;app/ui" --add-binary "<pt>/adb.exe;platform-tools" --add-binary "<pt>/AdbWinApi.dll;platform-tools" --add-binary "<pt>/AdbWinUsbApi.dll;platform-tools" app/main.py`, then zips `dist/HD Upgrader` to `dist/HD-Upgrader.zip`.
- [ ] **Step 2:** Run it → `dist\HD Upgrader\HD Upgrader.exe` exists.
- [ ] **Step 3:** Launch the exe with PATH stripped of adb → phone card shows the Redmi as connected (bundled adb used); close.
