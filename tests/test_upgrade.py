import os
import shutil

import pytest

from app.core import upgrade as up
from app.core.pipeline import Result
from app.core.progress import Progress
from app.core.scan import read_folder


def setup_pair(tmp_path, jpeg, folder_name="photos", n=2):
    folder = tmp_path / folder_name
    hd_dir = tmp_path / "cache"
    for i in range(n):
        jpeg(str(folder / ("IMG-20261127-WA%04d.jpg" % i)), (600, 800), seed=i, quality=60)
        jpeg(str(hd_dir / ("IMG-20261128-WA%04d.jpg" % (100 + i))), (1200, 1600), seed=i, quality=92)
    items = sorted(read_folder(str(folder), Progress()), key=lambda i: i.rel)
    results = [Result(it, "upgrade", str(hd_dir / ("IMG-20261128-WA%04d.jpg" % (100 + k))), (1200, 1600),
                      os.path.getsize(hd_dir / ("IMG-20261128-WA%04d.jpg" % (100 + k))), "")
               for k, it in enumerate(items)]
    return str(folder), results


def snapshot(folder):
    return {os.path.relpath(os.path.join(d, f), folder): open(os.path.join(d, f), "rb").read()
            for d, _, fs in os.walk(folder) for f in fs}


def test_upgrade_moves_original_out_of_folder(tmp_path, jpeg):
    folder, results = setup_pair(tmp_path, jpeg)
    before = snapshot(folder)
    run = up.upgrade(folder, results, Progress())
    after = snapshot(folder)
    assert sorted(after) == sorted(before)  # same names, nothing added
    for r in results:
        assert after[r.item.rel] == open(r.hd_path, "rb").read()
        assert open(os.path.join(run.backup_dir, r.item.rel), "rb").read() == before[r.item.rel]
    assert os.path.dirname(run.backup_dir) == folder + "_lowres_backup"
    assert os.path.isfile(os.path.join(run.backup_dir, "upgrade_log.csv"))
    assert run.upgraded == [r.item.rel for r in results] and run.errors == []
    assert up.resolution_summary(folder) == (0, 2)  # 1200x1600 is not above 1600


def test_failure_restores_original(tmp_path, jpeg, monkeypatch):
    folder, results = setup_pair(tmp_path, jpeg)
    before = snapshot(folder)
    real_copy = shutil.copy2

    def broken_copy(src, dst, **kw):
        if str(dst).endswith(".hdtmp"):
            raise OSError("disk full")
        return real_copy(src, dst, **kw)
    monkeypatch.setattr(up.shutil, "copy2", broken_copy)
    run = up.upgrade(folder, results, Progress())
    assert snapshot(folder) == before
    assert len(run.errors) == 2 and "disk full" in run.errors[0][1]
    assert not any(f for _, _, fs in os.walk(run.backup_dir) for f in fs if f.endswith(".jpg"))


def test_restore_puts_originals_back(tmp_path, jpeg):
    folder, results = setup_pair(tmp_path, jpeg)
    before = snapshot(folder)
    run = up.upgrade(folder, results, Progress())
    assert up.list_backups(folder) == [run.backup_dir]
    assert up.restore(folder, run.backup_dir) == 2
    assert snapshot(folder) == before
    assert up.list_backups(folder) == []


def test_delete_backup_refuses_other_paths(tmp_path, jpeg):
    folder, results = setup_pair(tmp_path, jpeg)
    with pytest.raises(ValueError):
        up.delete_backup(folder)
    with pytest.raises(ValueError):
        up.delete_backup(str(tmp_path))
    run = up.upgrade(folder, results, Progress())
    up.delete_backup(run.backup_dir)
    assert not os.path.exists(run.backup_dir)


def test_folder_with_spaces_and_unicode(tmp_path, jpeg):
    folder, results = setup_pair(tmp_path, jpeg, folder_name="New folder ñ")
    run = up.upgrade(folder, results, Progress())
    assert len(run.upgraded) == 2 and run.backup_dir.startswith(folder + "_lowres_backup")


def test_skips_non_upgrade_results(tmp_path, jpeg):
    folder, results = setup_pair(tmp_path, jpeg)
    results[1].bucket = "none"
    run = up.upgrade(folder, results, Progress())
    assert run.upgraded == [results[0].item.rel]
