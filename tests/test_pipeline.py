import datetime as dt
import os
import shutil

import pytest

from app.core.phone import Adb, PhoneFile
from app.core.pipeline import ScanError, run_scan, select_candidates
from app.core.progress import Cancelled, Progress
from app.core.scan import LocalItem

D27 = dt.date(2026, 11, 27)


def scan(folder, fake_phone, tmp_path, progress=None, window=(-1, 14)):
    return run_scan(str(folder), Adb(fake_phone.adb), progress or Progress(), window=window,
                    cache_root=str(tmp_path / "cache"))


def by_rel(report):
    return {r.item.rel: r for r in report.results}


def test_hd_under_different_name_is_found(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1, quality=60)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"), (2400, 3200), seed=1, quality=92)
    report = scan(pc, fake_phone, tmp_path)
    r = by_rel(report)["IMG-20261127-WA0005.jpg"]
    assert r.bucket == "upgrade", r.reason
    assert r.hd_dims == (2400, 3200) and os.path.isfile(r.hd_path)
    assert r.hd_path.startswith(str(tmp_path / "cache"))
    assert report.candidates == 1


def test_identical_sd_copy_not_downloaded(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    low = jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1)
    dest = fake_phone.path("WA:WhatsApp Images/Private/IMG-20261127-WA0005.jpg")
    os.makedirs(os.path.dirname(dest))
    shutil.copy2(low, dest)
    report = scan(pc, fake_phone, tmp_path)
    assert report.candidates == 0
    assert by_rel(report)["IMG-20261127-WA0005.jpg"].bucket == "none"


def test_out_of_window_ignored(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261227-WA0001.jpg"), (2400, 3200), seed=1)
    report = scan(pc, fake_phone, tmp_path)
    assert report.candidates == 0
    assert by_rel(report)["IMG-20261127-WA0005.jpg"].bucket == "none"


def test_duplicate_pc_files_share_hd(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1)
    shutil.copy2(pc / "IMG-20261127-WA0005.jpg", pc / "IMG-20261127-WA0005(1).jpg")
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"), (2400, 3200), seed=1)
    res = by_rel(scan(pc, fake_phone, tmp_path))
    assert res["IMG-20261127-WA0005.jpg"].bucket == "upgrade"
    assert res["IMG-20261127-WA0005(1).jpg"].bucket == "upgrade"
    assert res["IMG-20261127-WA0005.jpg"].hd_path == res["IMG-20261127-WA0005(1).jpg"].hd_path


def test_best_of_several_matches_and_burst_ignored(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=7)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"), (1800, 2400), seed=7)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0141.jpg"), (2400, 3200), seed=7)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0142.jpg"), (3000, 4000), seed=7, shift=0.15)
    r = by_rel(scan(pc, fake_phone, tmp_path))["IMG-20261127-WA0005.jpg"]
    assert r.bucket == "upgrade" and r.hd_dims == (2400, 3200)


def test_hd_copy_also_in_pc_folder_still_used(tmp_path, fake_phone, jpeg):
    # Real case: WA0039 (low) + WA0102 (its HD twin) both in the folder; the
    # phone's HD file has the same size as WA0102 and must still be a candidate.
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0039.jpg"), (960, 1280), seed=11, quality=60)
    hd = jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0102.jpg"), (3120, 4160), seed=11)
    shutil.copy2(hd, pc / "IMG-20261128-WA0102.jpg")
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0050.jpg"), (1200, 1600), seed=11, quality=95)
    res = by_rel(scan(pc, fake_phone, tmp_path))
    assert res["IMG-20261127-WA0039.jpg"].bucket == "upgrade"
    assert res["IMG-20261127-WA0039.jpg"].hd_dims == (3120, 4160)
    assert res["IMG-20261128-WA0102.jpg"].bucket == "already"


def test_already_hd_photo(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261128-WA0102.jpg"), (3120, 4160), seed=9)
    jpeg(fake_phone.path("WA:WhatsApp Images/IMG-20250101-WA0001.jpg"), (40, 30), seed=1)
    r = by_rel(scan(pc, fake_phone, tmp_path))["IMG-20261128-WA0102.jpg"]
    assert r.bucket == "already"


def test_cancel_during_copy(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    for i in range(3):
        jpeg(str(pc / ("IMG-20261127-WA%04d.jpg" % i)), (600, 800), seed=i)
        jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA%04d.jpg" % (100 + i)), (1200, 1600), seed=i)
    p = Progress()
    real_advance = p.advance

    def advance(n=1, nbytes=0, message=""):
        real_advance(n, nbytes, message)
        if p.snapshot()["stage"] == "Copying likely HD copies":
            p.cancel()
    p.advance = advance
    with pytest.raises(Cancelled):
        scan(pc, fake_phone, tmp_path, progress=p)
    cached = [f for _, _, fs in os.walk(tmp_path / "cache") for f in fs]
    assert len(cached) == 1 and not cached[0].endswith(".part")


def test_rescan_uses_cache(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"), (2400, 3200), seed=1)
    scan(pc, fake_phone, tmp_path)
    pulls_before = int(open(os.path.join(fake_phone.root, ".pulls")).read())
    report = scan(pc, fake_phone, tmp_path)
    assert int(open(os.path.join(fake_phone.root, ".pulls")).read()) == pulls_before
    assert by_rel(report)["IMG-20261127-WA0005.jpg"].bucket == "upgrade"


def test_phone_unplugged_mid_copy(tmp_path, fake_phone, jpeg, monkeypatch):
    pc = tmp_path / "pc"
    for i in range(6):
        jpeg(str(pc / ("IMG-20261127-WA%04d.jpg" % i)), (600, 800), seed=i)
        jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA%04d.jpg" % (100 + i)), (1200, 1600), seed=i)
    monkeypatch.setenv("FAKE_ADB_FAIL_AFTER", "2")
    with pytest.raises(ScanError) as e:
        scan(pc, fake_phone, tmp_path)
    assert "connection" in str(e.value).lower()
    monkeypatch.delenv("FAKE_ADB_FAIL_AFTER")
    report = scan(pc, fake_phone, tmp_path)  # resume
    assert sum(r.bucket == "upgrade" for r in report.results) == 6


def test_photos_without_name_date_do_not_limit_dates(tmp_path, fake_phone, jpeg):
    # A renamed photo saved today must still find an HD copy from weeks earlier.
    pc = tmp_path / "pc"
    jpeg(str(pc / "holiday.jpg"), (1200, 1600), seed=21, quality=60)  # mtime = now (Dec 2026+)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20250105-WA0007.jpg"), (2400, 3200), seed=21)
    r = by_rel(scan(pc, fake_phone, tmp_path))["holiday.jpg"]
    assert r.bucket == "upgrade", r.reason


def test_phone_copies_that_cannot_be_upgrades_are_not_copied(tmp_path, fake_phone, jpeg):
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1, quality=40)
    folder = "WA:WhatsApp Images/Private/"
    jpeg(fake_phone.path(folder + "IMG-20261128-WA0140.jpg"), (2400, 3200), seed=1)            # the HD copy
    jpeg(fake_phone.path(folder + "IMG-20261128-WA0141.jpg"), (1200, 1600), seed=2, quality=98)  # same res, bigger file
    jpeg(fake_phone.path(folder + "IMG-20261128-WA0142.jpg"), (1000, 1000), seed=3, quality=98)  # square: wrong shape
    jpeg(fake_phone.path(folder + "IMG-20261128-WA0143.jpg"), (4160, 3120), seed=1)            # rotated HD: keep
    report = scan(pc, fake_phone, tmp_path)
    pulled = int(open(os.path.join(fake_phone.root, ".pulls")).read())
    assert pulled == 2 and report.candidates == 2
    r = by_rel(report)["IMG-20261127-WA0005.jpg"]
    assert r.bucket == "upgrade" and r.hd_dims == (4160, 3120)  # most pixels wins


def test_pc_folder_source_finds_hd_under_other_name(tmp_path, jpeg):
    pc, src = tmp_path / "pc", tmp_path / "Phone copy"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1, quality=50)
    hd = jpeg(str(src / "WhatsApp" / "WhatsApp Images" / "Private" / "IMG-20261128-WA0140.jpg"), (2400, 3200), seed=1)
    jpeg(str(src / "WhatsApp" / "WhatsApp Images" / "Private" / "IMG-20261128-WA0141.jpg"), (2400, 3200), seed=2)
    report = run_scan(str(pc), None, Progress(), source_folder=str(src))
    r = by_rel(report)["IMG-20261127-WA0005.jpg"]
    assert r.bucket == "upgrade" and os.path.samefile(r.hd_path, hd)
    assert report.phone_files == 2


def test_pc_source_containing_the_folder_ignores_it(tmp_path, jpeg):
    # Upgrading Downloads\pc while the source is Downloads: pc's own files are not HD copies.
    parent = tmp_path / "Downloads"
    jpeg(str(parent / "pc" / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1)
    jpeg(str(parent / "other" / "IMG-20261128-WA0007.jpg"), (2400, 3200), seed=99)
    r = by_rel(run_scan(str(parent / "pc"), None, Progress(), source_folder=str(parent)))["IMG-20261127-WA0005.jpg"]
    assert r.bucket == "none"


def test_source_inside_the_folder_is_not_upgraded(tmp_path, jpeg):
    # Upgrading Downloads while the phone copy is Downloads\Phone copy.
    parent = tmp_path / "Downloads"
    jpeg(str(parent / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1)
    jpeg(str(parent / "Phone copy" / "IMG-20261128-WA0140.jpg"), (2400, 3200), seed=1)
    report = run_scan(str(parent), None, Progress(), source_folder=str(parent / "Phone copy"))
    assert [r.item.rel for r in report.results] == ["IMG-20261127-WA0005.jpg"]
    assert report.results[0].bucket == "upgrade"


def test_phone_scan_reuses_phone_copy_on_pc(tmp_path, fake_phone, jpeg):
    from app.core.mirror import mirror_path
    from app.core.phone import list_media
    pc = tmp_path / "pc"
    jpeg(str(pc / "IMG-20261127-WA0005.jpg"), (1200, 1600), seed=1, quality=50)
    jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"), (2400, 3200), seed=1)
    mirror = str(tmp_path / "Phone copy")
    (f,) = list_media(Adb(fake_phone.adb), Progress())
    os.makedirs(os.path.dirname(mirror_path(mirror, f)))
    shutil.copy2(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA0140.jpg"), mirror_path(mirror, f))
    report = run_scan(str(pc), Adb(fake_phone.adb), Progress(), cache_root=str(tmp_path / "cache"),
                      mirror_folder=mirror)
    assert not os.path.exists(os.path.join(fake_phone.root, ".pulls"))  # nothing pulled
    r = by_rel(report)["IMG-20261127-WA0005.jpg"]
    assert r.bucket == "upgrade" and r.hd_path == mirror_path(mirror, f)


def test_select_candidates_rules():
    items = [LocalItem("IMG-20261127-WA0001.jpg", "IMG-20261127-WA0001.jpg", "image", 150_000, (1200, 1600), D27),
             LocalItem("VID-20261127-WA0001.mp4", "VID-20261127-WA0001.mp4", "video", 2_000_000, None, D27)]
    f = lambda name, size, kind="image": PhoneFile("/x/" + name, size, 0, kind)
    files = [f("IMG-20261128-WA0001.jpg", 600_000),            # in window, bigger -> yes
             f("IMG-20261126-WA0001.jpg", 600_000),            # day before -> yes
             f("IMG-20261125-WA0001.jpg", 600_000),            # 2 days before -> no
             f("IMG-20261128-WA0002.jpg", 150_000),            # same size as PC copy -> no
             f("IMG-20261128-WA0003.jpg", 90_000),             # smaller -> no
             f("VID-20261128-WA0001.mp4", 5_000_000, "video"),  # video, bigger -> yes
             f("VID-20261128-WA0002.mp4", 1_000_000, "video")]  # video, smaller -> no
    names = sorted(os.path.basename(c.path) for c in select_candidates(items, files, (-1, 14)))
    assert names == ["IMG-20261126-WA0001.jpg", "IMG-20261128-WA0001.jpg", "VID-20261128-WA0001.mp4"]
