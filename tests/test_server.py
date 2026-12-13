"""HTTP security boundaries and update verification, against a real local server."""
import base64
import http.client
import json
import threading
from collections import deque

import pytest

import features
import server


def test_version_compare():
    assert server._ver("v1.10.0") > server._ver("1.9.9")
    assert server._ver("1.5.1-beta") == (1, 5, 1)
    assert server._ver("garbage") == (0,)


def test_release_signature():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    key = Ed25519PrivateKey.generate()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    data = b"installer bytes"
    sig = base64.b64encode(key.sign(data)).decode()
    orig, server.UPDATE_PUBLIC_KEY = server.UPDATE_PUBLIC_KEY, pub
    try:
        assert server.verify_release_signature(data, sig)
        assert not server.verify_release_signature(data + b"x", sig)
        assert not server.verify_release_signature(data, "not base64!")
    finally:
        server.UPDATE_PUBLIC_KEY = orig


def test_qnum():
    assert server._qnum({"h": ["2"]}, "h", 24) == 2.0
    assert server._qnum({"h": ["abc"]}, "h", 24) == 24.0
    assert server._qnum({"h": ["nan"]}, "h", 24) == 24.0
    assert server._qnum({"h": ["inf"]}, "h", 7, int) == 7
    assert server._qnum({}, "h", 7, int) == 7


class FakeSampler:
    def __init__(self):
        self.cond = threading.Condition()
        full = {"cpu": 1.0, "procs_cpu": [{"name": "a"}], "procs_mem": [], "procs_io": [], "procs_net": [],
                "alerts": [], "partitions": []}
        self.history = deque([dict(full, cpu=float(i)) for i in range(3)])
        self.latest = self.history[-1]
        self.seq = 3


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "sampler", FakeSampler())
    monkeypatch.setattr(server, "settings", features.Settings(tmp_path / "s.json"))
    srv = server.ExclusiveServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


def req(port, method, path, headers=None, body=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, path, body=body, headers={"Host": f"127.0.0.1:{port}", **(headers or {})})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, dict(r.getheaders()), data


def cookie():
    return {"Cookie": f"pmsess={server.SESSION}"}


def test_requires_session(live):
    assert req(live, "GET", "/api/history")[0] == 403
    assert req(live, "GET", "/api/history", {"Cookie": "pmsess=wrong"})[0] == 403


def test_blocks_dns_rebinding(live):
    assert req(live, "GET", "/api/history", {**cookie(), "Host": "evil.example"})[0] == 403


def test_session_link_sets_cookie(live):
    status, headers, _ = req(live, "GET", f"/?k={server.SESSION}")
    assert status == 302 and headers["Location"] == "/"
    assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]


def test_history_keeps_process_lists_only_on_newest(live):
    status, _, body = req(live, "GET", "/api/history", cookie())
    hist = json.loads(body)
    assert status == 200 and [h["cpu"] for h in hist] == [0.0, 1.0, 2.0]
    assert all("procs_cpu" not in h for h in hist[:-1])
    assert hist[-1]["procs_cpu"] == [{"name": "a"}]


def test_post_needs_custom_header(live):
    body = json.dumps({"units": "F"})
    assert req(live, "POST", "/api/settings", cookie(), body)[0] == 403
    status, _, _ = req(live, "POST", "/api/settings", {**cookie(), "X-PerfMon": "1",
                                                      "Content-Type": "application/json"}, body)
    assert status == 200 and server.settings.get("units") == "F"


def test_remote_view_needs_token_and_is_read_only(live, tmp_path):
    srv = server.ExclusiveServer(("127.0.0.1", 0), server.RemoteHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    try:
        token = server.settings.get("remote", "token")
        assert req(port, "GET", "/api/info")[0] == 403
        assert req(port, "GET", "/api/startup?token=" + token)[0] == 403  # not on the read-only list
        status, _, body = req(port, "GET", "/api/settings?token=" + token)
        assert status == 200 and json.loads(body) == {"units": "C"}  # no token or peers leaked
        assert req(port, "POST", "/api/settings", {"X-PerfMon": "1"}, "{}")[0] == 403
    finally:
        srv.shutdown()


def test_serves_split_ui_assets(live):
    status, _, page = req(live, "GET", "/", cookie())
    assert status == 200 and b'href="/app.css"' in page and b'src="/app.js"' in page and b'src="/lumen.js"' in page
    for path, ctype in (("/app.css", "text/css"), ("/app.js", "text/javascript"), ("/lumen.js", "text/javascript")):
        status, headers, body = req(live, "GET", path, cookie())
        assert status == 200 and headers["Content-Type"].startswith(ctype) and body
    assert req(live, "GET", "/app.js")[0] == 403          # still needs the session
    assert req(live, "GET", "/server.py", cookie())[0] == 404


def test_quit_app_does_not_recurse(monkeypatch):
    """Destroying a window fires its closing event, which calls quit_app again: that must not loop."""
    import threading as th
    exits, destroyed = [], []

    class Win:
        def destroy(self):
            destroyed.append(self)
            server.quit_app()  # what the closing handler used to do

    monkeypatch.setattr(server, "_quit_lock", th.Lock())
    monkeypatch.setattr(server, "tray", None)
    monkeypatch.setattr(server, "overlay_window", None)
    monkeypatch.setattr(server, "main_window", Win())
    monkeypatch.setattr(server.os, "_exit", exits.append)
    server.quit_app()
    assert len(destroyed) == 1 and exits == [0]
    server.quit_app()  # a later call does nothing
    assert exits == [0]


def test_quit_from_close_event_leaves_closing_window_alone(monkeypatch):
    import threading as th
    destroyed = []

    class Win:
        def destroy(self):
            destroyed.append(self)

    monkeypatch.setattr(server, "_quit_lock", th.Lock())
    monkeypatch.setattr(server, "tray", None)
    monkeypatch.setattr(server, "overlay_window", None)
    monkeypatch.setattr(server, "main_window", Win())
    monkeypatch.setattr(server.os, "_exit", lambda code: None)
    server.quit_app(from_close_event=True)
    assert destroyed == []


def test_ask_streams_events_and_needs_header(live, monkeypatch):
    import assistant

    def fake_ask(model, messages, tools, info, cancel=None):
        assert messages == [{"role": "user", "content": "hi"}] and model == assistant.DEFAULT_MODEL
        yield {"type": "tool", "name": "get_live_status"}
        yield {"type": "done", "text": "All good"}
    monkeypatch.setattr(assistant, "ask", fake_ask)
    monkeypatch.setattr(server, "system_info", lambda: {})
    body = json.dumps({"messages": [{"role": "user", "content": "hi"}]})
    assert req(live, "POST", "/api/ask", cookie(), body)[0] == 403
    status, headers, data = req(live, "POST", "/api/ask", {**cookie(), "X-PerfMon": "1"}, body)
    assert status == 200 and headers["Content-Type"] == "application/x-ndjson"
    assert [json.loads(x) for x in data.splitlines()] == [{"type": "tool", "name": "get_live_status"},
                                                          {"type": "done", "text": "All good"}]


def test_ask_stops_the_model_when_the_page_goes_away(live, monkeypatch):
    import socket
    import time
    import assistant
    seen = {}

    def slow_ask(model, messages, tools, info, cancel=None):
        seen["cancel"] = cancel
        t0 = time.time()
        while not cancel.cancelled and time.time() - t0 < 5:  # a model "thinking", sending nothing
            time.sleep(0.05)
        seen["secs"] = time.time() - t0
        yield {"type": "done", "text": ""}
    monkeypatch.setattr(assistant, "ask", slow_ask)
    monkeypatch.setattr(server, "system_info", lambda: {})
    body = b'{"messages": [{"role": "user", "content": "hi"}]}'
    s = socket.create_connection(("127.0.0.1", live))
    s.sendall(b"POST /api/ask HTTP/1.1\r\nHost: 127.0.0.1\r\nX-PerfMon: 1\r\n"
              + f"Cookie: pmsess={server.SESSION}\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
    time.sleep(0.5)
    s.close()  # the user pressed Stop
    for _ in range(60):
        if "secs" in seen:
            break
        time.sleep(0.1)
    assert seen["cancel"].cancelled and seen["secs"] < 4


def test_windows_accent_is_none_off_windows(monkeypatch):
    monkeypatch.setattr(server.sys, "platform", "linux")
    assert server.windows_accent() is None
    assert "accent" in server.system_info()
