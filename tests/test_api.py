import os
import time

from app.api import Api


def make_api(tmp_path, fake_phone):
    return Api(adb_path=fake_phone.adb, cache_root=str(tmp_path / "cache"),
               settings_path=str(tmp_path / "settings.json"))


def wait(api, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        p = api.progress()
        if p["finished"]:
            return p
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def build(tmp_path, fake_phone, jpeg, n=3):
    pc = tmp_path / "My photos"
    for i in range(n):
        jpeg(str(pc / ("IMG-20261127-WA%04d.jpg" % i)), (600, 800), seed=i, quality=60)
        jpeg(fake_phone.path("WA:WhatsApp Images/Private/IMG-20261128-WA%04d.jpg" % (100 + i)), (1200, 1600), seed=i)
    jpeg(str(pc / "IMG-20261127-WA0050.jpg"), (600, 800), seed=50)  # no HD on phone
    return str(pc)


def test_api_scan_flow_with_fake_phone(tmp_path, fake_phone, jpeg):
    api = make_api(tmp_path, fake_phone)
    folder = build(tmp_path, fake_phone, jpeg)
    info = api.set_folder(folder)
    assert info == {"path": folder, "photos": 4, "videos": 0}
    status = api.phone_status()
    assert status["state"] == "ready" and status["model"] == "22120RN86G"
    assert api.start_scan() == {"ok": True}
    p = wait(api)
    assert p["error"] is None and p["job"] == "scan"
    res = api.results()
    assert len(res["upgrade"]) == 3 and len(res["none"]) == 1 and res["already"] == []
    row = res["upgrade"][0]
    assert row["old_dims"] == [600, 800] and row["new_dims"] == [1200, 1600]
    assert api.thumb("local", row["rel"]).startswith("data:image/jpeg;base64,")
    assert api.thumb("hd", row["rel"]).startswith("data:image/jpeg;base64,")


def test_api_upgrade_and_restore(tmp_path, fake_phone, jpeg):
    api = make_api(tmp_path, fake_phone)
    folder = build(tmp_path, fake_phone, jpeg)
    api.set_folder(folder)
    api.start_scan()
    wait(api)
    rels = [r["rel"] for r in api.results()["upgrade"]]
    assert api.start_upgrade(rels) == {"ok": True}
    p = wait(api)
    assert p["error"] is None and p["job"] == "upgrade"
    s = api.done_summary()
    assert s["upgraded"] == 3 and s["errors"] == [] and s["total"] == 4
    assert os.path.isdir(s["backup_dir"])
    assert api.restore_last() == 3
    assert not os.path.exists(s["backup_dir"])


def test_api_cancelled_upgrade_is_reported(tmp_path, fake_phone, jpeg, monkeypatch):
    api = make_api(tmp_path, fake_phone)
    folder = build(tmp_path, fake_phone, jpeg)
    api.set_folder(folder)
    api.start_scan()
    wait(api)
    from app.core import upgrade as up
    real = up.upgrade

    def cancel_first(folder, results, progress):
        progress.cancel()
        return real(folder, results, progress)
    monkeypatch.setattr("app.api.upgrade.upgrade", cancel_first)
    api.start_upgrade([r["rel"] for r in api.results()["upgrade"]])
    wait(api)
    s = api.done_summary()
    assert s["cancelled"] is True and s["upgraded"] == 0


def test_api_phone_states_and_errors(tmp_path, fake_phone, jpeg, monkeypatch):
    api = make_api(tmp_path, fake_phone)
    monkeypatch.setenv("FAKE_ADB_STATE", "unauthorized")
    assert api.phone_status()["state"] == "unauthorized"
    monkeypatch.setenv("FAKE_ADB_STATE", "none")
    assert api.phone_status()["state"] == "none"
    assert api.start_scan()["ok"] is False  # no folder / no phone


def test_api_settings_roundtrip(tmp_path, fake_phone):
    api = make_api(tmp_path, fake_phone)
    assert api.settings() == {"window_before": 1, "window_after": 14}
    api.save_settings({"window_before": 2, "window_after": 30})
    again = make_api(tmp_path, fake_phone)
    assert again.settings() == {"window_before": 2, "window_after": 30}
