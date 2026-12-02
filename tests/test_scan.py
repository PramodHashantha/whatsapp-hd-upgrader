import datetime as dt
import os
import time

import pytest

from app.core.progress import Cancelled, Progress
from app.core.scan import date_from_name, read_folder


def test_date_from_name():
    assert date_from_name("IMG-20261127-WA0005.jpg") == dt.date(2026, 11, 27)
    assert date_from_name("VID-20261128-WA0127.mp4") == dt.date(2026, 11, 28)
    assert date_from_name("WhatsApp Image 2026-11-27 at 8.21.10 PM (1).jpeg") == dt.date(2026, 11, 27)
    assert date_from_name("photo.jpg") is None
    assert date_from_name("IMG-20261399-WA0001.jpg") is None  # invalid month


def test_read_folder_skips_hidden_and_non_media(tmp_path, jpeg):
    jpeg(str(tmp_path / "IMG-20261127-WA0001.jpg"), (120, 160), seed=1)
    jpeg(str(tmp_path / "sub" / "IMG-20261127-WA0002.jpg"), (160, 120), seed=2)
    jpeg(str(tmp_path / ".sync" / "a.jpg"), (10, 10), seed=3)
    (tmp_path / "notes.txt").write_text("x")
    items = read_folder(str(tmp_path), Progress())
    rels = sorted(i.rel for i in items)
    assert rels == ["IMG-20261127-WA0001.jpg", os.path.join("sub", "IMG-20261127-WA0002.jpg")]
    first = [i for i in items if i.rel == "IMG-20261127-WA0001.jpg"][0]
    assert first.kind == "image" and first.dims == (120, 160)
    assert first.date == dt.date(2026, 11, 27) and first.size > 0


def test_read_folder_falls_back_to_mtime_date(tmp_path, jpeg):
    p = jpeg(str(tmp_path / "holiday.jpg"), (40, 30), seed=1)
    stamp = time.mktime((2025, 5, 4, 12, 0, 0, 0, 0, -1))
    os.utime(p, (stamp, stamp))
    (item,) = read_folder(str(tmp_path), Progress())
    assert item.date == dt.date(2025, 5, 4)


def test_progress_eta_and_cancel():
    seen = []
    p = Progress()
    p.stage("Copying", total=10, total_bytes=1000)
    for _ in range(4):
        p.advance(1, nbytes=100, message="file")
    s = p.snapshot()
    assert (s["stage"], s["done"], s["total"], s["bytes_done"], s["bytes_total"]) == ("Copying", 4, 10, 400, 1000)
    assert s["eta_seconds"] is not None and s["message"] == "file"
    p.stage("Matching", total=2)
    assert p.snapshot()["stages_done"] == ["Copying"]
    p.check()  # no cancel yet
    p.cancel()
    with pytest.raises(Cancelled):
        p.check()
