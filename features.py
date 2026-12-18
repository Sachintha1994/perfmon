"""PerfMon features beyond the live sampler: settings, long-term history, alerts, throttling,
network quality, Windows events, startup apps, cleanup, large files, power plans, stress test,
exports, remote view and other PCs.

Everything here is driven by server.py; nothing runs on import except constants.
"""
import csv
import ctypes
import hashlib
import heapq
import hmac
import html
import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path

import psutil

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(cmd, timeout=15):
    """Run a console command without flashing a window; return stdout ('' on failure)."""
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              creationflags=NO_WINDOW, encoding="utf-8", errors="replace").stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def powershell(script, timeout=30):
    return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + script], timeout)


def downloads_dir():
    d = Path.home() / "Downloads"
    return d if d.is_dir() else Path.home()


def reveal(path):
    """Open Explorer with `path` selected."""
    subprocess.Popen(["explorer", f"/select,{path}"], creationflags=NO_WINDOW)


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
DEFAULTS = {
    "units": "C",                 # C or F
    "interval": 1,                # seconds between samples: 1, 2 or 5
    "close_to_tray": True,        # closing the window keeps PerfMon running in the tray
    "alerts": {
        "enabled": True,
        "cpu_temp": 95,           # °C
        "cpu_load": 95, "cpu_load_mins": 3,
        "mem": 95,                # % for 2 minutes
        "disk_free_gb": 10,
        "battery_low": 15,        # % while on battery
        "throttle": True,
    },
    "rules": [],                  # custom alert rules, see clean_rules()
    "weekly_report": True,
    "widget": {"on_start": False, "x": None, "y": None},  # mini widget: open with PerfMon, last position
    "game_mode": True,            # game overlay with FPS while a full-screen game runs
    "agent": False,               # this PC only reports to another PC (no window, remote view on)        # Monday notice that last week's report is ready
    "data_cap": {"gb": 0, "day": 1},  # monthly internet allowance (0 = off) and the day it resets        # Monday notice that last week's report is ready
    "ping_host": "1.1.1.1",       # internet latency target ("" = gateway only)
    "history_days": 7,
    "speedtest_auto": 0,          # hours between automatic speed tests: 0 (off), 6 or 24
    "remote": {"enabled": False, "port": 8766, "token": ""},
    "peers": [],                  # [{"name", "url"}] other PCs running PerfMon remote view
    # Ask PerfMon: the local Ollama model to use; "chosen" once the user picks one (until then the
    # app's current default is used, so a better default reaches people who never changed it)
    "assistant": {"model": "qwen3:1.7b", "chosen": False},
}


RULE_METRICS = {  # metric -> (label, unit, min, max)
    "cpu": ("CPU load", "%", 1, 100), "mem": ("Memory in use", "%", 1, 100),
    "cpu_temp": ("CPU temperature", "°C", 30, 110), "gpu_temp": ("GPU temperature", "°C", 30, 110),
    "app_cpu": ("App CPU", "%", 1, 100), "app_mem": ("App memory", "GB", 0.1, 256),
}


def clean_rules(rules):
    """Validated custom alert rules: [{id, metric, app, value, mins}] (at most 20)."""
    out = []
    for r in rules[:20]:
        if not isinstance(r, dict) or r.get("metric") not in RULE_METRICS:
            continue
        _, _, lo, hi = RULE_METRICS[r["metric"]]
        v, m = r.get("value"), r.get("mins", 0)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
            continue
        if isinstance(m, bool) or not isinstance(m, (int, float)) or not 0 <= m <= 60:
            continue
        app = r.get("app") if isinstance(r.get("app"), str) else ""
        app = app.strip()[:80]
        if r["metric"].startswith("app_") and not re.fullmatch(r"[\w .()+\-]{1,80}", app):
            continue
        rid = r.get("id") if isinstance(r.get("id"), str) and re.fullmatch(r"[\w-]{1,24}", r["id"]) else secrets.token_hex(4)
        out.append({"id": rid, "metric": r["metric"], "app": app if r["metric"].startswith("app_") else "",
                    "value": v, "mins": m})
    return out


def rule_value(rule, snap):
    """The rule's metric in this sample (None if it can't be read). App metrics add up every
    process with that name, so "chrome.exe" means all of Chrome."""
    m, t = rule["metric"], snap.get("temps") or {}
    if m == "cpu":
        return snap.get("cpu")
    if m == "mem":
        return (snap.get("mem") or {}).get("percent")
    if m in ("cpu_temp", "gpu_temp"):
        return t.get(m[:3])
    name, seen, cpu, mem = rule["app"].lower(), set(), 0.0, 0
    for p in (snap.get("procs_cpu") or []) + (snap.get("procs_mem") or []):
        if (p.get("name") or "").lower() == name and p.get("pid") not in seen:
            seen.add(p.get("pid"))
            cpu += p.get("cpu") or 0
            mem += p.get("mem") or 0
    if not seen:
        return 0.0
    return cpu if m == "app_cpu" else mem / 1024 ** 3


def rule_text(rule):
    label, unit, _, _ = RULE_METRICS[rule["metric"]]
    who = f"{rule['app']} " if rule["app"] else ""
    what = "CPU" if rule["metric"] == "app_cpu" else "memory" if rule["metric"] == "app_mem" else label
    sep = "" if unit == "%" else " "
    hold = f" for {rule['mins']:g} min" if rule["mins"] else ""
    return f"{who}{what} above {rule['value']:g}{sep}{unit}{hold}"


class Settings:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = json.loads(json.dumps(DEFAULTS))
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self._merge(self.data, saved)
        except (OSError, ValueError):
            pass
        if not self.data["assistant"].get("chosen"):
            self.data["assistant"]["model"] = DEFAULTS["assistant"]["model"]
        if not self.data["remote"]["token"]:
            self.data["remote"]["token"] = secrets.token_urlsafe(18)
            self.save()

    @staticmethod
    def _merge(base, new):
        for k, v in new.items():
            if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                Settings._merge(base[k], v)
            elif k in base:
                base[k] = v

    def get(self, *keys):
        v = self.data
        for k in keys:
            v = v[k]
        return v

    def update(self, patch):
        """Apply a validated partial update from the UI."""
        clean = {}
        if patch.get("units") in ("C", "F"):
            clean["units"] = patch["units"]
        if patch.get("interval") in (1, 2, 5):
            clean["interval"] = patch["interval"]
        if isinstance(patch.get("close_to_tray"), bool):
            clean["close_to_tray"] = patch["close_to_tray"]
        if isinstance(patch.get("ping_host"), str) and re.fullmatch(r"[\w.\-:]{0,100}", patch["ping_host"]):
            clean["ping_host"] = patch["ping_host"]
        if patch.get("history_days") in (1, 7, 30):
            clean["history_days"] = patch["history_days"]
        if patch.get("speedtest_auto") in (0, 6, 24):
            clean["speedtest_auto"] = patch["speedtest_auto"]
        a = patch.get("alerts")
        if isinstance(a, dict):
            ca = {}
            for k, lo, hi in (("cpu_temp", 60, 110), ("cpu_load", 50, 100), ("cpu_load_mins", 1, 60),
                              ("mem", 50, 100), ("disk_free_gb", 1, 500), ("battery_low", 5, 50)):
                if isinstance(a.get(k), (int, float)) and lo <= a[k] <= hi:
                    ca[k] = a[k]
            for k in ("enabled", "throttle"):
                if isinstance(a.get(k), bool):
                    ca[k] = a[k]
            clean["alerts"] = ca
        if isinstance(patch.get("rules"), list):
            clean["rules"] = clean_rules(patch["rules"])
        w = patch.get("widget")
        if isinstance(w, dict):
            cw = {}
            if isinstance(w.get("on_start"), bool):
                cw["on_start"] = w["on_start"]
            for k in ("x", "y"):
                if isinstance(w.get(k), int) and not isinstance(w[k], bool) and -20000 <= w[k] <= 20000:
                    cw[k] = w[k]
            clean["widget"] = cw
        for k in ("game_mode", "agent"):
            if isinstance(patch.get(k), bool):
                clean[k] = patch[k]
        dc = patch.get("data_cap")
        if isinstance(dc, dict):
            cd = {}
            if isinstance(dc.get("gb"), (int, float)) and not isinstance(dc["gb"], bool) and 0 <= dc["gb"] <= 100000:
                cd["gb"] = dc["gb"]
            if isinstance(dc.get("day"), int) and not isinstance(dc["day"], bool) and 1 <= dc["day"] <= 28:
                cd["day"] = dc["day"]
            clean["data_cap"] = cd
        if isinstance(patch.get("weekly_report"), bool):
            clean["weekly_report"] = patch["weekly_report"]
        r = patch.get("remote")
        if isinstance(r, dict):
            cr = {}
            if isinstance(r.get("enabled"), bool):
                cr["enabled"] = r["enabled"]
            if r.get("new_token") is True:
                cr["token"] = secrets.token_urlsafe(18)
            clean["remote"] = cr
        a = patch.get("assistant")
        if isinstance(a, dict) and isinstance(a.get("model"), str) and re.fullmatch(r"[\w.\-:/]{1,80}", a["model"]):
            clean["assistant"] = {"model": a["model"], "chosen": True}
        with self.lock:
            self._merge(self.data, clean)
            self.save()
        return self.data

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Long-term history (SQLite): one averaged row every 10 s, top apps every minute
# --------------------------------------------------------------------------- #
COLS = ("cpu", "mem", "swap", "cpu_temp", "gpu_temp", "disk_temp", "disk_r", "disk_w",
        "net_rx", "net_tx", "power_cpu", "power_bat", "battery", "clock", "gpu_load", "throttle", "ping",
        "plugged")
MAX_COLS = {"cpu_temp", "gpu_temp", "disk_temp", "throttle"}   # keep the peak, not the average


def flatten(s):
    t = s.get("temps") or {}
    p = t.get("power") or {}
    g = (t.get("gpus") or [None])[0] or {}
    th = s.get("throttle") or {}
    net = s.get("netq") or {}
    return {
        "cpu": s["cpu"], "mem": s["mem"]["percent"], "swap": s["swap"]["percent"],
        "cpu_temp": t.get("cpu"), "gpu_temp": t.get("gpu"), "disk_temp": t.get("disk"),
        "disk_r": s["disk_io"]["read"], "disk_w": s["disk_io"]["write"],
        "net_rx": s["net"]["rx"], "net_tx": s["net"]["tx"],
        "power_cpu": p.get("cpu"), "power_bat": p.get("battery"),
        "battery": (s.get("battery") or {}).get("percent"),
        "clock": t.get("cpu_clock") or s.get("freq"), "gpu_load": g.get("load"),
        "throttle": 1 if th.get("active") else 0,
        "ping": (net.get("internet") or {}).get("last"),
        "plugged": None if not s.get("battery") else (1 if s["battery"]["plugged"] else 0),
    }


class History:
    def __init__(self, path, settings):
        self.path, self.settings = path, settings
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute(f"CREATE TABLE IF NOT EXISTS samples (t INTEGER PRIMARY KEY, "
                            f"{', '.join(c + ' REAL' for c in COLS)})")
            self.db.execute("CREATE TABLE IF NOT EXISTS apps (t INTEGER, name TEXT, cpu REAL, mem REAL)")
            self.db.execute("CREATE INDEX IF NOT EXISTS apps_t ON apps (t)")
            self.db.execute("CREATE TABLE IF NOT EXISTS events (t INTEGER, kind TEXT, text TEXT)")
            # internet data per app per local day (only when PerfMon can see per-app traffic)
            self.db.execute("CREATE TABLE IF NOT EXISTS app_net (day TEXT, name TEXT, rx REAL, tx REAL, "
                            "PRIMARY KEY (day, name))")
            # speed tests are few and small: kept for a year, independent of history_days
            self.db.execute("CREATE TABLE IF NOT EXISTS speedtests (t INTEGER PRIMARY KEY, ping REAL, jitter REAL, "
                            "down REAL, up REAL, auto INTEGER)")
            # columns added in later versions (CREATE TABLE IF NOT EXISTS leaves old databases as they were)
            have = {r[1] for r in self.db.execute("PRAGMA table_info(samples)")}
            for c in COLS:
                if c not in have:
                    self.db.execute(f"ALTER TABLE samples ADD COLUMN {c} REAL")
            # battery capacity once a day, to show wear over months (kept independent of history_days)
            self.db.execute("CREATE TABLE IF NOT EXISTS battery_capacity (day TEXT PRIMARY KEY, full REAL, "
                            "design REAL, wear REAL)")
            self.db.commit()
        self.buf, self.apps, self.last_flush, self.last_apps, self.last_prune = [], {}, time.time(), time.time(), 0
        self.last_capacity = 0
        self.net_acc, self.last_net_add, self.last_net_flush = {}, None, time.time()

    def _add_app_net(self, snap, now):
        """Per-app bytes, from the per-app rates in the sample times the time since the last one."""
        dt = 0 if self.last_net_add is None else min(now - self.last_net_add, 10)
        if snap.get("procs_net") is not None:
            self.last_net_add = now
        for p in snap.get("procs_net") or []:
            if p.get("net_rx") or p.get("net_tx"):
                a = self.net_acc.setdefault(p["name"], [0.0, 0.0])
                a[0] += (p.get("net_rx") or 0) * dt
                a[1] += (p.get("net_tx") or 0) * dt
        if now - self.last_net_flush >= 60 and self.net_acc:
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            with self.lock:
                self.db.executemany("INSERT INTO app_net VALUES (?, ?, ?, ?) ON CONFLICT(day, name) DO UPDATE "
                                    "SET rx = rx + excluded.rx, tx = tx + excluded.tx",
                                    [(day, k, v[0], v[1]) for k, v in self.net_acc.items()])
                self.db.commit()
            self.net_acc, self.last_net_flush = {}, now

    def data_usage(self, since, until=None):
        """Internet bytes down/up since `since` (whole PC), and per app where known."""
        until = time.time() if until is None else until
        with self.lock:
            rx, tx = self.db.execute("SELECT SUM(net_rx), SUM(net_tx) FROM samples WHERE t >= ? AND t <= ?",
                                     (since, until)).fetchone()
            d0 = time.strftime("%Y-%m-%d", time.localtime(since))
            apps = self.db.execute("SELECT name, SUM(rx), SUM(tx) FROM app_net WHERE day >= ? GROUP BY name "
                                   "ORDER BY SUM(rx) + SUM(tx) DESC LIMIT 10", (d0,)).fetchall()
        return {"since": since, "rx": (rx or 0) * 10, "tx": (tx or 0) * 10,
                "apps": [{"name": a[0], "rx": a[1], "tx": a[2]} for a in apps]}

    def add(self, snap):
        self.buf.append(flatten(snap))
        for p in snap.get("procs_cpu") or []:
            a = self.apps.setdefault(p["name"], [0.0, 0.0, 0])
            a[0] += p["cpu"]
            a[1] = max(a[1], p["mem"])
            a[2] += 1
        now = time.time()
        self._add_app_net(snap, now)
        if now - self.last_flush >= 10 and self.buf:
            row = {}
            for c in COLS:
                vals = [b[c] for b in self.buf if b[c] is not None]
                row[c] = (max(vals) if c in MAX_COLS else sum(vals) / len(vals)) if vals else None
            with self.lock:
                self.db.execute(f"INSERT OR REPLACE INTO samples (t, {', '.join(COLS)}) VALUES "
                                f"({', '.join('?' * (len(COLS) + 1))})", [int(now)] + [row[c] for c in COLS])
                self.db.commit()
            self.buf, self.last_flush = [], now
        if now - self.last_apps >= 60 and self.apps:
            n = max(1, max(a[2] for a in self.apps.values()))
            top = sorted(self.apps.items(), key=lambda kv: kv[1][0], reverse=True)[:8]
            with self.lock:
                self.db.executemany("INSERT INTO apps VALUES (?, ?, ?, ?)",
                                    [(int(now), k, v[0] / n, v[1]) for k, v in top])
                self.db.commit()
            self.apps, self.last_apps = {}, now
        bhw = (snap.get("temps") or {}).get("battery_hw") or {}
        if now - self.last_capacity >= 3600 and bhw.get("full"):
            with self.lock:
                self.db.execute("INSERT OR REPLACE INTO battery_capacity VALUES (?, ?, ?, ?)",
                                (time.strftime("%Y-%m-%d", time.localtime(now)), bhw["full"], bhw.get("design"),
                                 bhw.get("wear")))
                self.db.commit()
            self.last_capacity = now
        if now - self.last_prune > 3600:
            cut = now - self.settings.get("history_days") * 86400
            with self.lock:
                for tbl in ("samples", "apps", "events"):
                    self.db.execute(f"DELETE FROM {tbl} WHERE t < ?", (cut,))
                self.db.execute("DELETE FROM app_net WHERE day < ?",
                                (time.strftime("%Y-%m-%d", time.localtime(max(86400, now - 62 * 86400))),))
                self.db.commit()
            self.last_prune = now

    def battery_report(self, hours):
        """Discharge sessions (stretches on battery), drain speed and capacity over time."""
        since = time.time() - hours * 3600
        with self.lock:
            rows = self.db.execute("SELECT t, battery, plugged, power_bat FROM samples WHERE t >= ? AND battery "
                                   "IS NOT NULL AND plugged IS NOT NULL ORDER BY t", (since,)).fetchall()
            cap = self.db.execute("SELECT day, full, design, wear FROM battery_capacity ORDER BY day").fetchall()
        return {"hours": hours, **battery_sessions(rows),
                "capacity": [{"day": d, "full": f, "design": g, "wear": w} for d, f, g, w in cap]}

    def log_event(self, kind, text):
        with self.lock:
            self.db.execute("INSERT INTO events VALUES (?, ?, ?)", (int(time.time()), kind, text))
            self.db.commit()

    def range(self, hours, points=600):
        since = time.time() - hours * 3600
        bucket = max(10, int(hours * 3600 / points))
        agg = ", ".join(f"{'MAX' if c in MAX_COLS else 'AVG'}({c})" for c in COLS)
        with self.lock:
            rows = self.db.execute(f"SELECT MIN(t), {agg} FROM samples WHERE t >= ? "
                                   f"GROUP BY t / {bucket} ORDER BY 1", (since,)).fetchall()
        return {"cols": ["t", *COLS], "rows": rows, "bucket": bucket}

    def rows(self, hours):
        with self.lock:
            return self.db.execute(f"SELECT t, {', '.join(COLS)} FROM samples WHERE t >= ? ORDER BY t",
                                   (time.time() - hours * 3600,)).fetchall()

    def add_speedtest(self, r):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO speedtests VALUES (?, ?, ?, ?, ?, ?)",
                            (r["t"], r["ping"], r["jitter"], r["down"], r["up"], 1 if r.get("auto") else 0))
            self.db.execute("DELETE FROM speedtests WHERE t < ?", (time.time() - 365 * 86400,))
            self.db.commit()

    def speedtests(self, days):
        with self.lock:
            rows = self.db.execute("SELECT t, ping, jitter, down, up, auto FROM speedtests WHERE t >= ? ORDER BY t",
                                   (time.time() - days * 86400,)).fetchall()
        return [{"t": r[0], "ping": r[1], "jitter": r[2], "down": r[3], "up": r[4], "auto": bool(r[5])} for r in rows]

    def heatmap(self, days):
        """Average CPU and memory per local day and hour, for the activity heatmap."""
        since = time.time() - days * 86400
        with self.lock:
            rows = self.db.execute(
                "SELECT strftime('%Y-%m-%d', t, 'unixepoch', 'localtime') AS d, "
                "CAST(strftime('%H', t, 'unixepoch', 'localtime') AS INTEGER) AS h, "
                "AVG(cpu), AVG(mem), COUNT(*) FROM samples WHERE t >= ? GROUP BY d, h ORDER BY d, h",
                (since,)).fetchall()
        return {"days": days, "cells": [{"d": r[0], "h": r[1], "cpu": r[2], "mem": r[3], "mins": round(r[4] * 10 / 60)}
                                        for r in rows]}

    def daily(self, days, until=None):
        """One row per local day: averages, peaks and busy minutes."""
        until = time.time() if until is None else until
        with self.lock:
            rows = self.db.execute(
                "SELECT strftime('%Y-%m-%d', t, 'unixepoch', 'localtime') AS d, COUNT(*), AVG(cpu), MAX(cpu), AVG(mem), "
                "MAX(mem), MAX(cpu_temp), SUM(CASE WHEN cpu >= 90 THEN 1 ELSE 0 END), SUM(throttle) "
                "FROM samples WHERE t >= ? AND t <= ? GROUP BY d ORDER BY d", (until - days * 86400, until)).fetchall()
        mins = lambda k: round((k or 0) * 10 / 60)
        return [{"day": r[0], "mins": mins(r[1]), "cpu_avg": r[2], "cpu_max": r[3], "mem_avg": r[4], "mem_max": r[5],
                 "cpu_temp_max": r[6], "cpu_busy_mins": mins(r[7]), "throttle_mins": mins(r[8])} for r in rows]

    def spikes(self, hours, cpu=85, mem=90, gap=60, limit=30):
        """Stretches where CPU or memory ran high, newest first, each with the apps that were on
        top during it (from the per-minute app table, widened by a minute so short spikes match)."""
        since = time.time() - hours * 3600
        with self.lock:
            rows = self.db.execute("SELECT t, cpu, mem FROM samples WHERE t >= ? AND (cpu >= ? OR mem >= ?) ORDER BY t",
                                   (since, cpu, mem)).fetchall()
        runs = []
        for t, c, m in rows:
            c, m = c or 0, m or 0
            if runs and t - runs[-1]["end"] <= gap:
                r = runs[-1]
                r["end"], r["cpu_max"], r["mem_max"] = t, max(r["cpu_max"], c), max(r["mem_max"], m)
            else:
                runs.append({"start": t, "end": t, "cpu_max": c, "mem_max": m})
        runs = runs[-limit:][::-1]
        with self.lock:
            for r in runs:
                r["secs"] = r["end"] - r["start"] + 10
                r["kind"] = "cpu" if r["cpu_max"] >= cpu else "mem"
                apps = self.db.execute("SELECT name, AVG(cpu), MAX(mem) FROM apps WHERE t >= ? AND t <= ? "
                                       "GROUP BY name ORDER BY 2 DESC LIMIT 5", (r["start"] - 60, r["end"] + 60)).fetchall()
                r["apps"] = [{"name": a[0], "cpu": a[1], "mem": a[2]} for a in apps]
                ev = self.db.execute("SELECT t, kind, text FROM events WHERE t >= ? AND t <= ? ORDER BY t LIMIT 5",
                                     (r["start"] - 60, r["end"] + 60)).fetchall()
                r["events"] = [{"t": e[0], "kind": e[1], "text": e[2]} for e in ev]
        return runs

    def summary(self, hours, until=None):
        """Averages, peaks, top apps and events for the `hours` before `until` (default: now)."""
        until = time.time() if until is None else until
        since = until - hours * 3600
        with self.lock:
            r = self.db.execute(
                "SELECT COUNT(*), AVG(cpu), MAX(cpu), AVG(mem), MAX(mem), MAX(cpu_temp), AVG(cpu_temp), "
                "SUM(throttle), SUM(CASE WHEN cpu >= 90 THEN 1 ELSE 0 END), "
                "SUM(CASE WHEN mem >= 90 THEN 1 ELSE 0 END), MAX(gpu_temp), MAX(disk_temp), "
                "AVG(ping), SUM(net_rx), SUM(net_tx), MIN(t) FROM samples WHERE t >= ? AND t <= ?",
                (since, until)).fetchone()
            apps = self.db.execute(
                "SELECT name, AVG(cpu) * COUNT(*) / (SELECT MAX(1, COUNT(DISTINCT t)) FROM apps WHERE t >= ? AND t <= ?), "
                "MAX(mem) FROM apps WHERE t >= ? AND t <= ? GROUP BY name ORDER BY 2 DESC LIMIT 8",
                (since, until, since, until)).fetchall()
            events = self.db.execute("SELECT t, kind, text FROM events WHERE t >= ? AND t <= ? ORDER BY t DESC LIMIT 50",
                                     (since, until)).fetchall()
        n = r[0] or 0
        mins = lambda k: round((k or 0) * 10 / 60)  # rows are 10 s apart
        return {
            "hours": hours, "samples": n, "since": r[15], "covered_mins": mins(n),
            "cpu_avg": r[1], "cpu_max": r[2], "mem_avg": r[3], "mem_max": r[4],
            "cpu_temp_max": r[5], "cpu_temp_avg": r[6], "throttle_mins": mins(r[7]),
            "cpu_busy_mins": mins(r[8]), "mem_full_mins": mins(r[9]),
            "gpu_temp_max": r[10], "disk_temp_max": r[11], "ping_avg": r[12],
            "net_rx": (r[13] or 0) * 10, "net_tx": (r[14] or 0) * 10,
            "apps": [{"name": a[0], "cpu": a[1], "mem": a[2]} for a in apps],
            "events": [{"t": e[0], "kind": e[1], "text": e[2]} for e in events],
        }


def battery_sessions(rows, gap=120):
    """Split (t, percent, plugged, watts) rows into discharge sessions. A row counts as on battery when
    the charger was out for most of its 10 s; a pause longer than `gap` (PC off or asleep) ends a session."""
    sessions, cur, prev_t = [], None, None
    for t, pct, plugged, watts in rows:
        on_bat = plugged < 0.5
        if cur and (not on_bat or t - prev_t > gap):
            sessions.append(cur)
            cur = None
        if on_bat:
            if cur is None:
                cur = {"start": t, "end": t, "from": pct, "to": pct, "w": []}
            cur.update(end=t, to=pct)
            if watts:
                cur["w"].append(watts)
        prev_t = t
    if cur:
        sessions.append(cur)
    out = []
    for c in sessions:
        secs = c["end"] - c["start"]
        if secs < 300:  # ignore unplugging for a moment
            continue
        used = max(0.0, c["from"] - c["to"])
        out.append({"start": c["start"], "end": c["end"], "secs": secs, "from": c["from"], "to": c["to"],
                    "per_hour": used / (secs / 3600), "watts": sum(c["w"]) / len(c["w"]) if c["w"] else None})
    total = sum(x["secs"] for x in out)
    used = sum(max(0.0, x["from"] - x["to"]) for x in out)
    per_hour = used / (total / 3600) if total and used else None
    watts = [x["watts"] for x in out if x["watts"]]
    return {"sessions": list(reversed(out))[:20], "on_battery_secs": total, "per_hour": per_hour,
            "full_runtime_h": 100 / per_hour if per_hour else None,
            "watts": sum(watts) / len(watts) if watts else None}


def health_score(summary, snap, events_info):
    """0-100 score plus plain-language tips, from the last 24 h and the current state."""
    score, tips = 100, []

    def hit(points, tip):
        nonlocal score
        score -= points
        tips.append({"points": points, "text": tip})

    s = summary
    if s["samples"]:
        if (s["mem_avg"] or 0) >= 85:
            hit(15, f"Memory averaged {s['mem_avg']:.0f}% in use. Close apps you don't need, or add RAM.")
        elif s["mem_full_mins"] >= 30:
            hit(8, f"Memory was over 90% for {s['mem_full_mins']} minutes.")
        if (s["cpu_temp_max"] or 0) >= 95:
            hit(15, f"The CPU reached {s['cpu_temp_max']:.0f} °C. Clean the vents and use the laptop on a hard surface.")
        elif (s["cpu_temp_max"] or 0) >= 88:
            hit(6, f"The CPU peaked at {s['cpu_temp_max']:.0f} °C.")
        if s["throttle_mins"] >= 10:
            hit(10, f"The CPU slowed itself down (throttled) for {s['throttle_mins']} minutes.")
        if s["cpu_busy_mins"] >= 60:
            hit(6, f"The CPU was over 90% for {s['cpu_busy_mins']} minutes. See which apps under History.")
    t = (snap or {}).get("temps") or {}
    for p in (snap or {}).get("partitions") or []:
        free = p["total"] - p["used"]
        if p["percent"] >= 90 or free < 10 * 1024 ** 3:
            hit(12, f"Drive {p['mount'].rstrip(chr(92))} has only {free / 1024 ** 3:.0f} GB free. "
                    f"Use Tools → Cleanup or move large files.")
    for d in t.get("drives") or []:
        if d.get("status") == "Critical":
            hit(25, f"{d['name']} reports critical health. Back up your files now.")
        elif d.get("status") == "Fair":
            hit(8, f"{d['name']} has {d['life']:.0f}% life left.")
    b = t.get("battery_hw")
    if b and b.get("wear") is not None:
        if b["wear"] >= 40:
            hit(10, f"The battery has lost {b['wear']:.0f}% of its capacity. Consider replacing it.")
        elif b["wear"] >= 25:
            hit(5, f"The battery has lost {b['wear']:.0f}% of its capacity.")
    if events_info:
        crashes = sum(1 for e in events_info.get("events", []) if e["kind"] in ("bsod", "unexpected"))
        if crashes:
            hit(min(20, crashes * 7), f"{crashes} crash or unexpected shutdown(s) in the last 30 days. See Startup & events.")
    return {"score": max(0, score), "tips": sorted(tips, key=lambda x: -x["points"])}


# --------------------------------------------------------------------------- #
# Throttling detection
# --------------------------------------------------------------------------- #
class Throttle:
    """Heuristic: under load, the CPU's average core clock falls well below what it reached
    under load earlier this session. Heat is blamed when the CPU is near its limit."""

    def __init__(self):
        self.ref = 0.0
        self.hist = deque(maxlen=5)

    def check(self, snap):
        t = snap.get("temps") or {}
        clock = t.get("cpu_clock")
        load = snap["cpu"]
        if not clock:
            return {"active": False, "known": False}
        if load >= 50:
            self.ref = max(self.ref, clock)
        slow = load >= 70 and self.ref > 0 and clock < 0.65 * self.ref
        self.hist.append(slow)
        active = sum(self.hist) >= 3  # 3 of the last 5 samples, to ignore blips
        reason = None
        if active:
            hot = (t.get("cpu") or 0) >= 90 or (t.get("tjmax_dist") is not None and t["tjmax_dist"] <= 5)
            on_bat = snap.get("battery") and not snap["battery"]["plugged"]
            reason = "heat" if hot else "battery power saving" if on_bat else "power limit"
        return {"active": active, "known": True, "reason": reason, "clock": clock,
                "ref": self.ref or None, "pct": round(clock / self.ref * 100) if self.ref else None}


# --------------------------------------------------------------------------- #
# Alerts
# --------------------------------------------------------------------------- #
class Alerts:
    COOLDOWN = 15 * 60

    def _once(self, key, title, text):
        """An alert sent at most once per key (e.g. once per billing month), not every cooldown."""
        if key not in self.last_sent:
            self._cond(key, True, 0, title, text)

    def _slow_checks(self):
        cap = self.settings.get("data_cap")
        if cap.get("gb"):
            st = data_cap_status(self.history, cap)
            period = time.strftime("%Y-%m-%d", time.localtime(cap_period_start(cap["day"])))
            for lim in (100, 80):
                if st["pct"] >= lim:
                    self._once(f"cap{lim}:{period}", "Internet allowance " + ("used up" if lim == 100 else "80% used"),
                               f"{st['used'] / 1e9:.1f} GB of {cap['gb']:g} GB used since the {cap['day']}.")
                    break
        for d in _DISK_CACHE["data"] or []:
            for level, text in d["warnings"]:
                if level == "crit":
                    self._once(f"diskrel:{d.get('name')}:{text[:30]}", "Drive may fail", f"{d.get('name')}: {text}")

    def __init__(self, settings, history, notify):
        self.settings, self.history, self.notify = settings, history, notify
        self.since = {}       # condition -> first time it was true
        self.last_sent = {}
        self.recent = deque(maxlen=30)
        self.last_slow = 0

    def _cond(self, key, true, hold, title, text):
        now = time.time()
        if not true:
            self.since.pop(key, None)
            return
        start = self.since.setdefault(key, now)
        if now - start >= hold and now - self.last_sent.get(key, 0) >= self.COOLDOWN:
            self.last_sent[key] = now
            item = {"t": now, "key": key, "title": title, "text": text}
            self.recent.appendleft(item)
            self.history.log_event("alert", f"{title}: {text}")
            try:
                self.notify(title, text)
            except Exception:
                pass

    def check(self, snap):
        a = self.settings.get("alerts")
        if not a["enabled"]:
            return
        t = snap.get("temps") or {}
        if t.get("cpu") is not None:
            self._cond("cpu_temp", t["cpu"] >= a["cpu_temp"], 10, "CPU is very hot",
                       f"{t['cpu']:.0f} °C. Close heavy apps and check the vents aren't blocked.")
        top = (snap.get("procs_cpu") or [{}])[0].get("name", "an app")
        self._cond("cpu_load", snap["cpu"] >= a["cpu_load"], a["cpu_load_mins"] * 60, "CPU maxed out",
                   f"{snap['cpu']:.0f}% for {a['cpu_load_mins']} min. Busiest app: {top}.")
        topm = (snap.get("procs_mem") or [{}])[0].get("name", "an app")
        self._cond("mem", snap["mem"]["percent"] >= a["mem"], 120, "Memory almost full",
                   f"{snap['mem']['percent']:.0f}% in use. Biggest user: {topm}.")
        for p in snap.get("partitions") or []:
            free = (p["total"] - p["used"]) / 1024 ** 3
            self._cond(f"disk:{p['mount']}", free < a["disk_free_gb"], 0, "Drive almost full",
                       f"{p['mount'].rstrip(chr(92))} has {free:.1f} GB free.")
        b = snap.get("battery")
        if b:
            self._cond("battery", not b["plugged"] and b["percent"] <= a["battery_low"], 0, "Battery low",
                       f"{b['percent']:.0f}% left. Plug in the charger.")
        th = snap.get("throttle") or {}
        if a["throttle"]:
            self._cond("throttle", th.get("active"), 30, "CPU is throttling",
                       f"Running at {th.get('pct')}% of its normal speed because of {th.get('reason')}.")
        if time.time() - self.last_slow >= 300:   # data allowance and disk health: every 5 minutes
            self.last_slow = time.time()
            self._slow_checks()
        for r in self.settings.get("rules") or []:
            v = rule_value(r, snap)
            unit = RULE_METRICS[r["metric"]][1]
            self._cond(f"rule:{r['id']}", v is not None and v > r["value"], r["mins"] * 60, "Your alert: " + rule_text(r),
                       f"Now {v:.1f} {unit}." if v is not None else "")
        for d in t.get("drives") or []:
            self._cond(f"ssd:{d['name']}", d.get("status") == "Critical", 0, "Drive health critical",
                       f"{d['name']}: back up your files.")


# --------------------------------------------------------------------------- #
# Network quality: Wi-Fi details + ping to the gateway and the internet
# --------------------------------------------------------------------------- #
_PHY = {4: "802.11a", 5: "802.11b", 6: "802.11g", 7: "802.11n", 8: "802.11ac", 9: "802.11ad",
        10: "802.11ax", 11: "802.11be"}
_AUTH = {1: "Open", 2: "Shared", 3: "WPA-Enterprise", 4: "WPA-Personal", 6: "WPA2-Enterprise",
         7: "WPA2-Personal", 8: "WPA3-Enterprise", 9: "WPA3-Personal", 10: "OWE", 11: "WPA3-Enterprise"}


def _wifi_wlanapi():
    """Wi-Fi details from the Native Wifi API (wlanapi.dll). Unlike `netsh` output, this doesn't
    depend on the Windows display language. Returns None if there's no Wi-Fi adapter or it fails."""
    from ctypes import wintypes as wt

    class GUID(ctypes.Structure):
        _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ctypes.c_ubyte * 8)]

    class IFACE(ctypes.Structure):
        _fields_ = [("guid", GUID), ("desc", ctypes.c_wchar * 256), ("state", ctypes.c_int)]

    class IFLIST(ctypes.Structure):
        _fields_ = [("n", wt.DWORD), ("idx", wt.DWORD), ("items", IFACE * 64)]

    class SSID(ctypes.Structure):
        _fields_ = [("len", wt.ULONG), ("ssid", ctypes.c_ubyte * 32)]

    class ASSOC(ctypes.Structure):
        _fields_ = [("ssid", SSID), ("bss_type", ctypes.c_int), ("bssid", ctypes.c_ubyte * 6),
                    ("phy", ctypes.c_int), ("phy_idx", wt.ULONG), ("quality", wt.ULONG),
                    ("rx", wt.ULONG), ("tx", wt.ULONG)]

    class SEC(ctypes.Structure):
        _fields_ = [("enabled", wt.BOOL), ("onex", wt.BOOL), ("auth", ctypes.c_int), ("cipher", ctypes.c_int)]

    class CONN(ctypes.Structure):
        _fields_ = [("state", ctypes.c_int), ("mode", ctypes.c_int), ("profile", ctypes.c_wchar * 256),
                    ("assoc", ASSOC), ("sec", SEC)]

    api = ctypes.WinDLL("wlanapi")
    api.WlanOpenHandle.argtypes = [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.HANDLE)]
    api.WlanEnumInterfaces.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(IFLIST))]
    api.WlanQueryInterface.argtypes = [wt.HANDLE, ctypes.POINTER(GUID), ctypes.c_int, ctypes.c_void_p,
                                       ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    api.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    api.WlanCloseHandle.argtypes = [wt.HANDLE, ctypes.c_void_p]
    ver, h = wt.DWORD(), wt.HANDLE()
    if api.WlanOpenHandle(2, None, ctypes.byref(ver), ctypes.byref(h)):
        return None
    try:
        lst = ctypes.POINTER(IFLIST)()
        if api.WlanEnumInterfaces(h, None, ctypes.byref(lst)) or not lst:
            return None
        try:
            ifaces = [lst.contents.items[i] for i in range(min(lst.contents.n, 64))]
            if not ifaces:
                return None
            it = next((i for i in ifaces if i.state == 1), ifaces[0])  # 1 = connected
            guid, desc = GUID.from_buffer_copy(it.guid), it.desc
            res = {"connected": it.state == 1, "ssid": None, "signal": None, "rx_rate": None, "tx_rate": None,
                   "band": None, "channel": None, "radio": None, "auth": None, "adapter": desc}
            if not res["connected"]:
                return res
            size, ptr, phy = wt.DWORD(), ctypes.c_void_p(), None
            if not api.WlanQueryInterface(h, ctypes.byref(guid), 7, None, ctypes.byref(size), ctypes.byref(ptr), None) and ptr:
                try:
                    c = CONN.from_address(ptr.value)
                    a = c.assoc
                    phy = a.phy
                    res.update(ssid=bytes(a.ssid.ssid[:min(a.ssid.len, 32)]).decode("utf-8", "replace"),
                               signal=float(a.quality), rx_rate=a.rx / 1000, tx_rate=a.tx / 1000,
                               radio=_PHY.get(a.phy), auth=_AUTH.get(c.sec.auth))
                finally:
                    api.WlanFreeMemory(ptr)
            ptr = ctypes.c_void_p()
            if not api.WlanQueryInterface(h, ctypes.byref(guid), 8, None, ctypes.byref(size), ctypes.byref(ptr), None) and ptr:
                try:
                    ch = wt.ULONG.from_address(ptr.value).value
                    res["channel"] = str(ch)
                    # 6 GHz reuses 1-233, so only name the band when the channel number is unambiguous
                    if phy not in (None, 10, 11) and 1 <= ch <= 14:
                        res["band"] = "2.4 GHz"
                    elif phy not in (None, 10, 11) and 36 <= ch <= 177:
                        res["band"] = "5 GHz"
                finally:
                    api.WlanFreeMemory(ptr)
            return res
        finally:
            api.WlanFreeMemory(lst)
    finally:
        api.WlanCloseHandle(h, None)


def wifi_info():
    """Wi-Fi details. The Native Wifi API works in every Windows language; `netsh` (English labels)
    fills in what it can't name, such as the band on Wi-Fi 6E/7."""
    try:
        w = _wifi_wlanapi()
    except Exception:
        w = None
    if w is not None:
        if w["connected"] and not w["band"]:
            w["band"] = (_wifi_netsh() or {}).get("band")
        return w
    return _wifi_netsh()


def _wifi_netsh():
    out = run(["netsh", "wlan", "show", "interfaces"], 8)
    blocks, cur = [], {}
    for line in out.splitlines():
        m = re.match(r"\s{4}([^:]+?)\s*:\s(.*)$", line)
        if not m:
            continue
        k, v = m.group(1).strip().lower(), m.group(2).strip()
        if k == "name" and cur:
            blocks.append(cur)
            cur = {}
        cur[k] = v
    if cur:
        blocks.append(cur)
    w = next((b for b in blocks if b.get("state", "").lower() == "connected"), blocks[0] if blocks else None)
    if not w:
        return None
    num = lambda s: float(re.sub(r"[^\d.]", "", s) or 0) if s else None
    rx = next((v for k, v in w.items() if k.startswith("receive rate")), None)
    tx = next((v for k, v in w.items() if k.startswith("transmit rate")), None)
    return {"connected": w.get("state", "").lower() == "connected", "ssid": w.get("ssid"),
            "signal": num(w.get("signal")), "rx_rate": num(rx), "tx_rate": num(tx),
            "band": w.get("band"), "channel": w.get("channel"), "radio": w.get("radio type"),
            "auth": w.get("authentication"), "adapter": w.get("description")}


def default_gateway():
    # `route print` lists routes as plain numbers whatever the Windows language: pick the
    # default route (0.0.0.0/0) with the lowest metric. `ipconfig` (English labels) is the fallback.
    best = None
    for gw, metric in re.findall(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)\s+\S+\s+(\d+)\s*$",
                                 run(["route", "print", "-4", "0.0.0.0"], 8), re.M):
        if best is None or int(metric) < best[1]:
            best = (gw, int(metric))
    if best:
        return best[0]
    out = run(["ipconfig"], 8)
    gws = re.findall(r"Default Gateway[ .]*:\s*([0-9a-fA-F:.%]+)", out)
    gws += re.findall(r"^\s+([0-9a-fA-F:.%]+)\s*$", out, re.M)
    v4 = [g for g in gws if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", g)]
    return (v4 or [g for g in gws if ":" in g] or [None])[0]


def ping(host):
    out = run(["ping", "-n", "1", "-w", "1500", host], 5)
    m = re.search(r"[=<]\s*(\d+)\s*ms", out)
    return int(m.group(1)) if m else None


class NetQuality(threading.Thread):
    def __init__(self, settings):
        super().__init__(daemon=True, name="netq")
        self.settings = settings
        self.wifi, self.gateway = None, None
        self.samples = {"gateway": deque(maxlen=60), "internet": deque(maxlen=60)}

    def run(self):
        n = 0
        while True:
            try:
                if n % 6 == 0:
                    self.wifi = wifi_info()
                    self.gateway = default_gateway()
                if self.gateway:
                    self.samples["gateway"].append((time.time(), ping(self.gateway)))
                host = self.settings.get("ping_host")
                if host:
                    self.samples["internet"].append((time.time(), ping(host)))
            except Exception:
                pass
            n += 1
            time.sleep(5)

    @staticmethod
    def _stats(dq):
        vals = [v for _, v in dq]
        if not vals:
            return None
        ok = [v for v in vals if v is not None]
        jitter = (sum(abs(a - b) for a, b in zip(ok, ok[1:])) / (len(ok) - 1)) if len(ok) > 1 else None
        return {"last": vals[-1], "avg": sum(ok) / len(ok) if ok else None, "jitter": jitter,
                "loss": round((len(vals) - len(ok)) / len(vals) * 100), "count": len(vals),
                "series": [[t, v] for t, v in dq]}

    def state(self, series=False):
        res = {"wifi": self.wifi, "gateway_ip": self.gateway, "host": self.settings.get("ping_host")}
        for k, dq in self.samples.items():
            st = self._stats(dq)
            if st and not series:
                st.pop("series")
            res[k] = st
        inet = res.get("internet") or res.get("gateway")
        res["verdict"] = None if not inet else (
            "Offline" if inet["loss"] >= 50 else
            "Unstable" if inet["loss"] >= 5 or (inet["jitter"] or 0) > 40 else
            "Slow" if (inet["avg"] or 0) > 150 else "Good")
        return res


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def net_rates(prev, now, dt):
    """{conn: (in, out) byte counters} twice -> {pid: (rx/s, tx/s)}. Keys are (pid, conn id); a
    connection seen for the first time only sets its baseline, and counter drops are ignored."""
    out = {}
    for key, (bi, bo) in now.items():
        if key not in prev:
            continue
        pi, po = prev[key]
        rx, tx = max(0, bi - pi) / dt, max(0, bo - po) / dt
        if rx or tx:
            a = out.get(key[0], (0.0, 0.0))
            out[key[0]] = (a[0] + rx, a[1] + tx)
    return out


class AppNet:
    """Download/upload speed per app from TCP extended statistics (GetPerTcpConnectionEStats).
    Turning statistics on for a connection needs administrator rights, so this only works when
    PerfMon runs as admin; otherwise `ok` is False and the page shows connection counts only.
    Covers IPv4 TCP (most traffic); UDP such as QUIC and video calls isn't counted."""

    def __init__(self):
        self.ok = os.name == "nt" and is_admin()
        self._prev, self._t, self._api = {}, None, None

    def _setup(self):
        from ctypes import wintypes as wt

        class ROW(ctypes.Structure):  # MIB_TCPROW_OWNER_PID; its first 5 fields are a MIB_TCPROW
            _fields_ = [("state", wt.DWORD), ("laddr", wt.DWORD), ("lport", wt.DWORD),
                        ("raddr", wt.DWORD), ("rport", wt.DWORD), ("pid", wt.DWORD)]

        class ROD(ctypes.Structure):  # TCP_ESTATS_DATA_ROD_v0
            _fields_ = [("bytes_out", ctypes.c_uint64), ("segs_out", ctypes.c_uint64),
                        ("bytes_in", ctypes.c_uint64), ("segs_in", ctypes.c_uint64),
                        ("all_out", ctypes.c_uint64), ("all_in", ctypes.c_uint64),
                        ("soft_err", wt.ULONG), ("soft_reason", wt.ULONG), ("snd_una", wt.ULONG),
                        ("snd_nxt", wt.ULONG), ("snd_max", wt.ULONG), ("acked", ctypes.c_uint64),
                        ("rcv_nxt", wt.ULONG), ("received", ctypes.c_uint64)]

        ip = ctypes.WinDLL("iphlpapi")
        ip.GetExtendedTcpTable.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.DWORD), wt.BOOL, wt.ULONG,
                                           ctypes.c_int, wt.ULONG]
        ip.SetPerTcpConnectionEStats.argtypes = [ctypes.POINTER(ROW), ctypes.c_int, ctypes.c_void_p, wt.ULONG,
                                                 wt.ULONG, wt.ULONG]
        ip.GetPerTcpConnectionEStats.argtypes = [ctypes.POINTER(ROW), ctypes.c_int, ctypes.c_void_p, wt.ULONG,
                                                 wt.ULONG, ctypes.c_void_p, wt.ULONG, wt.ULONG,
                                                 ctypes.c_void_p, wt.ULONG, wt.ULONG]
        for f in ("GetExtendedTcpTable", "SetPerTcpConnectionEStats", "GetPerTcpConnectionEStats"):
            getattr(ip, f).restype = wt.ULONG
        self._api = (ip, ROW, ROD)
        self._enabled = set()

    def _rows(self):
        from ctypes import wintypes as wt
        ip, ROW, _ = self._api
        size = wt.DWORD(0)
        ip.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 4, 0)  # AF_INET, OWNER_PID_CONNECTIONS
        for _ in range(3):  # the table can grow between the two calls
            buf = (ctypes.c_byte * (size.value + 4096))()
            size = wt.DWORD(len(buf))
            if ip.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 4, 0) == 0:
                n = wt.DWORD.from_buffer(buf).value
                return list((ROW * n).from_buffer(buf, 4))
        return []

    def read(self):
        """{pid: (rx bytes/s, tx bytes/s)}; {} until two samples exist, or when unavailable."""
        if not self.ok:
            return {}
        try:
            if self._api is None:
                self._setup()
            ip, ROW, ROD = self._api
            now, t, alive = {}, time.monotonic(), set()
            on = ctypes.c_ubyte(1)  # TCP_ESTATS_DATA_RW_v0.EnableCollection
            for r in self._rows():
                if r.state != 5 or not r.pid:  # established only
                    continue
                conn = (r.laddr, r.lport, r.raddr, r.rport)
                alive.add(conn)
                row = ROW(r.state, r.laddr, r.lport, r.raddr, r.rport, r.pid)
                if conn not in self._enabled:
                    if ip.SetPerTcpConnectionEStats(ctypes.byref(row), 1, ctypes.byref(on), 0, 1, 0) == 0:
                        self._enabled.add(conn)
                    continue
                rod = ROD()
                if ip.GetPerTcpConnectionEStats(ctypes.byref(row), 1, None, 0, 0, None, 0, 0,
                                                ctypes.byref(rod), 0, ctypes.sizeof(rod)) == 0:
                    now[(r.pid, conn)] = (rod.bytes_in, rod.bytes_out)
            self._enabled &= alive
            prev, pt = self._prev, self._t
            self._prev, self._t = now, t
            return net_rates(prev, now, max(t - pt, 0.5)) if pt else {}
        except Exception:
            self.ok = False
            return {}


def app_connections():
    """Open network connections per app (Windows doesn't expose per-app bandwidth without admin tracing)."""
    counts = {}
    try:
        for c in psutil.net_connections("inet"):
            if c.pid and c.raddr:
                counts[c.pid] = counts.get(c.pid, 0) + 1
    except (psutil.AccessDenied, OSError):
        pass
    return counts


# --------------------------------------------------------------------------- #
# GPU usage per app (Windows "GPU Engine" performance counters, like Task Manager)
# --------------------------------------------------------------------------- #
_GPU_INST = re.compile(r"pid_(\d+)_.*_engtype_(.+)$", re.I)


def gpu_by_pid(items):
    """{instance name: utilization %} -> {pid: busiest engine %}. Task Manager shows an app's GPU % as
    its busiest engine type (3D, Copy, Video Decode...), each summed over that app's engines."""
    per = {}
    for name, val in items.items():
        m = _GPU_INST.search(name or "")
        if m and val and val > 0:
            key = (int(m.group(1)), m.group(2).strip().lower())
            per[key] = per.get(key, 0.0) + val
    out = {}
    for (pid, _), v in per.items():
        out[pid] = min(100.0, max(out.get(pid, 0.0), v))
    return out


class GpuProcs:
    """Reads \\GPU Engine(*)\\Utilization Percentage through PDH (Windows 10 1709+, no admin needed).
    English counter names work in every Windows language. The query is rebuilt every 30 s so it picks
    up apps started since; any failure just means no GPU column."""
    PATH = "\\GPU Engine(*)\\Utilization Percentage"
    REBUILD = 30.0

    def __init__(self):
        self.ok = os.name == "nt"
        self._q = self._c = None
        self._built = 0.0
        self._pdh = None

    def _api(self):
        from ctypes import wintypes as wt
        pdh = ctypes.WinDLL("pdh")
        pdh.PdhOpenQueryW.argtypes = [wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)]
        pdh.PdhAddEnglishCounterW.argtypes = [wt.HANDLE, wt.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)]
        pdh.PdhCollectQueryData.argtypes = [wt.HANDLE]
        pdh.PdhGetFormattedCounterArrayW.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                                     ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        pdh.PdhCloseQuery.argtypes = [wt.HANDLE]
        for f in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData",
                  "PdhGetFormattedCounterArrayW", "PdhCloseQuery"):
            getattr(pdh, f).restype = wt.DWORD
        return pdh

    def _build(self):
        from ctypes import wintypes as wt
        if self._q:
            self._pdh.PdhCloseQuery(self._q)
            self._q = None
        q, c = wt.HANDLE(), wt.HANDLE()
        if self._pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)):
            raise OSError("PdhOpenQuery failed")
        if self._pdh.PdhAddEnglishCounterW(q, self.PATH, 0, ctypes.byref(c)):
            self._pdh.PdhCloseQuery(q)
            raise OSError("no GPU Engine counters")
        self._pdh.PdhCollectQueryData(q)  # rates need two samples: the first is the baseline
        self._q, self._c, self._built = q, c, time.monotonic()

    def read(self):
        """{pid: GPU %}, or {} when unavailable. Call every couple of seconds."""
        if not self.ok:
            return {}
        try:
            from ctypes import wintypes as wt
            if self._pdh is None:
                self._pdh = self._api()
            if not self._q or time.monotonic() - self._built > self.REBUILD:
                self._build()
                return {}
            if self._pdh.PdhCollectQueryData(self._q):
                return {}

            class VAL(ctypes.Structure):
                _fields_ = [("status", wt.DWORD), ("value", ctypes.c_double)]

            class ITEM(ctypes.Structure):
                _fields_ = [("name", wt.LPWSTR), ("v", VAL)]

            FMT = 0x00000200 | 0x00008000  # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
            size, count = wt.DWORD(0), wt.DWORD(0)
            rc = self._pdh.PdhGetFormattedCounterArrayW(self._c, FMT, ctypes.byref(size), ctypes.byref(count), None)
            if rc != 0x800007D2 or not size.value:  # PDH_MORE_DATA
                return {}
            buf = (ctypes.c_byte * size.value)()
            if self._pdh.PdhGetFormattedCounterArrayW(self._c, FMT, ctypes.byref(size), ctypes.byref(count), buf):
                return {}
            arr = ctypes.cast(buf, ctypes.POINTER(ITEM))
            return gpu_by_pid({arr[i].name: arr[i].v.value for i in range(count.value) if arr[i].v.status in (0, 1)})
        except Exception:
            self.ok = False  # no counters on this PC (old Windows, no WDDM 2 driver): stop trying
            return {}


# --------------------------------------------------------------------------- #
# Windows events: crashes, unexpected shutdowns, app crashes, boot time
# --------------------------------------------------------------------------- #
_EV_CACHE = {"t": 0, "data": None}

EVENTS_PS = r"""
$since = (Get-Date).AddDays(-30)
$out = @()
$sys = Get-WinEvent -FilterHashtable @{LogName='System'; Id=41,6008,1001,12,7001; StartTime=$since} -ErrorAction SilentlyContinue
foreach ($e in $sys) {
  $out += [pscustomobject]@{ t = [int64](($e.TimeCreated.ToUniversalTime() - [datetime]'1970-01-01').TotalSeconds);
    id = $e.Id; src = $e.ProviderName; msg = ($e.Message -split "`n")[0] }
}
$app = Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='Application Error','Application Hang'; StartTime=$since} -MaxEvents 200 -ErrorAction SilentlyContinue
foreach ($e in $app) {
  $out += [pscustomobject]@{ t = [int64](($e.TimeCreated.ToUniversalTime() - [datetime]'1970-01-01').TotalSeconds);
    id = $e.Id; src = $e.ProviderName; msg = $e.Properties[0].Value }
}
$out | ConvertTo-Json -Compress
"""


def windows_events(force=False):
    if not force and _EV_CACHE["data"] and time.time() - _EV_CACHE["t"] < 600:
        return _EV_CACHE["data"]
    raw = powershell(EVENTS_PS, 60).strip()
    try:
        items = json.loads(raw) if raw else []
    except ValueError:
        items = []
    if isinstance(items, dict):
        items = [items]
    events, boots, logons, app_crashes = [], [], [], {}
    for e in items:
        i, src = e.get("id"), e.get("src") or ""
        if i == 12 and "Kernel-General" in src:
            boots.append(e["t"])
        elif i == 7001 and "Winlogon" in src:
            logons.append(e["t"])
        elif i == 41:
            events.append({"t": e["t"], "kind": "unexpected", "text": "The PC restarted without shutting down "
                           "properly (power loss, crash or forced power-off)."})
        elif i == 6008:
            continue  # same incident as 41, less detail
        elif i == 1001 and "WER" in src:
            events.append({"t": e["t"], "kind": "bsod", "text": "Blue screen (system crash)."})
        elif src in ("Application Error", "Application Hang"):
            name = str(e.get("msg") or "?")
            hang = src == "Application Hang"
            a = app_crashes.setdefault((name, hang), {"name": name, "kind": "hang" if hang else "crash",
                                                      "count": 0, "last": 0})
            a["count"] += 1
            a["last"] = max(a["last"], e["t"])
    boots.sort()
    logons.sort()
    boot_list = []
    for b in boots[-10:]:
        lg = next((x for x in logons if x >= b), None)
        boot_list.append({"t": b, "to_logon": (lg - b) if lg and lg - b < 1800 else None})
    data = {"events": sorted(events, key=lambda x: -x["t"]),
            "app_crashes": sorted(app_crashes.values(), key=lambda x: -x["count"]),
            "boots": list(reversed(boot_list)), "boot_time": psutil.boot_time()}
    _EV_CACHE.update(t=time.time(), data=data)
    return data


# --------------------------------------------------------------------------- #
# Startup apps (Run keys + Startup folders), enable/disable like Task Manager
# --------------------------------------------------------------------------- #
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"


def _startup_sources():
    import winreg
    H, M = winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE
    return [
        ("HKCU", H, RUN, H, APPROVED + r"\Run", "reg"),
        ("HKLM", M, RUN, M, APPROVED + r"\Run", "reg"),
        ("HKLM32", M, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run", M, APPROVED + r"\Run32", "reg"),
        ("user-folder", H, os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup"),
         H, APPROVED + r"\StartupFolder", "dir"),
        ("all-folder", M, os.path.join(os.environ.get("PROGRAMDATA", ""), r"Microsoft\Windows\Start Menu\Programs\StartUp"),
         M, APPROVED + r"\StartupFolder", "dir"),
    ]


def _approved(winreg, root, key, name):
    try:
        with winreg.OpenKey(root, key) as k:
            v, _ = winreg.QueryValueEx(k, name)
            return not (v and v[0] & 1)  # odd first byte = disabled
    except OSError:
        return True


def _exe_of(cmd):
    cmd = os.path.expandvars(cmd or "").strip()
    m = re.match(r'"([^"]+)"', cmd) or re.match(r"(\S+\.exe)", cmd, re.I) or re.match(r"(\S+)", cmd)
    return m.group(1) if m else ""


IMPACT_RANK = {"High": 3, "Medium": 2, "Low": 1, "Not measured": 0}


def startup_impact(cpu_s, read_bytes):
    """Task Manager-style rating from what an app used while Windows was starting: High above
    1 s of CPU or 3 MB read from disk, Low below 0.3 s and 0.3 MB, Medium in between."""
    if cpu_s is None and read_bytes is None:
        return "Not measured"
    cpu_s, read_bytes = cpu_s or 0, read_bytes or 0
    if cpu_s > 1 or read_bytes > 3e6:
        return "High"
    if cpu_s > 0.3 or read_bytes > 3e5:
        return "Medium"
    return "Low"


def _boot_usage():
    """CPU seconds and disk reads per exe name, for processes that started in the first 5 minutes
    after boot. Counted only for the first 15 minutes after boot, while the totals still mostly
    show start-up work; later the last measurement is kept."""
    now, boot = time.time(), psutil.boot_time()
    if now - boot > 15 * 60:
        return _BOOT_USAGE.get(boot)
    use = {}
    for p in psutil.process_iter(["name", "create_time", "cpu_times"]):
        try:
            if p.info["create_time"] - boot > 300:
                continue
            n = (p.info["name"] or "").lower()
            c = p.info["cpu_times"]
            try:
                rb = p.io_counters().read_bytes
            except (psutil.AccessDenied, AttributeError):
                rb = 0
            u = use.setdefault(n, [0.0, 0])
            u[0] += (c.user + c.system) if c else 0
            u[1] += rb
        except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError):
            pass
    _BOOT_USAGE.clear()
    _BOOT_USAGE[boot] = use
    return use


_BOOT_USAGE = {}


def startup_apps():
    import winreg
    running = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            n = (p.info["name"] or "").lower()
            running[n] = running.get(n, 0) + (p.info["memory_info"].rss if p.info["memory_info"] else 0)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    boot = _boot_usage()
    items = []
    for src, root, path, aroot, akey, kind in _startup_sources():
        entries = []
        if kind == "reg":
            try:
                with winreg.OpenKey(root, path) as k:
                    i = 0
                    while True:
                        try:
                            name, val, _ = winreg.EnumValue(k, i)
                        except OSError:
                            break
                        entries.append((name, str(val)))
                        i += 1
            except OSError:
                pass
        elif os.path.isdir(path):
            entries = [(f, os.path.join(path, f)) for f in os.listdir(path) if f.lower() != "desktop.ini"]
        for name, cmd in entries:
            full = cmd if kind == "dir" else _exe_of(cmd)
            if kind == "reg" and full and not os.path.isabs(full):
                full = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", full)
            exe = os.path.basename(_exe_of(cmd)).lower()
            items.append({"id": f"{src}|{name}", "name": os.path.splitext(name)[0] if kind == "dir" else name,
                          "command": cmd, "source": src, "enabled": _approved(winreg, aroot, akey, name),
                          "all_users": src not in ("HKCU", "user-folder"),
                          "running": exe in running, "mem": running.get(exe),
                          "impact": startup_impact(*(boot[exe] if boot and exe in boot else (None, None))),
                          "icon": Icons.key(full) if full and os.path.exists(full) else None})
    return sorted(items, key=lambda x: (not x["enabled"], -IMPACT_RANK[x["impact"]], x["name"].lower()))


def set_startup(item_id, enabled):
    import winreg
    src, _, name = item_id.partition("|")
    s = next((x for x in _startup_sources() if x[0] == src), None)
    if not s:
        return False, "Unknown startup entry."
    _, _, _, aroot, akey, _ = s
    data = bytes([2 if enabled else 3]) + bytes(3) + (bytes(8) if enabled else
                                                    int(time.time() * 1e7 + 116444736000000000).to_bytes(8, "little"))
    try:
        with winreg.CreateKeyEx(aroot, akey, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, data)
        return True, None
    except PermissionError:
        return False, "This entry is for all users, so changing it needs administrator rights. Use Task Manager → Startup apps."
    except OSError as e:
        return False, str(e)


# --------------------------------------------------------------------------- #
# App icons: extract an exe's (or shortcut's) icon with the Windows shell, serve as PNG
# --------------------------------------------------------------------------- #
from ctypes import wintypes as _wt


class _SHFILEINFOW(ctypes.Structure):
    _fields_ = [("hIcon", _wt.HANDLE), ("iIcon", ctypes.c_int), ("dwAttributes", _wt.DWORD),
                ("szDisplayName", ctypes.c_wchar * 260), ("szTypeName", ctypes.c_wchar * 80)]


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", _wt.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", _wt.WORD), ("biBitCount", _wt.WORD), ("biCompression", _wt.DWORD),
                ("biSizeImage", _wt.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", _wt.DWORD), ("biClrImportant", _wt.DWORD)]


def _win_api():
    """Private DLL handles with 64-bit-safe signatures (handles are pointers, not ints)."""
    H = _wt.HANDLE
    sh, us, gd, ole = (ctypes.WinDLL(n) for n in ("shell32", "user32", "gdi32", "ole32"))
    sh.SHGetFileInfoW.argtypes = [_wt.LPCWSTR, _wt.DWORD, ctypes.POINTER(_SHFILEINFOW), ctypes.c_uint, ctypes.c_uint]
    sh.SHGetFileInfoW.restype = ctypes.c_size_t
    us.GetDC.argtypes, us.GetDC.restype = [H], H
    us.ReleaseDC.argtypes = [H, H]
    us.DrawIconEx.argtypes = [H, ctypes.c_int, ctypes.c_int, H, ctypes.c_int, ctypes.c_int, ctypes.c_uint, H, ctypes.c_uint]
    us.DestroyIcon.argtypes = [H]
    gd.CreateCompatibleDC.argtypes, gd.CreateCompatibleDC.restype = [H], H
    gd.CreateDIBSection.argtypes = [H, ctypes.POINTER(_BMIH), ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p), H, _wt.DWORD]
    gd.CreateDIBSection.restype = H
    gd.SelectObject.argtypes, gd.SelectObject.restype = [H, H], H
    gd.DeleteObject.argtypes = [H]
    gd.DeleteDC.argtypes = [H]
    return sh, us, gd, ole


def _icon_png(path, size=32):
    from PIL import Image
    import io
    sh, us, gd, ole = _win_api()
    ole.CoInitialize(None)
    info = _SHFILEINFOW()
    if not sh.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info), 0x100) or not info.hIcon:  # SHGFI_ICON
        return None
    screen = us.GetDC(None)
    dc = gd.CreateCompatibleDC(screen)

    def draw(flags):
        bmi = _BMIH(ctypes.sizeof(_BMIH), size, -size, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bmp = gd.CreateDIBSection(dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        old = gd.SelectObject(dc, bmp)
        us.DrawIconEx(dc, 0, 0, info.hIcon, size, size, 0, None, flags)
        data = ctypes.string_at(bits, size * size * 4)
        gd.SelectObject(dc, old)
        gd.DeleteObject(bmp)
        return data
    try:
        img = Image.frombuffer("RGBA", (size, size), draw(0x3), "raw", "BGRA", 0, 1)  # DI_NORMAL
        if img.getextrema()[3][1] == 0:  # old icon without alpha: use its mask for transparency
            mask = Image.frombuffer("RGBA", (size, size), draw(0x1), "raw", "BGRA", 0, 1).convert("L")
            img.putalpha(mask.point(lambda v: 0 if v > 127 else 255))
    finally:
        gd.DeleteDC(dc)
        us.ReleaseDC(None, screen)
        us.DestroyIcon(info.hIcon)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


class Icons:
    """Icon keys are a hash of the file path, so the page can cache each icon for good."""
    paths, pngs = {}, {}
    lock = threading.Lock()
    _todo = None

    @classmethod
    def key(cls, path):
        if not path or not os.path.isfile(path):  # e.g. "Registry", "MemCompression": no file, no icon
            return None
        k = hashlib.sha1(path.lower().encode("utf-8", "replace")).hexdigest()[:16]
        if k not in cls.paths:
            cls.paths[k] = path
            cls._warm(k)
        return k

    @classmethod
    def _warm(cls, k):
        """Extract new icons in the background (~0.3 s each), so the page gets them instantly.
        Otherwise a page full of new icons ties up the browser's 6 connections and stalls the live feed."""
        import queue
        if cls._todo is None:
            cls._todo = queue.Queue()

            def worker():
                while True:
                    cls.png(cls._todo.get())
            threading.Thread(target=worker, daemon=True, name="icons").start()
        cls._todo.put(k)

    @classmethod
    def png(cls, key):
        if key in cls.pngs:
            return cls.pngs[key]
        path = cls.paths.get(key)
        if not path or not os.path.exists(path):
            return None
        with cls.lock:
            if key in cls.pngs:  # extracted by the other thread while we waited
                return cls.pngs[key]
            try:
                png = _icon_png(path)
            except Exception:
                png = None
            cls.pngs[key] = png
        return png


# --------------------------------------------------------------------------- #
# End task
# --------------------------------------------------------------------------- #
PROTECTED = {"system", "registry", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
             "lsass.exe", "svchost.exe", "dwm.exe", "fontdrvhost.exe", "memcompression", "secure system",
             "librehardwaremonitor.exe"}


def end_task(pid):
    if not isinstance(pid, int) or pid <= 4 or pid == os.getpid():
        return False, "This process can't be ended from PerfMon."
    try:
        p = psutil.Process(pid)
        name = p.name()
        if name.lower() in PROTECTED or pid in {c.pid for c in psutil.Process(os.getpid()).children(True)}:
            return False, f"{name} is part of Windows or PerfMon and can't be ended here."
        p.terminate()
        try:
            p.wait(3)
        except psutil.TimeoutExpired:
            p.kill()
        return True, f"{name} was ended."
    except psutil.NoSuchProcess:
        return True, "The process had already exited."
    except psutil.AccessDenied:
        return False, "Windows denied access. This app runs as administrator; end it from Task Manager."


# --------------------------------------------------------------------------- #
# Cleanup: temp folders, crash dumps, Recycle Bin
# --------------------------------------------------------------------------- #
class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def recycle_bin_size():
    info = _SHQUERYRBINFO(ctypes.sizeof(_SHQUERYRBINFO), 0, 0)
    try:
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return info.i64Size, info.i64NumItems
    except (AttributeError, OSError):
        pass
    return 0, 0


def _browser_caches(la, ra):
    """Cache folders of Chromium browsers (every profile) and Firefox. Cookies, logins and
    history live elsewhere, so only downloaded web content is removed."""
    roots = []
    for vendor in (("Google", "Chrome"), ("Microsoft", "Edge"), ("BraveSoftware", "Brave-Browser"), ("Vivaldi",)):
        ud = la.joinpath(*vendor, "User Data")
        if ud.is_dir():
            for prof in ud.iterdir():
                if prof.is_dir() and (prof.name == "Default" or prof.name.startswith("Profile ")):
                    roots += [prof / "Cache", prof / "Code Cache", prof / "GPUCache"]
    for base in (la / "Mozilla" / "Firefox" / "Profiles", ra / "Mozilla" / "Firefox" / "Profiles"):
        if base.is_dir():
            roots += [prof / "cache2" for prof in base.iterdir() if prof.is_dir()]
    return roots


def _clean_targets():
    """(key, label, [folders]) for each kind of file that's safe to remove."""
    la = Path(os.environ.get("LOCALAPPDATA", ""))
    ra = Path(os.environ.get("APPDATA", ""))
    return [
        ("temp", "Your temporary files", [Path(os.environ.get("TEMP", la / "Temp"))]),
        ("wintemp", "Windows temporary files", [Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Temp"]),
        ("browser", "Browser cache (Chrome, Edge, Brave, Firefox)", _browser_caches(la, ra)),
        ("dumps", "App crash dumps", [la / "CrashDumps"]),
        ("wer", "Windows error reports", [la / "Microsoft" / "Windows" / "WER"]),
        ("thumbs", "Thumbnail cache", [la / "Microsoft" / "Windows" / "Explorer"]),
    ]


def _files(root, kind, min_age):
    now = time.time()
    for dp, dns, fns in os.walk(root, onerror=lambda e: None):
        for fn in fns:
            if kind == "thumbs" and not fn.lower().startswith(("thumbcache_", "iconcache_")):
                continue
            p = os.path.join(dp, fn)
            try:
                st = os.stat(p, follow_symlinks=False)
                if now - st.st_mtime >= min_age:
                    yield p, st.st_size
            except OSError:
                pass


class Cleanup:
    """Scans in the background (a big Temp folder can take a while) and reports progress."""
    state = {"running": False, "items": [], "done_at": None, "result": None}
    lock = threading.Lock()

    @classmethod
    def start_scan(cls):
        with cls.lock:
            if cls.state["running"]:
                return False
            cls.state = {"running": True, "items": [], "done_at": None, "result": cls.state.get("result")}
        threading.Thread(target=cls._scan, daemon=True).start()
        return True

    @classmethod
    def _scan(cls):
        st = cls.state
        try:
            for key, label, roots in _clean_targets():
                item = {"key": key, "label": label, "path": str(roots[0]) if len(roots) == 1 else None,
                        "size": 0, "files": 0}
                st["items"].append(item)
                for root in roots:
                    if root.is_dir():
                        for _, s in _files(root, key, 86400):
                            item["size"] += s
                            item["files"] += 1
            rb, rn = recycle_bin_size()
            st["items"].append({"key": "recycle", "label": "Recycle Bin", "path": None, "size": rb, "files": rn})
        finally:
            st["running"] = False
            st["done_at"] = time.time()


def cleanup_run(keys):
    freed, failed = 0, 0
    for key, _, roots in _clean_targets():
        if key not in keys:
            continue
        for root in roots:
            if not root.is_dir():
                continue
            for p, s in list(_files(root, key, 86400)):  # only files untouched for a day
                try:
                    os.remove(p)
                    freed += s
                except OSError:
                    failed += 1  # in use or protected
    if "recycle" in keys:
        before, _ = recycle_bin_size()
        # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
        try:
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
        except (AttributeError, OSError):
            pass
        freed += before - recycle_bin_size()[0]
    return {"freed": freed, "skipped": failed}


# --------------------------------------------------------------------------- #
# Large files finder (background scan of the user's folders)
# --------------------------------------------------------------------------- #
class LargeFiles:
    state = {"running": False, "scanned": 0, "files": [], "folders": [], "root": None, "done_at": None}
    lock = threading.Lock()
    MIN = 50 * 1024 * 1024

    @classmethod
    def start(cls):
        with cls.lock:
            if cls.state["running"]:
                return False
            cls.state = {"running": True, "scanned": 0, "files": [], "folders": [],
                         "root": str(Path.home()), "done_at": None}
        threading.Thread(target=cls._scan, daemon=True).start()
        return True

    @classmethod
    def _scan(cls):
        st, root = cls.state, Path.home()
        heap, folders = [], {}
        try:
            for top in root.iterdir():
                total = 0
                stack = [top]
                while stack:
                    cur = stack.pop()
                    try:
                        if cur.is_symlink():
                            continue
                        if cur.is_file():
                            s = cur.stat().st_size
                            total += s
                            st["scanned"] += 1
                            if s >= cls.MIN:
                                item = (s, str(cur))
                                heapq.heappush(heap, item) if len(heap) < 60 else heapq.heappushpop(heap, item)
                            continue
                        with os.scandir(cur) as it:
                            for e in it:
                                try:
                                    if e.is_symlink() or (e.is_dir(follow_symlinks=False) and
                                                          e.stat(follow_symlinks=False).st_file_attributes & 0x400):
                                        continue  # junction / reparse point
                                    if e.is_dir(follow_symlinks=False):
                                        stack.append(Path(e.path))
                                    elif e.is_file(follow_symlinks=False):
                                        s = e.stat(follow_symlinks=False).st_size
                                        total += s
                                        st["scanned"] += 1
                                        if s >= cls.MIN:
                                            item = (s, e.path)
                                            heapq.heappush(heap, item) if len(heap) < 60 else heapq.heappushpop(heap, item)
                                except OSError:
                                    pass
                    except OSError:
                        pass
                folders[top.name] = total
                st["folders"] = sorted(({"name": k, "size": v} for k, v in folders.items()), key=lambda x: -x["size"])
                st["files"] = [{"path": p, "size": s, "name": os.path.basename(p)}
                               for s, p in sorted(heap, reverse=True)]
        finally:
            st["running"] = False
            st["done_at"] = time.time()

    @classmethod
    def can_reveal(cls, path):
        try:
            p = Path(path).resolve()
            return p.is_file() and Path.home().resolve() in p.parents
        except OSError:
            return False


# --------------------------------------------------------------------------- #
# Power plans
# --------------------------------------------------------------------------- #
GUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"


def power_plans():
    plans = []
    for line in run(["powercfg", "/list"], 10).splitlines():
        m = re.search(rf"({GUID})\s+\((.*)\)\s*(\*)?", line)
        if m:
            plans.append({"guid": m.group(1).lower(), "name": m.group(2), "active": bool(m.group(3))})
    return plans


def set_power_plan(guid):
    if not any(p["guid"] == str(guid).lower() for p in power_plans()):
        return False
    run(["powercfg", "/setactive", guid], 10)
    return any(p["active"] and p["guid"] == guid.lower() for p in power_plans())


# --------------------------------------------------------------------------- #
# Stress test (cooling / stability)
# --------------------------------------------------------------------------- #
def _burn(seconds):
    block = os.urandom(65536)
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        hashlib.sha256(block).digest()
    return True


class Stress:
    lock = threading.Lock()
    state = {"running": False, "minutes": 0, "elapsed": 0, "samples": [], "result": None,
             "error": None, "stopped": False}
    SAFETY_C = 100

    @classmethod
    def start(cls, minutes, get_snap, busy):
        minutes = max(1, min(30, int(minutes)))
        with cls.lock:
            if cls.state["running"] or busy():
                return False
            cls.state = {"running": True, "minutes": minutes, "elapsed": 0, "samples": [], "result": None,
                         "error": None, "stopped": False}
        threading.Thread(target=cls._run, args=(minutes, get_snap), daemon=True).start()
        return True

    @classmethod
    def stop(cls):
        cls.state["stopped"] = True

    @classmethod
    def _run(cls, minutes, get_snap):
        import multiprocessing as mp
        st = cls.state
        n = psutil.cpu_count() or 1
        t0, end = time.time(), time.time() + minutes * 60
        abort = None
        try:
            with mp.Pool(n) as pool:
                while time.time() < end and not st["stopped"]:
                    job = pool.map_async(_burn, [2.0] * n)
                    while not job.ready():
                        time.sleep(0.5)
                    s = get_snap() or {}
                    t = s.get("temps") or {}
                    th = s.get("throttle") or {}
                    st["samples"].append({"t": round(time.time() - t0), "cpu": s.get("cpu"), "temp": t.get("cpu"),
                                          "clock": t.get("cpu_clock") or s.get("freq"),
                                          "power": (t.get("power") or {}).get("cpu"), "throttle": th.get("active")})
                    st["elapsed"] = time.time() - t0
                    if (t.get("cpu") or 0) >= cls.SAFETY_C:
                        abort = f"Stopped early: the CPU reached {t['cpu']:.0f} °C."
                        break
        except Exception as e:
            st["error"] = str(e)
        sm = st["samples"]
        temps = [x["temp"] for x in sm if x["temp"] is not None]
        clocks = [x["clock"] for x in sm if x["clock"]]
        first = clocks[: max(1, len(clocks) // 6)]
        last = clocks[-max(1, len(clocks) // 3):]
        drop = (1 - (sum(last) / len(last)) / (sum(first) / len(first))) * 100 if clocks else None
        thr = sum(1 for x in sm if x["throttle"])
        peak = max(temps) if temps else None
        verdict = ("Overheating" if abort or (peak or 0) >= 98 else
                   "Throttles under sustained load" if (drop or 0) >= 20 or thr >= max(3, len(sm) // 5) else
                   "Cooling is fine")
        st["result"] = {"peak_temp": peak, "avg_temp": sum(temps[-len(last):]) / len(temps[-len(last):]) if temps else None,
                        "clock_start": sum(first) / len(first) if clocks else None,
                        "clock_end": sum(last) / len(last) if clocks else None,
                        "clock_drop": drop, "throttled_s": thr * 2, "seconds": round(time.time() - t0),
                        "verdict": verdict, "note": abort or ("Stopped by you." if st["stopped"] else None)}
        st["running"] = False


# --------------------------------------------------------------------------- #
# Exports: CSV of history, HTML system report (print to PDF from the browser)
# --------------------------------------------------------------------------- #
def export_csv(history, hours):
    path = downloads_dir() / f"PerfMon-history-{time.strftime('%Y%m%d-%H%M')}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", *COLS])
        for r in history.rows(hours):
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r[0])),
                        *["" if v is None else round(v, 2) for v in r[1:]]])
    return path


def export_report(info, snap, summary, health, events, bench):
    e = html.escape
    t = (snap or {}).get("temps") or {}
    gb = lambda b: f"{b / 1024 ** 3:.1f} GB"
    rows = lambda pairs: "".join(f"<tr><th>{e(str(k))}</th><td>{e(str(v))}</td></tr>" for k, v in pairs if v not in (None, ""))
    f1 = lambda v, u="": "–" if v is None else f"{v:.0f}{u}"
    sections = [("This PC", rows([("Computer", info["hostname"]), ("Windows", info["os"]), ("Processor", info["cpu"]),
                                 ("Cores / threads", f"{info['physical_cores']} / {info['logical_cores']}"),
                                 ("Memory", gb(info["ram_total"])), ("PerfMon", info["version"])]))]
    sections.append(("Health score", f"<p class='score'>{health['score']}<small>/100</small></p><ul>"
                     + "".join(f"<li>{e(x['text'])}</li>" for x in health["tips"]) + "</ul>"
                     if health["tips"] else f"<p class='score'>{health['score']}<small>/100</small></p><p>No problems found.</p>"))
    s = summary
    sections.append(("Last 24 hours", rows([("Data covered", f"{s['covered_mins'] // 60} h {s['covered_mins'] % 60} min"),
                                           ("CPU average / peak", f"{f1(s['cpu_avg'], '%')} / {f1(s['cpu_max'], '%')}"),
                                           ("Memory average / peak", f"{f1(s['mem_avg'], '%')} / {f1(s['mem_max'], '%')}"),
                                           ("CPU temperature average / peak", f"{f1(s['cpu_temp_avg'], ' °C')} / {f1(s['cpu_temp_max'], ' °C')}"),
                                           ("Minutes throttled", s["throttle_mins"]),
                                           ("Busiest apps", ", ".join(a["name"] for a in s["apps"][:5]))])))
    parts = "".join(f"<tr><th>{e(p['mount'])}</th><td>{gb(p['total'] - p['used'])} free of {gb(p['total'])}</td></tr>"
                    for p in (snap or {}).get("partitions") or [])
    drives = "".join(f"<tr><th>{e(d['name'])}</th><td>{e(d.get('status') or '–')} · life {f1(d.get('life'), '%')} · "
                     f"{f1(d.get('hours'))} hours on · {f1(d.get('written_gb'))} GB written</td></tr>" for d in t.get("drives") or [])
    sections.append(("Storage", parts + drives))
    b = t.get("battery_hw")
    if b:
        sections.append(("Battery", rows([("Model", b["name"]), ("Wear", f1(b.get("wear"), "%")),
                                          ("Capacity now / new", f"{(b.get('full') or 0) / 1000:.1f} / {(b.get('design') or 0) / 1000:.1f} Wh")])))
    if t.get("gpus"):
        sections.append(("Graphics", rows([(g["name"], "integrated" if g.get("integrated") else "dedicated") for g in t["gpus"]])))
    if bench:
        r = bench[-1]
        sections.append(("Latest benchmark", rows([("Score", r.get("score")), ("Date", time.strftime("%Y-%m-%d", time.localtime(r["t"])))])))
    if events:
        sections.append(("Crashes and shutdowns (30 days)",
                         "".join(f"<tr><th>{time.strftime('%Y-%m-%d %H:%M', time.localtime(x['t']))}</th><td>{e(x['text'])}</td></tr>"
                                 for x in events.get("events", [])[:15]) or "<p>None.</p>"))
    body = "".join(f"<section><h2>{e(h)}</h2>{'<table>' + c + '</table>' if c.startswith('<tr') else c}</section>" for h, c in sections)
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>PerfMon report – {e(info['hostname'])}</title>
<style>body{{font:14px 'Segoe UI',system-ui,sans-serif;color:#111;max-width:860px;margin:32px auto;padding:0 20px}}
h1{{margin:0}}.sub{{color:#666;margin:4px 0 24px}}section{{border:1px solid #ddd;border-radius:10px;padding:14px 18px;margin:0 0 14px;break-inside:avoid}}
h2{{font-size:16px;margin:0 0 10px}}table{{border-collapse:collapse;width:100%}}th{{text-align:left;font-weight:500;color:#555;width:38%;padding:4px 8px 4px 0;vertical-align:top}}
td{{padding:4px 0}}.score{{font-size:40px;font-weight:700;margin:0}}.score small{{font-size:16px;color:#777}}
.print{{position:fixed;top:16px;right:16px;padding:8px 14px;border-radius:8px;border:0;background:#2a6ff0;color:#fff;cursor:pointer}}
@media print{{.print{{display:none}}}}</style></head><body>
<button class="print" onclick="print()">Print / Save as PDF</button>
<h1>PerfMon system report</h1><p class="sub">{e(info['hostname'])} · {time.strftime('%d %B %Y, %H:%M')}</p>{body}</body></html>"""
    path = downloads_dir() / f"PerfMon-report-{time.strftime('%Y%m%d-%H%M')}.html"
    path.write_text(doc, encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# Remote view (read-only, token-protected) and other PCs
# --------------------------------------------------------------------------- #
def lan_ips():
    ips = []
    for name, addrs in psutil.net_if_addrs().items():
        stats = psutil.net_if_stats().get(name)
        if not stats or not stats.isup or name.lower().startswith(("vethernet", "loopback", "bluetooth")):
            continue
        for a in addrs:
            if a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254.")):
                ips.append(a.address)
    return ips


def token_ok(given, expected):
    return bool(given) and bool(expected) and hmac.compare_digest(str(given), str(expected))


def peer_summary(snap, info, health):
    t = (snap or {}).get("temps") or {}
    b = (snap or {}).get("battery")
    return {"host": info["hostname"], "cpu_name": info["cpu"], "version": info["version"],
            "cpu": snap["cpu"] if snap else None, "mem": snap["mem"]["percent"] if snap else None,
            "temp": t.get("cpu"), "battery": b and {"percent": b["percent"], "plugged": b["plugged"]},
            "uptime": snap.get("uptime") if snap else None, "health": health and health["score"],
            "disk": [{"mount": p["mount"], "percent": p["percent"]} for p in (snap or {}).get("partitions") or []][:3]}


def normalize_peer_url(url):
    """Accept the URL shown on the other PC's Settings page: http://IP:PORT/?token=..."""
    u = urllib.parse.urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        return None
    token = urllib.parse.parse_qs(u.query).get("token", [""])[0]
    if not token:
        return None
    return f"{u.scheme}://{u.netloc}/api/peer?token={urllib.parse.quote(token)}", f"{u.scheme}://{u.netloc}/?token={urllib.parse.quote(token)}"


def _peer_num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _peer_str(v, n=120):
    return v[:n] if isinstance(v, str) else None


def clean_peer(d):
    """Keep only the fields the dashboard shows, with the right types. Another PC's reply is
    untrusted: it must not be able to inject markup or replace our own name/url for it."""
    d = d if isinstance(d, dict) else {}
    b = d.get("battery")
    return {
        "host": _peer_str(d.get("host")), "cpu_name": _peer_str(d.get("cpu_name")),
        "version": _peer_str(d.get("version"), 20),
        "cpu": _peer_num(d.get("cpu")), "mem": _peer_num(d.get("mem")), "temp": _peer_num(d.get("temp")),
        "uptime": _peer_num(d.get("uptime")), "health": _peer_num(d.get("health")),
        "battery": {"percent": _peer_num(b.get("percent")), "plugged": b.get("plugged") is True}
        if isinstance(b, dict) and _peer_num(b.get("percent")) is not None else None,
        "disk": [{"mount": _peer_str(x.get("mount"), 40) or "?", "percent": _peer_num(x.get("percent")) or 0}
                 for x in (d.get("disk") if isinstance(d.get("disk"), list) else [])[:3] if isinstance(x, dict)],
    }


def fetch_peer(api_url):
    try:
        with urllib.request.urlopen(api_url, timeout=4) as r:
            return {"ok": True, **clean_peer(json.loads(r.read(256 * 1024).decode("utf-8")))}
    except Exception as e:
        return {"ok": False, "error": e.__class__.__name__}


# --------------------------------------------------------------------------- #
# Internet speed test (Cloudflare's public speed-test endpoints)
# --------------------------------------------------------------------------- #
class SpeedTest:
    """Measures ping, download and upload against speed.cloudflare.com in a background thread.
    About 25 MB down and 10 MB up per run; each phase also stops after a time limit."""
    HOST = "speed.cloudflare.com"
    STREAMS, DOWN_BYTES, UP_BYTES, LIMIT = 4, 6_000_000, 2_500_000, 12.0
    lock = threading.Lock()
    state = {"phase": "idle", "live": 0.0, "progress": 0.0, "error": None, "result": None}
    path = None  # where the last result is kept between launches; set by the server
    on_result = None  # callback(result) — the server stores every result in the history database

    @classmethod
    def load(cls, path):
        cls.path = Path(path)
        try:
            cls.state["result"] = json.loads(cls.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass

    @classmethod
    def running(cls):
        return cls.state["phase"] in ("ping", "download", "upload")

    @classmethod
    def start(cls, auto=False):
        with cls.lock:
            if cls.running():
                return False
            cls.state.update(phase="ping", live=0.0, progress=0.0, error=None, auto=auto)
        threading.Thread(target=cls._run, daemon=True).start()
        return True

    @classmethod
    def _conn(cls):
        import http.client
        return http.client.HTTPSConnection(cls.HOST, timeout=10)

    @classmethod
    def _headers(cls):
        return {"User-Agent": "PerfMon"}

    @classmethod
    def _ping(cls):
        c, rtts = cls._conn(), []
        try:
            for i in range(9):
                t = time.perf_counter()
                c.request("GET", "/__down?bytes=0", headers=cls._headers())
                c.getresponse().read()
                if i:  # the first one includes the TLS handshake
                    rtts.append((time.perf_counter() - t) * 1000)
                cls.state["progress"] = i / 8
        finally:
            c.close()
        jitter = sum(abs(a - b) for a, b in zip(rtts, rtts[1:])) / max(1, len(rtts) - 1)
        return min(rtts), jitter

    @classmethod
    def _transfer(cls, upload):
        """Run STREAMS parallel transfers; returns Mbps. Updates live speed while running."""
        total = cls.STREAMS * (cls.UP_BYTES if upload else cls.DOWN_BYTES)
        moved, errors, lk = [0], [], threading.Lock()
        t0 = time.perf_counter()
        deadline = t0 + cls.LIMIT

        def add(n):
            with lk:
                moved[0] += n
                dt = time.perf_counter() - t0
                cls.state["live"] = moved[0] * 8 / dt / 1e6 if dt > 0.2 else 0.0
                cls.state["progress"] = min(1.0, max(moved[0] / total, (time.perf_counter() - t0) / cls.LIMIT))

        def worker():
            c = cls._conn()
            try:
                if upload:
                    chunk = os.urandom(64 * 1024)
                    c.putrequest("POST", "/__up")
                    for k, v in {**cls._headers(), "Content-Type": "application/octet-stream",
                                 "Content-Length": str(cls.UP_BYTES)}.items():
                        c.putheader(k, v)
                    c.endheaders()
                    sent = 0
                    while sent < cls.UP_BYTES:
                        n = min(len(chunk), cls.UP_BYTES - sent)
                        c.send(chunk[:n])
                        sent += n
                        add(n)
                        if time.perf_counter() > deadline:
                            return  # out of time: what was sent still counts
                    c.getresponse().read()
                else:
                    c.request("GET", f"/__down?bytes={cls.DOWN_BYTES}", headers=cls._headers())
                    r = c.getresponse()
                    while data := r.read(64 * 1024):
                        add(len(data))
                        if time.perf_counter() > deadline:
                            return
            except OSError as e:
                errors.append(e)
            finally:
                c.close()

        ts = [threading.Thread(target=worker, daemon=True) for _ in range(cls.STREAMS)]
        [t.start() for t in ts]
        [t.join(cls.LIMIT + 10) for t in ts]
        dt = time.perf_counter() - t0
        if not moved[0]:
            raise OSError(errors[0] if errors else "no data transferred")
        return moved[0] * 8 / dt / 1e6

    @classmethod
    def _run(cls):
        st = cls.state
        try:
            ping, jitter = cls._ping()
            st.update(phase="download", live=0.0, progress=0.0)
            down = cls._transfer(upload=False)
            st.update(phase="upload", live=0.0, progress=0.0)
            up = cls._transfer(upload=True)
            res = {"t": int(time.time()), "ping": round(ping, 1), "jitter": round(jitter, 1),
                   "down": round(down, 1), "up": round(up, 1), "server": cls.HOST, "auto": st.get("auto", False)}
            st.update(phase="done", live=0.0, progress=1.0, result=res)
            if cls.path:
                try:
                    cls.path.write_text(json.dumps(res), encoding="utf-8")
                except OSError:
                    pass
            if cls.on_result:
                try:
                    cls.on_result(res)
                except Exception:
                    pass
        except Exception as e:  # network down, DNS, TLS, timeouts…
            st.update(phase="error", live=0.0, error=f"Speed test failed: {e}")


# --------------------------------------------------------------------------- #
# Auto troubleshooter ("My PC is slow")
# --------------------------------------------------------------------------- #
def _gb(n):
    return f"{n / 1024 ** 3:.1f} GB"


def troubleshoot(snap, startup=None, plans=None, summary=None):
    """Runs every "why is my PC slow?" check against the live sample and returns one result
    per check, worst first. Each result: id, title, status (bad/warn/ok/skip), detail and an
    optional fix the page can offer: {"kind": "kill", "pid", "name"} or {"kind": "page", "page"}."""
    snap = snap or {}
    out = []

    def add(cid, title, status, detail, fix=None):
        out.append({"id": cid, "title": title, "status": status, "detail": detail, "fix": fix})

    def kill(p):
        return {"kind": "kill", "pid": p["pid"], "name": p["name"], "label": f"End {p['name']}"} if p.get("pid") else None

    procs = [p for p in snap.get("procs_cpu") or [] if "idle" not in (p.get("name") or "").lower()]
    cpu = snap.get("cpu")
    if cpu is None:
        add("cpu", "Processor load", "skip", "No live reading yet.")
    else:
        top = procs[0] if procs else None
        if cpu >= 85 and top and top.get("cpu", 0) >= 25:
            add("cpu", "Processor load", "bad", f"CPU is at {cpu:.0f}%. {top['name']} alone uses {top['cpu']:.0f}%.", kill(top))
        elif cpu >= 85:
            add("cpu", "Processor load", "bad", f"CPU is at {cpu:.0f}% with many apps sharing it. Close apps you aren't using.")
        elif cpu >= 60:
            add("cpu", "Processor load", "warn", f"CPU is fairly busy at {cpu:.0f}%." +
                (f" The busiest app is {top['name']} ({top['cpu']:.0f}%)." if top else ""), kill(top) if top and top.get("cpu", 0) >= 25 else None)
        else:
            add("cpu", "Processor load", "ok", f"CPU is at {cpu:.0f}%, which is fine.")

    mem = (snap.get("mem") or {}).get("percent")
    topm = (snap.get("procs_mem") or [None])[0]
    if mem is None:
        add("mem", "Memory (RAM)", "skip", "No live reading yet.")
    elif mem >= 90:
        add("mem", "Memory (RAM)", "bad", f"Memory is {mem:.0f}% full, so Windows has to use the much slower disk." +
            (f" {topm['name']} uses the most ({_gb(topm['mem'])})." if topm else ""), kill(topm) if topm else None)
    elif mem >= 80:
        add("mem", "Memory (RAM)", "warn", f"Memory is {mem:.0f}% full." +
            (f" {topm['name']} uses the most ({_gb(topm['mem'])})." if topm else ""), kill(topm) if topm else None)
    else:
        add("mem", "Memory (RAM)", "ok", f"Memory is {mem:.0f}% full, which leaves enough room.")

    t = snap.get("temps") or {}
    thr = (snap.get("throttle") or {}).get("active")
    ct = t.get("cpu")
    if thr:
        add("heat", "Heat and throttling", "bad", "The CPU is slowing itself down (throttling), usually because of heat or a "
            "power limit. Plug in the charger and make sure the vents aren't blocked.", {"kind": "page", "page": "thermals", "label": "Open Thermals"})
    elif ct is not None and ct >= 90:
        add("heat", "Heat and throttling", "bad", f"The CPU is at {ct:.0f} °C. Clean the vents and use the laptop on a hard surface.",
            {"kind": "page", "page": "thermals", "label": "Open Thermals"})
    elif ct is not None and ct >= 80:
        add("heat", "Heat and throttling", "warn", f"The CPU is warm at {ct:.0f} °C.", {"kind": "page", "page": "thermals", "label": "Open Thermals"})
    elif ct is None:
        add("heat", "Heat and throttling", "skip", "Temperatures aren't available. No throttling seen.")
    else:
        add("heat", "Heat and throttling", "ok", f"The CPU is at {ct:.0f} °C and isn't throttling.")

    sysd = next(iter(snap.get("partitions") or []), None)
    if not sysd:
        add("disk", "Free disk space", "skip", "No drive information yet.")
    else:
        free = sysd["total"] - sysd["used"]
        name = sysd["mount"].rstrip("\\")
        fix = {"kind": "page", "page": "tools", "label": "Open Cleanup"}
        if sysd["percent"] >= 95 or free < 5 * 1024 ** 3:
            add("disk", "Free disk space", "bad", f"Drive {name} has only {_gb(free)} free. Windows slows down when the system drive is full.", fix)
        elif sysd["percent"] >= 85 or free < 15 * 1024 ** 3:
            add("disk", "Free disk space", "warn", f"Drive {name} has {_gb(free)} free. Cleaning up soon will help.", fix)
        else:
            add("disk", "Free disk space", "ok", f"Drive {name} has {_gb(free)} free.")

    io = next(iter(snap.get("procs_io") or []), None)
    rate = (io.get("io_r", 0) + io.get("io_w", 0)) if io else 0
    if rate >= 50e6:
        add("io", "Disk activity", "warn", f"{io['name']} is reading and writing {rate / 1e6:.0f} MB/s, which can make other apps slow to open.", kill(io))
    else:
        add("io", "Disk activity", "ok", "No app is keeping the disk busy.")

    if startup is None:
        add("startup", "Startup apps", "skip", "Startup apps can't be read here.")
    else:
        on = [s for s in startup if s.get("enabled")]
        heavy = sorted((s for s in on if (s.get("mem") or 0) >= 200 * 1024 ** 2), key=lambda s: -s["mem"])
        fix = {"kind": "page", "page": "startup", "label": "Open Startup apps"}
        if len(on) >= 15 or len(heavy) >= 3:
            add("startup", "Startup apps", "warn", f"{len(on)} apps start with Windows" +
                (f"; the heaviest are {', '.join(s['name'] for s in heavy[:3])}." if heavy else ".") +
                " Turning off the ones you don't need makes start-up and the whole PC faster.", fix)
        else:
            add("startup", "Startup apps", "ok", f"{len(on)} apps start with Windows, which is reasonable.", fix if on else None)

    up = snap.get("uptime")
    if up is None:
        add("uptime", "Time since restart", "skip", "Unknown.")
    elif up >= 7 * 86400:
        add("uptime", "Time since restart", "warn", f"The PC hasn't restarted for {up / 86400:.0f} days. A restart clears "
            "leftover memory use and finishes Windows updates.")
    else:
        add("uptime", "Time since restart", "ok", f"Restarted {up / 86400:.1f} days ago." if up >= 86400 else
            f"Restarted {up / 3600:.0f} hours ago.")

    if plans:
        act = next((p for p in plans if p.get("active")), None)
        if act and re.search(r"saver|saving", act["name"], re.I):
            add("power", "Power plan", "warn", f"The power plan is \"{act['name']}\", which keeps the CPU slow on purpose.",
                {"kind": "page", "page": "tools", "label": "Change power plan"})
        elif act:
            add("power", "Power plan", "ok", f"The power plan is \"{act['name']}\".")

    if summary and summary.get("samples"):
        if (summary.get("mem_full_mins") or 0) >= 60:
            add("trend", "Last 24 hours", "warn", f"Memory was over 90% for {summary['mem_full_mins']} minutes today. "
                "More RAM or fewer open apps would help.", {"kind": "page", "page": "history", "label": "Open History"})
        else:
            add("trend", "Last 24 hours", "ok", "No long stretches of full memory in the last 24 hours.")

    rank = {"bad": 0, "warn": 1, "ok": 2, "skip": 3}
    out.sort(key=lambda r: rank[r["status"]])
    bad = sum(r["status"] == "bad" for r in out)
    warn = sum(r["status"] == "warn" for r in out)
    verdict = (f"Found {bad} problem{'s' * (bad != 1)} slowing your PC" if bad else
               f"Nothing serious, {warn} thing{'s' * (warn != 1)} worth a look" if warn else "Your PC looks healthy")
    return {"verdict": verdict, "bad": bad, "warn": warn, "checks": out, "time": time.time()}


# --------------------------------------------------------------------------- #
# Weekly health report
# --------------------------------------------------------------------------- #
def weekly_data(history, health=None, events_info=None, now=None):
    """Last 7 days against the 7 before them (when history goes back that far)."""
    now = time.time() if now is None else now
    this, prev = history.summary(168, now), history.summary(168, now - 168 * 3600)
    crashes = [e for e in (events_info or {}).get("events", []) if e["kind"] in ("bsod", "unexpected")
               and e["t"] >= now - 7 * 86400]
    alerts = [e for e in this["events"] if e["kind"] == "alert"]
    spikes = [s for s in history.spikes(168) if s["start"] <= now]
    return {"now": now, "this": this, "prev": prev if prev["samples"] else None,
            "days": history.daily(7, now), "health": health, "crashes": crashes,
            "alerts": len(alerts), "spikes": spikes[:8]}


def _trend(cur, old, lower_is_better=True, unit="%"):
    if cur is None:
        return "–"
    s = f"{cur:.0f}{unit}"
    if old is None:
        return s
    d = cur - old
    if abs(d) < 1:
        return s + " (same as last week)"
    better = (d < 0) == lower_is_better
    return s + f" ({'▼' if d < 0 else '▲'} {abs(d):.0f}{unit} vs last week, {'better' if better else 'worse'})"


def weekly_report_html(data, hostname):
    e = html.escape
    t, p = data["this"], data["prev"] or {}
    f1 = lambda v, u="": "–" if v is None else f"{v:.0f}{u}"
    hm = lambda m: f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"
    rows = lambda pairs: "".join(f"<tr><th>{e(str(k))}</th><td>{e(str(v))}</td></tr>" for k, v in pairs)
    secs = []
    if data["health"]:
        h = data["health"]
        secs.append(("Health score today", f"<p class='score'>{h['score']}<small>/100</small></p>" +
                     ("<ul>" + "".join(f"<li>{e(x['text'])}</li>" for x in h["tips"]) + "</ul>" if h["tips"] else "<p>No problems found.</p>")))
    if not t["samples"]:
        secs.append(("This week", "<p>No history saved yet. Keep PerfMon running and check again in a few days.</p>"))
    else:
        secs.append(("This week at a glance", "<table>" + rows([
            ("PerfMon was watching for", hm(t["covered_mins"])),
            ("Average CPU", _trend(t["cpu_avg"], p.get("cpu_avg"))),
            ("Average memory", _trend(t["mem_avg"], p.get("mem_avg"))),
            ("Hottest CPU", _trend(t["cpu_temp_max"], p.get("cpu_temp_max"), unit=" °C")),
            ("Time with CPU over 90%", hm(t["cpu_busy_mins"])),
            ("Time with memory over 90%", hm(t["mem_full_mins"])),
            ("Time throttled", hm(t["throttle_mins"])),
            ("Alerts", data["alerts"]),
            ("Crashes or unexpected shutdowns", len(data["crashes"])),
        ]) + "</table>"))
        bar = lambda v, c: f"<span class='bar' style='width:{max(0, min(100, v or 0)):.0f}%;background:{c}'></span>"
        days = "".join(f"<tr><th>{time.strftime('%a %d %b', time.strptime(d['day'], '%Y-%m-%d'))}</th>"
                       f"<td>{bar(d['cpu_avg'], '#e8733a')} CPU {f1(d['cpu_avg'], '%')} avg, {f1(d['cpu_max'], '%')} peak</td>"
                       f"<td>{bar(d['mem_avg'], '#3a7be8')} Memory {f1(d['mem_avg'], '%')}</td>"
                       f"<td>{f1(d['cpu_temp_max'], ' °C')}</td></tr>" for d in data["days"])
        secs.append(("Day by day", "<table class='days'><tr><th></th><th>CPU</th><th>Memory</th><th>Hottest</th></tr>" + days + "</table>"))
        secs.append(("Hungriest apps", "<table>" + rows([(a["name"], f"{a['cpu']:.1f}% CPU on average, up to {a['mem'] / 1024 ** 3:.1f} GB")
                                                         for a in t["apps"][:6]]) + "</table>" if t["apps"] else "<p>–</p>"))
        if data["spikes"]:
            secs.append(("Busiest moments", "<table>" + rows([
                (time.strftime("%a %H:%M", time.localtime(s["start"])),
                 f"{'CPU ' + f1(s['cpu_max'], '%') if s['kind'] == 'cpu' else 'Memory ' + f1(s['mem_max'], '%')} for {hm(max(1, round(s['secs'] / 60)))}"
                 + (f" · {', '.join(a['name'] for a in s['apps'][:3])}" if s["apps"] else "")) for s in data["spikes"]]) + "</table>"))
    if data["crashes"]:
        secs.append(("Crashes", "<table>" + rows([(time.strftime("%a %d %b %H:%M", time.localtime(c["t"])), c["text"])
                                                  for c in data["crashes"][:10]]) + "</table>"))
    body = "".join(f"<section><h2>{e(h)}</h2>{c}</section>" for h, c in secs)
    start = time.strftime("%d %b", time.localtime(data["now"] - 7 * 86400))
    end = time.strftime("%d %b %Y", time.localtime(data["now"]))
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>PerfMon weekly report – {e(hostname)}</title>
<style>body{{font:14px 'Segoe UI',system-ui,sans-serif;color:#111;max-width:900px;margin:32px auto;padding:0 20px}}
h1{{margin:0}}.sub{{color:#666;margin:4px 0 24px}}section{{border:1px solid #ddd;border-radius:10px;padding:14px 18px;margin:0 0 14px;break-inside:avoid}}
h2{{font-size:16px;margin:0 0 10px}}table{{border-collapse:collapse;width:100%}}th{{text-align:left;font-weight:500;color:#555;padding:4px 8px 4px 0;vertical-align:top}}
td{{padding:4px 8px 4px 0}}.score{{font-size:40px;font-weight:700;margin:0}}.score small{{font-size:16px;color:#777}}
.bar{{display:block;height:6px;border-radius:3px;margin-bottom:3px;min-width:2px}}
.print{{position:fixed;top:16px;right:16px;padding:8px 14px;border-radius:8px;border:0;background:#2a6ff0;color:#fff;cursor:pointer}}
@media print{{.print{{display:none}}}}</style></head><body>
<button class="print" onclick="print()">Print / Save as PDF</button>
<h1>PerfMon weekly report</h1><p class="sub">{e(hostname)} · {start} – {end}</p>{body}</body></html>"""
    path = downloads_dir() / f"PerfMon-weekly-{time.strftime('%Y%m%d', time.localtime(data['now']))}.html"
    path.write_text(doc, encoding="utf-8")
    return path



# --------------------------------------------------------------------------- #
# Game mode: notice a full-screen game, measure its FPS with PresentMon (MIT, Intel)
# --------------------------------------------------------------------------- #
NOT_GAMES = {"explorer.exe", "perfmon.exe", "python.exe", "pythonw.exe", "chrome.exe", "msedge.exe", "firefox.exe",
             "brave.exe", "opera.exe", "vlc.exe", "mpc-hc64.exe", "wmplayer.exe", "powerpnt.exe", "applicationframehost.exe",
             "searchhost.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe", "lockapp.exe", "textinputhost.exe",
             "msedgewebview2.exe", "zoom.exe", "teams.exe", "ms-teams.exe", "obs64.exe", "code.exe"}


def fullscreen_app():
    """(pid, exe name) of the app filling the whole screen in the foreground, or None."""
    if os.name != "nt":
        return None
    from ctypes import wintypes as wt
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    if not hwnd or hwnd in (u.GetDesktopWindow(), u.GetShellWindow()):
        return None
    r = wt.RECT()
    if not u.GetWindowRect(hwnd, ctypes.byref(r)):
        return None

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
    mi = MONITORINFO(ctypes.sizeof(MONITORINFO))
    if not u.GetMonitorInfoW(u.MonitorFromWindow(hwnd, 2), ctypes.byref(mi)):
        return None
    m = mi.rcMonitor
    if (r.left, r.top, r.right, r.bottom) != (m.left, m.top, m.right, m.bottom):
        return None
    pid = wt.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        name = psutil.Process(pid.value).name()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return None
    return None if name.lower() in NOT_GAMES else (pid.value, name)


class FpsMeter:
    """Turns PresentMon's CSV lines into frames per second and the 1% low, over the last 2 seconds."""

    def __init__(self, window=2.0):
        self.window, self.col, self.frames = window, None, deque()

    def feed(self, line, now=None):
        cells = line.strip().split(",")
        if self.col is None:
            for name in ("MsBetweenPresents", "FrameTime", "msBetweenPresents"):
                if name in cells:
                    self.col = cells.index(name)
                    return
            return
        try:
            ms = float(cells[self.col])
        except (IndexError, ValueError):
            return
        if ms <= 0:
            return
        now = time.monotonic() if now is None else now
        self.frames.append((now, ms))
        while self.frames and now - self.frames[0][0] > self.window:
            self.frames.popleft()

    def stats(self, now=None):
        now = time.monotonic() if now is None else now
        fr = [ms for t, ms in self.frames if now - t <= self.window]
        if len(fr) < 2:
            return {"fps": None, "low1": None}
        worst = sorted(fr, reverse=True)[:max(1, len(fr) // 100)]
        return {"fps": round(1000 / (sum(fr) / len(fr)), 1), "low1": round(1000 / (sum(worst) / len(worst)), 1)}


class GameMode:
    state = {"name": None, "pid": None, "fps": None, "low1": None, "fps_ok": None, "since": None}
    _proc = None
    _meter = None
    exe = None   # PresentMon.exe, set by the server when it is bundled

    @classmethod
    def start(cls, pid, name):
        cls.stop()
        cls.state = {"name": name, "pid": pid, "fps": None, "low1": None, "fps_ok": None, "since": time.time()}
        if not cls.exe or not os.path.exists(cls.exe):
            cls.state["fps_ok"] = False
            return
        cls._meter = FpsMeter()
        try:
            cls._proc = subprocess.Popen(
                [cls.exe, "--process_id", str(pid), "--output_stdout", "--no_console_stats", "--v1_metrics",
                 "--session_name", "PerfMonFPS", "--stop_existing_session", "--terminate_on_proc_exit"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, creationflags=NO_WINDOW)
        except OSError:
            cls.state["fps_ok"] = False
            return
        threading.Thread(target=cls._read, args=(cls._proc, cls._meter), daemon=True).start()

    @classmethod
    def _read(cls, proc, meter):
        for line in proc.stdout:
            meter.feed(line)
            if meter.frames:
                cls.state.update(meter.stats(), fps_ok=True)
        if cls._proc is proc and not meter.frames:
            cls.state["fps_ok"] = False   # PresentMon needs administrator rights (or Performance Log Users)

    @classmethod
    def tick(cls):
        if cls._meter is not None and cls.state["fps_ok"]:
            cls.state.update(cls._meter.stats())

    @classmethod
    def stop(cls):
        p, cls._proc, cls._meter = cls._proc, None, None
        if p is not None:
            try:
                p.kill()
            except OSError:
                pass
        cls.state = {"name": None, "pid": None, "fps": None, "low1": None, "fps_ok": None, "since": None}


# --------------------------------------------------------------------------- #
# Finding other PCs: an agent announces itself on the local network (UDP broadcast). The
# announcement carries no secret; adding the PC still needs the link with its token.
# --------------------------------------------------------------------------- #
DISCOVERY_PORT = 8767


def beacon_payload(name, port, version):
    return json.dumps({"perfmon": 1, "name": str(name)[:60], "port": int(port), "version": str(version)[:20]}).encode()


def parse_beacon(data, ip):
    try:
        d = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(d, dict) or d.get("perfmon") != 1 or not isinstance(d.get("port"), int) \
            or not 1 <= d["port"] <= 65535:
        return None
    name = re.sub(r"[^\w .\-]", "", str(d.get("name", "")))[:60] or ip
    return {"ip": ip, "name": name, "port": d["port"], "version": re.sub(r"[^\w.\-]", "", str(d.get("version", "")))[:20],
            "url": f"http://{ip}:{d['port']}/", "seen": time.time()}


class Discovery:
    found = {}
    _listening = False

    @classmethod
    def listen(cls):
        if cls._listening:
            return
        cls._listening = True

        def run():
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind(("", DISCOVERY_PORT))
            except OSError:
                cls._listening = False
                return
            while True:
                try:
                    data, (ip, _) = s.recvfrom(2048)
                except OSError:
                    continue
                b = parse_beacon(data, ip)
                if b and ip not in lan_ips():
                    cls.found[ip] = b

        threading.Thread(target=run, daemon=True, name="discovery").start()

    @classmethod
    def list(cls):
        now = time.time()
        return sorted((b for b in cls.found.values() if now - b["seen"] < 120), key=lambda b: b["name"].lower())

    @staticmethod
    def announce(payload):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.sendto(payload, ("255.255.255.255", DISCOVERY_PORT))
            s.close()
        except OSError:
            pass
# Internet data allowance
# --------------------------------------------------------------------------- #
def cap_period_start(day, now=None):
    """Start (local midnight) of the current billing month that resets on `day`."""
    lt = time.localtime(time.time() if now is None else now)
    y, m = lt.tm_year, lt.tm_mon
    if lt.tm_mday < day:
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return time.mktime((y, m, day, 0, 0, 0, 0, 0, -1))


def data_cap_status(history, cap, now=None):
    now = time.time() if now is None else now
    start = cap_period_start(cap.get("day", 1), now)
    use = history.data_usage(start, now)
    used = use["rx"] + use["tx"]
    gb = cap.get("gb") or 0
    return {**use, "used": used, "cap_gb": gb, "day": cap.get("day", 1),
            "pct": used / (gb * 1e9) * 100 if gb else None}


# --------------------------------------------------------------------------- #
# Disk health from Windows' own reliability counters (works for SATA and NVMe, HDD and SSD)
# --------------------------------------------------------------------------- #
_DISK_PS = (
    "Get-PhysicalDisk | ForEach-Object { $r = $_ | Get-StorageReliabilityCounter -ErrorAction SilentlyContinue; "
    "[pscustomobject]@{name=$_.FriendlyName; media=[string]$_.MediaType; health=[string]$_.HealthStatus; "
    "status=([string[]]$_.OperationalStatus -join ', '); size=$_.Size; wear=$r.Wear; temp=$r.Temperature; "
    "temp_max=$r.TemperatureMax; read_err=$r.ReadErrorsUncorrected; write_err=$r.WriteErrorsUncorrected; "
    "hours=$r.PowerOnHours; starts=$r.StartStopCycleCount} } | ConvertTo-Json -Compress")
_DISK_CACHE = {"t": 0, "data": None}


def disk_reliability(max_age=1800):
    if time.time() - _DISK_CACHE["t"] < max_age and _DISK_CACHE["data"] is not None:
        return _DISK_CACHE["data"]
    try:
        raw = json.loads(powershell(_DISK_PS, 40) or "[]")
    except (ValueError, OSError):
        raw = []
    disks = [raw] if isinstance(raw, dict) else raw if isinstance(raw, list) else []
    out = [{**d, "warnings": disk_warnings(d)} for d in disks if isinstance(d, dict)]
    _DISK_CACHE.update(t=time.time(), data=out)
    return out


def disk_warnings(d):
    """Early signs that a drive may fail, most serious first, as (level, text)."""
    w = []
    health = (d.get("health") or "").lower()
    if health in ("unhealthy", "2"):
        w.append(("crit", "Windows reports this drive as unhealthy. Back up your files now and plan to replace it."))
    elif health in ("warning", "1"):
        w.append(("warn", "Windows reports a warning for this drive. Back up important files."))
    if "predictive failure" in (d.get("status") or "").lower():
        w.append(("crit", "The drive predicts it will fail soon. Back up your files now."))
    errs = (d.get("read_err") or 0) + (d.get("write_err") or 0)
    if errs:
        w.append(("crit" if errs >= 10 else "warn", f"{errs} read/write errors couldn't be corrected. This often comes before a failure."))
    wear = d.get("wear")
    if wear is not None and wear >= 90:
        w.append(("crit", f"The SSD has used {wear}% of its rated life."))
    elif wear is not None and wear >= 70:
        w.append(("warn", f"The SSD has used {wear}% of its rated life. Plan a replacement in time."))
    if d.get("temp_max") and d["temp_max"] >= 70:
        w.append(("warn", f"The drive has reached {d['temp_max']} °C. Heat shortens a drive's life."))
    return w


# --------------------------------------------------------------------------- #
# Drivers and Windows Update (read-only check; installing stays with Windows Update)
# --------------------------------------------------------------------------- #
_DRIVER_PS = (
    "Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DriverDate -and $_.DeviceName -and "
    "$_.DeviceClass -in 'DISPLAY','NET','MEDIA','BLUETOOTH','HDC','SCSIADAPTER','SYSTEM','USB','CAMERA','IMAGE' "
    "-and $_.DriverProviderName -ne 'Microsoft' } | ForEach-Object { [pscustomobject]@{name=$_.DeviceName; "
    "cls=$_.DeviceClass; version=$_.DriverVersion; maker=$_.DriverProviderName; "
    "date=$_.DriverDate.ToString('yyyy-MM-dd')} } | ConvertTo-Json -Compress")
_WU_PS = (
    "$o=[ordered]@{}; try { $s=(New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher(); "
    "$r=$s.Search('IsInstalled=0 and IsHidden=0'); $o.pending=@($r.Updates | ForEach-Object { [pscustomobject]@{"
    "title=$_.Title; severity=[string]$_.MsrcSeverity; downloaded=$_.IsDownloaded; "
    "driver=($_.Type -eq 2)} }) } catch { $o.error=$_.Exception.Message }; "
    "$h=Get-HotFix -ErrorAction SilentlyContinue | Where-Object InstalledOn | Sort-Object InstalledOn -Descending | "
    "Select-Object -First 1; if ($h) { $o.last_installed=$h.InstalledOn.ToString('yyyy-MM-dd') }; "
    "$o.reboot=Test-Path 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\WindowsUpdate\\Auto Update\\RebootRequired'; "
    "$o | ConvertTo-Json -Compress -Depth 4")


def summarize_updates(drivers, wu, now=None):
    """Old drivers (3+ years) and Windows Update state, with plain-language findings."""
    now = time.time() if now is None else now
    old = []
    seen = set()
    for d in drivers or []:
        try:
            age = (now - time.mktime(time.strptime(d["date"], "%Y-%m-%d"))) / 86400 / 365.25
        except (KeyError, TypeError, ValueError):
            continue
        key = (d.get("name"), d.get("version"))
        if age >= 3 and key not in seen:
            seen.add(key)
            old.append({**d, "years": round(age, 1)})
    old.sort(key=lambda d: -d["years"])
    wu = wu or {}
    pending = wu.get("pending") or []
    if isinstance(pending, dict):
        pending = [pending]
    findings = []
    important = [u for u in pending if (u.get("severity") or "").lower() in ("critical", "important")]
    if important:
        findings.append(("crit", f"{len(important)} important security update(s) are waiting. Install them from Windows Update."))
    elif pending:
        findings.append(("warn", f"{len(pending)} update(s) are waiting in Windows Update."))
    if wu.get("reboot"):
        findings.append(("warn", "Windows needs a restart to finish installing updates."))
    if wu.get("last_installed"):
        try:
            days = (now - time.mktime(time.strptime(wu["last_installed"], "%Y-%m-%d"))) / 86400
            if days > 60:
                findings.append(("warn", f"The last update was installed {days:.0f} days ago."))
        except ValueError:
            pass
    if old:
        findings.append(("warn", f"{len(old)} driver(s) are 3 or more years old. Check the PC or device maker's website for newer ones."))
    if wu.get("error"):
        findings.append(("info", "Windows Update couldn't be checked: " + str(wu["error"])[:200]))
    if not findings:
        findings.append(("ok", "Windows and your drivers look up to date."))
    return {"old_drivers": old[:30], "pending": pending[:30], "reboot": bool(wu.get("reboot")),
            "last_installed": wu.get("last_installed"), "findings": [{"level": a, "text": b} for a, b in findings]}


class UpdateCheck:
    """Runs the (slow, online) Windows Update search in the background."""
    state = {"running": False, "result": None, "done_at": None}
    lock = threading.Lock()

    @classmethod
    def start(cls):
        with cls.lock:
            if cls.state["running"]:
                return False
            cls.state = {"running": True, "result": cls.state.get("result"), "done_at": cls.state.get("done_at")}
        threading.Thread(target=cls._run, daemon=True).start()
        return True

    @classmethod
    def _run(cls):
        try:
            try:
                drivers = json.loads(powershell(_DRIVER_PS, 90) or "[]")
            except ValueError:
                drivers = []
            try:
                wu = json.loads(powershell(_WU_PS, 180) or "{}")
            except ValueError:
                wu = {"error": "no answer"}
            cls.state["result"] = summarize_updates([drivers] if isinstance(drivers, dict) else drivers, wu)
        finally:
            cls.state["running"] = False
            cls.state["done_at"] = time.time()
