#!/usr/bin/env python3
"""
pull_hd.py - pull ONLY the HD WhatsApp files that match your low-quality
downloads from the phone (via ADB), then optionally upgrade them with
hd_replace.py (must sit in the same folder as this script).

Requirements: Python 3, Android platform-tools (adb) on PATH,
USB debugging enabled on the phone, phone connected and authorised.
The phone is only read from - nothing on it is changed.

By default it looks in every WhatsApp media folder that exists on the phone:
  /sdcard/Android/media/com.whatsapp/WhatsApp/Media       (Android 11+)
  /sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media
  /sdcard/WhatsApp/Media and /sdcard/WhatsApp Business/Media (older phones)
Hidden folders (.Statuses, .Links, .trash ...) are ignored.

DRY RUN by default: it lists what would be pulled and does not copy anything.

Examples:
  python pull_hd.py --target "C:\\Users\\me\\Downloads\\WhatsApp"            (preview)
  python pull_hd.py --target "C:\\Users\\me\\Downloads\\WhatsApp" --pull      (copy matches from phone)
  python pull_hd.py --target "C:\\Users\\me\\Downloads\\WhatsApp" --pull --apply  (copy + replace low-quality files)
"""
import argparse
import os
import posixpath
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hd_replace import canon, is_media, walk  # noqa: E402

CANDIDATE_ROOTS = [
    "/sdcard/Android/media/com.whatsapp/WhatsApp/Media",
    "/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media",
    "/sdcard/WhatsApp/Media",
    "/sdcard/WhatsApp Business/Media",
]


class Adb:
    def __init__(self, path, serial=None):
        self.base = [path] + (["-s", serial] if serial else [])

    def run(self, *args):
        return subprocess.run(self.base + list(args), capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    def shell(self, *words):
        # adb joins shell arguments with spaces and hands them to the phone's
        # shell, so every word must be quoted for paths with spaces to work.
        return self.run("shell", " ".join(shlex.quote(w) for w in words))


def find_adb(user_path):
    if user_path:
        return user_path
    found = shutil.which("adb")
    if found:
        return found
    # winget installs here but PATH only updates in new terminals
    pk = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages")
    if os.path.isdir(pk):
        for d in os.listdir(pk):
            exe = os.path.join(pk, d, "platform-tools", "adb.exe")
            if d.startswith("Google.PlatformTools") and os.path.isfile(exe):
                return exe
    return "adb"


def list_phone_files(adb, root):
    res = adb.shell("find", root + "/", "-type", "f")
    files = []
    for line in res.stdout.splitlines():
        p = posixpath.normpath(line.strip())
        if not p.startswith(root + "/"):
            continue
        rel = p[len(root) + 1:]
        if any(part.startswith(".") for part in rel.split("/")[:-1]):
            continue  # hidden folders: .Statuses, .Links, .trash ...
        if is_media(rel.rsplit("/", 1)[-1]):
            files.append(p)
    return files, res


def root_label(root):
    if "w4b" in root or "Business" in root:
        return "business" if "Android/media" in root else "business_legacy"
    return "whatsapp" if "Android/media" in root else "whatsapp_legacy"


def main():
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--target", required=True, help="PC folder with the low-quality files")
    ap.add_argument("--out", help='PC folder for pulled HD files (default "<target>_hd_from_phone")')
    ap.add_argument("--phone-root", action="append",
                    help="WhatsApp Media folder on the phone (repeatable; default: auto-detect)")
    ap.add_argument("--adb", help="path to adb if not on PATH")
    ap.add_argument("--serial", help="phone serial, if more than one device is connected")
    ap.add_argument("--pull", action="store_true", help="actually copy files from the phone")
    ap.add_argument("--apply", action="store_true",
                    help="after pulling, replace low-quality files (implies --pull)")
    args = ap.parse_args()
    if args.apply:
        args.pull = True

    if not os.path.isdir(args.target):
        sys.exit("Folder not found: " + args.target)
    target = os.path.abspath(args.target)
    out = os.path.abspath(args.out or (target.rstrip("\\/") + "_hd_from_phone"))

    adb = Adb(find_adb(args.adb), args.serial)
    try:
        dev = adb.run("devices").stdout.strip().splitlines()[1:]
    except FileNotFoundError:
        sys.exit("adb not found. Install Android platform-tools (winget install Google.PlatformTools) "
                 "or point to it with --adb.")
    ready = [l.split()[0] for l in dev if l.split()[1:2] == ["device"]]
    if not ready:
        sys.exit("No authorised phone found. Connect USB, enable USB debugging and accept the prompt.\n"
                 "adb devices said: " + (" | ".join(dev) or "(nothing)"))
    if len(ready) > 1 and not args.serial:
        sys.exit("More than one device connected - pick one with --serial: " + ", ".join(ready))

    wanted = {canon(os.path.basename(p)) for p in walk(target)}
    print("%d unique file names in your PC folder" % len(wanted))

    roots = [r.rstrip("/") for r in (args.phone_root or CANDIDATE_ROOTS)]
    for r in roots:
        if ":" in r or "\\" in r or not r.startswith("/"):
            sys.exit("--phone-root must be a phone path like /sdcard/..., got: %s\n"
                     "(Git Bash rewrites /paths - run from PowerShell/cmd, or set MSYS_NO_PATHCONV=1)" % r)
    print("Listing files on the phone (this is quick)...")
    phone_files = []
    for root in roots:
        files, res = list_phone_files(adb, root)
        if files:
            print("  %-60s %d media files" % (root, len(files)))
            phone_files += [(root, p) for p in files]
        elif args.phone_root:
            print("  %-60s nothing found %s" % (root, res.stderr.strip()[:150]))
    if not phone_files:
        sys.exit("No WhatsApp media found on the phone. Check the path with:\n"
                 "  adb shell ls /sdcard/Android/media")

    to_pull = [(r, p) for r, p in phone_files if canon(posixpath.basename(p)) in wanted]
    found = {canon(posixpath.basename(p)) for _, p in to_pull}
    print("%d phone files match your names (%d%% of the phone's files)"
          % (len(to_pull), 100 * len(to_pull) // max(1, len(phone_files))))
    missing = sorted(wanted - found)
    if missing:
        print("%d of your names were not found on the phone, e.g. %s"
              % (len(missing), ", ".join(missing[:5])))
    per_name = {}
    for _, p in to_pull:
        per_name.setdefault(canon(posixpath.basename(p)), []).append(p)
    clashes = {k: v for k, v in per_name.items() if len(v) > 1}
    if clashes:
        print("%d names exist in more than one phone folder (all are pulled; "
              "hd_replace picks the one that is the same picture):" % len(clashes))
        for k, v in sorted(clashes.items())[:5]:
            print("   %s: %s" % (k, " | ".join(posixpath.dirname(x) for x in v)))

    if not args.pull:
        for _, p in to_pull[:15]:
            print("   would pull:", p)
        if len(to_pull) > 15:
            print("   ... and %d more" % (len(to_pull) - 15))
        print("\nPreview only. Add --pull to copy them, or --pull --apply to also replace.")
        return

    failed = skipped = 0
    for i, (root, p) in enumerate(to_pull, 1):
        rel = p[len(root) + 1:]
        dest = os.path.join(out, root_label(root), *rel.split("/"))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = dest + ".part"  # half-finished pulls never get the real name
        if os.path.exists(dest):
            skipped += 1  # pulled completely in an earlier run - lets you resume
            if os.path.exists(part):
                os.remove(part)
        else:
            r = adb.run("pull", "-a", p, part)
            if r.returncode == 0 and os.path.isfile(part):
                os.replace(part, dest)
            else:
                failed += 1
                if os.path.exists(part):
                    os.remove(part)
                print("  failed:", p, (r.stderr or r.stdout).strip()[:150])
        if i % 25 == 0 or i == len(to_pull):
            print("  pulled %d / %d" % (i, len(to_pull)))
    print("HD files are in: %s (%d already there, %d failed)" % (out, skipped, failed))

    cmd = [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hd_replace.py"),
           "--hd", out, "--target", target]
    if args.apply:
        cmd.append("--apply")
    print("\nRunning: " + subprocess.list2cmdline(cmd) + "\n")
    sys.exit(subprocess.run(cmd).returncode)


if __name__ == "__main__":
    main()
