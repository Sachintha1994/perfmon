"""Browser smoke test: starts the real server headless, opens every page in Chromium and fails on
any JavaScript error. Skipped when Playwright isn't installed (CI installs it in the ui job)."""
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def app_url(tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    env = {**os.environ, "PERFMON_NO_BROWSER": "1", "PYTHONUNBUFFERED": "1",
           "HOME": str(home), "APPDATA": str(home), "LOCALAPPDATA": str(home)}
    p = subprocess.Popen([sys.executable, "server.py"], cwd=ROOT, env=env, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True)
    url, end = None, time.time() + 60
    while time.time() < end and url is None:
        line = p.stdout.readline()
        if not line and p.poll() is not None:
            break
        if "running at " in line:
            url = line.split("running at ", 1)[1].strip()
    if not url:
        p.kill()
        pytest.fail("server didn't start")
    yield url
    p.kill()
    p.wait(10)


def test_every_page_loads_without_errors(app_url):
    with sync_api.sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(app_url)
        page.wait_for_selector("#p-overview.on")
        page.wait_for_function("document.querySelector('#navProcs') !== null")
        pages = page.eval_on_selector_all("#nav a[data-page]", "as => as.map(a => a.dataset.page)")
        assert len(pages) >= 10
        for name in pages:
            page.click(f'#nav a[data-page="{name}"]')
            page.wait_for_selector(f"#p-{name}.on")
            page.wait_for_timeout(300)
        page.click('#nav a[data-page="tools"]')
        page.click("#tsRun")
        page.wait_for_function("document.querySelectorAll('#tsList .li').length >= 5", timeout=30000)
        assert page.text_content("#tsVerdict").strip() not in ("", "Checking…")
        page.click("#askFab")
        page.wait_for_selector("#askPanel:not([hidden]) #askInput")
        page.keyboard.press("Escape")
        page.wait_for_selector("#askPanel", state="hidden")
        page.click('#nav a[data-page="history"]')
        page.wait_for_selector("#spikeList .empty, #spikeList details")
        page.click('#nav a[data-page="settings"]')
        page.fill("#ruleApp", "chrome")
        page.fill("#ruleValue", "3")
        page.click("#ruleAdd")
        page.wait_for_function("document.querySelector('#ruleList').textContent.includes('chrome.exe memory above 3 GB')")
        page.click("#ruleList button")
        page.wait_for_selector("#ruleList .empty")
        b.close()
    assert errors == [], errors
