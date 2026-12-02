"""Stand-in for adb.exe in tests.

Like the real adb, the arguments after `shell` are JOINED with spaces and run
by a POSIX shell, so unquoted paths with spaces break exactly as on a phone.
Env: FAKE_ADB_PHONE = folder that plays the phone root ("/" on the phone),
     FAKE_ADB_STATE = device | unauthorized | none,
     FAKE_ADB_FAIL_AFTER = n  -> every pull after the n-th fails (unplugged).
"""
import os
import shutil
import subprocess
import sys

BASH = r"C:\Program Files\Git\bin\bash.exe"
PHONE = os.environ["FAKE_ADB_PHONE"].replace("\\", "/").rstrip("/")
STATE = os.environ.get("FAKE_ADB_STATE", "device")
COUNTER = os.path.join(os.environ["FAKE_ADB_PHONE"], ".pulls")

a = sys.argv[1:]
if a[:1] == ["-s"]:
    a = a[2:]
if a and a[0] == "devices":
    print("List of devices attached")
    if STATE != "none":
        extra = " product:earth_global model:22120RN86G device:earth" if STATE == "device" else ""
        print("FAKE123        %s%s" % (STATE, extra))
    print()
    sys.exit(0)
if STATE != "device":
    sys.stderr.write("adb: device unauthorized.\n")
    sys.exit(1)
if a[0] == "exec-out":
    # raw binary output, like the real `adb exec-out`
    cmd = " ".join(a[1:]).replace("/sdcard", PHONE + "/sdcard")
    r = subprocess.run([BASH, "-c", cmd], capture_output=True)
    sys.stdout.buffer.write(r.stdout)
    sys.stdout.flush()
    sys.exit(r.returncode)
if a[0] == "shell" and " ".join(a[1:]).startswith("getprop"):
    prop = " ".join(a[1:]).split()[-1].strip("'")
    print(os.environ.get("FAKE_ADB_PROP_" + prop.replace(".", "_"), ""))
    sys.exit(0)
if a[0] == "shell":
    cmd = " ".join(a[1:]).replace("/sdcard", PHONE + "/sdcard")
    if "-exec" in cmd and "+" in cmd.split():
        # Real phone (toybox find) on a 19,400-file folder: aborts half-way.
        sys.stderr.write("find: exec stat: Argument list too long\n")
        sys.exit(126)
    r = subprocess.run([BASH, "-c", cmd], capture_output=True, text=True, encoding="utf-8")
    sys.stdout.write(r.stdout.replace(PHONE, ""))
    sys.stderr.write(r.stderr.replace(PHONE, ""))
    sys.exit(r.returncode)
if a[0] == "pull":
    args = [x for x in a[1:] if x != "-a"]
    n = int(open(COUNTER).read()) if os.path.exists(COUNTER) else 0
    with open(COUNTER, "w") as f:
        f.write(str(n + 1))
    limit = os.environ.get("FAKE_ADB_FAIL_AFTER")
    if limit is not None and n >= int(limit):
        sys.stderr.write("adb: error: device 'FAKE123' not found\n")
        sys.exit(1)
    src = PHONE + args[0]
    if not os.path.isfile(src):
        sys.stderr.write("adb: error: remote object '%s' does not exist\n" % args[0])
        sys.exit(1)
    shutil.copy2(src, args[1])
    print("%s: 1 file pulled" % args[0])
    sys.exit(0)
sys.exit("fake adb: unsupported " + " ".join(a))
