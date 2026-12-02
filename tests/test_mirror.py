import os

import pytest

from app.core.mirror import mirror_path, plan_mirror, run_mirror
from app.core.phone import Adb, PhoneFile
from app.core.pipeline import ScanError
from app.core.progress import Cancelled, Progress


def fill(fake_phone, jpeg):
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0001.jpg"), (400, 300), seed=1)
    jpeg(fake_phone.path("WA:WhatsApp Images/Sent/IMG-20261128-WA0002.jpg"), (400, 300), seed=2)
    jpeg(fake_phone.path("BIZ:WhatsApp Images/IMG-20261128-WA0001.jpg"), (400, 300), seed=3)  # same name, other app
    vid = fake_phone.path("WA:WhatsApp Video/Private/VID-20261128-WA0003.mp4")
    os.makedirs(os.path.dirname(vid), exist_ok=True)
    with open(vid, "wb") as f:
        f.write(b"v" * 3000)


def test_mirror_path_keeps_phone_structure(tmp_path):
    f = PhoneFile("/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/Private/a.jpg", 1, 0, "image")
    b = PhoneFile("/sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media/WhatsApp Images/a.jpg", 1, 0, "image")
    assert mirror_path(str(tmp_path), f) == os.path.join(str(tmp_path), "WhatsApp", "WhatsApp Images", "Private", "a.jpg")
    assert mirror_path(str(tmp_path), b) == os.path.join(str(tmp_path), "WhatsApp Business", "WhatsApp Images", "a.jpg")


def test_first_run_copies_all_second_run_copies_only_new(tmp_path, fake_phone, jpeg):
    fill(fake_phone, jpeg)
    dest = str(tmp_path / "Phone copy")
    adb = Adb(fake_phone.adb)
    r1 = run_mirror(adb, dest, Progress())
    assert (r1.copied, r1.skipped, r1.failed) == (4, 0, 0)
    pulls = int(open(os.path.join(fake_phone.root, ".pulls")).read())
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261129-WA0009.jpg"), (400, 300), seed=9)  # new on phone
    r2 = run_mirror(adb, dest, Progress())
    assert (r2.copied, r2.skipped) == (1, 4)
    assert int(open(os.path.join(fake_phone.root, ".pulls")).read()) == pulls + 1
    assert os.path.isfile(os.path.join(dest, "WhatsApp Business", "WhatsApp Images", "IMG-20261128-WA0001.jpg"))


def test_changed_size_is_copied_again(tmp_path, fake_phone, jpeg):
    fill(fake_phone, jpeg)
    dest = str(tmp_path / "copy")
    adb = Adb(fake_phone.adb)
    run_mirror(adb, dest, Progress())
    local = os.path.join(dest, "WhatsApp", "WhatsApp Video", "Private", "VID-20261128-WA0003.mp4")
    with open(local, "wb") as f:
        f.write(b"half")  # e.g. damaged copy
    r = run_mirror(adb, dest, Progress())
    assert r.copied == 1 and os.path.getsize(local) == 3000


def test_plan_counts_and_kinds(tmp_path, fake_phone, jpeg):
    fill(fake_phone, jpeg)
    adb = Adb(fake_phone.adb)
    from app.core.phone import list_media
    files = list_media(adb, Progress())
    plan = plan_mirror(files, str(tmp_path / "copy"), kinds=("image",))
    assert plan.total == 3 and len(plan.todo) == 3 and plan.have == 0
    assert plan.todo_bytes == sum(f.size for f in plan.todo)


def test_not_enough_space_refuses(tmp_path, fake_phone, jpeg, monkeypatch):
    fill(fake_phone, jpeg)
    import app.core.mirror as m
    monkeypatch.setattr(m, "free_bytes", lambda path: 10)
    with pytest.raises(ScanError) as e:
        run_mirror(Adb(fake_phone.adb), str(tmp_path / "copy"), Progress())
    assert "space" in str(e.value).lower()


def test_cancel_and_unplug(tmp_path, fake_phone, jpeg, monkeypatch):
    fill(fake_phone, jpeg)
    p = Progress()
    p.cancel()
    with pytest.raises(Cancelled):
        run_mirror(Adb(fake_phone.adb), str(tmp_path / "copy"), p)
    monkeypatch.setenv("FAKE_ADB_FAIL_AFTER", "0")
    with pytest.raises(ScanError):
        run_mirror(Adb(fake_phone.adb), str(tmp_path / "copy2"), Progress())
    leftovers = [f for _, _, fs in os.walk(tmp_path / "copy2") for f in fs]
    assert leftovers == []
