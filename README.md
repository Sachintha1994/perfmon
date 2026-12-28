<p align="center">
  <img src="packaging/icon.png" width="96" alt="PerfMon icon">
</p>

<h1 align="center">PerfMon</h1>

<p align="center">
  A live performance monitor and benchmark for Windows laptops and PCs —<br>
  real-time graphs for CPU, memory, disk, network, battery and temperatures in a clean desktop app,<br>
  with five looks to pick from (Lumen, Aurora, Fluent, Neon, Ember), each in dark and light.
</p>

<p align="center">
  <a href="https://github.com/Sachintha1994/perfmon/releases/latest/download/PerfMon-Setup.exe"><img alt="Download PerfMon for Windows" src="https://img.shields.io/badge/Download-PerfMon--Setup.exe-2a6ff0?style=for-the-badge&logo=windows&logoColor=white"></a>
  <br>
  <sub>Windows 10/11 · 64-bit · ~23 MB · <a href="https://github.com/Sachintha1994/perfmon/releases/latest">release notes &amp; checksums</a></sub>
</p>

<p align="center">
  <img src="docs/screenshot.png" alt="PerfMon Overview in the Aurora style: what is slowing the PC, CPU, memory, drive and battery gauges, the live CPU usage chart with per-core load, and the sidebar with live CPU, memory and drive meters" width="900">
</p>

## Features

- **Live dashboard (1-second refresh)** — a **"What's slowing my PC?"** card that names the biggest cause (and can end the app), animated ring gauges for CPU, memory, system drive and battery, the CPU chart and per-core load right below them, live download/upload in Mbps and an internet speed test, with a health badge that tells you at a glance whether the machine is running smoothly or under load. Live CPU, memory and drive meters stay visible in the sidebar on every page.
- **Live graphs (last 5 minutes)** — CPU usage (with average, peak and clock speed), RAM and page file, disk read/write, and network download/upload. Hover any graph for exact values at that moment.
- **Per-core load** — a fill bar for every logical processor.
- **Temperatures** — CPU package, every P-/E-core, SSD (with its warning/critical limits) and GPU, with a live chart, peak values, a Thermals page listing every sensor, and Normal / Warm / Hot / Critical status. Works out of the box with the installer ([details](#temperature-monitoring)).
- **Processes** — the top 15 apps by CPU, memory, **GPU**, disk & network I/O or open connections (plus download/upload speed per app when run as administrator), with a name filter and **End task** (shown when you hover a row, so the table stays calm).
- **Hardware** — GPU load, clocks, memory, temperature and power for Intel, AMD and NVIDIA; live power draw (CPU package, whole platform, graphics, battery); battery health (capacity left vs. new, wear); **CPU throttling detection**; fan speeds and voltages where the PC reports them.
- **Storage** — used / free space for every drive, plus **drive health**: life left, temperature, power-on hours, data written, spare blocks, with a Good / Fair / Critical rating.
- **Network** — Wi-Fi signal, speed, band and security; ping, packet loss and jitter to your router and the internet; which apps are online.
- **History** — every 10 seconds saved to a local database (1 / 7 / 30 days): CPU, memory, temperatures, battery and power charts for the last hour, day, week or month, a **health score** with plain-language tips, a **battery report** (time on battery, drain per hour, how long a full charge lasts, capacity over time), the hungriest apps and minutes spent throttling or maxed out.
- **Ask PerfMon (AI chat)** — ask in plain words ("Why is my PC slow right now?", "What used the most memory yesterday?") and get an answer from an AI model that runs **on your own PC** with [Ollama](https://ollama.com) (free, open source; nothing leaves the computer). PerfMon picks the data that fits the question (live readings, history, health score, crash log, startup apps, drives) and the model explains it; the chat shows which data was used. It can only look: it never closes apps or changes settings. One-time setup: install Ollama, then PerfMon downloads the model for you (default `qwen3:1.7b`, about 1.4 GB, fast enough on a laptop without a graphics card). With a graphics card, `qwen3:4b` or `qwen3:8b` give better answers: pick one in the Ask PerfMon chat. Open it with the round button at the bottom right of any page.
- **Alerts** — Windows notifications when the CPU is too hot, maxed out, memory is full, a drive is almost full, the battery is low, the CPU throttles or a drive's health turns critical. Limits are adjustable, and you can add your own rules, such as "chrome.exe memory above 4 GB for 2 min".
- **Startup & events** — startup apps with on/off switches (like Task Manager), boot-to-sign-in time, blue screens and unexpected shutdowns, and apps that crashed or froze in the last 30 days.
- **Troubleshooter** — "Is my PC slow? Find out why" on the Tools page checks CPU, memory, heat, disk, startup apps, restarts and the power plan, and offers a one-click fix.
- **Tools** — cleanup (temp files, crash dumps, thumbnail cache, Recycle Bin), large-file finder, power-plan switcher, CPU **stress test** with a cooling verdict, CSV export of history and a printable **system report**.
- **Tray icon & mini overlay** — closing the window keeps PerfMon in the tray (live CPU % on the icon, alerts keep working); a small always-on-top overlay shows CPU, memory, temperature and network.
- **Game mode** — a small overlay with FPS, CPU and GPU while a full-screen game runs (FPS needs PerfMon to run as administrator).
- **Remote view & other PCs** — optionally view this PC's dashboard from a phone or another PC on your network (read-only, link with a secret token), and watch several PCs from one dashboard.
- **Benchmark** — a ~20 second test of single-core CPU, multi-core CPU, memory bandwidth and disk read/write speed, producing an overall score. Results are saved so you can track scores over time.
- **Built-in updates** — PerfMon tells you when a new version is out and can download, verify and install it for you ([details](#updating)).
- **Five styles, dark and light** — pick a look under **Settings → Appearance**: **Lumen** (frosted glass with a warm orange glow; the default), **Aurora** (frosted glass, cyan to violet), **Fluent** (calm Windows 11 grey and blue), **Neon** (black with an electric green glow) or **Ember** (the classic graphite and orange). Every style has a dark and a light theme (the **Theme** button at the bottom of the sidebar). Your choice is remembered on this PC.
- **Keyboard friendly** — the sidebar navigation works with Tab and Enter, focus is always clearly visible, and small text meets contrast guidelines.
- **Settings** — °C / °F, refresh rate (1, 2 or 5 s), history length, alert limits, tray behaviour, appearance.

### Styles

<table>
  <tr>
    <td><img src="docs/style-fluent.png" alt="Overview page in the Fluent style: Windows 11 grey and blue"><br><sub><b>Fluent</b> · calm Windows 11 grey and blue</sub></td>
    <td><img src="docs/style-neon.png" alt="Overview page in the Neon style: black with electric green accents"><br><sub><b>Neon</b> · black with an electric green glow</sub></td>
  </tr>
  <tr>
    <td><img src="docs/style-ember.png" alt="Overview page in the Ember style: graphite and orange"><br><sub><b>Ember</b> · the classic graphite and orange</sub></td>
    <td><img src="docs/style-aurora-light.png" alt="Overview page in the Aurora style with the light theme"><br><sub><b>Aurora, light theme</b> · every style also comes in light</sub></td>
  </tr>
</table>

Switch styles under **Settings → Appearance**:

<p align="center">
  <img src="docs/settings.png" alt="Settings page with the Appearance card: Aurora, Fluent, Neon and Ember style tiles, plus units, refresh rate and alert limits" width="900">
</p>

### Screenshots

<table>
  <tr>
    <td><img src="docs/processes.png" alt="Processes page: top apps sorted by CPU, memory, GPU, disk or network, with app icons, a name filter and End task on hover"><br><sub><b>Processes</b> · top apps by CPU, memory, GPU, disk, network</sub></td>
    <td><img src="docs/thermals.png" alt="Thermals page: thermal status verdict, CPU, SSD and hottest-core gauges, temperature history and per-core tiles"><br><sub><b>Thermals</b> · CPU, core, SSD and GPU temperatures</sub></td>
  </tr>
  <tr>
    <td><img src="docs/hardware.png" alt="Hardware page: GPU load and memory, live power draw chart, battery health, CPU throttling status, fans and voltages"><br><sub><b>Hardware</b> · GPU, power draw, battery health, throttling</sub></td>
    <td><img src="docs/history.png" alt="History page: health score with tips, 24-hour summary, activity-by-hour heatmap, CPU and memory chart"><br><sub><b>History</b> · health score, activity heatmap, long-term charts</sub></td>
  </tr>
  <tr>
    <td><img src="docs/network.png" alt="Network page: Wi-Fi signal and details, ping chart to the router and internet, speed test history with automatic tests, apps using the internet"><br><sub><b>Network</b> · Wi-Fi, ping, speed test history, apps online</sub></td>
    <td><img src="docs/tools.png" alt="Tools page: cleanup with sizes per category, power plan switcher, export buttons and the stress test"><br><sub><b>Tools</b> · cleanup, power plans, stress test, export</sub></td>
  </tr>
</table>

Everything stays on your PC. The only network traffic PerfMon creates on its own is the update check (GitHub) and a small ping every 5 seconds to measure connection quality (`1.1.1.1` by default; change or turn off under Settings).

## Download & install

### ⬇ [Download PerfMon-Setup.exe](https://github.com/Sachintha1994/perfmon/releases/latest/download/PerfMon-Setup.exe)

This link always gets the newest version. Older versions and SHA-256 checksums are on the [Releases page](https://github.com/Sachintha1994/perfmon/releases).

1. **Download** [`PerfMon-Setup.exe`](https://github.com/Sachintha1994/perfmon/releases/latest/download/PerfMon-Setup.exe).
2. **Run it.** If Windows shows *"Windows protected your PC"*, click **More info → Run anyway** (the installer isn't code-signed yet).
3. **Click "Yes"** on the administrator prompt. Setup needs it once, to install the temperature sensor driver.
4. **Click through the wizard** and keep *"Enable temperature monitoring"* ticked, then **Finish**. PerfMon opens straight away.

- **Everything is included** — the installer also sets up temperature monitoring (LibreHardwareMonitor + the PawnIO sensor driver), so temperatures work straight away with no extra downloads.
- Asks for administrator rights once (to install the sensor driver and a sign-in task); PerfMon itself runs as a normal app.
- Optional desktop shortcut and "start when I sign in" option. Temperature monitoring can be unticked during setup.
- Uninstall from **Settings → Apps** like any other program.

Requires Windows 10 (1809 or later) or Windows 11, 64-bit, with the Microsoft Edge WebView2 runtime, which is preinstalled on Windows 11.

> **Windows SmartScreen:** the installer isn't code-signed yet, so Windows may show "Windows protected your PC". Click **More info → Run anyway**. Each release lists the installer's SHA-256 so you can verify the download.

> **Upgrading from 1.0 or 1.1:** those versions installed per-user (in `%LOCALAPPDATA%\Programs\PerfMon`), while 1.2+ installs to Program Files. Uninstall the old version from **Settings → Apps** first so you don't end up with two copies. If you had installed LibreHardwareMonitor separately, exit it (tray icon → **Exit**) before installing, as it would occupy the port the bundled copy uses; you can then uninstall it.

## Updating

PerfMon checks GitHub for a newer release shortly after it starts and every few hours. When one is available:

- an **Update to vX.Y.Z** button appears at the bottom of the sidebar, and
- the **System** page shows an **Updates** card with **Download & install**, a link to what's new, and **Check for updates** to check right away.

**Download & install** downloads `PerfMon-Setup.exe` from the latest GitHub release and checks it twice: against the SHA-256 that GitHub publishes for the file, and against the release's Ed25519 signature (`PerfMon-Setup.exe.sig`). The signing key is kept offline by the maintainer and never touches GitHub, so even someone who took over the GitHub account couldn't publish an installer that PerfMon would run. If either check fails, the file is deleted and nothing is installed. (From 1.4.0 on, unsigned updates are refused. Versions 1.2.2–1.3.2 only check the SHA-256.) Then it starts the installer, which asks for administrator permission once. PerfMon closes, is upgraded in place with your previous setup choices, and reopens on the new version.

The update check is a single anonymous request to the public GitHub API (`api.github.com/repos/Sachintha1994/perfmon/releases/latest`). No data about your computer is sent. If you're offline, the check just fails quietly. You can always update manually by running the newest installer from the [download link](https://github.com/Sachintha1994/perfmon/releases/latest/download/PerfMon-Setup.exe).

## Temperature monitoring

<p align="center">
  <img src="docs/thermals.png" alt="PerfMon Thermals page: thermal status verdict, CPU, SSD and hottest-core gauges, 5-minute temperature history, per-core temperature tiles and a sensor sheet grouped by hardware" width="900">
</p>

Windows doesn't provide a standard way for normal (non-admin) apps to read CPU temperature — reading it needs a low-level hardware driver. PerfMon therefore reads temperatures from the free, open-source [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) running in the background, while PerfMon itself stays an ordinary non-admin app.

**With the installer, there's nothing to set up.** It bundles and configures:

| Component | What it's for | Where it goes |
|---|---|---|
| LibreHardwareMonitor 0.9.6 (MPL-2.0) | Reads CPU, SSD and GPU sensors | `PerfMon\LibreHardwareMonitor\`, preset to serve data on `127.0.0.1:8085` only and stay in the tray |
| PawnIO 2.2.0 (GPL-2.0) | Signed kernel driver LibreHardwareMonitor uses for CPU sensors | System-wide (skipped if already installed) |
| Scheduled task `\PerfMon\Sensors` | Starts LibreHardwareMonitor elevated at sign-in, without a UAC prompt each time — also on battery | Task Scheduler |

PerfMon also starts the task itself if temperatures aren't available when it opens. Uninstalling PerfMon removes LibreHardwareMonitor and the task; PawnIO is left in place (other tools may use it) and can be removed from **Settings → Apps**. Licenses and source links are in `THIRD-PARTY-NOTICES.txt` in the install folder.

**Running from source / using your own LibreHardwareMonitor:** run LibreHardwareMonitor and turn on **Options → Remote Web Server → Run** (port `8085`). Until temperatures are available the dashboard shows a setup card with a start button. If LibreHardwareMonitor uses a different port, set `PERFMON_LHM_URL`, e.g. `http://127.0.0.1:8086/data.json`.

On machines with an NVIDIA GPU, the GPU temperature is shown even without LibreHardwareMonitor.

Temperature bands used for status: CPU — warm ≥ 80 °C, hot ≥ 90 °C, critical ≥ 95 °C. SSD — warm ≥ 60 °C, hot/critical at the drive's own reported warning/critical limits. GPU — warm ≥ 75 °C, hot ≥ 83 °C, critical ≥ 90 °C.

## Run from source

Requires Python 3.10+.

```bat
git clone https://github.com/Sachintha1994/perfmon.git
cd perfmon
pip install -r requirements.txt
python server.py
```

Or just double-click `run.bat`.

Options:

| Command | What it does |
|---|---|
| `python server.py` | Opens PerfMon in its own desktop window |
| `python server.py --browser` | Opens the dashboard in your default browser instead |
| `python server.py --page thermals` | Opens on a specific page (`overview`, `processes`, `thermals`, `storage`, `benchmark`, `system`) |
| `set PERFMON_NO_BROWSER=1` then `python server.py` | Runs the server only (headless) |

The dashboard is served on `http://127.0.0.1:8765` (or a free port if 8765 is taken). It only listens on localhost.

## Tests

```bat
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest
```

GitHub Actions runs the lint and tests on every push and pull request (Windows runner), and on `main` and version tags also builds the app and installer and attaches the **unsigned** installer to the run. Release signing still happens offline with `packaging\sign_release.py`.

## Build the installer

```bat
build.bat
```

This will:

1. install the build dependencies (PyInstaller, Pillow),
2. download LibreHardwareMonitor and PawnIO into `vendor/` and verify them against pinned SHA-256 hashes (`packaging/fetch_vendor.py`),
3. draw the app icon (`packaging/make_icon.py`),
4. bundle `dist/PerfMon/PerfMon.exe` with PyInstaller,
5. compile `installer/PerfMon-Setup-<version>.exe` with [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`).

If Inno Setup isn't installed, step 5 is skipped and the portable app in `dist/PerfMon/` still works.

**Signing releases.** After building the installer, `build.bat` signs it with the release key (`packaging/sign_release.py sign-build`), writing `installer/PerfMon-Setup-<version>.exe.sig`. Upload that file to the GitHub release as **`PerfMon-Setup.exe.sig`**, next to `PerfMon-Setup.exe`. Without it, installed copies won't offer **Download & install**.

- The private key lives at `%USERPROFILE%\.perfmon-signing\release.key` (or `PERFMON_SIGNING_KEY`), readable only by your Windows account. Keep an offline backup (USB stick, password manager). It must never be committed; `.gitignore` excludes `*.key` and `*.pem`.
- The matching public key is `UPDATE_PUBLIC_KEY` in `server.py`. Signing refuses to run if the two don't match.
- If the key is ever lost, existing installs can't be updated in-app; users would need to install a new version manually. If it's ever leaked, publish a release with a new public key straight away.
- One-time setup on a new machine: `python packaging\sign_release.py keygen`, then put the printed public key in `server.py`.

## How it works

```
┌──────────────────────────── server.py ────────────────────────────┐
│ Sampler thread ── psutil every 1 s ──► latest snapshot + 5-min    │
│   + temps from LibreHardwareMonitor     history buffer            │
│     (127.0.0.1:8085/data.json, started at sign-in by the          │
│      \PerfMon\Sensors task, or by PerfMon if it isn't running)    │
│ HTTP server (127.0.0.1)                                           │
│   GET  /                       dashboard (static/index.html)      │
│   GET  /stream                 Server-Sent Events, 1 msg/second   │
│   GET  /api/info               static system details              │
│   GET  /api/history            last 5 minutes of samples          │
│   GET  /api/update/check       newest GitHub release vs. this one │
│   POST /api/update/install     download, verify, run installer    │
│   GET  /api/update/status      download progress                  │
│   GET  /api/temps/status       is LibreHardwareMonitor available  │
│   POST /api/temps/start-lhm    launch LibreHardwareMonitor        │
│   POST /api/benchmark          start a benchmark run              │
│   GET  /api/benchmark          benchmark progress / result        │
│   GET  /api/benchmark/history  saved benchmark runs               │
└───────────────────────────────────────────────────────────────────┘
            ▲                                     
            │  pywebview (Edge WebView2) desktop window
            │  — or any browser with --browser
```

- The UI is a single dependency-free HTML file; charts are drawn on `<canvas>`.
- `features.py` holds everything beyond the live sampler: settings, the SQLite history, alerts, throttling detection, network quality, Windows events, startup apps, cleanup, large files, power plans, the stress test, exports and remote view. Its endpoints (`/api/summary`, `/api/network`, `/api/events`, `/api/startup`, `/api/cleanup`, `/api/largefiles`, `/api/power-plans`, `/api/stress`, `/api/export`, `/api/settings`, `/api/peers`, …) are served by the same local server.
- Benchmark CPU and memory tests run in separate worker processes so the app itself doesn't skew the result.
- Data lives in `%LOCALAPPDATA%\PerfMon\`: `settings.json`, `history.db` (SQLite) and `benchmarks.json`.

**Security.** The dashboard server listens on `127.0.0.1` only and answers only requests addressed to `localhost`/`127.0.0.1` (blocks DNS rebinding). Each launch creates a random secret that only PerfMon's own window receives (it's swapped for an `HttpOnly` cookie and removed from the address bar), and every request must carry it, so other users or programs on the same PC can't read your data or use its actions. Actions (end task, cleanup, startup changes, settings…) require a custom request header that other websites can't send, so a web page you visit can't trigger them. Remote view, when turned on, is a separate read-only server that needs the secret token from the link; it can't change anything, list files or see startup apps.

### About the benchmark score

The score is a simple weighted composite (single-core 30%, multi-core 35%, memory 15%, disk write 20%) scaled so that a typical mid-range laptop lands around 1000. It's meant for comparing runs **on the same machine** — e.g. plugged in vs. on battery, before vs. after a cleanup — not as an industry-standard benchmark. For best results, plug in the charger and close heavy apps. Disk read speed may be inflated by the Windows file cache.

## Project structure

```
perfmon/
├── server.py              # sampler, sensors, benchmark, HTTP server, window, tray
├── features.py            # history, alerts, network, events, startup, tools, remote
├── assistant.py           # Ask PerfMon: local Ollama client, data picking, prompt
├── static/index.html      # the dashboard UI
├── requirements.txt
├── run.bat                # run from source
├── build.bat              # build exe + installer
├── packaging/
│   ├── make_icon.py       # generates icon.ico / icon.png
│   ├── fetch_vendor.py    # downloads + verifies LibreHardwareMonitor and PawnIO
│   ├── sensors.ps1        # creates/removes the sign-in task for the sensors
│   ├── LibreHardwareMonitor.config   # preset: local web server, tray
│   ├── THIRD-PARTY-NOTICES.txt
│   ├── licenses/          # MPL-2.0 (LibreHardwareMonitor), GPL-2.0 (PawnIO)
│   └── PerfMon.iss        # Inno Setup installer script
└── docs/                  # README screenshots
```

`vendor/` (LibreHardwareMonitor and PawnIO downloaded by `build.bat`), `dist/`, `build/` and `installer/` are build output and not committed.

## Changelog

**2.0.1**
- **Ask PerfMon** is now a round chat button at the bottom right of every page. Click it to open the chat over the page; close with ✕ or Esc (Ctrl+K also opens it).

**2.0.0** — Big feature release.
- **Find and fix slowdowns:** a troubleshooter (Tools: "Is my PC slow? Find out why") checks CPU, memory, heat, disk, startup apps, restarts and the power plan, and offers a one-click fix.
- **History:** a "What happened?" list shows when CPU or memory ran high and which apps were busy. A weekly health report, with an optional Monday notice, opens in your browser and can be saved as PDF.
- **Alerts:** add your own, such as "chrome.exe memory above 4 GB for 2 min". Early warnings when a drive may fail. A monthly internet allowance with alerts at 80% and 100%, and data used per app.
- **Cleanup and startup:** one-click cleanup now includes browser caches (logins and history are kept). Startup apps show their impact on start-up (High/Medium/Low).
- **System:** a check for waiting Windows updates and drivers 3 or more years old.
- **Ask PerfMon:** sentences with numbers that don't match PerfMon's data are removed. Questions in Sinhala get the exact figures in Sinhala.
- **Games and widget:** game mode shows FPS, CPU and GPU in a small overlay while a full-screen game runs. It uses PresentMon (MIT) and needs PerfMon to run as administrator for FPS. The mini widget can open with PerfMon and remembers where you put it.
- **Other PCs:** agent mode runs a PC without a window so another PC can watch it, and finds PerfMon PCs on your network.
- **Fixes:** a test that sometimes failed on Windows, and new automatic browser tests of every page.

**1.7.0** — New **Lumen** style, now the default: frosted glass panels with a warm orange glow (dark and light). Pages slide in the direction of the tab you pick and their titles type themselves. The background glow turns green when the PC is calm and red when the CPU is very busy. New: Ctrl+K command palette, pop-up alerts in the app with an optional soft chime, Zen mode (only the big numbers), a time-travel slider on the CPU chart for the last 24 hours, achievements and a short startup intro. Settings → Effects has Glass (Auto/Full/Lite; Auto picks Lite on slow graphics), an Animations switch and matching your Windows accent colour. Your saved style is kept.

**1.6.1** — Ask PerfMon is faster and more accurate, also on laptops without a graphics card: PerfMon now picks the data that fits the question (for example yesterday's history) and the AI only explains it, in one step, so answers come sooner and Stop works right away. Questions in Sinhala or Singlish are understood and answered in Sinhala. Answers show PerfMon's exact figures in a separate box from the AI's summary. The default model is now qwen3:1.7b (about 1.4 GB); a model you picked yourself is kept. The model picker is a drop-down in the app's own style.

**1.6.0** — New: **Ask PerfMon**, a chat on the Insights menu where you ask about your PC in plain words ("Why is my PC slow right now?", "What used the most memory yesterday?") and an AI model running on your own PC with Ollama (free, open source) answers from PerfMon's live readings, history, health score, crash log, startup apps and drives. Nothing leaves the computer, and it can only look: it never closes apps or changes settings. PerfMon helps with the one-time setup and downloads the model for you; on PCs without a graphics card pick a faster model (qwen3:1.7b or llama3.2:3b). The Windows title bar now matches the current style and Dark/Light mode instead of staying white. README refreshed with screenshots of the Aurora look.

**1.5.4** — UI polish: the CPU chart sits higher on the Overview page, live CPU/RAM meters in the sidebar, and a quieter process table with End task shown on hover. Accessibility: the navigation works with the keyboard, focus is clearly visible, and faint text is easier to read.

**1.5.3** — New look: the Aurora style is now the default, with Fluent, Neon and the original Ember style to pick from in Settings → Appearance. Fix: ending PerfMon from Task Manager (also when it runs as administrator or is hidden in the tray) no longer shows a .NET "InsufficientExecutionStackException" error; PerfMon now closes cleanly.

**1.5.2** — New: GPU usage per app (Processes → By GPU), a battery report on the History page (time on battery, drain per hour, how long a full charge lasts, capacity over time), and network speed per app when PerfMon runs as administrator. Wi-Fi details and the router ping now work on Windows in any language. The benchmark's disk read now measures the disk, not the file cache. Security: data from other PCs (Other PCs page) is now checked and escaped. Faster first load. Now MIT-licensed, with tests and automatic builds on GitHub Actions.

**1.5.1** — Fix: hovering a gauge that sits inside another card (History health score, Overview thermal status, Hardware) no longer lifts it as a square box with a hard shadow.

**1.5.0** — New look and new features. Graphite-and-orange redesign with the Geist typeface, animated cards, count-up numbers, gauge sweeps, chart draw-in and sliding tab indicators. New: a "What's slowing my PC?" card that names the biggest cause and can end the app, live download/upload tiles in Mbps, an internet speed test (Cloudflare) with saved history and optional automatic tests, an activity-by-hour heatmap on the History page, and a reorganized Thermals page with a sensor sheet grouped by hardware.

**1.4.0** — Security. In-app updates are now verified with an Ed25519 signature from a key kept offline, so a compromised GitHub account can't push an installer that PerfMon would run; unsigned updates are refused. The local dashboard now requires a per-launch secret that only PerfMon's own window gets, so other users or programs on the same PC can't read its data or end apps, clean files or change settings through it.

**1.3.2** — Hardware page: the CPU speed & throttling card now has a live chart of the average core clock against the best clock seen under load, so throttling shows as the clock line falling below the reference.

**1.3.1** — Real app icons: the Processes page, the Overview app lists, Network, History and Startup apps now show each program's own icon (extracted from its .exe or shortcut and cached), with the coloured letters as the fallback for Windows-internal processes and apps Windows won't let PerfMon inspect.

**1.3.0** — Big feature release. New pages: **Hardware** (GPU for Intel/AMD/NVIDIA, power draw, battery health, throttling detection, fans and voltages), **Network** (Wi-Fi details, ping, packet loss, jitter, apps online), **History** (7-day database, charts, health score with tips, hungriest apps), **Startup & events** (startup apps on/off, boot time, crashes), **Tools** (cleanup, large-file finder, power plans, stress test, CSV export, system report), **Other PCs** and **Settings**. Drive health on the Storage page; disk/network I/O, connections and **End task** on the Processes page. Windows **alerts**, a **tray icon** with live CPU %, close-to-tray, a **mini overlay**, °C/°F and refresh-rate settings, and an optional read-only **remote view**. Fixes: a second program could bind PerfMon's port and take over the dashboard; the server could refuse connections when a page made several requests at once. Hardened the local server against requests from other websites.

**1.2.3** — Fix: the temperature setup card no longer appears now and then while LibreHardwareMonitor is running. Under heavy CPU or memory load LibreHardwareMonitor can reply slowly; PerfMon now polls it in the background with a longer timeout and keeps the last reading for 20 seconds before treating temperatures as unavailable.

**1.2.2** — In-app updates: PerfMon checks for new releases, and **Download & install** (System page, or the sidebar button) downloads the installer, verifies its SHA-256 and upgrades in place. Footer on every page: "Developed By Thilina Weerasinghe". Pages can be opened by URL hash (`#thermals`, …) at any time.

**1.2.1** — Fix: 1.2.0 didn't create the sign-in task for the temperature sensors (a script error that setup didn't report). Setup now warns if this step fails, and stops any separately running LibreHardwareMonitor so the bundled copy can serve sensor data on port 8085.

**1.2.0** — The installer now includes everything needed for temperatures: LibreHardwareMonitor, the PawnIO sensor driver and a sign-in task, so temperatures work right after install. Installs to Program Files (admin once). Third-party licenses are installed alongside the app.

**1.1.0** — Temperature monitoring: CPU package / per-core, SSD and GPU temperatures, a new Thermals page, temperature in the health badge. Window opens maximized; 5-minute chart history.

**1.0.0** — First release: live dashboard, CPU / memory / disk / network graphs, per-core load, processes, storage, benchmark with history, dark and light themes, Windows installer.

## Code signing

Installers are Authenticode-signed for free through [SignPath Foundation](https://signpath.org), which signs open-source projects. This is separate from the offline Ed25519 signature that the in-app updater checks. One-time setup:

1. Apply at [signpath.org/apply](https://signpath.org/apply) with this repository (it is MIT-licensed).
2. Once accepted, create a project with slug `perfmon` and a signing policy `release-signing` in SignPath, linked to this repository's GitHub Actions.
3. Add the repository secret `SIGNPATH_API_TOKEN` and the variable `SIGNPATH_ORGANIZATION_ID` (Settings → Secrets and variables → Actions).

Then pushing a `v*` tag builds the installer, has SignPath sign it, and attaches `PerfMon-signed-<tag>` to the Actions run. Download that file, run `python packaging\sign_release.py sign PerfMon-Setup.exe` on the **signed** file (Authenticode changes the bytes, so the Ed25519 signature must come last), and upload both to the release. Until the secrets exist, the signing step is skipped.

## License

PerfMon is released under the [MIT License](LICENSE).

## License notes

PerfMon's installer bundles [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) (MPL-2.0) and [PawnIO](https://github.com/namazso/PawnIO) (GPL-2.0) unmodified. Their license texts are in [`packaging/licenses/`](packaging/licenses) and [`packaging/THIRD-PARTY-NOTICES.txt`](packaging/THIRD-PARTY-NOTICES.txt), and are installed with the app.

## Tech stack

Python · [LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor) + [PawnIO](https://github.com/namazso/PawnIO) (temperatures) · [psutil](https://github.com/giampaolo/psutil) · [pywebview](https://pywebview.flowrl.com/) · HTML/CSS/JavaScript (canvas) · PyInstaller · Inno Setup
