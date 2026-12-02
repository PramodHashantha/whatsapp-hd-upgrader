import os
import shutil
import subprocess

import pytest

from app.core import match


def test_same_picture_upscaled_is_upgrade(tmp_path, jpeg):
    low = jpeg(str(tmp_path / "low.jpg"), (1200, 1600), seed=1, quality=70)
    hd = jpeg(str(tmp_path / "hd.jpg"), (2400, 3200), seed=1, quality=92)
    verdict, reason = match.compare_image(low, hd)
    assert verdict == "upgrade", reason


def test_different_picture_same_aspect_is_different(tmp_path, jpeg):
    low = jpeg(str(tmp_path / "low.jpg"), (1200, 1600), seed=1)
    hd = jpeg(str(tmp_path / "hd.jpg"), (2400, 3200), seed=2)
    assert match.compare_image(low, hd)[0] == "different"


def test_burst_like_pictures_rejected(tmp_path, jpeg):
    low = jpeg(str(tmp_path / "low.jpg"), (1200, 1600), seed=3, shift=0.0)
    hd = jpeg(str(tmp_path / "hd.jpg"), (2400, 3200), seed=3, shift=0.15)
    assert match.picture_diff(low, hd) > match.SAME_PICTURE_MAX_DIFF
    assert match.compare_image(low, hd)[0] == "different"


def test_same_size_copy_is_already(tmp_path, jpeg):
    low = jpeg(str(tmp_path / "low.jpg"), (1200, 1600), seed=4)
    copy = str(tmp_path / "copy.jpg")
    shutil.copy2(low, copy)
    assert match.compare_image(low, copy)[0] == "already"


def test_rotated_exif_hd_matches(tmp_path, jpeg):
    low = jpeg(str(tmp_path / "low.jpg"), (1200, 1600), seed=5)
    hd = jpeg(str(tmp_path / "hd.jpg"), (2400, 3200), seed=5, exif_orientation=6)
    assert match.image_size(hd) == (3200, 2400)  # stored landscape
    verdict, reason = match.compare_image(low, hd)
    assert verdict == "upgrade", reason


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")
def test_video_longer_is_different(tmp_path):
    def clip(path, secs, size, rate):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "testsrc=duration=%d:size=%s:rate=30" % (secs, size), "-b:v", rate, path],
                       check=True)
        return path
    low = clip(str(tmp_path / "low.mp4"), 3, "320x568", "200k")
    hd_same = clip(str(tmp_path / "hd.mp4"), 3, "1080x1920", "3M")
    hd_long = clip(str(tmp_path / "long.mp4"), 6, "1080x1920", "3M")
    assert match.compare_video(low, hd_same)[0] == "upgrade"
    assert match.compare_video(low, hd_long)[0] == "different"
    assert match.compare_video(hd_same, low)[0] == "already"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs ffmpeg")
def test_different_video_same_length_is_different(tmp_path):
    # Real bug: 13 of 20 video "upgrades" were other clips that just had the same length.
    def clip(path, src, size, rate):
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "%s=duration=3:size=%s:rate=30" % (src, size), "-b:v", rate, path], check=True)
        return path
    low = clip(str(tmp_path / "low.mp4"), "testsrc", "320x568", "200k")
    other = clip(str(tmp_path / "other.mp4"), "smptebars", "1080x1920", "4M")
    verdict, reason = match.compare_video(low, other)
    assert verdict == "different", reason


def test_video_without_ffmpeg_is_never_upgraded(tmp_path, monkeypatch):
    low, hd = tmp_path / "a.mp4", tmp_path / "b.mp4"
    low.write_bytes(b"x" * 1000)
    hd.write_bytes(b"y" * 5000)
    monkeypatch.setattr(match.shutil, "which", lambda name: None)
    verdict, reason = match.compare_video(str(low), str(hd))
    assert verdict == "different" and "ffmpeg" in reason
