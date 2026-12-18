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


def test_gpu_by_pid_uses_busiest_engine():
    items = {
        "pid_100_luid_0x0_0x1_phys_0_eng_0_engtype_3D": 20.0,
        "pid_100_luid_0x0_0x1_phys_0_eng_1_engtype_3D": 15.0,       # same engine type: summed
        "pid_100_luid_0x0_0x1_phys_0_eng_4_engtype_VideoDecode": 30.0,
        "pid_200_luid_0x0_0x1_phys_0_eng_0_engtype_Copy": 0.0,       # idle apps are left out
        "pid_300_luid_0x0_0x1_phys_0_eng_0_engtype_3D": 250.0,       # capped at 100
        "garbage": 50.0,
    }
    assert features.gpu_by_pid(items) == {100: 35.0, 300: 100.0}


def test_gpu_procs_off_windows_is_empty():
    g = features.GpuProcs()
    g.ok = False
    assert g.read() == {}


def test_battery_sessions():
    rows = []
    t = 0
    for i in range(60):          # 10 min unplugged, 100% -> 95%
        rows.append((t, 100 - i * 5 / 59, 0, 8.0))
        t += 10
    rows.append((t, 95, 1, None))  # plugged in
    t += 10
    rows.append((t + 3600, 90, 0, None))  # short blip after a long gap: ignored (< 5 min)
    r = features.battery_sessions(rows)
    (s,) = r["sessions"]
    assert s["secs"] == 590 and round(s["from"]) == 100 and round(s["to"]) == 95
    assert r["per_hour"] == pytest.approx(5 / (590 / 3600))
    assert r["full_runtime_h"] == pytest.approx(100 / r["per_hour"])
    assert r["watts"] == 8.0
    assert features.battery_sessions([]) == {"sessions": [], "on_battery_secs": 0, "per_hour": None,
                                             "full_runtime_h": None, "watts": None}


def test_history_migrates_old_db_and_stores_battery(settings, tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE samples (t INTEGER PRIMARY KEY, cpu REAL)")  # a database from an older version
    con.commit()
    con.close()
    h = features.History(db, settings)
    cols = {r[1] for r in h.db.execute("PRAGMA table_info(samples)")}
    assert set(features.COLS) <= cols
    h.add(snap(battery={"percent": 80, "plugged": False},
               temps={"cpu": 60, "battery_hw": {"full": 45000, "design": 50000, "wear": 10}}))
    rep = h.battery_report(24)
    assert rep["capacity"][0]["full"] == 45000 and rep["sessions"] == []


def test_net_rates_per_app():
    a, b, c = ("c1",), ("c2",), ("c3",)
    prev = {(10, a): (1000, 500), (10, b): (0, 0), (20, c): (5000, 5000)}
    now = {(10, a): (3000, 1500), (10, b): (1000, 0), (20, c): (4000, 5000),  # counter dropped: ignored
           (30, ("new",)): (999, 999)}                                       # first sight: baseline only
    assert features.net_rates(prev, now, 2.0) == {10: (1500.0, 500.0)}


def test_app_net_off_without_admin():
    n = features.AppNet()
    n.ok = False
    assert n.read() == {}


def test_troubleshoot_finds_problems_and_fixes():
    gb = 1024 ** 3
    snap = {"cpu": 95, "mem": {"percent": 93}, "uptime": 10 * 86400, "throttle": {"active": True},
            "procs_cpu": [{"pid": 7, "name": "game.exe", "cpu": 60, "mem": gb}],
            "procs_mem": [{"pid": 8, "name": "chrome.exe", "cpu": 5, "mem": 3 * gb}],
            "procs_io": [{"pid": 9, "name": "backup.exe", "io_r": 40e6, "io_w": 20e6}],
            "partitions": [{"mount": "C:\\", "total": 100 * gb, "used": 97 * gb, "percent": 97}]}
    startup = [{"name": f"a{i}", "enabled": True, "mem": 300 * 1024 ** 2} for i in range(4)]
    plans = [{"name": "Power saver", "active": True}]
    r = features.troubleshoot(snap, startup, plans)
    by = {c["id"]: c for c in r["checks"]}
    assert by["cpu"]["status"] == "bad" and by["cpu"]["fix"]["pid"] == 7
    assert by["mem"]["fix"]["name"] == "chrome.exe"
    assert by["heat"]["status"] == "bad" and by["disk"]["status"] == "bad"
    assert {by[k]["status"] for k in ("io", "startup", "uptime", "power")} == {"warn"}
    assert r["bad"] == 4 and r["checks"][0]["status"] == "bad"


def test_troubleshoot_healthy_and_empty():
    gb = 1024 ** 3
    snap = {"cpu": 10, "mem": {"percent": 40}, "uptime": 3600, "temps": {"cpu": 50},
            "partitions": [{"mount": "C:\\", "total": 500 * gb, "used": 100 * gb, "percent": 20}]}
    r = features.troubleshoot(snap, [], [{"name": "Balanced", "active": True}], {"samples": 5, "mem_full_mins": 0})
    assert r["bad"] == r["warn"] == 0 and r["verdict"] == "Your PC looks healthy"
    r = features.troubleshoot(None)
    assert r["bad"] == 0 and all(c["status"] in ("skip", "ok") for c in r["checks"])


def test_rules_are_validated(settings):
    rules = [{"metric": "app_mem", "app": "chrome.exe", "value": 4, "mins": 2},
             {"metric": "cpu", "value": 90, "mins": 0, "id": "keep-me"},
             {"metric": "app_cpu", "app": "<script>", "value": 50},      # bad app name
             {"metric": "cpu", "value": 500},                           # out of range
             {"metric": "disk", "value": 5}, "junk", {"metric": "mem", "value": True}]
    out = settings.update({"rules": rules})["rules"]
    assert [r["metric"] for r in out] == ["app_mem", "cpu"]
    assert out[1]["id"] == "keep-me" and out[1]["app"] == ""
    assert features.rule_text(out[0]) == "chrome.exe memory above 4 GB for 2 min"
    assert features.rule_text(out[1]) == "CPU load above 90%"
    assert len(features.clean_rules([rules[1]] * 30)) == 20


def test_rule_value_adds_up_app_processes():
    gb = 1024 ** 3
    s = {"cpu": 40, "mem": {"percent": 70}, "temps": {"cpu": 80},
         "procs_cpu": [{"pid": 1, "name": "Chrome.exe", "cpu": 20, "mem": gb}],
         "procs_mem": [{"pid": 1, "name": "Chrome.exe", "cpu": 20, "mem": gb}, {"pid": 2, "name": "chrome.exe", "cpu": 5, "mem": 2 * gb}]}
    r = lambda m, app="": features.rule_value({"metric": m, "app": app}, s)
    assert r("app_mem", "chrome.exe") == pytest.approx(3) and r("app_cpu", "chrome.exe") == 25
    assert r("app_mem", "zoom.exe") == 0 and r("cpu") == 40 and r("mem") == 70 and r("cpu_temp") == 80 and r("gpu_temp") is None


def test_custom_rule_fires_after_hold(settings, tmp_path, monkeypatch):
    settings.update({"rules": [{"metric": "cpu", "value": 80, "mins": 1}]})
    sent = []
    al = features.Alerts(settings, features.History(tmp_path / "h.db", settings), lambda t, x: sent.append(t))
    now = [1_000_000.0]
    monkeypatch.setattr(features.time, "time", lambda: now[0])
    al.check(snap(cpu=90))
    assert not [t for t in sent if t.startswith("Your alert")]
    now[0] += 61
    al.check(snap(cpu=90))
    assert "Your alert: CPU load above 80% for 1 min" in sent


def _fill(h, monkeypatch, points):
    """points: [(t, cpu, mem, app)] written straight to the history tables."""
    with h.lock:
        for t, c, m, app in points:
            h.db.execute("INSERT INTO samples (t, cpu, mem) VALUES (?, ?, ?)", (t, c, m))
            if app:
                h.db.execute("INSERT INTO apps VALUES (?, ?, ?, ?)", (t, app, c - 5, 1024 ** 3))
        h.db.commit()


def test_spikes_group_runs_and_name_apps(settings, tmp_path, monkeypatch):
    h = features.History(tmp_path / "h.db", settings)
    base = 2_000_000
    monkeypatch.setattr(features.time, "time", lambda: base + 3600)
    _fill(h, monkeypatch, [(base + i * 10, 95, 50, "game.exe" if i == 3 else None) for i in range(6)]
          + [(base + 1000, 40, 50, None), (base + 2000, 30, 95, "chrome.exe")])
    sp = h.spikes(2)
    assert len(sp) == 2
    assert sp[0]["kind"] == "mem" and sp[0]["apps"][0]["name"] == "chrome.exe"
    assert sp[1]["kind"] == "cpu" and sp[1]["secs"] == 60 and sp[1]["cpu_max"] == 95
    assert sp[1]["apps"][0]["name"] == "game.exe"


def test_weekly_report(settings, tmp_path, monkeypatch):
    h = features.History(tmp_path / "h.db", settings)
    now = 3_000_000
    monkeypatch.setattr(features.time, "time", lambda: now)
    monkeypatch.setattr(features, "downloads_dir", lambda: tmp_path)
    _fill(h, monkeypatch, [(now - d * 86400 - 600, 30 + d, 60, "app.exe") for d in range(10)]
          + [(now - 300, 92, 60, "game.exe")])
    d = features.weekly_data(h, {"score": 90, "tips": []}, {"events": [{"t": now - 100, "kind": "bsod", "text": "Blue screen"}]}, now)
    assert d["this"]["samples"] == 8 and d["prev"]["samples"] == 3 and len(d["crashes"]) == 1
    assert 7 <= len(d["days"]) <= 8 and d["spikes"][0]["apps"][0]["name"] == "game.exe"
    page = features.weekly_report_html(d, "MY-PC <b>").read_text(encoding="utf-8")
    assert "MY-PC &lt;b&gt;" in page and "Day by day" in page and "vs last week" in page and "Blue screen" in page
    empty = features.weekly_data(features.History(tmp_path / "e.db", settings), None, None, now)
    assert "No history saved yet" in features.weekly_report_html(empty, "PC").read_text(encoding="utf-8")


def test_startup_impact_levels():
    assert features.startup_impact(None, None) == "Not measured"
    assert features.startup_impact(2.0, 0) == "High" and features.startup_impact(0, 5e6) == "High"
    assert features.startup_impact(0.5, 0) == "Medium" and features.startup_impact(0.1, 1e6) == "Medium"
    assert features.startup_impact(0.1, 1e4) == "Low"


def test_browser_caches_cover_every_profile(tmp_path):
    la, ra = tmp_path / "local", tmp_path / "roaming"
    for prof in ("Default", "Profile 2", "System Profile"):
        (la / "Google" / "Chrome" / "User Data" / prof).mkdir(parents=True)
    (la / "Microsoft" / "Edge" / "User Data" / "Default").mkdir(parents=True)
    (ra / "Mozilla" / "Firefox" / "Profiles" / "abc.default").mkdir(parents=True)
    roots = {str(p.relative_to(tmp_path)).replace("\\", "/") for p in features._browser_caches(la, ra)}
    assert "local/Google/Chrome/User Data/Profile 2/Cache" in roots
    assert "local/Microsoft/Edge/User Data/Default/GPUCache" in roots
    assert "roaming/Mozilla/Firefox/Profiles/abc.default/cache2" in roots
    assert not any("System Profile" in r for r in roots)


def test_cleanup_scans_and_removes_old_browser_cache(tmp_path, monkeypatch):
    import os
    import time as _t
    cache = tmp_path / "Google" / "Chrome" / "User Data" / "Default" / "Cache"
    cache.mkdir(parents=True)
    old, new = cache / "f_old", cache / "f_new"
    old.write_bytes(b"x" * 1000)
    new.write_bytes(b"y" * 10)
    os.utime(old, (_t.time() - 3 * 86400,) * 2)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "ra"))
    monkeypatch.setenv("TEMP", str(tmp_path / "none"))
    monkeypatch.setattr(features, "recycle_bin_size", lambda: (0, 0))
    features.Cleanup.state = {"running": True, "items": [], "done_at": None}
    features.Cleanup._scan()
    item = next(i for i in features.Cleanup.state["items"] if i["key"] == "browser")
    assert item["files"] == 1 and item["size"] == 1000
    assert features.cleanup_run(["browser"])["freed"] == 1000
    assert not old.exists() and new.exists()


def test_fps_meter():
    m = features.FpsMeter()
    m.feed("Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,MsBetweenPresents,MsInPresentAPI")
    for i in range(99):
        m.feed(f"game.exe,1,0x1,DXGI,0,0,{16.0},0.1", now=i * 0.016)
    m.feed("game.exe,1,0x1,DXGI,0,0,50.0,0.1", now=1.6)
    m.feed("bad line", now=1.6)
    st = m.stats(now=1.6)
    assert 58 < st["fps"] < 63 and st["low1"] == 20.0
    assert features.FpsMeter().stats() == {"fps": None, "low1": None}


def test_game_mode_without_presentmon(monkeypatch):
    features.GameMode.exe = None
    features.GameMode.start(1234, "game.exe")
    assert features.GameMode.state["name"] == "game.exe" and features.GameMode.state["fps_ok"] is False
    features.GameMode.stop()
    assert features.GameMode.state["name"] is None


def test_beacon_round_trip():
    b = features.parse_beacon(features.beacon_payload("Kitchen <PC>", 8766, "1.7.0"), "192.168.1.20")
    assert b["name"] == "Kitchen PC" and b["url"] == "http://192.168.1.20:8766/" and b["version"] == "1.7.0"
    assert features.parse_beacon(b"junk", "1.2.3.4") is None
    assert features.parse_beacon(b'{"perfmon":1,"port":99999}', "1.2.3.4") is None


def test_widget_game_agent_settings(settings):
    d = settings.update({"widget": {"on_start": True, "x": 100, "y": True}, "game_mode": False, "agent": "yes"})
    assert d["widget"] == {"on_start": True, "x": 100, "y": None}
    assert d["game_mode"] is False and d["agent"] is False
def test_disk_warnings():
    assert features.disk_warnings({"health": "Healthy", "wear": 10, "read_err": 0, "temp_max": 45}) == []
    w = features.disk_warnings({"health": "Unhealthy", "status": "Predictive Failure", "wear": 92,
                                "read_err": 12, "write_err": 0, "temp_max": 75})
    assert [x[0] for x in w] == ["crit", "crit", "crit", "crit", "warn"]
    assert features.disk_warnings({"health": "Healthy", "wear": 75})[0][0] == "warn"


def test_summarize_updates():
    now = features.time.mktime((2026, 12, 18, 12, 0, 0, 0, 0, -1))
    drivers = [{"name": "Wi-Fi", "version": "1", "date": "2020-01-01"}, {"name": "Wi-Fi", "version": "1", "date": "2020-01-01"},
               {"name": "GPU", "version": "2", "date": "2026-06-01"}, {"name": "bad", "date": "x"}]
    wu = {"pending": [{"title": "Security update", "severity": "Critical"}, {"title": "Defender", "severity": ""}],
          "reboot": True, "last_installed": "2026-08-01"}
    r = features.summarize_updates(drivers, wu, now)
    assert [d["name"] for d in r["old_drivers"]] == ["Wi-Fi"] and r["old_drivers"][0]["years"] > 6
    assert [f["level"] for f in r["findings"]] == ["crit", "warn", "warn", "warn"]
    ok = features.summarize_updates([], {"pending": [], "last_installed": "2026-12-10"}, now)
    assert ok["findings"] == [{"level": "ok", "text": "Windows and your drivers look up to date."}]


def test_data_usage_and_cap(settings, tmp_path, monkeypatch):
    h = features.History(tmp_path / "h.db", settings)
    now = features.time.mktime((2026, 12, 18, 12, 0, 0, 0, 0, -1))
    clock = [now]
    monkeypatch.setattr(features.time, "time", lambda: clock[0])
    with h.lock:
        h.db.execute("INSERT INTO samples (t, net_rx, net_tx) VALUES (?, ?, ?)", (now - 3600, 60e6, 40e6))
        h.db.execute("INSERT INTO samples (t, net_rx, net_tx) VALUES (?, ?, ?)", (now - 30 * 86400, 1e9, 1e9))
        h.db.commit()
    h.last_net_flush = now
    for _ in range(3):
        h.add(snap(procs_net=[{"name": "steam.exe", "net_rx": 1e6, "net_tx": 0}]))
        clock[0] += 5
    clock[0] += 60
    h.add(snap(procs_net=[]))
    st = features.data_cap_status(h, {"gb": 1, "day": 10})
    assert st["used"] == 1e9 and st["pct"] == 100
    assert st["apps"][0]["name"] == "steam.exe" and st["apps"][0]["rx"] == 10e6
    assert features.cap_period_start(20, now) == features.time.mktime((2026, 11, 20, 0, 0, 0, 0, 0, -1))
    assert settings.update({"data_cap": {"gb": -1, "day": 40}})["data_cap"] == {"gb": 0, "day": 1}
    settings.update({"data_cap": {"gb": 1, "day": 10}})
    sent = []
    al = features.Alerts(settings, h, lambda t, x: sent.append(t))
    al._slow_checks()
    al._slow_checks()
    assert sent == ["Internet allowance used up"]
