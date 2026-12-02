import os

import pytest

from app.core.phone import Adb, PullError, list_devices, list_media, pull
from app.core.progress import Progress


def test_list_devices_states(fake_phone, monkeypatch):
    (d,) = list_devices(fake_phone.adb)
    assert (d.serial, d.state, d.model) == ("FAKE123", "device", "22120RN86G")
    monkeypatch.setenv("FAKE_ADB_STATE", "unauthorized")
    (d,) = list_devices(fake_phone.adb)
    assert d.state == "unauthorized"
    monkeypatch.setenv("FAKE_ADB_STATE", "none")
    assert list_devices(fake_phone.adb) == []


def test_device_name_prefers_marketing_name(fake_phone, monkeypatch):
    from app.core.phone import device_name
    monkeypatch.setenv("FAKE_ADB_PROP_ro_product_marketname", "Redmi 12C")
    assert device_name(Adb(fake_phone.adb), fallback="22120RN86G") == "Redmi 12C"
    monkeypatch.delenv("FAKE_ADB_PROP_ro_product_marketname")
    assert device_name(Adb(fake_phone.adb), fallback="22120RN86G") == "22120RN86G"


def test_list_media_handles_spaces_and_business_root(fake_phone, jpeg):
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"), (40, 30), seed=1)
    jpeg(fake_phone.path("WA:WhatsApp Images/IMG-20261128-WA0141.jpg"), (40, 30), seed=2)
    jpeg(fake_phone.path("BIZ:WhatsApp Images/IMG-20261128-WA0001.jpg"), (40, 30), seed=3)
    jpeg(fake_phone.path("WA:.Statuses/IMG-20261128-WA0142.jpg"), (40, 30), seed=4)
    jpeg(fake_phone.path("WA:WhatsApp Images/.trash/IMG-20261128-WA0143.jpg"), (40, 30), seed=5)
    jpeg(fake_phone.path("WA:WhatsApp Profile Photos/IMG-20261128-WA0144.jpg"), (40, 30), seed=6)
    os.makedirs(os.path.dirname(fake_phone.path("WA:WhatsApp Video/Private/x")), exist_ok=True)
    with open(fake_phone.path("WA:WhatsApp Video/Private/VID-20261128-WA0127.mp4"), "wb") as f:
        f.write(b"v" * 5000)
    open(fake_phone.path("WA:WhatsApp Images/Private/.nomedia"), "w").close()

    files = list_media(Adb(fake_phone.adb), Progress())
    by_path = {f.path: f for f in files}
    assert set(by_path) == {
        fake_phone.remote("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"),
        fake_phone.remote("WA:WhatsApp Images/IMG-20261128-WA0141.jpg"),
        fake_phone.remote("BIZ:WhatsApp Images/IMG-20261128-WA0001.jpg"),
        fake_phone.remote("WA:WhatsApp Video/Private/VID-20261128-WA0127.mp4"),
    }
    vid = by_path[fake_phone.remote("WA:WhatsApp Video/Private/VID-20261128-WA0127.mp4")]
    assert (vid.size, vid.kind) == (5000, "video") and vid.mtime > 0


def test_peek_headers_reads_file_starts(fake_phone, jpeg):
    from app.core.phone import peek_headers
    a = jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG 1.jpg"), (400, 300), seed=1)
    b = jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-2 & co.jpg"), (30, 40), seed=2)
    paths = [fake_phone.remote("WA:WhatsApp Images/Private/IMG 1.jpg"),
             fake_phone.remote("WA:WhatsApp Images/Private/missing.jpg"),
             fake_phone.remote("WA:WhatsApp Images/Private/IMG-2 & co.jpg")]
    got = peek_headers(Adb(fake_phone.adb), paths, nbytes=500, batch=2)
    assert got[paths[0]] == open(a, "rb").read()[:500]
    assert got[paths[2]] == open(b, "rb").read()[:500]
    assert not got.get(paths[1])


def test_pull_failure_leaves_no_file(fake_phone, tmp_path):
    dest = str(tmp_path / "out" / "missing.jpg")
    with pytest.raises(PullError):
        pull(Adb(fake_phone.adb), "/sdcard/nope/missing.jpg", dest)
    assert not os.path.exists(dest) and not os.path.exists(dest + ".part")


def test_pull_success(fake_phone, tmp_path, jpeg):
    src = jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG 1.jpg"), (40, 30), seed=1)
    dest = str(tmp_path / "out" / "sub dir" / "IMG 1.jpg")
    pull(Adb(fake_phone.adb), fake_phone.remote("WA:WhatsApp Images/Private/IMG 1.jpg"), dest)
    assert open(dest, "rb").read() == open(src, "rb").read()
    assert not os.path.exists(dest + ".part")
