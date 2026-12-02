import os
import random
import sys

import pytest
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def draw_picture(size, seed, shift=0.0):
    """Seeded random-shapes picture. `shift` moves one big shape (burst-shot like)."""
    w, h = size
    rnd = random.Random(seed)
    im = Image.new("RGB", (w, h), tuple(rnd.randrange(256) for _ in range(3)))
    d = ImageDraw.Draw(im)
    for _ in range(25):
        x0, y0 = rnd.random() * w, rnd.random() * h
        x1, y1 = x0 + rnd.random() * w / 2, y0 + rnd.random() * h / 2
        d.rectangle([x0, y0, x1, y1], fill=tuple(rnd.randrange(256) for _ in range(3)))
    if shift:
        dx = shift * w
        d.ellipse([w * 0.1 + dx, h * 0.3, w * 0.6 + dx, h * 0.7], fill=(250, 250, 250))
        d.rectangle([w * 0.5 - dx, h * 0.05, w * 0.95 - dx, h * 0.35], fill=(10, 10, 10))
    return im


def make_jpeg(path, size, seed, quality=85, shift=0.0, exif_orientation=None):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    im = draw_picture(size, seed, shift)
    kw = {"quality": quality}
    if exif_orientation:
        # store the picture rotated on disk, with EXIF telling viewers to rotate it back
        im = im.rotate(90, expand=True)  # counter-clockwise; orientation 6 = rotate 90 CW to view
        exif = Image.Exif()
        exif[0x0112] = exif_orientation
        kw["exif"] = exif
    im.save(path, "JPEG", **kw)
    return path


@pytest.fixture
def jpeg():
    return make_jpeg


WA = "sdcard/Android/media/com.whatsapp/WhatsApp/Media"
BIZ = "sdcard/Android/media/com.whatsapp.w4b/WhatsApp Business/Media"


class FakePhone:
    def __init__(self, root, adb):
        self.root, self.adb = root, adb

    def path(self, rel):
        """Local path for a phone path like 'WA:WhatsApp Images/Private/x.jpg'."""
        base = {"WA": WA, "BIZ": BIZ}[rel.split(":", 1)[0]]
        return os.path.join(self.root, base, rel.split(":", 1)[1])

    def remote(self, rel):
        base = {"WA": WA, "BIZ": BIZ}[rel.split(":", 1)[0]]
        return "/" + base + "/" + rel.split(":", 1)[1]


@pytest.fixture
def fake_phone(tmp_path, monkeypatch):
    """Empty fake phone + fake adb.cmd; returns FakePhone(root, adb_path)."""
    root = tmp_path / "phone"
    os.makedirs(root / WA)
    cmd = tmp_path / "adb.cmd"
    cmd.write_text('@"%s" -I "%s" %%*\r\n' % (sys.executable, os.path.join(ROOT, "tests", "fake_adb.py")))
    monkeypatch.setenv("FAKE_ADB_PHONE", str(root))
    monkeypatch.setenv("FAKE_ADB_STATE", "device")
    monkeypatch.delenv("FAKE_ADB_FAIL_AFTER", raising=False)
    return FakePhone(str(root), str(cmd))
