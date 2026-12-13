"""Title bar colouring: colour parsing and safe no-op behaviour off Windows."""
import json
import sys

import pytest

import server
import titlebar
import test_server
from test_server import cookie, req

live = test_server.live  # reuse the real local server fixture


def test_parse_hex():
    assert titlebar.parse_hex("#060814") == (6, 8, 20)
    assert titlebar.parse_hex(" e6e9f8 ") == (0xe6, 0xe9, 0xf8)
    for bad in (None, "", "#fff", "rgba(0,0,0,1)", "#gggggg", "#12345678", 5):
        assert titlebar.parse_hex(bad) is None


def test_colorref_is_bgr():
    assert titlebar.colorref((0x11, 0x22, 0x33)) == 0x332211


@pytest.mark.skipif(sys.platform == "win32", reason="checks the non-Windows no-op")
def test_apply_is_noop_off_windows():
    assert titlebar.apply("PerfMon — Performance Monitor", "#060814", "#eef1ff", True) is False
    assert titlebar.find_window("anything") is None


def test_titlebar_endpoint_without_window(live, monkeypatch):
    monkeypatch.setattr(server, "main_window", None)
    body = json.dumps({"bg": "#060814", "fg": "#eef1ff", "dark": True})
    assert req(live, "POST", "/api/titlebar", cookie(), body)[0] == 403  # needs X-PerfMon
    status, _, data = req(live, "POST", "/api/titlebar", {**cookie(), "X-PerfMon": "1",
                                                          "Content-Type": "application/json"}, body)
    assert status == 200 and json.loads(data) == {"ok": False}
