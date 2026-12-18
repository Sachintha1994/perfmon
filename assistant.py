"""
Ask PerfMon - a chat assistant that answers questions about this PC.

It talks to a local Ollama server (https://ollama.com, free and open source), so nothing leaves
the computer. The model is given a few read-only "tools" (live status, history, health, crashes,
startup apps) and decides which to call - the same tool-calling agent loop that LangGraph's
ReAct agent runs, written out here so the app needs no extra Python packages.

The agent can only look. It has no tool that changes anything on the PC.
"""
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request

OLLAMA_URL = os.environ.get("PERFMON_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_MODEL = "qwen3:1.7b"  # 4b models take minutes per answer on a PC without a graphics card
SUGGESTED_MODELS = ("qwen3:1.7b", "llama3.2:3b", "qwen3:4b", "qwen3:8b")
NUM_CTX = 8192           # Ollama's default 4096 overflows once two or three tool results are in
NUM_PREDICT = 800        # cap on one answer, so a rambling model can't keep a CPU-only PC busy for long
# Ollama's own processes: when the model is running they are the busiest apps, and that's expected
AI_PROCESSES = {"ollama.exe", "ollama app.exe", "llama-server.exe", "ollama_llama_server.exe", "ollama"}
# PerfMon itself and the sensor reader it starts: closing them only stops the monitoring
OWN_PROCESSES = {"perfmon.exe", "librehardwaremonitor.exe"}
_NO_THINK_FLAG = set()   # models whose Ollama refused the "think" option
MAX_HISTORY = 12         # earlier chat messages kept for context
MAX_TOOL_CHARS = 6000    # cap on what one tool result adds to the prompt


class OllamaError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Ollama HTTP client (stdlib only)
# --------------------------------------------------------------------------- #
class Cancel:
    """Stops a question part-way: shuts the connection to Ollama, which makes Ollama stop generating."""

    def __init__(self):
        self.cancelled = False
        self._lock = threading.Lock()
        self._socks = []

    def watch(self, resp):
        sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)
        with self._lock:
            if sock is not None:
                self._socks.append(sock)
            if self.cancelled:
                self._shut(sock)

    def __call__(self):
        with self._lock:
            self.cancelled = True
            for sock in self._socks:
                self._shut(sock)

    @staticmethod
    def _shut(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except (OSError, AttributeError):
            pass


def _request(path, body=None, timeout=10):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(OLLAMA_URL + path, data=data, method="POST" if data else "GET",
                                 headers={"Content-Type": "application/json"})
    # Ollama is on this machine: never send the request through a system proxy
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error") or str(e)
        except (ValueError, OSError):
            msg = str(e)
        raise OllamaError(msg) from None
    except (urllib.error.URLError, OSError) as e:
        raise OllamaError(f"Ollama isn't running ({getattr(e, 'reason', e)})") from None


def _lines(resp):
    with resp:
        for raw in resp:
            raw = raw.strip()
            if raw:
                try:
                    yield json.loads(raw)
                except ValueError:
                    continue


def status(model):
    """Is Ollama running, which models are installed, and is the chosen one among them?"""
    try:
        # generous timeouts: a CPU-only PC running the model can be slow to answer
        with _request("/api/version", timeout=10) as r:
            version = json.loads(r.read()).get("version")
        with _request("/api/tags", timeout=15) as r:
            models = sorted(m.get("name", "") for m in json.loads(r.read()).get("models", []))
    except (OllamaError, ValueError) as e:
        return {"running": False, "error": str(e), "model": model, "models": [],
                "suggested": list(SUGGESTED_MODELS)}
    return {"running": True, "version": version, "model": model, "models": models,
            "has_model": has_model(model, models), "suggested": list(SUGGESTED_MODELS)}


def has_model(model, models):
    """'qwen3:4b' matches 'qwen3:4b'; a bare 'llama3.2' matches 'llama3.2:latest'."""
    want = model if ":" in model else model + ":latest"
    return want in models


def pull(model, cancel=None):
    """Download a model; yields progress dicts {status, total, completed}."""
    resp = _request("/api/pull", {"model": model, "stream": True}, timeout=600)
    if cancel:
        cancel.watch(resp)
    for d in _lines(resp):
        if d.get("error"):
            raise OllamaError(d["error"])
        yield {k: d[k] for k in ("status", "total", "completed") if k in d}


def chat_stream(model, messages, tools, cancel=None):
    """One model turn. Yields ("token", text) as the answer streams, ("thinking", None) while a
    reasoning model thinks, then ("done", message)."""
    body = {"model": model, "messages": messages, "stream": True, "keep_alive": "15m",
            "options": {"temperature": 0.2, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT}}
    if tools:
        body["tools"] = tools
    if model not in _NO_THINK_FLAG:
        body["think"] = False  # thinking takes minutes on a PC without a graphics card
    try:
        resp = _request("/api/chat", body, timeout=600)
    except OllamaError as e:
        if "think" not in str(e).lower() or "think" not in body:
            raise
        _NO_THINK_FLAG.add(model)  # this model or Ollama version doesn't take the option
        del body["think"]
        resp = _request("/api/chat", body, timeout=600)
    if cancel:
        cancel.watch(resp)
    content, calls = [], []
    for d in _lines(resp):
        if d.get("error"):
            raise OllamaError(d["error"])
        m = d.get("message") or {}
        if m.get("thinking"):
            yield "thinking", None
        if m.get("content"):
            content.append(m["content"])
            yield "token", m["content"]
        calls += m.get("tool_calls") or []
        if d.get("done"):
            break
    yield "done", {"role": "assistant", "content": strip_think("".join(content)), "tool_calls": calls}


def strip_think(text):
    """Older Ollama versions leave a reasoning model's <think>…</think> block in the answer."""
    return re.sub(r"<think>.*?(</think>|$)", "", text, flags=re.S).strip()


# --------------------------------------------------------------------------- #
# Tools: read-only views of PerfMon's own data
# --------------------------------------------------------------------------- #
def _gb(b):
    return None if b is None else round(b / 1024 ** 3, 1)


def _mb(b):
    return None if b is None else round(b / 1024 ** 2)


def _app(p, *keys):
    name = p.get("name") or "?"
    if name.lower() in AI_PROCESSES:
        name += " (the AI model answering this question - expected, not a problem)"
    elif name.lower() in OWN_PROCESSES:
        name += " (part of PerfMon - don't close it)"
    out = {"name": name, "pid": p.get("pid")}
    for k in keys:
        if k == "mem":
            out["memory_mb"] = _mb(p.get("mem"))
        elif k == "io":
            out["disk_mb_s"] = round(((p.get("io_r") or 0) + (p.get("io_w") or 0)) / 1e6, 2)
        elif k == "net":
            out["net_kb_s"] = round(((p.get("net_rx") or 0) + (p.get("net_tx") or 0)) / 1e3, 1)
            out["connections"] = p.get("conns")
        elif k == "cpu":
            out["cpu_pct"] = p.get("cpu")
        elif k == "gpu":
            out["gpu_pct"] = p.get("gpu")
    return out


def _round(v, n=1):
    return None if v is None else round(v, n)


class Tools:
    """Runs the model's tool calls against the app. `ctx` supplies the app's data sources:
    snap() -> latest sample, store -> features.History, health() -> health score dict,
    events() -> windows_events(), startup() -> startup_apps(), info() -> system_info()."""

    def __init__(self, ctx):
        self.ctx = ctx

    def run(self, name, args):
        fn = getattr(self, "t_" + str(name), None)
        if fn is None:
            return {"error": f"unknown tool {name}"}
        try:
            return fn(**{k: v for k, v in (args or {}).items() if k in fn.__code__.co_varnames})
        except Exception as e:  # a broken tool must not end the conversation
            return {"error": f"{type(e).__name__}: {e}"}

    def _snap(self):
        s = self.ctx["snap"]()
        if not s:
            raise RuntimeError("no live data yet")
        return s

    def t_get_live_status(self):
        s = self._snap()
        t = s.get("temps") or {}
        bat = s.get("battery")
        g = s.get("gpu") or ((t.get("gpus") or [None])[0]) or None
        return {
            "cpu_pct": s.get("cpu"), "cpu_mhz": s.get("freq"), "cpu_max_mhz": s.get("freq_max"),
            "memory_pct": s["mem"]["percent"], "memory_used_gb": _gb(s["mem"]["used"]),
            "memory_total_gb": _gb(s["mem"]["total"]), "swap_pct": s["swap"]["percent"],
            "disk_read_mb_s": round(s["disk_io"]["read"] / 1e6, 2),
            "disk_write_mb_s": round(s["disk_io"]["write"] / 1e6, 2),
            "net_down_kb_s": round(s["net"]["rx"] / 1e3, 1), "net_up_kb_s": round(s["net"]["tx"] / 1e3, 1),
            "temps_c": {k: _round(t.get(k)) for k in ("cpu", "gpu", "disk") if t.get(k) is not None} or
                       "unknown (LibreHardwareMonitor not running)",
            "gpu": g and {k: g.get(k) for k in ("name", "util", "load", "temp") if g.get(k) is not None},
            "throttling": (s.get("throttle") or {}).get("active", False),
            "battery": bat and {"pct": bat["percent"], "plugged_in": bat["plugged"],
                                "minutes_left": bat["secsleft"] and round(bat["secsleft"] / 60)},
            "process_count": s.get("proc_count"), "uptime_hours": round((s.get("uptime") or 0) / 3600, 1),
            "top_cpu": [_app(p, "cpu", "mem") for p in (s.get("procs_cpu") or [])[:5]],
            "top_memory": [_app(p, "mem", "cpu") for p in (s.get("procs_mem") or [])[:5]],
            "recent_alerts": [{"title": a.get("title"), "text": a.get("text")} for a in s.get("alerts") or []],
        }

    def t_get_top_apps(self, resource="cpu"):
        s = self._snap()
        key, fields = {"cpu": ("procs_cpu", ("cpu", "mem")), "memory": ("procs_mem", ("mem", "cpu")),
                       "disk": ("procs_io", ("io",)), "network": ("procs_net", ("net",)),
                       "gpu": ("procs_gpu", ("gpu",))}.get(resource, ("procs_cpu", ("cpu", "mem")))
        apps = [_app(p, *fields) for p in (s.get(key) or [])[:10]]
        note = None
        if resource == "gpu" and not s.get("gpu_procs_ok"):
            note = "per-app GPU use isn't available on this PC"
        if resource == "network" and not s.get("app_net_ok"):
            note = "per-app network speed needs PerfMon to run as administrator; showing open connections"
        return {"resource": resource, "apps": apps, **({"note": note} if note else {})}

    def t_get_history(self, hours_ago_start=24, hours_ago_end=0):
        start = max(0.25, min(float(hours_ago_start), 24 * 30))
        end = max(0.0, min(float(hours_ago_end or 0), start - 0.25))
        now = time.time()
        s = self.ctx["store"].summary(start - end, until=now - end * 3600)
        if not s["samples"]:
            return {"note": "no history saved for that period (PerfMon wasn't running)"}
        fmt = lambda t: time.strftime("%a %d %b %H:%M", time.localtime(t))
        return {
            "period": f"{fmt(now - start * 3600)} to {fmt(now - end * 3600)}",
            "minutes_recorded": s["covered_mins"],
            "cpu_avg_pct": _round(s["cpu_avg"]), "cpu_peak_pct": _round(s["cpu_max"]),
            "memory_avg_pct": _round(s["mem_avg"]), "memory_peak_pct": _round(s["mem_max"]),
            "cpu_temp_avg_c": _round(s["cpu_temp_avg"]), "cpu_temp_peak_c": _round(s["cpu_temp_max"]),
            "throttled_minutes": s["throttle_mins"], "cpu_over_90_minutes": s["cpu_busy_mins"],
            "memory_over_90_minutes": s["mem_full_mins"], "ping_avg_ms": _round(s["ping_avg"]),
            "downloaded_gb": _gb(s["net_rx"]), "uploaded_gb": _gb(s["net_tx"]),
            "most_cpu_apps": [{"name": a["name"], "avg_cpu_pct": _round(a["cpu"])} for a in s["apps"][:5]],
            "most_memory_apps": [{"name": a["name"], "peak_memory_mb": _mb(a["mem"])}
                                 for a in sorted(s["apps"], key=lambda a: -(a["mem"] or 0))[:5]],
            "alerts": [{"when": fmt(e["t"]), "kind": e["kind"], "text": e["text"]} for e in s["events"][:15]],
        }

    def t_get_health(self):
        return self.ctx["health"]()

    def t_get_crashes(self):
        ev = self.ctx["events"]() or {}
        fmt = lambda t: time.strftime("%d %b %H:%M", time.localtime(t))
        crashes = ev.get("app_crashes", [])
        sys_ev = ev.get("events", [])
        return {
            "summary": (f"{len(sys_ev)} system crash(es) or unexpected shutdown(s) and {len(crashes)} app(s) that "
                        f"crashed or froze in the last 30 days" if sys_ev or crashes else
                        "no crashes in the last 30 days"),
            "system_events": [{"when": fmt(e["t"]), "kind": e["kind"], "text": e["text"]}
                              for e in ev.get("events", [])[:15]],
            "app_crashes": [{"app": a["name"], "kind": a["kind"], "count": a["count"], "last": fmt(a["last"])}
                            for a in ev.get("app_crashes", [])[:12]],
            "recent_boots": [{"when": fmt(b["t"]), "seconds_to_desktop": b["to_logon"]}
                             for b in ev.get("boots", [])[:5]],
        }

    def t_get_startup_apps(self):
        return [{"name": x.get("name"), "enabled": x.get("enabled"), "running_now": x.get("running"),
                 "memory_mb": _mb(x.get("mem"))} for x in self.ctx["startup"]() or []]

    def t_get_storage(self):
        s = self._snap()
        drives = [{"drive": p["mount"], "filesystem": p["fs"], "total_gb": _gb(p["total"]),
                   "free_gb": _gb(p["total"] - p["used"]), "used_pct": p["percent"]}
                  for p in s.get("partitions") or []]
        health = [{k: d.get(k) for k in ("name", "status", "life", "temp") if d.get(k) is not None}
                  for d in (s.get("temps") or {}).get("drives") or []]
        return {"drives": drives, "drive_health": health or "unknown"}


# --------------------------------------------------------------------------- #
# Answering: PerfMon picks the data, the model explains it
# --------------------------------------------------------------------------- #
# Small models running on a PC without a graphics card (the common case for a laptop) don't choose
# tools reliably and take minutes per turn. So PerfMon decides from the question which data is
# relevant, fetches it itself, and makes one model call that only has to explain it.
_SINHALA = re.compile(r"[඀-෿]")
TOPICS = (  # (tool, args or None for "work them out", words that ask for it) - English, Sinhala, Singlish
    ("get_history", None, r"yesterday|last (night|week|month|\d+ ?(hours?|days?))|past|earlier|history|"
                          r"today|this morning|ago|\bweek\b|ඊයේ|ඊයෙ|අද|පහුගිය|කලින්|iye|\bada\b|giya"),
    ("get_crashes", {}, r"crash|කඩා|වැටුණ|blue ?screen|bsod|freez|hang|froze|shut ?down|restart|reboot|error|"
                        r"not responding|ක්‍රෑෂ්|crash|hira|nawatun"),
    ("get_startup_apps", {}, r"start ?up|boot|start with windows|on startup|ආරම්භ|startup"),
    ("get_storage", {}, r"disk|drive|storage|space|ssd|hdd|\bfull\b|\bc:|clean ?up|ඉඩ|disk|ida"),
    ("get_top_apps", {"resource": "disk"}, r"disk (use|usage|activity|busy)|reading|writing|100% disk"),
    ("get_top_apps", {"resource": "network"}, r"network|internet|wi-?fi|download|upload|data usage|bandwidth|"
                                              r"ජාල|net eka"),
    ("get_top_apps", {"resource": "gpu"}, r"\bgpu\b|graphics|video card|ග්‍රැෆික්"),
    ("get_health", {}, r"health|overall|score|battery|condition|okay|ok\b|සෞඛ්‍ය|හොඳ|බැටරි|hondada"),
)
# What a Sinhala / Singlish question is about, in English, so a small model understands it
INTENTS = (
    (r"රත්|උෂ්ණ|රස්නෙ|රස්නය|\brath|heat|hot\b|temperature", "Is the PC too hot? Give the CPU temperature."),
    (r"හෙමින්|slow|හිර වෙ|lag|ස්ලෝ", "Why is the PC slow?"),
    (r"මතක|\bram\b|memory", "Which apps use the most memory?"),
    (r"කඩා|crash|වැටුණ", "Have any apps or Windows crashed recently? Name them."),
    (r"බැටරි|battery", "How is the battery?"),
    (r"ඉඩ|storage|disk", "How much free disk space is there?"),
    (r"startup|ආරම්භ", "Which startup apps could be turned off?"),
)
STEP_LABEL = {"get_live_status": "live readings", "get_history": "history", "get_crashes": "event log",
              "get_startup_apps": "startup apps", "get_storage": "drives", "get_top_apps": "busiest apps",
              "get_health": "health score"}

SYSTEM = """You are "Ask PerfMon", the assistant inside PerfMon, a performance monitor on this Windows PC.
You answer questions about this PC using ONLY the data given with each question. Never invent numbers or app names.

How to answer:
- Answer directly. Do not explain your reasoning or show your thinking.
- Start with a one-sentence answer, then up to 3 short bullet points with what to do. Simple words, no jargon.
- Round numbers. If the data doesn't cover the question, say so plainly.
- You can only look: tell the user how to fix things themselves, e.g. "Processes page > End task",
  "Startup & events page", "Tools > Cleanup".
- Ollama, "ollama app" and llama-server are the AI answering right now: never blame them or say to close them.
- Memory up to about 80% in use is normal for Windows. CPU up to about 85 °C is normal under load.
/no_think"""


def _window(q):
    """(hours_ago_start, hours_ago_end, label) for the period a question asks about."""
    now = time.time()
    lt = time.localtime(now)
    today_h = (now - time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))) / 3600
    m = re.search(r"(\d+)\s*(hour|hr|day)", q)
    if re.search(r"yesterday|ඊයේ|ඊයෙ|\biye\b", q):
        return today_h + 24, today_h, "yesterday"
    if m:
        n = int(m.group(1)) * (24 if m.group(2) == "day" else 1)
        return min(n, 24 * 30), 0, f"the last {m.group(1)} {m.group(2)}s"
    if re.search(r"week|7 days", q):
        return 24 * 7, 0, "the last 7 days"
    if re.search(r"month|30 days", q):
        return 24 * 30, 0, "the last 30 days"
    if re.search(r"today|this morning|\bada\b|අද", q):
        return max(today_h, 0.25), 0, "today"
    return 24, 0, "the last 24 hours"


def pick_data(question):
    """The tool calls whose data answers `question`, live readings always first."""
    q = question.lower()
    calls = [("get_live_status", {})]
    for name, args, words in TOPICS:
        if re.search(words, q) and (name, args) not in calls:
            if name == "get_history":
                start, end, _ = _window(q)
                args = {"hours_ago_start": start, "hours_ago_end": end}
            calls.append((name, args))
    return calls


def english_gloss(question):
    """For a Sinhala question, what it most likely asks, in English ("" if it isn't Sinhala)."""
    if not _SINHALA.search(question):
        return ""
    q = question.lower()
    return " ".join(g for words, g in INTENTS if re.search(words, q)) or "How is the PC doing right now?"


def _c(v):
    return "–" if v is None else f"{v:.0f} °C"


def key_facts(name, args, r):
    """The few numbers and names that answer a question, worked out by PerfMon itself and shown
    above the model's answer, so they are right even when a small model leaves them out."""
    if not isinstance(r, dict) or "error" in r:
        return [] if not isinstance(r, list) else _startup_facts(r)
    strip = lambda n: str(n).split(" (")[0]  # noqa: E731  drop our "(part of PerfMon…)" labels
    if name == "get_live_status":
        t = r.get("temps_c") if isinstance(r.get("temps_c"), dict) else {}
        out = [f"CPU {r['cpu_pct']:.0f}% · memory {r['memory_pct']:.0f}% "
               f"({r['memory_used_gb']} of {r['memory_total_gb']} GB)"
               + (f" · CPU {_c(t.get('cpu'))}" if t.get("cpu") is not None else "")
               + (" · throttling" if r.get("throttling") else "")]
        def firsts(apps):  # one entry per app name, and never PerfMon's own or the AI's processes
            seen = set()
            return [a for a in apps if "(" not in a["name"] and not (a["name"] in seen or seen.add(a["name"]))][:2]
        busy, mem = firsts(r.get("top_cpu", [])), firsts(r.get("top_memory", []))
        if busy:
            out.append("Most CPU now: " + ", ".join(f"{a['name']} {a['cpu_pct']:.0f}%" for a in busy))
        if mem:
            out.append("Most memory now: " + ", ".join(f"{a['name']} {a['memory_mb']:,} MB" for a in mem))
        return out
    if name == "get_history":
        if "period" not in r:
            return [r.get("note", "")]
        out = [f"{r['period']}: CPU avg {r['cpu_avg_pct'] or 0:.0f}% · memory peak {r['memory_peak_pct'] or 0:.0f}%"
               + (f" · CPU peak {_c(r['cpu_temp_peak_c'])}" if r.get("cpu_temp_peak_c") is not None else "")]
        if r.get("most_memory_apps"):
            out.append("Most memory: " + ", ".join(f"{strip(a['name'])} {a['peak_memory_mb']:,} MB"
                                                   for a in r["most_memory_apps"][:3]))
        if r.get("most_cpu_apps"):
            out.append("Most CPU: " + ", ".join(f"{strip(a['name'])} {a['avg_cpu_pct']:.0f}%"
                                                for a in r["most_cpu_apps"][:3]))
        return out
    if name == "get_crashes":
        items = [f"{e['text'].rstrip('.')} ({e['when']})" for e in r.get("system_events", [])[:2]]
        items += [f"{a['app']} {'froze' if a['kind'] == 'hang' else 'crashed'}"
                  f"{' ' + str(a['count']) + ' times' if a['count'] > 1 else ''} (last {a['last']})"
                  for a in r.get("app_crashes", [])[:4]]
        return items or ["No crashes in the last 30 days"]
    if name == "get_storage":
        return [f"Drive {d['drive'].rstrip(chr(92))} {d['free_gb']} GB free of {d['total_gb']} GB"
                for d in r.get("drives", [])]
    if name == "get_health":
        tips = r.get("tips") or []
        return [f"Health score {r.get('score')}/100"] + [t["text"] for t in tips[:2]]
    if name == "get_top_apps":
        return [f"{args.get('resource', '').title()}: " + ", ".join(strip(a["name"]) for a in r.get("apps", [])[:3])] \
            if r.get("apps") else []
    return []


def _startup_facts(apps):
    on = [a for a in apps if a.get("enabled")]
    heavy = sorted((a for a in on if a.get("memory_mb")), key=lambda a: -a["memory_mb"])[:3]
    return [f"{len(on)} of {len(apps)} startup apps are on"] + (
        ["Heaviest: " + ", ".join(f"{a['name']} {a['memory_mb']:,} MB" for a in heavy)] if heavy else [])


# --------------------------------------------------------------------------- #
# Fact check: small models often get numbers wrong, so a sentence with a number that
# isn't in PerfMon's data (or close to one) is taken out of the answer.
# --------------------------------------------------------------------------- #
_NUM_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(%|percent|gb|mb|°\s*c|degrees|c\b)", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9*\-])|\n+")


def known_numbers(data):
    """Every number in the data the model was given, with GB/MB conversions."""
    nums = set()

    def walk(v):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)):
            nums.add(float(v))
        elif isinstance(v, str):
            for m in re.finditer(r"\d+(?:\.\d+)?", v.replace(",", "")):
                nums.add(float(m.group()))
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x)
    walk([r for _, _, r in data])
    nums |= {80.0, 85.0, 90.0, 100.0}  # the normal ranges named in SYSTEM
    extra = set()
    for n in nums:
        extra |= {n / 1024, n * 1024, n / 1000, n * 1000}
    return nums | extra


def _supported(value, nums):
    return any(abs(value - n) <= max(1.5, abs(n) * 0.03) for n in nums)


def fact_check(text, data):
    """(checked text, number of sentences removed). Sentences whose numbers can't be found in
    PerfMon's data are dropped; everything else is kept as written."""
    nums = known_numbers(data)
    kept, removed = [], 0
    for line in text.split("\n"):
        parts = [p for p in _SENT.split(line) if p is not None]
        good = []
        for sent in parts:
            bad = [m for m in _NUM_UNIT.finditer(sent)
                   if not _supported(float(m.group(1).replace(",", "")), nums)]
            if bad:
                removed += 1
            else:
                good.append(sent)
        if good or not parts:
            kept.append(" ".join(good))
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return out, removed


# --------------------------------------------------------------------------- #
# Sinhala: PerfMon's own facts, translated with fixed phrases (always correct), because
# small local models write broken Sinhala.
# --------------------------------------------------------------------------- #
SI_PHRASES = [
    ("Most CPU now:", "දැන් වැඩිපුරම CPU පාවිච්චි කරන්නේ:"), ("Most memory now:", "දැන් වැඩිපුරම RAM පාවිච්චි කරන්නේ:"),
    ("Most memory:", "වැඩිපුරම RAM:"), ("Most CPU:", "වැඩිපුරම CPU:"), ("memory peak", "RAM උපරිමය"),
    ("CPU avg", "CPU සාමාන්‍යය"), ("CPU peak", "CPU උපරිම උෂ්ණත්වය"), ("throttling", "CPU එක වේගය අඩු කරනවා (throttling)"),
    ("Health score", "සෞඛ්‍ය ලකුණු"), ("No crashes in the last 30 days", "පහුගිය දින 30 තුළ crashes නෑ"),
    ("startup apps are on", "startup apps on කරලා තියෙනවා"), ("Heaviest:", "බරම ඒවා:"),
    (" GB free of ", " GB නිදහස්, මුළු "), ("Drive ", "Drive "), (" of ", " න් "), (" memory ", " RAM "),
    ("yesterday", "ඊයේ"), ("today", "අද"), ("the last 24 hours", "පහුගිය පැය 24"), ("the last 7 days", "පහුගිය දින 7"),
    ("the last 30 days", "පහුගිය දින 30"), ("froze", "හිර වුණා"), ("crashed", "crash වුණා"), (" times", " වතාවක්"),
]


def to_sinhala(fact):
    for en, si in SI_PHRASES:
        fact = fact.replace(en, si)
    return fact


def build_prompt(question, data, info):
    lt = time.localtime()
    pc = ", ".join(str(x) for x in (info.get("cpu"), info.get("os"),
                                    f"{_gb(info.get('ram_total'))} GB RAM" if info.get("ram_total") else None) if x)
    parts = [f"PC: {pc or 'unknown'}. Local time: {time.strftime('%A %d %B %Y, %H:%M', lt)}."]
    for name, args, result in data:
        label = STEP_LABEL.get(name, name)
        if name == "get_history":
            label = f"history for {result.get('period', 'that period')}"
        elif name == "get_top_apps":
            label = f"busiest apps by {args.get('resource')}"
        parts.append(f"[{label}]\n" + json.dumps(result, default=str, separators=(",", ":"))[:MAX_TOOL_CHARS])
    # small local models write broken Sinhala, so a Sinhala question gets a plain English answer
    lang = ("simple English (the question is in Sinhala; first restate it in English in a few words)"
            if _SINHALA.search(question) else "the same language as the question")
    gloss = english_gloss(question)
    parts.append(f"Question: {question}" + (f"\n(In English: {gloss})" if gloss else "") + f"\nAnswer in {lang}.")
    return "\n\n".join(parts)


def clean_history(msgs):
    """Only plain user/assistant text from the page, newest last, capped."""
    out = []
    for m in msgs if isinstance(msgs, list) else []:
        if isinstance(m, dict) and m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            text = m["content"].strip()[:4000]
            if text:
                out.append({"role": m["role"], "content": text})
    return out[-MAX_HISTORY:]


def ask(model, history, tools, info, chat=None, cancel=None):
    """Answer the last user message in `history`. Yields events for the page:
    {"type": "tool", "name"} for each kind of data looked at, {"type": "token", "text"} as the answer
    streams, and finally {"type": "done", "text"} or {"type": "error", "message"}."""
    history = clean_history(history)
    if not history or history[-1]["role"] != "user":
        yield {"type": "error", "message": "Ask a question first."}
        return
    if chat is None:
        chat = lambda m, ms, t: chat_stream(m, ms, t, cancel)  # noqa: E731
    question = history[-1]["content"]
    data = []
    for name, args in pick_data(question):
        yield {"type": "tool", "name": name}
        data.append((name, args, tools.run(name, args)))
    # live numbers only when the question is about right now; otherwise the topic's own facts
    shown = data if len(data) == 1 else data[1:]
    facts = [f for name, args, r in shown for f in key_facts(name, args, r) if f]
    sinhala = bool(_SINHALA.search(question))
    if facts:
        yield {"type": "facts", "items": [to_sinhala(f) for f in facts] if sinhala else facts, "sinhala": sinhala}
    # earlier turns as plain text (their data isn't repeated: it keeps the prompt, and the wait, short)
    msgs = [{"role": "system", "content": SYSTEM}] + history[-(MAX_HISTORY // 2):-1]
    msgs.append({"role": "user", "content": build_prompt(question, data, info)})
    try:
        final = None
        for kind, val in chat(model, msgs, []):
            if kind == "token":
                yield {"type": "token", "text": val}
            elif kind == "thinking":
                yield {"type": "thinking"}
            else:
                final = val
        text, removed = fact_check(strip_think(final["content"]) if final else "", data)
        yield {"type": "done", "text": text, "removed": removed}
    except OllamaError as e:
        if not (cancel and cancel.cancelled):
            yield {"type": "error", "message": str(e)}
    except (OSError, ValueError):
        if not (cancel and cancel.cancelled):  # a stopped question ends here, as its connection was shut
            raise
