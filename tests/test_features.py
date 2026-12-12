"""Settings validation, history database, health score, throttling, network stats and peers."""
import json

import pytest

import features


@pytest.fixture
def settings(tmp_path):
    return features.Settings(tmp_path / "settings.json")


def test_settings_defaults_and_token(settings, tmp_path):
    assert settings.get("units") == "C"
    assert len(settings.get("remote", "token")) > 10
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["remote"]["token"] == settings.get("remote", "token")


def test_settings_update_rejects_bad_values(settings):
    settings.update({"units": "K", "interval": 3, "ping_host": "a b;rm", "history_days": 99,
                     "alerts": {"cpu_temp": 500, "mem": "90", "enabled": "yes"},
                     "remote": {"enabled": 1, "token": "mine"}, "unknown": 1})
    assert settings.get("units") == "C" and settings.get("interval") == 1
    assert settings.get("ping_host") == "1.1.1.1" and settings.get("history_days") == 7
    assert settings.get("alerts", "cpu_temp") == 95 and settings.get("alerts", "enabled") is True
    assert settings.get("remote", "enabled") is False and settings.get("remote", "token") != "mine"
    assert "unknown" not in settings.data


def test_settings_update_accepts_good_values(settings):
    old = settings.get("remote", "token")
    settings.update({"units": "F", "interval": 5, "ping_host": "8.8.8.8", "alerts": {"cpu_temp": 85},
                     "remote": {"enabled": True, "new_token": True}})
    assert settings.get("units") == "F" and settings.get("interval") == 5
    assert settings.get("alerts", "cpu_temp") == 85 and settings.get("alerts", "mem") == 95
    assert settings.get("remote", "enabled") is True and settings.get("remote", "token") != old


def test_settings_survive_corrupt_file(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text("{not json")
    assert features.Settings(p).get("units") == "C"


def snap(cpu=50.0, mem=40.0, temp=70.0, **extra):
    return {"cpu": cpu, "mem": {"percent": mem}, "swap": {"percent": 1.0},
            "disk_io": {"read": 1.0, "write": 2.0}, "net": {"rx": 3.0, "tx": 4.0},
            "temps": {"cpu": temp}, "procs_cpu": [{"name": "app.exe", "cpu": cpu, "mem": 100}], **extra}


def test_history_flush_and_summary(settings, tmp_path, monkeypatch):
    h = features.History(tmp_path / "h.db", settings)
    now = [1_000_000.0]
    monkeypatch.setattr(features.time, "time", lambda: now[0])
    h.last_flush = h.last_apps = now[0]
    for i, (c, t) in enumerate([(20, 60), (40, 90), (60, 70)]):
        now[0] += 5
        h.add(snap(cpu=c, temp=t))
    rows = h.rows(1)
    assert len(rows) == 1
    cols = dict(zip(("t", *features.COLS), rows[0]))
    assert cols["cpu"] == pytest.approx(30)   # average of the samples before the flush
    assert cols["cpu_temp"] == 90             # temperatures keep the peak
    s = h.summary(1)
    assert s["samples"] == 1 and s["cpu_temp_max"] == 90
    h.log_event("test", "hello")
    assert h.summary(1)["events"][0]["text"] == "hello"


def test_health_score():
    empty = {"samples": 0}
    assert features.health_score(empty, None, None) == {"score": 100, "tips": []}
    s = {"samples": 100, "mem_avg": 90, "mem_full_mins": 0, "cpu_temp_max": 96, "throttle_mins": 0,
         "cpu_busy_mins": 0}
    snp = {"partitions": [{"mount": "C:\\", "total": 100 * 1024 ** 3, "used": 95 * 1024 ** 3, "percent": 95}],
           "temps": {"drives": [{"name": "SSD", "status": "Critical"}]}}
    r = features.health_score(s, snp, {"events": [{"kind": "bsod"}] * 5})
    assert r["score"] == 100 - 15 - 15 - 12 - 25 - 20
    assert r["tips"][0]["points"] == 25


def test_throttle_needs_three_slow_samples():
    th = features.Throttle()
    base = {"cpu": 90, "temps": {"cpu_clock": 4000, "cpu": 70}, "battery": None}
    assert not th.check(base)["active"]
    slow = {**base, "temps": {"cpu_clock": 2000, "cpu": 95}}
    results = [th.check(slow) for _ in range(3)]
    assert [r["active"] for r in results] == [False, False, True]
    assert results[-1]["reason"] == "heat" and results[-1]["pct"] == 50
    assert features.Throttle().check({"cpu": 90, "temps": {}}) == {"active": False, "known": False}


def test_netquality_stats():
    st = features.NetQuality._stats([(0, 10), (1, None), (2, 30), (3, 20)])
    assert st["loss"] == 25 and st["avg"] == 20 and st["jitter"] == 15 and st["last"] == 20


def test_clean_peer_drops_markup_and_unknown_fields():
    p = features.clean_peer({"host": "pc", "cpu": "<img onerror=x>", "health": 80, "version": "1.5.1",
                             "url": "javascript:alert(1)", "name": "evil", "battery": {"percent": "x"},
                             "disk": [{"mount": "C:", "percent": 12}, "junk"]})
    assert p["cpu"] is None and p["health"] == 80 and p["battery"] is None
    assert "url" not in p and "name" not in p
    assert p["disk"] == [{"mount": "C:", "percent": 12.0}]
    assert features.clean_peer("not a dict")["host"] is None


def test_normalize_peer_url():
    assert features.normalize_peer_url("ftp://x/?token=a") is None
    assert features.normalize_peer_url("http://10.0.0.2:8766/") is None
    api, url = features.normalize_peer_url(" http://10.0.0.2:8766/?token=a+b ")
    assert api == "http://10.0.0.2:8766/api/peer?token=a%20b"
    assert url.startswith("http://10.0.0.2:8766/?token=")


def test_token_ok():
    assert features.token_ok("abc", "abc")
    assert not features.token_ok("", "")
    assert not features.token_ok("abc", "abd")


def test_default_gateway_route_print(monkeypatch):
    out = """
     Network Destination        Netmask          Gateway       Interface  Metric
          0.0.0.0          0.0.0.0      192.168.1.1    192.168.1.23     35
          0.0.0.0          0.0.0.0         10.0.0.1       10.0.0.5     25
          0.0.0.0          0.0.0.0         On-link        10.8.0.2      5
"""
    monkeypatch.setattr(features, "run", lambda cmd, timeout=15: out if cmd[0] == "route" else "")
    assert features.default_gateway() == "10.0.0.1"


def test_exe_of():
    assert features._exe_of('"C:\\Program Files\\App\\app.exe" --min') == "C:\\Program Files\\App\\app.exe"
    assert features._exe_of("C:\\Tools\\x.exe /s") == "C:\\Tools\\x.exe"
