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
DEFAULT_MODEL = "qwen3:4b"
SUGGESTED_MODELS = ("qwen3:4b", "qwen3:1.7b", "llama3.2:3b", "qwen3:8b")
MAX_STEPS = 4            # model turns per question (each may call tools)
NUM_CTX = 8192           # Ollama's default 4096 overflows once two or three tool results are in
NUM_PREDICT = 800        # cap on one answer, so a rambling model can't keep a CPU-only PC busy for long
# Ollama's own processes: when the model is running they are the busiest apps, and that's expected
AI_PROCESSES = {"ollama.exe", "ollama app.exe", "llama-server.exe", "ollama_llama_server.exe", "ollama"}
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
    body = {"model": model, "messages": messages, "tools": tools, "stream": True, "keep_alive": "15m",
            "options": {"temperature": 0.2, "num_ctx": NUM_CTX, "num_predict": NUM_PREDICT}}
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
def _fn(name, description, props=None, required=()):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props or {}, "required": list(required)}}}


TOOLS = [
    _fn("get_live_status", "Current CPU, memory, disk, network, GPU, temperatures, battery, throttling and "
        "the apps using the most CPU and memory right now. Use for 'why is my PC slow now' questions."),
    _fn("get_top_apps", "The apps using the most of one resource right now.",
        {"resource": {"type": "string", "enum": ["cpu", "memory", "disk", "network", "gpu"]}}, ["resource"]),
    _fn("get_history", "Averages, peaks, the hungriest apps and alerts over a past period. hours_ago_start "
        "is how far back the period begins, hours_ago_end where it ends (0 = now). For 'yesterday' use the "
        "hours since yesterday's midnight given in the system prompt.",
        {"hours_ago_start": {"type": "number"}, "hours_ago_end": {"type": "number"}}, ["hours_ago_start"]),
    _fn("get_health", "PerfMon's 0-100 health score for the last 24 hours with the reasons points were lost."),
    _fn("get_crashes", "Blue screens, unexpected shutdowns, crashed or frozen apps and boot times from the "
        "Windows event log (last 30 days)."),
    _fn("get_startup_apps", "Apps that start with Windows and whether each is enabled."),
    _fn("get_storage", "Drives with total size, used space and free space, and drive health if known."),
]


def _gb(b):
    return None if b is None else round(b / 1024 ** 3, 1)


def _mb(b):
    return None if b is None else round(b / 1024 ** 2)


def _app(p, *keys):
    name = p.get("name") or "?"
    if name.lower() in AI_PROCESSES:
        name += " (the AI model answering this question - expected, not a problem)"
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
        s = self.ctx["store"].summary(start, until=now - end * 3600)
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
            "hungriest_apps": [{"name": a["name"], "avg_cpu_pct": _round(a["cpu"]),
                                "peak_memory_mb": _mb(a["mem"])} for a in s["apps"]],
            "apps_note": "apps are the top CPU users each minute; peak_memory_mb is their highest memory then",
            "alerts": [{"when": fmt(e["t"]), "kind": e["kind"], "text": e["text"]} for e in s["events"][:15]],
        }

    def t_get_health(self):
        return self.ctx["health"]()

    def t_get_crashes(self):
        ev = self.ctx["events"]() or {}
        fmt = lambda t: time.strftime("%d %b %H:%M", time.localtime(t))
        return {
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
# The agent loop
# --------------------------------------------------------------------------- #
SYSTEM = """You are "Ask PerfMon", the assistant inside PerfMon, a performance monitor running on this Windows PC.
Answer the user's questions about this PC's speed, temperatures, memory, battery, storage, crashes and apps.

Rules:
- Always call a tool to get real numbers before answering about the PC. Never invent numbers or app names.
- You can only look. You cannot close apps or change settings. When something should be done, tell the user
  how to do it themselves (e.g. "Processes page -> End task", "Startup & events page", "Tools -> Cleanup").
- Be short and practical: the likely cause first, then 1-3 concrete tips. Use simple words, no jargon.
- Use bullet points for lists. Round numbers. Say "about" for estimates.
- Reply in the same language the user writes in.
- If a tool says data is unknown or missing, say so plainly.
- Ollama / llama-server is the AI model answering right now. Never blame it or tell the user to end it.
- The current readings and health score are below, so for questions about right now answer straight away
  without calling a tool. Call tools only for other things (history, crashes, startup apps, drives, one resource).

PC: {pc}
Local time now: {now}. Yesterday's midnight was {midnight_h:.1f} hours ago; today's midnight was {today_h:.1f} hours ago.

Current readings: {live}
Health score: {health}"""


def system_prompt(info, live="unknown", health="unknown"):
    now = time.time()
    lt = time.localtime(now)
    today = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    pc = ", ".join(str(x) for x in (info.get("cpu"), info.get("os"),
                                    f"{_gb(info.get('ram_total'))} GB RAM" if info.get("ram_total") else None) if x)
    return SYSTEM.format(pc=pc or "unknown", now=time.strftime("%A %d %B %Y, %H:%M", lt),
                         today_h=(now - today) / 3600, midnight_h=(now - today) / 3600 + 24,
                         live=live, health=health)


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
    {"type": "tool", "name"}, {"type": "token", "text"}, {"type": "reset"} (drop streamed text: the model
    went on to call a tool), and finally {"type": "done", "text"} or {"type": "error", "message"}."""
    history = clean_history(history)
    if not history or history[-1]["role"] != "user":
        yield {"type": "error", "message": "Ask a question first."}
        return
    if chat is None:
        chat = lambda m, ms, t: chat_stream(m, ms, t, cancel)  # noqa: E731
    # Give the model the live readings and health score up front: on a PC without a graphics card each
    # model turn takes minutes, and most questions are about right now, so this saves a whole tool round.
    dump = lambda name: json.dumps(tools.run(name, {}), default=str, separators=(",", ":"))  # noqa: E731
    msgs = [{"role": "system", "content": system_prompt(info, dump("get_live_status"), dump("get_health"))}]
    msgs += history
    try:
        for step in range(MAX_STEPS):
            # last step: no tools, so the model has to answer with what it has
            offer = TOOLS if step < MAX_STEPS - 1 else []
            streamed, final = False, None
            for kind, val in chat(model, msgs, offer):
                if kind == "token":
                    streamed = True
                    yield {"type": "token", "text": val}
                elif kind == "thinking":
                    yield {"type": "thinking"}
                else:
                    final = val
            calls = final["tool_calls"] if final else []
            if not calls:
                yield {"type": "done", "text": final["content"] if final else ""}
                return
            if streamed:
                yield {"type": "reset"}
            msgs.append({"role": "assistant", "content": final["content"], "tool_calls": calls})
            for c in calls:
                f = c.get("function") or {}
                name, args = f.get("name"), f.get("arguments") or {}
                if isinstance(args, str):  # some models send the arguments as a JSON string
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                yield {"type": "tool", "name": name}
                result = json.dumps(tools.run(name, args if isinstance(args, dict) else {}), default=str)
                msgs.append({"role": "tool", "tool_name": name, "content": result[:MAX_TOOL_CHARS]})
        yield {"type": "done", "text": "Sorry, I couldn't work that out. Try asking in a simpler way."}
    except OllamaError as e:
        if not (cancel and cancel.cancelled):
            yield {"type": "error", "message": str(e)}
    except (OSError, ValueError):
        if not (cancel and cancel.cancelled):  # a stopped question ends here, as its connection was shut
            raise
