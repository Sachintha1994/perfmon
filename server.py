"""
PerfMon - live laptop performance dashboard.

Run:  python server.py            (opens a desktop window)
      python server.py --browser  (opens in the default browser instead)
"""
import hashlib
import hmac
import json
import secrets
import select
import multiprocessing as mp
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import ctypes
import re
import urllib.parse
import urllib.request
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

import assistant
import features
import titlebar

APP_NAME = "PerfMon"
MAIN_TITLE = f"{APP_NAME} — Performance Monitor"
APP_VERSION = "2.0.0"
HOST, PORT = "127.0.0.1", 8765
INTERVAL = 1.0          # seconds between samples
HISTORY = 300           # samples kept for the graphs (5 minutes)
# When frozen by PyInstaller, bundled files live under sys._MEIPASS.
BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
STATIC = BASE / "static"
DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME
BENCH_FILE = DATA_DIR / "benchmarks.json"
# LibreHardwareMonitor's "Remote Web Server" (Options -> Remote Web Server -> Run)
LHM_URL = os.environ.get("PERFMON_LHM_URL", "http://127.0.0.1:8085/data.json")


# --------------------------------------------------------------------------- #
# Temperatures (via LibreHardwareMonitor)
# --------------------------------------------------------------------------- #
# Windows has no standard non-admin API for CPU temperature, so PerfMon reads
# the JSON published by LibreHardwareMonitor's local web server.
_SKIP_TEMP = ("distance to tjmax", "warning temperature", "critical temperature",
              "thermal sensor limit")
_KIND_BY_ICON = {"cpu": "cpu", "nvidia": "gpu", "ati": "gpu", "amd": "gpu", "intel": "gpu",
                 "hdd": "disk", "mainboard": "board", "battery": "battery", "ram": "ram"}


def _parse_temp(v):
    """'65.0 °C' -> 65.0 ; converts °F to °C if LHM is set to Fahrenheit."""
    try:
        num = float(v.split()[0].replace(",", "."))
    except (ValueError, IndexError, AttributeError):
        return None
    return round((num - 32) * 5 / 9, 1) if v.rstrip().endswith("F") else num


# Installed layout: <app>\PerfMon.exe + <app>\LibreHardwareMonitor\ ; from source: vendor\
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent / "vendor"
BUNDLED_LHM = APP_DIR / "LibreHardwareMonitor" / "LibreHardwareMonitor.exe"
SENSOR_TASK = r"\PerfMon\Sensors"  # created by the installer; runs LHM elevated without a UAC prompt
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find_lhm_exe():
    cands = [str(BUNDLED_LHM), shutil.which("LibreHardwareMonitor")]
    la = Path(os.environ.get("LOCALAPPDATA", ""))
    cands += [str(p) for p in (la / "Microsoft" / "WinGet" / "Packages").glob(
        "LibreHardwareMonitor*/LibreHardwareMonitor.exe")]
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), str(la / "Programs")):
        if base:
            cands.append(str(Path(base) / "LibreHardwareMonitor" / "LibreHardwareMonitor.exe"))
    return next((c for c in cands if c and Path(c).is_file()), None)


def lhm_running():
    return any((p.info["name"] or "").lower() == "librehardwaremonitor.exe"
               for p in psutil.process_iter(["name"]))


def sensor_task_exists():
    try:
        return subprocess.run(["schtasks", "/Query", "/TN", SENSOR_TASK], capture_output=True,
                              creationflags=_NO_WINDOW, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def start_lhm(allow_uac=True):
    """Start LibreHardwareMonitor: via the installer's scheduled task (no prompt) if present,
    otherwise directly (its manifest triggers a UAC prompt). Returns how it was started."""
    try:
        if subprocess.run(["schtasks", "/Run", "/TN", SENSOR_TASK], capture_output=True,
                          creationflags=_NO_WINDOW, timeout=10).returncode == 0:
            return "task"
    except (OSError, subprocess.SubprocessError):
        pass
    exe = find_lhm_exe()
    if exe and allow_uac:
        os.startfile(exe)
        return "direct"
    return None


def autostart_sensors():
    """On launch: if temperatures aren't available yet, quietly start the bundled sensor task."""
    time.sleep(2.5)
    if sampler and not sampler.thermals.ok and not lhm_running():
        start_lhm(allow_uac=False)


class Thermals:
    """Polls LibreHardwareMonitor; falls back to NVIDIA GPU temp if that's all there is."""

    # LHM can answer slowly when the PC is under heavy CPU/memory load. Poll it on its own
    # thread (so the sampler never stalls) and keep the last good reading for a grace period,
    # so one slow reply doesn't make the dashboard think temperatures are unavailable.
    TIMEOUT = 3.0
    GRACE = 20.0

    def __init__(self):
        self.ok = False
        self._data = None
        self._at = 0.0
        threading.Thread(target=self._poll, daemon=True, name="lhm-poll").start()

    def _fetch(self):
        with urllib.request.urlopen(LHM_URL, timeout=self.TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    def _poll(self):
        while True:
            try:
                self._data, self._at = self._fetch(), time.monotonic()
                time.sleep(1)
            except Exception:
                time.sleep(1 if self.ok else 5)  # back off while LHM is absent

    def read(self, gpu=None):
        fresh = self._data is not None and time.monotonic() - self._at < self.GRACE
        self.ok = fresh
        data = self._data if fresh else None
        if data is None:
            res = {"source": "none", "sensors": [], "cpu": None, "gpu": None, "disk": None,
                   "gpus": [], "power": None, "battery_hw": None, "drives": [],
                   "cpu_clock": None, "tjmax_dist": None, "fans": [], "voltages": []}
            if gpu and gpu.get("temp") is not None:
                res.update(source="nvidia", gpu=gpu["temp"], sensors=[{
                    "id": "nvidia/0", "hw": gpu["name"], "kind": "gpu", "name": "GPU Core",
                    "value": gpu["temp"], "max": None}])
            if gpu:
                res["gpus"] = [{"name": gpu["name"], "load": gpu["util"], "integrated": False,
                                "temp": gpu.get("temp"), "clock": None, "mem_clock": None,
                                "power": None, "fan": None, "mem_used": gpu["mem_used"],
                                "mem_total": gpu["mem_total"], "mem_shared": False}]
            return res

        sensors, limits = [], {}

        def walk(node, hw=None, kind=None):
            if node.get("HardwareId"):
                hw = node.get("Text")
                icon = (node.get("ImageURL") or "").rsplit("/", 1)[-1].split(".")[0].lower()
                kind = _KIND_BY_ICON.get(icon, "other")
            if node.get("Type") == "Temperature":
                name = node.get("Text") or "?"
                val = _parse_temp(node.get("Value"))
                low = name.lower()
                if any(k in low for k in ("warning temperature", "critical temperature")):
                    limits.setdefault(hw, {})["warn" if "warning" in low else "crit"] = val
                elif val is not None and not any(k in low for k in _SKIP_TEMP) and val > 0:
                    sensors.append({"id": node.get("SensorId"), "hw": hw, "kind": kind,
                                    "name": name, "value": val,
                                    "max": _parse_temp(node.get("Max"))})
            for c in node.get("Children", []):
                walk(c, hw, kind)

        walk(data)
        for s in sensors:
            if s["hw"] in limits:
                s["limits"] = limits[s["hw"]]

        def pick(kind, *prefer):
            group = [s for s in sensors if s["kind"] == kind]
            for want in prefer:
                for s in group:
                    if s["name"].lower() == want:
                        return s["value"]
            return max((s["value"] for s in group), default=None)

        return {"source": "lhm", "sensors": sensors,
                "cpu": pick("cpu", "cpu package", "core max", "core average", "cpu cores"),
                "gpu": pick("gpu", "gpu core", "gpu hot spot"),
                "disk": pick("disk", "composite temperature", "temperature"),
                **hardware_details(data)}


# --------------------------------------------------------------------------- #
# GPU, power, battery and drive health (also from LibreHardwareMonitor)
# --------------------------------------------------------------------------- #
def _num(v):
    """'12.5 W' / '1,054.2 MB' / 'NaN %' -> float or None."""
    try:
        x = float(str(v).split()[0].replace(",", ""))
    except (ValueError, IndexError):
        return None
    return None if x != x else x  # NaN


def _timespan(v):
    """'1:45:49' -> seconds."""
    try:
        parts = [int(p) for p in str(v).split(":")]
    except ValueError:
        return None
    secs = 0
    for p in parts:
        secs = secs * 60 + p
    return secs or None


def hardware_details(data):
    """Group LHM sensors by hardware, then pull out GPUs, power draw, battery wear and SSD health."""
    hws = []

    def walk(node, cur=None):
        if node.get("HardwareId"):
            icon = (node.get("ImageURL") or "").rsplit("/", 1)[-1].split(".")[0].lower()
            cur = {"name": node.get("Text"), "kind": _KIND_BY_ICON.get(icon, "other"), "s": []}
            hws.append(cur)
        elif node.get("Type") and cur is not None:
            cur["s"].append((node["Type"], (node.get("Text") or "").strip().lower(), node.get("Value")))
        for c in node.get("Children", []):
            walk(c, cur)

    walk(data)

    def get(hw, typ, *names, contains=False):
        for want in names:
            for t, n, v in hw["s"]:
                if t == typ and (want in n if contains else n == want):
                    x = _num(v)
                    if x is not None:
                        return x
        return None

    def vals(hw, typ, prefix=""):
        return [x for t, n, v in hw["s"] if t == typ and n.startswith(prefix)
                for x in [_num(v)] if x is not None]

    gpus = []
    for hw in (h for h in hws if h["kind"] == "gpu"):
        load = get(hw, "Load", "gpu core")
        if load is None:  # Intel/AMD iGPU: busiest Direct3D engine, like Task Manager
            load = max(vals(hw, "Load", "d3d"), default=None)
        used = get(hw, "SmallData", "gpu memory used", "d3d dedicated memory used")
        total = get(hw, "SmallData", "gpu memory total", "d3d dedicated memory total")
        shared = not total
        if shared:
            used = get(hw, "SmallData", "d3d shared memory used")
            total = get(hw, "SmallData", "d3d shared memory total")
        gpus.append({
            "name": hw["name"], "load": load,
            "integrated": "integrated" in (hw["name"] or "").lower() or "uhd" in (hw["name"] or "").lower()
                          or shared,
            "temp": get(hw, "Temperature", "gpu core", "gpu hot spot"),
            "clock": get(hw, "Clock", "gpu core"),
            "mem_clock": get(hw, "Clock", "gpu memory"),
            "power": max(vals(hw, "Power"), default=None),
            "fan": max(vals(hw, "Fan"), default=None),
            "mem_used": used, "mem_total": total, "mem_shared": shared,
        })

    cpu = next((h for h in hws if h["kind"] == "cpu"), None)
    power = {
        "cpu": get(cpu, "Power", "cpu package") if cpu else None,
        "cores": get(cpu, "Power", "cpu cores") if cpu else None,
        "platform": get(cpu, "Power", "cpu platform") if cpu else None,
        "gpu": sum(g["power"] for g in gpus if g["power"]) or None,
    }

    battery = None
    bat = next((h for h in hws if h["kind"] == "battery"), None)
    if bat:
        charging = any(t == "Power" and "charge rate" in n and "discharge" not in n for t, n, _ in bat["s"])
        battery = {
            "name": bat["name"], "charging": charging,
            "rate": get(bat, "Power", "charge rate", "discharge rate"),
            "voltage": get(bat, "Voltage", "voltage"),
            "level": get(bat, "Level", "charge level"),
            "wear": get(bat, "Level", "degradation level"),
            "design": get(bat, "Energy", "designed capacity"),
            "full": get(bat, "Energy", "fully-charged capacity", "full charged capacity"),
            "remaining": get(bat, "Energy", "remaining capacity"),
            "time_left": next((_timespan(v) for t, n, v in bat["s"] if t == "TimeSpan"), None),
        }
        power["battery"] = battery["rate"]

    drives = []
    for hw in (h for h in hws if h["kind"] == "disk"):
        life = get(hw, "Level", "life", "remaining life")
        spare = get(hw, "Level", "available spare")
        spare_min = get(hw, "Level", "available spare threshold")
        crit_flag = (life is not None and life < 10) or (
            spare is not None and spare_min is not None and spare <= spare_min)
        status = (None if life is None and spare is None else
                  "Critical" if crit_flag else "Fair" if life is not None and life < 50 else "Good")
        drives.append({
            "name": hw["name"], "status": status, "life": life,
            "used": get(hw, "Level", "percentage used"),
            "spare": spare, "spare_min": spare_min,
            "temp": get(hw, "Temperature", "composite temperature", "temperature"),
            "warn": get(hw, "Temperature", "warning temperature"),
            "crit": get(hw, "Temperature", "critical temperature"),
            "hours": get(hw, "Factor", "power on hours", "power-on hours", contains=True),
            "cycles": get(hw, "Factor", "power on count", "power cycle count", contains=True),
            "read_gb": get(hw, "Data", "data read", "total bytes read"),
            "written_gb": get(hw, "Data", "data written", "total bytes written"),
            "size_gb": get(hw, "Data", "total space"),
            "free_gb": get(hw, "Data", "free space"),
            "activity": get(hw, "Load", "total activity"),
        })

    # average core clock (for throttling detection) and headroom to the CPU's thermal limit
    cpu_clock = tjmax_dist = None
    if cpu:
        cc = [x for t, n, v in cpu["s"] if t == "Clock" and "core" in n for x in [_num(v)] if x]
        cpu_clock = sum(cc) / len(cc) if cc else None
        dd = [x for t, n, v in cpu["s"] if t == "Temperature" and "distance to tjmax" in n
              for x in [_num(v)] if x is not None]
        tjmax_dist = min(dd) if dd else None

    fans = [{"hw": h["name"], "name": n.title(), "rpm": x} for h in hws for t, n, v in h["s"]
            if t == "Fan" for x in [_num(v)] if x is not None]
    volts = [{"hw": h["name"], "name": n.title(), "v": x} for h in hws for t, n, v in h["s"]
             if t == "Voltage" for x in [_num(v)] if x is not None]

    return {"gpus": gpus, "power": power, "battery_hw": battery, "drives": drives,
            "cpu_clock": cpu_clock, "tjmax_dist": tjmax_dist, "fans": fans, "voltages": volts}

# --------------------------------------------------------------------------- #
# Sampler
# --------------------------------------------------------------------------- #
class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.cond = threading.Condition()
        self.latest = None
        self.history = deque(maxlen=HISTORY)
        self.seq = 0
        self._procs = {}
        self._nvidia = shutil.which("nvidia-smi")
        self._last_disk = psutil.disk_io_counters()
        self._last_net = psutil.net_io_counters()
        self._last_t = time.monotonic()
        self.thermals = Thermals()
        self._gpu_procs = features.GpuProcs()
        self._app_net = features.AppNet()
        psutil.cpu_percent(percpu=True)  # prime

    # ---- helpers ---------------------------------------------------------- #
    def _top_processes(self, n=15):
        # Reuse Process objects between samples so cpu_percent() has a baseline.
        seen, items = {}, []
        ncpu = psutil.cpu_count() or 1
        now = time.monotonic()
        dt = max(now - getattr(self, "_io_t", now - 1), 0.5)
        self._io_t, prev_io, io_now = now, getattr(self, "_io", {}), {}
        self._conn_tick = getattr(self, "_conn_tick", 0) + 1
        if self._conn_tick % 3 == 1:  # every ~6 s: open connections per app
            self._conns = features.app_connections()
        conns = getattr(self, "_conns", {})
        gpu = self._gpu_procs.read()
        net = self._app_net.read()
        for p in psutil.process_iter(["name", "memory_info", "io_counters"]):
            try:
                proc = self._procs.get(p.pid, p)
                cpu = proc.cpu_percent(None)
                seen[p.pid] = proc
                if p.pid == 0:  # System Idle Process
                    continue
                mi, io = p.info["memory_info"], p.info["io_counters"]
                rate = None
                if io:
                    io_now[p.pid] = (io.read_bytes, io.write_bytes)
                    if p.pid in prev_io:
                        r0, w0 = prev_io[p.pid]
                        rate = (max(io.read_bytes - r0, 0) / dt, max(io.write_bytes - w0, 0) / dt)
                items.append({"pid": p.pid, "name": p.info["name"] or "?",
                              "cpu": round(cpu / ncpu, 1),
                              "mem": mi.rss if mi else 0,
                              "io_r": rate[0] if rate else 0, "io_w": rate[1] if rate else 0,
                              "conns": conns.get(p.pid, 0), "gpu": round(gpu.get(p.pid, 0.0), 1),
                              "net_rx": net.get(p.pid, (0, 0))[0], "net_tx": net.get(p.pid, (0, 0))[1]})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        self._procs, self._io = seen, io_now
        by_cpu = sorted(items, key=lambda i: i["cpu"], reverse=True)[:n]
        by_mem = sorted(items, key=lambda i: i["mem"], reverse=True)[:n]
        by_io = sorted(items, key=lambda i: i["io_r"] + i["io_w"], reverse=True)[:n]
        # with per-app speeds (admin), busiest first; otherwise by number of open connections
        by_net = sorted((i for i in items if i["conns"] or i["net_rx"] or i["net_tx"]),
                        key=lambda i: (i["net_rx"] + i["net_tx"], i["conns"]), reverse=True)[:n]
        by_gpu = sorted((i for i in items if i["gpu"] > 0), key=lambda i: i["gpu"], reverse=True)[:n]
        # icons only for the ~60 processes actually shown; exe path looked up once per pid
        icons = getattr(self, "_icons", {})
        self._icons = {pid: k for pid, k in icons.items() if pid in seen}
        for it in {id(i): i for lst in (by_cpu, by_mem, by_io, by_net, by_gpu) for i in lst}.values():
            if it["pid"] not in self._icons:
                try:
                    self._icons[it["pid"]] = features.Icons.key(psutil.Process(it["pid"]).exe())
                except (psutil.Error, OSError):
                    self._icons[it["pid"]] = None
            it["icon"] = self._icons[it["pid"]]
        return by_cpu, by_mem, len(items), by_io, by_net, by_gpu

    def _gpu(self):
        if not self._nvidia:
            return None
        try:
            out = subprocess.run(
                [self._nvidia,
                 "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout.strip().splitlines()[0]
            name, util, used, total, temp = [x.strip() for x in out.split(",")]
            return {"name": name, "util": float(util), "mem_used": float(used),
                    "mem_total": float(total), "temp": float(temp)}
        except Exception:
            self._nvidia = None
            return None

    def _partitions(self):
        parts = []
        for p in psutil.disk_partitions(all=False):
            if "cdrom" in p.opts or not p.fstype:
                continue
            try:
                u = psutil.disk_usage(p.mountpoint)
                parts.append({"mount": p.mountpoint, "fs": p.fstype,
                              "total": u.total, "used": u.used, "percent": u.percent})
            except (PermissionError, OSError):
                pass
        return parts

    # ---- main sample ------------------------------------------------------ #
    def sample(self, tick):
        now = time.monotonic()
        dt = max(now - self._last_t, 1e-6)
        self._last_t = now

        per_core = psutil.cpu_percent(percpu=True)
        cpu = sum(per_core) / len(per_core)
        freq = psutil.cpu_freq()
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()

        d = psutil.disk_io_counters()
        n = psutil.net_io_counters()
        disk_r = (d.read_bytes - self._last_disk.read_bytes) / dt if d else 0
        disk_w = (d.write_bytes - self._last_disk.write_bytes) / dt if d else 0
        net_rx = (n.bytes_recv - self._last_net.bytes_recv) / dt
        net_tx = (n.bytes_sent - self._last_net.bytes_sent) / dt
        self._last_disk, self._last_net = d, n

        bat = psutil.sensors_battery()
        snap = {
            "t": time.time(),
            "cpu": round(cpu, 1),
            "cores": [round(c, 1) for c in per_core],
            "freq": round(freq.current) if freq else None,
            "freq_max": round(freq.max) if freq else None,
            "mem": {"percent": vm.percent, "used": vm.used, "total": vm.total,
                    "available": vm.available},
            "swap": {"percent": sw.percent, "used": sw.used, "total": sw.total},
            "disk_io": {"read": max(disk_r, 0), "write": max(disk_w, 0)},
            "net": {"rx": max(net_rx, 0), "tx": max(net_tx, 0)},
            "battery": None if bat is None else {
                "percent": round(bat.percent, 1), "plugged": bat.power_plugged,
                "secsleft": bat.secsleft if bat.secsleft not in (
                    psutil.POWER_TIME_UNLIMITED, psutil.POWER_TIME_UNKNOWN) else None},
            "uptime": time.time() - psutil.boot_time(),
        }
        # heavier stuff every 2nd tick
        if tick % 2 == 0 or self.latest is None:
            by_cpu, by_mem, count, by_io, by_net, by_gpu = self._top_processes()
            snap.update(procs_cpu=by_cpu, procs_mem=by_mem, proc_count=count, procs_io=by_io,
                        procs_net=by_net, procs_gpu=by_gpu, gpu_procs_ok=self._gpu_procs.ok, app_net_ok=self._app_net.ok,
                        partitions=self._partitions(), gpu=self._gpu())
        else:
            for k in ("procs_cpu", "procs_mem", "proc_count", "procs_io", "procs_net", "procs_gpu",
                      "gpu_procs_ok", "app_net_ok", "partitions", "gpu"):
                snap[k] = self.latest.get(k)
        snap["temps"] = self.thermals.read(snap.get("gpu"))
        snap["throttle"] = self.throttle.check(snap)
        features.GameMode.tick()
        snap["game"] = dict(features.GameMode.state) if features.GameMode.state["name"] else None
        if netq:
            snap["netq"] = netq.state()
        snap["alerts"] = list(alerts.recent)[:5] if alerts else []
        return snap

    def run(self):
        tick = 0
        self.throttle = features.Throttle()
        while True:
            start = time.monotonic()
            try:
                snap = self.sample(tick)
                with self.cond:
                    self.latest = snap
                    self.history.append(snap)
                    self.seq += 1
                    self.cond.notify_all()
                for hook in (alerts and alerts.check, store and store.add):
                    if hook:
                        try:
                            hook(snap)
                        except Exception as e:
                            print("hook error:", e)
            except Exception as e:  # never let the sampler die
                print("sampler error:", e)
            tick += 1
            interval = settings.get("interval") if settings else INTERVAL
            time.sleep(max(0, interval - (time.monotonic() - start)))


def cpu_name():
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
                return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    return platform.processor() or platform.machine()


def windows_accent():
    """Windows accent colour as #rrggbb (Settings > Personalisation > Colours), or None."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as k:
            v = winreg.QueryValueEx(k, "AccentColor")[0]   # stored as 0xAABBGGRR
        return f"#{v & 0xFF:02x}{(v >> 8) & 0xFF:02x}{(v >> 16) & 0xFF:02x}"
    except (OSError, TypeError, ValueError):
        return None


def system_info():
    vm = psutil.virtual_memory()
    return {
        "app": APP_NAME, "version": APP_VERSION,
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()} (build {platform.version()})",
        "cpu": cpu_name(),
        "physical_cores": psutil.cpu_count(logical=False),
        "logical_cores": psutil.cpu_count(),
        "ram_total": vm.total,
        "python": platform.python_version(),
        "accent": windows_accent(),
    }


# --------------------------------------------------------------------------- #
# Benchmark (runs on demand)
# --------------------------------------------------------------------------- #
def _cpu_work(seconds):
    """Hash 64 KB blocks for `seconds`, return MB hashed."""
    block = os.urandom(65536)
    end = time.perf_counter() + seconds
    n = 0
    while time.perf_counter() < end:
        hashlib.sha256(block).digest()
        n += 1
    return n * 65536 / 1e6


def _mem_work(seconds):
    """Copy a 256 MB buffer into a pre-allocated one; return GB/s copied."""
    size = 256 * 1024 * 1024
    src, dst = bytearray(size), bytearray(size)
    dst[:] = src  # touch pages once
    reps, t0 = 0, time.perf_counter()
    while time.perf_counter() - t0 < seconds:
        dst[:] = src
        reps += 1
    return reps * size / (time.perf_counter() - t0) / 1e9


def _read_uncached(path, chunk):
    """Read a file straight from the disk, bypassing the Windows file cache (which still holds the
    file we just wrote, and would otherwise report RAM speed). Returns seconds taken."""
    if sys.platform != "win32":
        raise OSError("unbuffered read is Windows-only")
    from ctypes import wintypes as wt
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    k32.CreateFileW.restype = wt.HANDLE
    k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
    k32.VirtualAlloc.restype = ctypes.c_void_p
    k32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
    # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING, FILE_FLAG_NO_BUFFERING | FILE_FLAG_SEQUENTIAL_SCAN
    h = k32.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x20000000 | 0x08000000, None)
    if h in (None, wt.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    buf = k32.VirtualAlloc(None, chunk, 0x3000, 0x04)  # page-aligned, as unbuffered I/O requires
    try:
        if not buf:
            raise ctypes.WinError(ctypes.get_last_error())
        got = wt.DWORD()
        t0 = time.perf_counter()
        while True:
            if not k32.ReadFile(h, buf, chunk, ctypes.byref(got), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if got.value == 0:
                break
        return time.perf_counter() - t0
    finally:
        if buf:
            k32.VirtualFree(buf, 0, 0x8000)
        k32.CloseHandle(h)


def run_benchmark(progress):
    res = {}
    dur = 3.0

    # CPU/memory tests run in separate worker processes so the server's own
    # threads don't interfere with the measurement.
    progress("CPU single-core")
    with mp.Pool(1) as pool:
        res["cpu_single_mbs"] = round(pool.apply(_cpu_work, (dur,)) / dur, 1)

    progress("CPU multi-core")
    workers = psutil.cpu_count() or 1
    with mp.Pool(workers) as pool:
        total = sum(pool.map(_cpu_work, [dur] * workers))
    res["cpu_multi_mbs"] = round(total / dur, 1)
    res["cpu_workers"] = workers

    progress("Memory bandwidth")
    with mp.Pool(1) as pool:
        res["mem_copy_gbs"] = round(pool.apply(_mem_work, (2.0,)), 2)

    progress("Disk write")
    fsize = 512 * 1024 * 1024
    chunk = os.urandom(4 * 1024 * 1024)
    fd, path = tempfile.mkstemp(prefix="perfmon_bench_")
    try:
        t0 = time.perf_counter()
        with os.fdopen(fd, "wb", buffering=0) as f:
            for _ in range(fsize // len(chunk)):
                f.write(chunk)
            os.fsync(f.fileno())
        res["disk_write_mbs"] = round(fsize / (time.perf_counter() - t0) / 1e6, 1)

        progress("Disk read")
        try:
            secs = _read_uncached(path, len(chunk))
            res["disk_read_cached"] = False
        except OSError:
            # no unbuffered I/O here: the file may come from the OS cache, so this is an upper bound
            t0 = time.perf_counter()
            with open(path, "rb", buffering=0) as f:
                while f.read(len(chunk)):
                    pass
            secs = time.perf_counter() - t0
            res["disk_read_cached"] = True
        res["disk_read_mbs"] = round(fsize / secs / 1e6, 1)
    finally:
        try:
            os.remove(path)
        except OSError:
            pass

    # Simple composite score (arbitrary reference = 1000 on a mid-range 2022 laptop)
    score = (res["cpu_single_mbs"] / 1500 * 300 +
             res["cpu_multi_mbs"] / 10000 * 350 +
             res["mem_copy_gbs"] / 10 * 150 +
             min(res["disk_write_mbs"], 5000) / 1500 * 200)
    res["score"] = round(score)
    progress("done")
    return res


# --------------------------------------------------------------------------- #
# Updates (GitHub releases)
# --------------------------------------------------------------------------- #
RELEASES_API = "https://api.github.com/repos/Sachintha1994/perfmon/releases/latest"
UPDATE_ASSET = "PerfMon-Setup.exe"
# Ed25519 public key for release signatures (packaging/sign_release.py). The private key is kept
# offline by the maintainer, so even someone with access to the GitHub account can't push an
# installer that PerfMon will run. Updates without a valid PerfMon-Setup.exe.sig are refused.
UPDATE_PUBLIC_KEY = "1d6dc50a639d9a929b8c72e66d285288148c51426203b0a3fa140c795b520422"


def verify_release_signature(data, sig_b64):
    import base64
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(UPDATE_PUBLIC_KEY)).verify(
            base64.b64decode(sig_b64.strip(), validate=True), data)
        return True
    except (InvalidSignature, ValueError):
        return False
FROZEN = getattr(sys, "frozen", False)


def _ver(v):
    try:
        return tuple(int(x) for x in str(v).lstrip("vV").split("-")[0].split("."))
    except ValueError:
        return (0,)


class Updater:
    """Checks the latest GitHub release; downloads, verifies (SHA-256) and launches its installer."""
    lock = threading.Lock()
    info = None          # last check result
    checked_at = 0.0
    state = {"phase": "idle", "done": 0, "total": 0, "error": None}

    @classmethod
    def check(cls, force=False):
        if not force and cls.info and time.time() - cls.checked_at < 3600:
            return cls.info
        req = urllib.request.Request(RELEASES_API, headers={
            "Accept": "application/vnd.github+json", "User-Agent": f"{APP_NAME}/{APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                rel = json.loads(r.read().decode("utf-8"))
        except Exception as e:
            return {"current": APP_VERSION, "ok": False, "error": f"Couldn't reach GitHub ({e.__class__.__name__})"}
        assets = [a for a in rel.get("assets", []) if a.get("name", "").lower().endswith(".exe")]
        asset = next((a for a in assets if a["name"] == UPDATE_ASSET), assets[0] if assets else None)
        latest = rel.get("tag_name", "").lstrip("vV")
        digest = (asset or {}).get("digest") or ""
        sig = next((a for a in rel.get("assets", []) if asset and a.get("name") == asset["name"] + ".sig"), None)
        cls.info = {
            "ok": True, "current": APP_VERSION, "latest": latest,
            "available": bool(asset) and _ver(latest) > _ver(APP_VERSION),
            "can_install": FROZEN and bool(asset) and digest.startswith("sha256:") and bool(sig),
            "signed": bool(sig), "sig_url": sig and sig.get("browser_download_url"),
            "title": rel.get("name") or rel.get("tag_name"), "notes_url": rel.get("html_url"),
            "published_at": rel.get("published_at"),
            "asset": asset and {"name": asset["name"], "size": asset.get("size"),
                                "url": asset.get("browser_download_url"),
                                "sha256": digest.split(":", 1)[1] if digest.startswith("sha256:") else None},
        }
        cls.checked_at = time.time()
        return cls.info

    @classmethod
    def install(cls):
        with cls.lock:
            if cls.state["phase"] in ("downloading", "verifying", "launching"):
                return False
            cls.state = {"phase": "downloading", "done": 0, "total": 0, "error": None}
        threading.Thread(target=cls._run, daemon=True).start()
        return True

    @classmethod
    def _run(cls):
        st = cls.state
        try:
            info = cls.check(force=True)
            if not info.get("ok"):
                raise RuntimeError(info.get("error"))
            if not info["available"]:
                raise RuntimeError("You already have the latest version.")
            if not info["can_install"]:
                raise RuntimeError("This copy can't update itself (running from source, or the "
                                   "release has no signed, verifiable installer).")
            a = info["asset"]
            folder = Path(tempfile.gettempdir()) / "PerfMon-update"
            folder.mkdir(exist_ok=True)
            dest = folder / f"PerfMon-Setup-{info['latest']}.exe"
            h = hashlib.sha256()
            req = urllib.request.Request(a["url"], headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
            with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as f:
                st["total"] = int(r.headers.get("Content-Length") or a.get("size") or 0)
                while chunk := r.read(256 * 1024):
                    f.write(chunk)
                    h.update(chunk)
                    st["done"] += len(chunk)
            st["phase"] = "verifying"
            if h.hexdigest() != a["sha256"]:
                dest.unlink(missing_ok=True)
                raise RuntimeError("Downloaded file failed the SHA-256 check and was deleted.")
            # The checksum comes from GitHub; the signature proves the file came from the maintainer.
            sreq = urllib.request.Request(info["sig_url"], headers={"User-Agent": f"{APP_NAME}/{APP_VERSION}"})
            with urllib.request.urlopen(sreq, timeout=15) as r:
                sig_b64 = r.read(4096).decode("ascii", "replace")
            if not verify_release_signature(dest.read_bytes(), sig_b64):
                dest.unlink(missing_ok=True)
                raise RuntimeError("The installer's signature is not valid, so it was deleted and not run. "
                                   "Download PerfMon only from its GitHub releases page.")
            st["phase"] = "launching"
            # Inno Setup elevates itself (UAC prompt), upgrades in place and relaunches PerfMon.
            # /SILENT keeps the user's previous choices (e.g. temperature monitoring).
            import ctypes
            rc = ctypes.windll.shell32.ShellExecuteW(None, "open", str(dest),
                                                    "/SILENT /SP- /NOCANCEL /RESTARTAPPLICATIONS", None, 1)
            if rc <= 32:
                raise RuntimeError(f"Couldn't start the installer (code {rc}).")
            st["phase"] = "closing"
            threading.Timer(2.0, lambda: os._exit(0)).start()  # let the installer replace our files
        except Exception as e:
            st.update(phase="error", error=str(e))


def update_checker():
    """Background check shortly after launch, then every 6 hours."""
    time.sleep(8)
    while True:
        try:
            Updater.check(force=True)
        except Exception:
            pass
        time.sleep(6 * 3600)


def load_bench_history():
    try:
        return json.loads(BENCH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def save_bench_result(r):
    hist = load_bench_history()
    hist.append({**r, "t": time.time(),
                 "plugged": (psutil.sensors_battery() or type("b", (), {"power_plugged": None})).power_plugged})
    hist = hist[-50:]
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        BENCH_FILE.write_text(json.dumps(hist), encoding="utf-8")
    except OSError:
        pass


class Bench:
    lock = threading.Lock()
    state = {"running": False, "stage": None, "result": None, "error": None}

    @classmethod
    def start(cls):
        with cls.lock:
            if cls.state["running"]:
                return False
            cls.state = {"running": True, "stage": "starting", "result": None, "error": None}

        def go():
            try:
                r = run_benchmark(lambda s: cls.state.__setitem__("stage", s))
                cls.state.update(result=r)
                save_bench_result(r)
            except Exception as e:
                cls.state.update(error=str(e))
            finally:
                cls.state["running"] = False
        threading.Thread(target=go, daemon=True).start()
        return True


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #
sampler = None
settings = store = alerts = netq = None   # set up in main()
tray = None


def latest_snap():
    return sampler.latest if sampler else None


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


def run_troubleshooter():
    return features.troubleshoot(latest_snap(), _safe(features.startup_apps), _safe(features.power_plans),
                                 _safe(store.summary, 24))


def current_health():
    return features.health_score(store.summary(24), latest_snap(), features._EV_CACHE["data"])


_ASSETS = {"/app.css": "text/css; charset=utf-8", "/app.js": "text/javascript; charset=utf-8",
           "/lumen.js": "text/javascript; charset=utf-8"}
_HEAVY_KEYS = frozenset(("procs_cpu", "procs_mem", "procs_io", "procs_net", "procs_gpu", "alerts"))


def _pull_events(model, cancel=None):
    try:
        for p in assistant.pull(model, cancel):
            yield {"type": "progress", **p}
        yield {"type": "done"}
    except (assistant.OllamaError, OSError, ValueError) as e:
        if not (cancel and cancel.cancelled):
            yield {"type": "error", "message": str(e)}


def _qnum(q, key, default, cast=float):
    """A number from the query string, or the default if it's missing or not a finite number."""
    try:
        v = cast(float((q.get(key) or [default])[0]))
    except (TypeError, ValueError, OverflowError):
        return cast(default)
    return v if v == v and v not in (float("inf"), float("-inf")) else cast(default)


class Handler(BaseHTTPRequestHandler):
    remote = False  # RemoteHandler: read-only LAN access with a token

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _watch_disconnect(self, on_gone, done):
        """Call on_gone() if the page closes the connection (Stop pressed, page closed) before `done` is set.
        Without this the server would only notice on its next write, and a model that is still thinking
        would keep the CPU busy for minutes."""
        sock = self.connection
        while not done.is_set():
            try:
                ready = select.select([sock], [], [], 0.5)[0]
                if ready and not sock.recv(1, socket.MSG_PEEK):
                    return on_gone()
            except (OSError, ValueError):
                return on_gone()
            if ready:
                return  # the page sent more data (it shouldn't): stop watching rather than spin

    def _ndjson(self, events, cancel=None):
        """Stream events as JSON lines (one per line) as they happen; the connection closes at the end."""
        done = threading.Event()
        if cancel:
            threading.Thread(target=self._watch_disconnect, args=(cancel, done), daemon=True).start()
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for ev in events:
                self.wfile.write(json.dumps(ev).encode() + b"\n")
                self.wfile.flush()
        except (ConnectionError, OSError):
            if cancel:
                cancel()  # the page went away (closed, or the user pressed Stop)
        finally:
            done.set()

    def _drain(self):
        """Read (and drop) a refused request's body before answering. Replying while the client
        is still sending makes Windows reset the connection (WinError 10053) instead of
        delivering the 403."""
        n = int(self.headers.get("Content-Length") or 0)
        if 0 < n <= 65536:
            self.rfile.read(n)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n or n > 65536:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            return {}

    def _local_ok(self):
        """Block DNS-rebinding: only answer requests addressed to this machine by loopback name."""
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return host in ("127.0.0.1", "localhost", "::1")

    def _query(self):
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)

    def _route(self):
        return urllib.parse.urlparse(self.path).path

    def _session_ok(self):
        """Per-launch secret: only PerfMon's own window (opened with ?k=SESSION, which sets a cookie)
        may use the local server, so other users or programs on this PC get 403."""
        m = re.search(r"(?:^|;\s*)pmsess=([^;]+)", self.headers.get("Cookie") or "")
        return bool(m) and hmac.compare_digest(m.group(1), SESSION)

    def do_GET(self):
        if not self.remote and not self._local_ok():
            return self.send_error(403)
        path, q = self._route(), self._query()
        if not self.remote:
            k = (q.get("k") or [""])[0]
            if path == "/" and k and hmac.compare_digest(k, SESSION):
                # trade the one-time URL secret for a cookie, and drop it from the address bar
                # (the #page fragment is kept by the browser across the redirect)
                self.send_response(302)
                self.send_header("Set-Cookie", f"pmsess={SESSION}; HttpOnly; SameSite=Strict; Path=/")
                self.send_header("Location", "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if not self._session_ok():
                return self.send_error(403, "Open PerfMon from its window or tray icon.")
        if self.remote:
            token = (q.get("token") or [None])[0] or self._cookie_token()
            if not features.token_ok(token, settings.get("remote", "token")):
                return self.send_error(403, "Open the link shown in PerfMon's Settings on the other PC.")
            if path not in ("/", "/index.html", "/stream", "/api/info", "/api/history", "/api/peer",
                            "/api/summary", "/api/heatmap", "/api/settings", "/api/battery", *_ASSETS) and not path.startswith(("/api/icon/", "/fonts/")):
                return self.send_error(403)
        if path in ("/", "/index.html"):
            body = (STATIC / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if self.remote and q.get("token"):
                self.send_header("Set-Cookie", f"pmtoken={q['token'][0]}; HttpOnly; SameSite=Strict; Path=/")
            self.end_headers()
            self.wfile.write(body)
        elif path in _ASSETS:
            body = (STATIC / path[1:]).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", _ASSETS[path])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")  # revalidate, so an update never mixes old and new files
            self.end_headers()
            self.wfile.write(body)
        elif path.startswith("/fonts/") and re.fullmatch(r"/fonts/[A-Za-z0-9-]+\.woff2", path):
            f = STATIC / "fonts" / path[len("/fonts/"):]
            if not f.is_file():
                return self.send_error(404)
            body = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "font/woff2")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=31536000, immutable")
            self.end_headers()
            self.wfile.write(body)
        elif path.startswith("/api/icon/") and path.endswith(".png"):
            png = features.Icons.png(path[len("/api/icon/"):-4])
            if not png:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.send_header("Cache-Control", "max-age=604800, immutable")
            self.end_headers()
            try:
                self.wfile.write(png)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass  # page navigated away
        elif path == "/api/info":
            self._json({**system_info(), "remote": self.remote})
        elif path == "/api/settings":
            s = json.loads(json.dumps(settings.data))
            if self.remote:
                s = {"units": s["units"]}
            else:
                port = settings.get("remote", "port")
                s["remote"]["urls"] = [f"http://{ip}:{port}/?token={s['remote']['token']}" for ip in features.lan_ips()]
                s["remote"]["running"] = remote_server is not None
            self._json(s)
        elif path == "/api/history/range":
            hours = _qnum(q, "hours", 24)
            self._json(store.range(max(0.25, min(hours, 24 * 30))))
        elif path == "/api/heatmap":
            days = _qnum(q, "days", 7, int)
            self._json(store.heatmap(max(1, min(days, 30))))
        elif path == "/api/summary":
            hours = _qnum(q, "hours", 24)
            self._json({**store.summary(max(1, min(hours, 24 * 30))), "health": current_health()})
        elif path == "/api/battery":
            self._json(store.battery_report(max(1, min(_qnum(q, "hours", 168), 24 * 30))))
        elif path == "/api/alerts":
            self._json(list(alerts.recent))
        elif path == "/api/network":
            self._json(netq.state(series=True))
        elif path == "/api/events":
            self._json(features.windows_events(force="force" in q))
        elif path == "/api/startup":
            self._json(features.startup_apps())
        elif path == "/api/peers/found":
            features.Discovery.listen()
            self._json(features.Discovery.list())
        elif path == "/api/disk-health":
            self._json(features.disk_reliability(0 if q.get("force") else 1800))
        elif path == "/api/data-usage":
            self._json(features.data_cap_status(store, settings.get("data_cap")))
        elif path == "/api/updates":
            self._json(features.UpdateCheck.state)
        elif path == "/api/spikes":
            self._json(store.spikes(max(1, min(_qnum(q, "hours", 24), 24 * 30))))
        elif path == "/api/troubleshoot":
            self._json(run_troubleshooter())
        elif path == "/api/cleanup":
            self._json(features.Cleanup.state)
        elif path == "/api/largefiles":
            self._json(features.LargeFiles.state)
        elif path == "/api/power-plans":
            self._json(features.power_plans())
        elif path == "/api/stress":
            self._json(features.Stress.state)
        elif path == "/api/peer":
            self._json(features.peer_summary(latest_snap(), system_info(), current_health()))
        elif path == "/api/peers":
            peers = settings.get("peers")
            res = [None] * len(peers)

            def one(i, p):
                res[i] = {**features.fetch_peer(p["api"]), "name": p["name"], "url": p["url"]}
            ts = [threading.Thread(target=one, args=(i, p)) for i, p in enumerate(peers)]
            [t.start() for t in ts]
            [t.join(6) for t in ts]
            self._json([{k: v for k, v in (r or {}).items() if k != "api"} for r in res])
        elif path == "/api/ask/status":
            self._json(assistant.status(settings.get("assistant", "model")))
        elif path == "/api/history":
            with sampler.cond:
                hist = list(sampler.history)
            # The graphs only need the numbers; the process lists are by far the biggest part of each
            # snapshot, so only the newest one keeps them (the page renders its tables from that one).
            self._json([s if i == len(hist) - 1 else {k: v for k, v in s.items() if k not in _HEAVY_KEYS}
                        for i, s in enumerate(hist)])
        elif self.path == "/api/benchmark":
            self._json(Bench.state)
        elif self.path == "/api/speedtest":
            self._json(features.SpeedTest.state)
        elif path == "/api/speedtest/history":
            days = _qnum(q, "days", 30, int)
            self._json(store.speedtests(max(1, min(days, 365))))
        elif self.path.startswith("/api/update/check"):
            self._json(Updater.check(force="force=1" in self.path))
        elif self.path == "/api/update/status":
            self._json({**Updater.state, "info": Updater.info})
        elif self.path == "/api/temps/status":
            self._json({"installed": bool(find_lhm_exe()), "bundled": BUNDLED_LHM.is_file(),
                        "task": sensor_task_exists(), "running": lhm_running(),
                        "connected": sampler.thermals.ok, "url": LHM_URL})
        elif self.path == "/api/benchmark/history":
            self._json(load_bench_history())
        elif path == "/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            last = -1
            try:
                while True:
                    with sampler.cond:
                        sampler.cond.wait_for(lambda: sampler.seq != last, timeout=5)
                        last, snap = sampler.seq, sampler.latest
                    if snap:
                        self.wfile.write(f"data: {json.dumps(snap)}\n\n".encode())
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
        else:
            self.send_error(404)

    def _cookie_token(self):
        m = re.search(r"(?:^|;\s*)pmtoken=([^;]+)", self.headers.get("Cookie") or "")
        return m and m.group(1)

    def do_POST(self):
        # Actions only from PerfMon's own page: a custom header can't be sent cross-site
        # without a CORS preflight, which this server never approves.
        if (self.remote or not self._local_ok() or not self._session_ok()
                or self.headers.get("X-PerfMon") != "1"):
            self._drain()
            return self.send_error(403)
        body = self._body()
        route = self._route()
        if route == "/api/settings":
            settings.update(body)
            apply_settings()
            return self._json({"ok": True})
        if route == "/api/titlebar":  # page tells us its colours so the native title bar matches
            if main_window is None:
                return self._json({"ok": False})
            dark = body.get("dark")
            return self._json({"ok": titlebar.apply(MAIN_TITLE, body.get("bg"), body.get("fg"),
                                                    dark if isinstance(dark, bool) else None)})
        if route == "/api/proc/kill":
            ok, msg = features.end_task(body.get("pid"))
            return self._json({"ok": ok, "message": msg}, 200 if ok else 400)
        if route == "/api/open-settings":  # fixed ms-settings pages only
            page = {"windowsupdate": "ms-settings:windowsupdate"}.get(body.get("page"))
            if page and os.name == "nt":
                os.startfile(page)
            return self._json({"ok": bool(page)})
        if route == "/api/updates":
            return self._json({"started": features.UpdateCheck.start()})
        if route == "/api/startup":
            ok, msg = features.set_startup(str(body.get("id", "")), bool(body.get("enabled")))
            return self._json({"ok": ok, "message": msg}, 200 if ok else 400)
        if route == "/api/cleanup":
            if body.get("scan"):
                return self._json({"started": features.Cleanup.start_scan()})
            keys = [k for k in body.get("keys", []) if isinstance(k, str)]
            res = features.cleanup_run(keys)
            features.Cleanup.state["result"] = res
            store.log_event("cleanup", f"Freed {res['freed'] / 1e6:.0f} MB")
            features.Cleanup.start_scan()  # refresh the numbers
            return self._json(res)
        if route == "/api/largefiles":
            return self._json({"started": features.LargeFiles.start()})
        if route == "/api/reveal":
            p = str(body.get("path", ""))
            if not features.LargeFiles.can_reveal(p):
                return self._json({"ok": False}, 400)
            features.reveal(p)
            return self._json({"ok": True})
        if route == "/api/power-plans":
            return self._json({"ok": features.set_power_plan(str(body.get("guid", "")))})
        if route == "/api/stress":
            if body.get("stop"):
                features.Stress.stop()
                return self._json({"ok": True})
            ok = features.Stress.start(body.get("minutes", 5), latest_snap, lambda: Bench.state["running"])
            return self._json({"started": ok}, 202 if ok else 409)
        if route == "/api/export":
            try:
                if body.get("kind") == "weekly":
                    path = weekly_report()
                    webbrowser.open(path.as_uri())
                elif body.get("kind") == "csv":
                    path = features.export_csv(store, max(1, min(float(body.get("hours", 24)), 24 * 30)))
                    features.reveal(path)
                else:
                    path = features.export_report(system_info(), latest_snap(), store.summary(24), current_health(),
                                                  features.windows_events(), load_bench_history())
                    webbrowser.open(path.as_uri())
                return self._json({"ok": True, "path": str(path)})
            except OSError as e:
                return self._json({"ok": False, "message": str(e)}, 500)
        if route == "/api/peers":
            peers = settings.get("peers")
            if body.get("remove") is not None:
                peers = [p for i, p in enumerate(peers) if i != body["remove"]]
            else:
                urls = features.normalize_peer_url(str(body.get("url", "")))
                if not urls:
                    return self._json({"ok": False, "message": "Paste the full link from the other PC's Settings page "
                                                              "(it ends with ?token=…)."}, 400)
                info = features.fetch_peer(urls[0])
                if not info["ok"]:
                    return self._json({"ok": False, "message": f"Couldn't reach that PC ({info['error']}). "
                                                              "Check it's on, remote view is on, and the firewall allows it."}, 400)
                peers = peers + [{"name": str(body.get("name") or info.get("host") or "PC")[:60],
                                  "api": urls[0], "url": urls[1]}]
            with settings.lock:
                settings.data["peers"] = peers
                settings.save()
            return self._json({"ok": True})
        if route == "/api/ask":
            tools = assistant.Tools({"snap": latest_snap, "store": store, "health": current_health,
                                     "events": features.windows_events, "startup": features.startup_apps})
            cancel = assistant.Cancel()
            return self._ndjson(assistant.ask(settings.get("assistant", "model"), body.get("messages"),
                                              tools, system_info(), cancel=cancel), cancel)
        if route == "/api/ask/pull":
            cancel = assistant.Cancel()
            return self._ndjson(_pull_events(settings.get("assistant", "model"), cancel), cancel)
        if route == "/api/alerts/test":
            notify("PerfMon alerts are working", "You'll get notifications like this when something needs attention.")
            return self._json({"ok": True})
        if route == "/api/overlay":
            toggle_overlay()
            return self._json({"ok": True})
        if self.path == "/api/update/install":
            started = Updater.install()
            return self._json({"started": started}, 202 if started else 409)
        if self.path == "/api/temps/start-lhm":
            try:
                how = start_lhm()
            except OSError as e:
                return self._json({"started": False, "reason": str(e)}, 500)
            if not how:
                return self._json({"started": False, "reason": "not_installed"}, 404)
            return self._json({"started": True, "via": how})
        if self.path == "/api/speedtest":
            started = features.SpeedTest.start()
            return self._json({"started": started}, 202 if started else 409)
        if self.path == "/api/benchmark":
            if features.Stress.state["running"]:
                return self._json({"started": False}, 409)
            started = Bench.start()
            self._json({"started": started}, 202 if started else 409)
        else:
            self.send_error(404)


class ExclusiveServer(ThreadingHTTPServer):
    # HTTPServer sets SO_REUSEADDR, which on Windows lets a second program bind the same port
    # and steal connections. Use an exclusive bind instead.
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 64  # default 5: pages that fire several requests at once got "connection refused"

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class RemoteHandler(Handler):
    remote = True


def make_server():
    for port in (PORT, 0):  # fall back to any free port if 8765 is taken
        try:
            return ExclusiveServer((HOST, port), Handler)
        except OSError:
            continue
    raise RuntimeError("could not bind a local port")


remote_server = None


def weekly_report():
    return features.weekly_report_html(features.weekly_data(store, current_health(), features._EV_CACHE["data"]),
                                       platform.node())


def game_watch():
    """Starts and stops game mode as full-screen games come and go."""
    features.GameMode.exe = str(APP_DIR / "PresentMon.exe")
    while True:
        try:
            fa = features.fullscreen_app() if settings.get("game_mode") else None
            cur = features.GameMode.state["pid"]
            if fa and fa[0] != cur:
                features.GameMode.start(*fa)
                store.log_event("game", f"Game mode: {fa[1]}")
                show_game_overlay(True)
            elif fa:
                _game_gone.away = None
            elif cur and (not psutil.pid_exists(cur) or _game_gone()):
                features.GameMode.stop()
                show_game_overlay(False)
        except Exception:
            pass
        time.sleep(2)


def _game_gone():
    """A game that's no longer in front for 10 s (alt-tabbed away for a while, or closed)."""
    _game_gone.away = getattr(_game_gone, "away", None) or time.time()
    if time.time() - _game_gone.away >= 10:
        _game_gone.away = None
        return True
    return False


def agent_beacon():
    """In agent mode, tell other PerfMons on the network that this PC can be watched."""
    while True:
        if settings.get("agent") and remote_server is not None:
            features.Discovery.announce(features.beacon_payload(platform.node(), settings.get("remote", "port"), APP_VERSION))
        time.sleep(15)
def disk_health_watch():
    """Reads Windows' drive reliability counters now and then, so alerts can warn early."""
    time.sleep(120)
    while True:
        _safe(features.disk_reliability, 0)
        time.sleep(6 * 3600)


def boot_impact_watch():
    """Measures startup apps during the first 15 minutes after boot (PerfMon itself starts at
    sign-in), so Startup apps can show their impact later."""
    while time.time() - psutil.boot_time() < 16 * 60:
        _safe(features._boot_usage)
        time.sleep(60)


WEEKLY_MARK = DATA_DIR / "weekly-report.txt"


def weekly_scheduler():
    """On Mondays (from 9:00) tells the user once that last week's report is ready."""
    time.sleep(300)
    while True:
        try:
            lt = time.localtime()
            week = time.strftime("%G-W%V", lt)
            done = WEEKLY_MARK.read_text(encoding="utf-8").strip() if WEEKLY_MARK.exists() else ""
            if settings.get("weekly_report") and lt.tm_wday == 0 and lt.tm_hour >= 9 and done != week:
                WEEKLY_MARK.write_text(week, encoding="utf-8")
                s = store.summary(168)
                if s["samples"]:
                    notify("Your weekly PC report is ready",
                           f"Average CPU {s['cpu_avg']:.0f}%, memory {s['mem_avg']:.0f}%. Open it from History → Weekly report.")
        except Exception:
            pass
        time.sleep(600)


def speedtest_scheduler():
    """Runs a speed test every N hours when Settings → speedtest_auto is on. Waits a few minutes
    after launch, and skips while a benchmark or stress test is running (it would skew both)."""
    time.sleep(180)
    while True:
        try:
            hours = settings.get("speedtest_auto")
            last = (features.SpeedTest.state.get("result") or {}).get("t", 0)
            busy = features.Stress.state["running"] or Bench.state.get("running")
            if hours and not busy and not features.SpeedTest.running() and time.time() - last >= hours * 3600:
                features.SpeedTest.start(auto=True)
        except Exception:
            pass
        time.sleep(60)


def apply_settings():
    """Start or stop the LAN remote view to match settings."""
    global remote_server
    want = settings.get("remote", "enabled") or settings.get("agent")
    if want and remote_server is None:
        try:
            remote_server = ExclusiveServer(("0.0.0.0", settings.get("remote", "port")), RemoteHandler)
            threading.Thread(target=remote_server.serve_forever, daemon=True).start()
        except OSError as e:
            print("remote view unavailable:", e)
    elif not want and remote_server is not None:
        srv, remote_server = remote_server, None
        threading.Thread(target=srv.shutdown, daemon=True).start()


# --------------------------------------------------------------------------- #
# Desktop shell: window, tray icon, mini overlay, notifications
# --------------------------------------------------------------------------- #
APP_URL = None
SESSION = secrets.token_urlsafe(32)  # new every launch; see Handler._session_ok
main_window = overlay_window = None
quitting = False


def app_url(page=""):
    """URL that logs a window in to this launch's session (the secret is swapped for a cookie)."""
    return f"{APP_URL}/?k={SESSION}" + (f"#{page}" if page else "")


def notify(title, text):
    """Windows notification: through the tray icon if there is one, else a PowerShell toast."""
    if tray is not None:
        try:
            tray.notify(text, title)
            return
        except Exception:
            pass
    ps = ("$t=[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime];"
          "$x=$t::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
          "$n=$x.GetElementsByTagName('text');$n.Item(0).InnerText=$env:PM_T;$n.Item(1).InnerText=$env:PM_B;"
          "$t::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe')"
          ".Show([Windows.UI.Notifications.ToastNotification]::new($x))")
    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                     env={**os.environ, "PM_T": title, "PM_B": text}, creationflags=_NO_WINDOW)


window_hidden = False  # main window is hidden in the tray


def show_main():
    global window_hidden
    if main_window is not None:
        window_hidden = False
        main_window.show()
        main_window.restore()
    else:
        webbrowser.open(app_url())


def toggle_overlay():
    global overlay_window
    try:
        import webview
    except ImportError:
        return webbrowser.open(app_url("mini"))
    if overlay_window is not None:
        w, overlay_window = overlay_window, None
        w.destroy()
        return
    w = settings.get("widget")
    x = w["x"] if isinstance(w.get("x"), int) else max(0, _screen_w() - 270)
    y = w["y"] if isinstance(w.get("y"), int) else 40
    overlay_window = webview.create_window(
        "PerfMon mini", app_url("mini"), width=250, height=176, resizable=False, frameless=True,
        easy_drag=True, on_top=True, background_color="#070707", x=x, y=y)

    def gone():
        global overlay_window
        overlay_window = None
    overlay_window.events.closed += gone
    moved = getattr(overlay_window.events, "moved", None)
    if moved is not None:  # pywebview 5+: remember where the user put the widget
        moved += lambda mx, my: settings.update({"widget": {"x": int(mx), "y": int(my)}})


game_window = None


def show_game_overlay(on):
    """A small always-on-top FPS box in the top-left corner while a game runs."""
    global game_window
    try:
        import webview
    except ImportError:
        return
    if not on:
        w, game_window = game_window, None
        if w is not None:
            try:
                w.destroy()
            except Exception:
                pass
        return
    if game_window is None and main_window is not None:
        game_window = webview.create_window("PerfMon game", app_url("game"), width=250, height=176, resizable=False,
                                            frameless=True, easy_drag=True, on_top=True, focus=False,
                                            background_color="#070707", x=16, y=16)


def _screen_w():
    try:
        return ctypes.windll.user32.GetSystemMetrics(0)
    except Exception:
        return 1600


_quit_lock = threading.Lock()


def quit_app(from_close_event=False):
    """Stop PerfMon. Safe to call more than once and from any thread.

    Destroying a window fires its `closing` event again, and that handler calls back in here. Doing
    that from inside the event (window close, Task Manager's End task) recursed until .NET ran out of
    stack ("InsufficientExecutionStackException" dialog that kept coming back). So: only the first call
    does the work, and when we are inside a close event the window is already going away and is not
    destroyed a second time."""
    global quitting
    if not _quit_lock.acquire(blocking=False):
        return  # already quitting
    quitting = True
    if tray is not None:
        try:
            tray.stop()
        except Exception:
            pass
    for w in (overlay_window, None if from_close_event else main_window):
        try:
            w and w.destroy()
        except Exception:
            pass
    os._exit(0)


def _tray_image(cpu):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    color = (236, 79, 80) if cpu >= 90 else (255, 138, 61) if cpu >= 70 else (77, 141, 255)
    d.rounded_rectangle((0, 0, 63, 63), 14, fill=color)
    try:
        font = ImageFont.truetype("segoeuib.ttf", 34 if cpu < 100 else 27)
    except OSError:
        font = ImageFont.load_default()
    d.text((32, 33), f"{cpu:.0f}", fill="white", font=font, anchor="mm")
    return img


def start_tray():
    """Tray icon showing live CPU %, with Open / Mini overlay / Quit."""
    global tray
    try:
        import pystray
    except ImportError:
        return
    menu = pystray.Menu(pystray.MenuItem("Open PerfMon", lambda: show_main(), default=True),
                        pystray.MenuItem("Mini overlay", lambda: toggle_overlay()),
                        pystray.Menu.SEPARATOR,
                        pystray.MenuItem("Quit PerfMon", lambda: quit_app()))
    tray = pystray.Icon(APP_NAME, _tray_image(0), APP_NAME, menu)

    def refresh():
        while tray is not None:
            s = latest_snap()
            if s:
                t = (s.get("temps") or {}).get("cpu")
                try:
                    tray.icon = _tray_image(s["cpu"])
                    tray.title = (f"{APP_NAME} · CPU {s['cpu']:.0f}% · RAM {s['mem']['percent']:.0f}%"
                                  + (f" · {t:.0f} °C" if t else ""))
                except Exception:
                    pass
            time.sleep(2)
    threading.Thread(target=refresh, daemon=True).start()
    threading.Thread(target=tray.run, daemon=True).start()


def main():
    global sampler, settings, store, alerts, netq, APP_URL, main_window
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    settings = features.Settings(DATA_DIR / "settings.json")
    store = features.History(DATA_DIR / "history.db", settings)
    features.SpeedTest.load(DATA_DIR / "speedtest.json")
    features.SpeedTest.on_result = store.add_speedtest
    if features.SpeedTest.state["result"]:  # results saved before history existed
        store.add_speedtest(features.SpeedTest.state["result"])
    threading.Thread(target=speedtest_scheduler, daemon=True, name="speedtest-auto").start()
    threading.Thread(target=weekly_scheduler, daemon=True, name="weekly-report").start()
    threading.Thread(target=game_watch, daemon=True, name="game-mode").start()
    threading.Thread(target=agent_beacon, daemon=True, name="agent-beacon").start()
    threading.Thread(target=disk_health_watch, daemon=True, name="disk-health").start()
    threading.Thread(target=boot_impact_watch, daemon=True, name="boot-impact").start()
    alerts = features.Alerts(settings, store, notify)
    netq = features.NetQuality(settings)
    netq.start()
    sampler = Sampler()
    sampler.start()
    srv = make_server()
    APP_URL = f"http://{HOST}:{srv.server_address[1]}"
    page = sys.argv[sys.argv.index("--page") + 1] if "--page" in sys.argv[:-1] else ""  # e.g. --page thermals
    url = app_url(page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    threading.Thread(target=autostart_sensors, daemon=True).start()
    threading.Thread(target=update_checker, daemon=True).start()
    threading.Thread(target=lambda: (time.sleep(20), features.windows_events()), daemon=True).start()
    apply_settings()

    use_browser = "--browser" in sys.argv or os.environ.get("PERFMON_BROWSER") == "1"
    if os.environ.get("PERFMON_NO_BROWSER") == "1":
        print(f"{APP_NAME} running at {url}")
        threading.Event().wait()
        return
    start_tray()
    if not use_browser:
        try:
            import webview
            minimized = "--minimized" in sys.argv or settings.get("agent")
            # open maximized: always fits the screen, whatever the display scaling
            global window_hidden
            window_hidden = minimized
            main_window = webview.create_window(MAIN_TITLE, url,
                                                width=1440, height=900, min_size=(980, 600), maximized=True,
                                                hidden=minimized, background_color="#070707")

            def on_closing():
                if quitting:
                    return None  # quit_app() is closing us: let the window go
                # keep running in the tray (alerts keep working) unless the user chose otherwise.
                # A second close request within a few seconds (e.g. Task Manager's End task, which
                # asks again when the window doesn't go away) means "really quit". So does a close
                # request while the window is already hidden in the tray: only Task Manager or
                # Windows itself can send one then, never the user's own click on the X.
                global window_hidden
                now = time.monotonic()
                again = now - getattr(on_closing, "last", -99.0) < 5
                on_closing.last = now
                if tray is not None and settings.get("close_to_tray") and not again \
                        and not window_hidden:
                    window_hidden = True
                    # hide from another thread: hiding inside the close event re-enters the GUI loop
                    threading.Thread(target=main_window.hide, daemon=True).start()
                    if not getattr(on_closing, "told", False):
                        on_closing.told = True
                        notify(APP_NAME, "PerfMon is still running in the tray. Right-click its icon to quit.")
                    return False
                # quit from another thread so this event can finish; never destroy the closing window
                threading.Thread(target=quit_app, kwargs={"from_close_event": True}, daemon=True).start()
                return None
            main_window.events.closing += on_closing
            # dark title bar from the first frame; the page then sends its exact colours
            main_window.events.shown += lambda: titlebar.apply(MAIN_TITLE, **titlebar.DEFAULT)
            if settings.get("widget", "on_start") and not settings.get("agent"):
                threading.Thread(target=lambda: (time.sleep(3), toggle_overlay()), daemon=True).start()
            webview.start()
            quit_app()
            return
        except Exception as e:  # no WebView2 etc. -> fall back to browser
            print("desktop window unavailable, using browser:", e)
    print(f"{APP_NAME} running at {url}  (Ctrl+C to stop)")
    webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    mp.freeze_support()
    main()
