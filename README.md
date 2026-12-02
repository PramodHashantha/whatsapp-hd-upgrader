# HD Upgrader

Swap low-quality WhatsApp photos on your PC for the HD copies that are already on your Android phone.

WhatsApp often saves or exports photos in standard quality (for example 960×1280 or 1200×1600)
even when they were sent in HD. The HD copies (for example 3120×4160) are often on the phone
already, under different file names. HD Upgrader finds them by comparing the pictures themselves,
then swaps them into your folder under the original file names.

Your phone is only read. Nothing on it is changed, moved or deleted.

## Use it

1. Unzip `HD-Upgrader.zip` and open `HD Upgrader\HD Upgrader.exe`.
2. Connect the phone with a USB cable and turn on **USB debugging**:
   Settings → About phone → tap **MIUI version** 7 times, then
   Settings → Additional settings → Developer options → **USB debugging**.
   Tap **Allow** when the phone asks.
3. **Choose folder**: pick the folder with your WhatsApp photos.
4. **Scan phone**: lists the phone's WhatsApp media (a few seconds), checks each photo's
   resolution on the phone, copies only the possible HD copies near your photos' dates, and
   matches them by picture.
5. **Review**: tick what to upgrade. Click a thumbnail to compare before and after.
6. **Upgrade**: each low-res photo moves to `<folder>_lowres_backup\<date-time>\` next to your
   folder, and its HD copy takes its place with the same name. Photos without an HD copy stay as
   they are, so the folder only holds the best version of each photo, ready for your sync app.

On the last screen, **Restore originals** undoes the upgrade, and **Delete backup** removes the
low-res copies once you're happy.

### Look in a folder on this PC instead

On the first screen, under **Look for HD copies in**, choose **A folder on this PC** and pick the
folder that may hold the sharper copies: your phone copy (below), an old phone backup, a Google
Photos export, anything. No phone or USB debugging needed. Matching works exactly the same.

### Copy phone to PC

**Copy phone to PC** in the left bar keeps a full copy of the phone's WhatsApp photos and videos
on this PC, in the same folders as on the phone (`WhatsApp\WhatsApp Images\Private\...`).
The first copy takes a while (about 20 GB for a busy phone). After that, only new files are
copied: a file that is already there with the same size is skipped. It shows how much is new and
the free space before starting, can be stopped at any time, and never deletes anything.

Once you have a phone copy, phone scans use it too: possible matches that are already copied
are read from the PC instead of the phone.

Settings: the date range of phone files to check (default 1 day before to 14 days after your
photos), and clearing the copied-file cache (`%LOCALAPPDATA%\HDUpgrader\cache`).

## How matching works

- Photos: a tiny grayscale fingerprint of each picture. The same photo at different quality
  scores 0–1.5; different photos, even burst shots, score 5 or more. Matches need a score of
  3.0 or less, more pixels, and the same shape.
- Before copying, the app reads just the first few KB of each phone photo (where the width and
  height are stored) and skips any that can't beat one of your photos. Only possible matches are
  copied.
- Videos: same length **and** the same frames at 20%, 50% and 80% of the clip, and at least 5%
  larger. This needs ffmpeg installed; without it, videos are never replaced.

## For developers

```
python -m pip install pillow pywebview pytest pyinstaller
python -m pytest            # tests use a fake adb + fake phone, no device needed
python -m app.main          # run from source
powershell -File build.ps1  # build dist\HD Upgrader\ and dist\HD-Upgrader.zip
```

The command-line tools `hd_replace.py` and `pull_hd.py` still work and share the matching code
in `app/core/match.py`.
