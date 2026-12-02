# HD Upgrader — design

Date: 2026-12-02 · Status: draft for approval

## Why

WhatsApp often stores and exports photos in "standard quality" (e.g. 1200x1600
or 960x1280, 100–350 KB) even when the sender sent HD. The HD copies
(e.g. 3120x4160, 0.5–1.7 MB) may already be on the phone, but under
**different file names** than the PC copies. Today this took a long manual
session: adb listing, pulling the right 70 files out of 19,400, content
matching, replacing. The app makes that a few clicks for a non-technical user.

Success: pick a folder → see "67 can be upgraded" with before/after previews →
click Upgrade → the folder contains the HD versions under the same names,
ready for the sync app to back up.

## Goals

- Windows desktop app with a clean, modern UI and clear progress for every
  long step (scan, copy, match, upgrade), including ETA and Cancel.
- Pick any PC folder; find HD copies on the connected phone's WhatsApp media;
  match by **picture content**, not name.
- Upgrade in place: HD file takes the original file name; the low-res file is
  **moved** to a backup folder **outside** the photo folder.
- Photos with no HD copy on the phone stay untouched and are listed clearly.
- Restore originals and Delete backups buttons.
- Videos too (see Matching).

## Non-goals

- AI upscaling or editing images.
- Changing, deleting or moving anything on the phone (phone is read-only).
- macOS/Linux, cloud services, MTP (plain file-transfer) mode.

## Anti-goals (failure even if it "works")

- Replacing a photo with a *different* photo (burst shots differ by only ~5.1
  on the content score; threshold must stay strict).
- Leaving both versions inside the photo folder (sync app would back up
  duplicates).
- Copying the whole phone folder (took hours before).
- Any write to the phone.

## Constraints and facts from testing (2026-12-02)

- Phone: Redmi 12C (Android, MIUI). Media under
  `/sdcard/Android/media/com.whatsapp/WhatsApp/Media/`.
  `WhatsApp Images/Private` = 19,400 files; `WhatsApp Video/Private` = 1,436.
- USB debugging is required. adb lists a folder with sizes in ~2 s;
  MTP name lookups took >10 min. (`find`/`stat` via toybox work.)
- Paths contain spaces → every adb shell argument must be quoted.
- HD copies were saved one day after the originals (27 Nov photos → 28 Nov
  HD files), with new WA numbers.
- Content score (16x16 grayscale, EXIF rotation applied, mean abs diff):
  same photo 0.0–1.4; different photos ≥ 5.1. Threshold 3.0.
- Target PC: Windows 11, Edge WebView2 present. Python 3.14 + Pillow on the
  dev machine; end users must not need Python.
- The user's photo folders may be synced by a sync app (Resilio-style `.sync`
  folder present) → hidden folders must be ignored; backups must live outside.

## Approaches considered

1. **Python + pywebview (HTML/CSS UI in a native window)** — *chosen.*
   Full design freedom for a modern look, real Windows folder picker, small
   exe (uses the Edge engine built into Windows), reuses the existing Python
   matching code.
2. Python + Tkinter/customtkinter — smallest dependency set, but looks dated
   and progress/grid views are clumsy. Rejected: UI quality is a stated goal.
3. Python + Qt (PySide6) — polished native widgets, but ~150 MB package and
   slower to style. Rejected on size/effort; viable fallback if WebView2 is a
   problem.

(The user described outcomes, not tech; the tech choice is Claude's call.)

## How it works

### Screens

```
1 Start     [Choose folder…]  Downloads\New folder · 68 photos, 0 videos
            Phone: ● Redmi 12C connected
                   (or: not found / allow USB debugging → step-by-step help)
            [ Scan phone ]
2 Scanning  ✓ Reading your folder        68 photos
            ✓ Listing phone              20,836 files
            ▸ Copying likely HD copies   23 / 70 · 31 MB of 71 MB
            ○ Matching pictures
            ███████░░░░░ 34% · about 1 min left              [Cancel]
3 Review    Tabs: Can upgrade (67) | No HD on phone (0) | Already HD (1)
            [before thumb] → [after thumb]  960×1280 → 3120×4160  ☑
            …  (all upgradable items ticked by default; Select all/none)
            [ Upgrade 67 photos ]
4 Upgrading ██████████ 67 / 67   (Cancel finishes the current file, then stops)
5 Done      67 upgraded · 68 of 68 photos above 1600 px
            Low-res originals moved to: Downloads\New folder_lowres_backup\…
            [Open folder] [Open backup] [Restore originals] [Delete backups]
```

One primary action per screen; plain-language messages; light theme with
dark-mode support.

### Scan pipeline

1. **Read PC folder** (recursive, skip hidden folders): images (.jpg/.jpeg,
   .png, .webp) and videos (.mp4, .3gp, .mov); dimensions, size, content
   signature; date from name (`IMG-YYYYMMDD-WA…`, `VID-…`,
   `WhatsApp Image YYYY-MM-DD at …`), else file modified date.
2. **Phone check**: `adb devices` → states: none / unauthorized / several
   (pick one) / ready. Auto-detect WhatsApp and WhatsApp Business roots
   (and legacy `/sdcard/WhatsApp/Media`).
3. **List phone media** in one adb call per root
   (`find … -type f -exec stat -c '%s|%Y|%n' {} +`), skipping hidden folders.
4. **Pick candidates**: date (from name, else phone mtime) within
   [earliest PC date − 1 day, latest PC date + 14 days] (window editable in
   Settings), and larger than the PC copies. Show count and MB before copying.
5. **Copy candidates** to a cache: `%LOCALAPPDATA%\HDUpgrader\cache\<serial>\…`
   (outside the photo folder), via `.part` files then rename (resumable;
   reused on rescans). Settings has "Clear cache".
6. **Match**:
   - Images: content score ≤ 3.0, more pixels, same (or rotated) aspect ratio;
     if several candidates match, take the highest resolution.
   - Videos: same length (±0.5 s) and ≥ 5 % larger, using ffprobe if
     installed; without ffprobe, videos match by file name + larger size only,
     and the Review screen says so.
   - Each PC file ends in exactly one bucket: Can upgrade / Already HD /
     No HD on phone. "Already HD" = a matching phone copy exists but is not
     bigger, or the photo's long side is already > 1600 px with no bigger
     match. A rescan after upgrading therefore shows upgraded files here.

### Upgrade (per ticked item)

1. Move the low-res file to `<folder>_lowres_backup\<YYYYMMDD-HHMMSS>\<same
   relative path>` (sibling of the photo folder, never inside it).
2. Copy the HD file into the photo folder under the **original file name**
   (temp name, then atomic rename). If step 2 fails, move the original back.
3. Write `upgrade_log.csv` into the backup run folder
   (file, old size/dims, new size/dims, HD source path).

**Restore originals** moves the backup files of a run back (overwriting the HD
versions; HD copies remain in the cache). **Delete backups** deletes a run's
backup folder after confirmation.

### Progress & cancel

All work runs in a background thread that reports
`{stage, done, total, bytes_done, bytes_total, message}` to the UI several
times per second. Cancel is cooperative: scan stops between files; upgrade
finishes the current file so the folder is never half-written.

Closing the window during an upgrade asks for confirmation and, if confirmed,
stops after the current file.

### Errors (plain-language, with a next step)

Phone unplugged mid-copy (resume on rescan) · USB debugging not allowed (show
how, MIUI-specific steps) · folder has no photos · disk full · no WhatsApp
folder on phone.

### Packaging

PyInstaller one-folder build (zipped for sharing) containing the app, Pillow,
pywebview and Android platform-tools (`adb.exe`, `AdbWinApi.dll`,
`AdbWinUsbApi.dll`). Launch = double-click `HD Upgrader.exe`.

### Code layout

```
HD_Quality/
  hd_replace.py, pull_hd.py      existing CLI tools, keep working
  app/
    core/   scan.py  phone.py  match.py  upgrade.py  progress.py
    ui/     index.html  app.css  app.js
    main.py (pywebview window + JS API)
  tests/    pytest, using the fake adb + fake phone from today's testing
  build.ps1 (PyInstaller)
```

Matching code (`jpeg_size`, content signature, checks) moves into
`app/core/match.py`; `hd_replace.py` imports from there.

## Calls Claude made (please check)

- Tech: pywebview + HTML/CSS, packaged with PyInstaller.
- Date window −1 / +14 days around PC photo dates, editable.
- Cache location `%LOCALAPPDATA%\HDUpgrader\cache`, kept between scans.
- All upgradable items pre-ticked on Review.
- ffprobe not bundled (large); used when installed.
- Backup folder naming stays `<folder>_lowres_backup\<timestamp>` as today.

## Left to the builder

Visual styling details, thumbnail size/caching, exact ETA smoothing, test
fixtures, icon.

---

## Addendum (2026-12-02): PC folder source + "Copy phone to PC"

**Why:** the user wants to compare against media already on the PC, and to keep a
full copy of the phone's WhatsApp media up to date without re-copying everything
(first copy is slow, later ones should only fetch new files). Scanning the phone
stays the main, default mode.

**Measured:** phone has 26,069 WhatsApp media files, 19.6 GB (9.6 GB photos,
10.0 GB videos). C: has ~29 GB free.

### A. Source: "Folder on this PC"
- Start screen gets a choice: **Phone** (default, recommended) or **A folder on
  this PC** (+ folder picker). Folder mode needs no phone / USB debugging.
- Pipeline lists the source folder's media (recursive, skipping hidden folders,
  `*_lowres_backup` and the folder being upgraded) instead of the phone, then
  applies the same date window, size rule, resolution/shape check (read locally)
  and picture/frame matching. No copy stage.

### B. "Copy phone to PC" (incremental mirror)
- New screen from the rail. User picks a destination once (remembered).
  Layout keeps the phone's structure: `<dest>\WhatsApp\WhatsApp Images\Private\…`,
  `<dest>\WhatsApp Business\…`.
- Before copying it shows: files/size on phone, already copied, still to copy
  (files + GB), free space on the destination drive; refuses to start if the
  remaining size does not fit.
- A file counts as already copied when the same relative path exists with the
  same size. Copies use `.part` + rename, resumable, Cancel stops between files,
  3 consecutive failures = "lost connection" error. Never deletes anything.
- Options: photos, videos (both on by default).

### C. Reuse in phone scans
- If a copy destination is set, the phone scan's copy stage first looks there:
  a candidate that exists with the same size is used directly, not pulled.

### Calls Claude made
- Copy layout mirrors the phone folders (keeps Private/Sent apart, avoids name clashes).
- "Already copied" = same path + same size (no hashing: fast, and WhatsApp never edits files in place).
- Mirror never deletes files that disappeared from the phone.
- Mirror destination stored in settings.json as `mirror_folder`.
