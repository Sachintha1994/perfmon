// ================= Lumen effects =================
// Page transitions, typing titles, health glow, tilt, command palette, toasts, time travel,
// Zen mode, sounds, Windows accent, startup intro and achievements. Loaded after app.js and
// uses its globals (go, render, REDUCED, charts, last, info, endTask, ...).
(() => {
const root = document.documentElement;
const FX = { glass: "auto", motion: true, sound: false, accent: false, intro: true };
try { Object.assign(FX, JSON.parse(localStorage.perfmonFx || "{}")); } catch {}
const saveFx = () => { try { localStorage.perfmonFx = JSON.stringify(FX); } catch {} };
const sysReduced = matchMedia("(prefers-reduced-motion: reduce)");
const lumen = () => root.dataset.skin === "lumen";

// ---- motion + glass ----
function applyMotion() { REDUCED = sysReduced.matches || !FX.motion; root.classList.toggle("nomo", !FX.motion); }
sysReduced.addEventListener?.("change", applyMotion);
let autoLite = false;
function applyGlass() { root.dataset.glass = FX.glass === "auto" ? (autoLite ? "lite" : "full") : FX.glass; }
// Auto: count frames for 2 s after start; under ~40 fps means the blur is too heavy for this GPU
if (FX.glass === "auto") { let n = 0; const t0 = performance.now();
  (function f(t) { n++; if (t - t0 < 2000) requestAnimationFrame(f);
    else { autoLite = n / ((t - t0) / 1000) < 40; applyGlass(); } })(t0); }
applyMotion(); applyGlass();

// ---- Windows accent colour (Lumen only) ----
const ACC_VARS = ["--acc-a", "--acc-b", "--acc-hi", "--acc-lo", "--acc-glow", "--acc-soft", "--s1", "--seq-hi"];
function applyAccent() {
  const c = FX.accent && lumen() && typeof info === "object" && info?.accent;
  if (!c) { ACC_VARS.forEach(v => root.style.removeProperty(v)); return; }
  const set = (v, x) => root.style.setProperty(v, x);
  set("--acc-a", c); set("--s1", c); set("--seq-hi", c);
  set("--acc-b", `color-mix(in srgb, ${c} 80%, #fff)`); set("--acc-hi", `color-mix(in srgb, ${c} 60%, #fff)`);
  set("--acc-lo", `color-mix(in srgb, ${c} 75%, #000)`); set("--acc-glow", `color-mix(in srgb, ${c} 45%, transparent)`);
  set("--acc-soft", `color-mix(in srgb, ${c} 14%, transparent)`);
  redrawAll();
}

// ---- typing page titles ----
function typeTitle(pageEl) {
  const h = pageEl?.querySelector(".page-head h1"); if (!h) return;
  if (h._twText == null || !h.querySelector(".tw-ch")) h._twText = h.textContent;
  const t = h._twText;
  if (REDUCED) { h.textContent = t; return; }
  const sp = Math.max(16, Math.min(38, 650 / Math.max(1, t.length))), d = 140;
  h.innerHTML = [...t].map((ch, i) => `<span class="tw-ch" style="animation-delay:${Math.round(d + i * sp)}ms">${esc(ch)}</span>`).join("")
    + `<span class="tw-cur" style="animation-delay:${d}ms;--end:${Math.round(t.length * sp)}ms"></span>`;
  h.setAttribute("aria-label", t);
}

// ---- page change: View Transition sliding toward the tab ----
const order = () => [...document.querySelectorAll("#nav a")].map(a => a.dataset.page);
const baseGo = go;
go = page => {
  const from = document.querySelector(".page.on")?.id.slice(2);
  const to = document.getElementById("p-" + page) ? page : "overview";
  const done = () => { typeTitle($("p-" + to)); visit(to); };
  if (!go.booted || REDUCED || !document.startViewTransition || from === to) { baseGo(page); done(); return; }
  const o = order(); root.style.setProperty("--dir", o.indexOf(to) < o.indexOf(from) ? -1 : 1);
  document.startViewTransition(() => baseGo(page)); done();
};
go.booted = false;
// keep the [data-goto] links and nav working through the new go()
const bootTitle = setInterval(() => { if (go.booted) { clearInterval(bootTitle); typeTitle(document.querySelector(".page.on")); } }, 100);

// ---- toasts + soft chime ----
let ac = null;
function chime(kind) {
  if (!FX.sound) return;
  try { ac ??= new AudioContext(); const o = ac.createOscillator(), g = ac.createGain(), t = ac.currentTime, warn = kind === "warn";
    o.type = "sine"; o.frequency.setValueAtTime(warn ? 523 : 784, t); o.frequency.exponentialRampToValueAtTime(warn ? 392 : 1047, t + .25);
    g.gain.setValueAtTime(.0001, t); g.gain.exponentialRampToValueAtTime(.12, t + .03); g.gain.exponentialRampToValueAtTime(.0001, t + .6);
    o.connect(g).connect(ac.destination); o.start(t); o.stop(t + .65); } catch {}
}
function toast(title, text, kind = "good") {
  const el = document.createElement("div"); el.className = "toast";
  el.style.setProperty("--c", `var(${{ good: "--good", warn: "--crit", info: "--acc-a" }[kind] || "--acc-a"})`);
  el.innerHTML = `<span class="d"></span><div><b></b><p></p></div>`;
  el.querySelector("b").textContent = title; el.querySelector("p").textContent = text;
  $("toasts").append(el); chime(kind);
  setTimeout(() => { el.classList.add("out"); setTimeout(() => el.remove(), 400); }, 4500);
}
window.toast = toast;

// ---- live hooks: health glow, heat, sparklines, toasts, achievements ----
const SPK = { gCpu: [], gMem: [], gThird: [], gBat: [] };
for (const id in SPK) $(id)?.querySelector(".g-info")?.insertAdjacentHTML("beforeend", `<svg class="g-spk" preserveAspectRatio="none" aria-hidden="true"></svg>`);
function sparkLine(svg, a) {
  if (!svg || a.length < 2) return; const W = 200, H = 22, mn = Math.min(...a), mx = Math.max(...a), r = mx - mn || 1;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = `<polyline points="${a.map((v, i) => `${(i / (a.length - 1) * W).toFixed(1)},${(H - 2 - (v - mn) / r * (H - 4)).toFixed(1)}`).join(" ")}"
    fill="none" stroke="var(--acc-a)" stroke-width="1.6" stroke-linejoin="round" vector-effect="non-scaling-stroke" opacity=".85"/>`;
}
let hotRun = 0, hotToastT = 0, lastAlertT = 0;
const baseRender = render;
render = s => {
  baseRender(s);
  if (typeof MINI !== "undefined" && MINI) return;
  root.dataset.health = s.cpu >= 85 ? "hot" : s.cpu < 15 ? "calm" : "ok";
  const t = s.temps?.cpu; $("gCpu")?.style.setProperty("--heat", t != null ? Math.max(0, Math.min(1, (t - 60) / 35)).toFixed(2) : Math.max(0, (s.cpu - 60) / 60).toFixed(2));
  const third = s.gpu ? s.gpu.util : s.partitions?.[0]?.percent;
  [["gCpu", s.cpu], ["gMem", s.mem?.percent], ["gThird", third], ["gBat", s.battery?.percent]].forEach(([id, v]) => {
    if (v == null) return; const a = SPK[id]; a.push(v); if (a.length > 40) a.shift();
    if (curPage === "overview") sparkLine($(id)?.querySelector(".g-spk"), a); });
  // toasts: a new Windows alert, or the CPU pinned above 90% for 5 samples
  const al = (s.alerts || []).at(-1);
  if (al && al.t > lastAlertT) { if (lastAlertT && Date.now() / 1000 - al.t < 120) toast(al.title, al.text, "warn"); lastAlertT = al.t; }
  hotRun = s.cpu >= 90 ? hotRun + 1 : 0;
  if (hotRun === 5 && Date.now() - hotToastT > 600000 && go.booted) { hotToastT = Date.now();
    const top = s.procs_cpu?.[0]; toast("CPU is running hot", top ? `${cleanName?.(top.name) ?? top.name} is the busiest app. Open Processes to end it.` : "Open Processes to see what is busy.", "warn"); }
  achTick(s);
};

// ---- gauge tilt (Lumen, full glass, motion on) ----
document.querySelectorAll(".card.gauge-card").forEach(k => {
  k.addEventListener("pointermove", e => { if (REDUCED || !lumen() || root.dataset.glass === "lite") return;
    const r = k.getBoundingClientRect(), x = (e.clientX - r.left) / r.width, y = (e.clientY - r.top) / r.height;
    k.classList.add("tilt"); k.style.setProperty("--ry", ((x - .5) * 10).toFixed(2) + "deg"); k.style.setProperty("--rx", ((.5 - y) * 8).toFixed(2) + "deg"); });
  k.addEventListener("pointerleave", () => k.classList.remove("tilt"));
});

// ---- time travel on the CPU chart ----
const past = new LineChart($("cCpuPast"), { series: [{ name: "CPU", color: "--s1" }], max: 100, fmt: pct,
  xfmt: t => new Date(t * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" }) });
let pastCache = null, pastAt = 0, ttTimer = 0;
async function showPast(qAgo) {   // qAgo: quarter-hours ago (0 = live)
  const live = qAgo === 0; $("cCpu").hidden = !live; $("cCpuPast").hidden = live;
  $("ttLabel").textContent = live ? "Live now" : qAgo < 4 ? `${qAgo * 15} min ago` : `${(qAgo / 4).toFixed(qAgo % 4 ? 2 : 0).replace(/\.?0+$/, "")} h ago`;
  if (live) { charts.cpu.draw(); return; }
  if (!pastCache || Date.now() - pastAt > 60000) { pastCache = await getJ("/api/history/range?hours=24").catch(() => null); pastAt = Date.now(); }
  if (!pastCache) return;
  const ci = pastCache.cols.indexOf("cpu"), end = Date.now() / 1000 - qAgo * 900, start = end - 3600;
  past.data = []; pastCache.rows.filter(r => r[0] >= start && r[0] <= end && r[ci] != null).forEach(r => past.data.push({ t: r[0], v: [r[ci]] }));
  past.shownMax = null; past.draw(); past.reveal();
  if (past.data.length < 2) $("ttLabel").textContent += " · no data saved";
}
$("ttRange").addEventListener("input", e => { clearTimeout(ttTimer); const q = 96 - +e.target.value; ttTimer = setTimeout(() => showPast(q), 60); });

// ---- Zen mode ----
function zen(on) { root.classList.toggle("zen", on); $("zenExit").hidden = !on; if (on) { if (curPage !== "overview") go("overview"); unlock("zen"); }
  requestAnimationFrame(redrawAll); }
$("zenBtn").onclick = () => zen(true); $("zenExit").onclick = () => zen(false);

// ---- command palette (Ctrl+K) ----
let palSel = 0, palList = [];
function palCmds() {
  const pages = [...document.querySelectorAll("#nav a")].filter(a => a.offsetParent).map(a =>
    [[...a.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join("").trim(), "Page", () => go(a.dataset.page)]);
  const apps = (last?.procs_cpu || []).filter(p => p.pid > 4).slice(0, 6).map(p => [`End ${cleanName?.(p.name) ?? p.name}`, `App · ${Math.round(p.cpu ?? 0)}% CPU`, () => endTask(p.pid, cleanName?.(p.name) ?? p.name)]);
  return [...pages, ["Ask PerfMon", "Chat", () => openAsk(true)], ["Zen mode", "View", () => zen(true)],
    ["Switch light / dark", "Look", () => $("themeBtn").click()], [paused ? "Resume live updates" : "Pause live updates", "Action", () => $("pauseBtn").click()],
    ["Glass: " + (root.dataset.glass === "lite" ? "switch to Full" : "switch to Lite"), "Look", () => setGlass(root.dataset.glass === "lite" ? "full" : "lite")], ...apps];
}
function palRender() {
  const q = $("palQ").value.trim().toLowerCase(); palList = palCmds().filter(c => c[0].toLowerCase().includes(q));
  palSel = Math.min(palSel, Math.max(0, palList.length - 1));
  $("palL").innerHTML = palList.map((c, i) => `<li role="option" data-i="${i}" class="${i === palSel ? "on" : ""}" aria-selected="${i === palSel}">${esc(c[0])}<span>${esc(c[1])}</span></li>`).join("")
    || `<li>No match</li>`;
}
let palPrev = null;
function palOpen(on) { $("pal").hidden = !on;
  if (on) { palPrev = document.activeElement; $("palQ").value = ""; palSel = 0; palRender(); $("palQ").focus(); } else palPrev?.focus?.(); }
function palRun(i) { const c = palList[i]; palOpen(false); c?.[2](); }
$("palBtn").onclick = () => palOpen(true);
$("palQ").addEventListener("input", () => { palSel = 0; palRender(); });
$("palL").addEventListener("click", e => { const li = e.target.closest("li[data-i]"); if (li) palRun(+li.dataset.i); });
$("pal").addEventListener("click", e => { if (e.target.id === "pal") palOpen(false); });
addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); palOpen($("pal").hidden); return; }
  if (!$("pal").hidden) {
    if (e.key === "Escape") palOpen(false);
    else if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const n = palList.length || 1; palSel = (palSel + (e.key === "ArrowDown" ? 1 : n - 1)) % n; palRender();
      $("palL").querySelector("li.on")?.scrollIntoView({ block: "nearest" }); }
    else if (e.key === "Enter") { e.preventDefault(); palRun(palSel); }
  } else if (e.key === "Escape" && root.classList.contains("zen")) zen(false);
});

// ---- achievements (kept on this PC) ----
const ACH = [["calm", "C", "Calm hour", "CPU under 30% for an hour"], ["explorer", "E", "Explorer", "Opened every page"],
  ["zen", "Z", "Zen master", "Tried Zen mode"], ["owl", "N", "Night owl", "Checked your PC after 11 PM"]];
let got = {}; try { got = JSON.parse(localStorage.perfmonAch || "{}"); } catch {}
const seen = new Set(); let calmRun = 0, calmT = 0;
function achRender(fresh) { $("ach").innerHTML = ACH.map(([k, ic, n, d]) =>
  `<div class="ach-b${got[k] ? "" : " lock"}${k === fresh ? " new" : ""}"><i>${ic}</i><div><b>${n}</b><small>${d}</small></div></div>`).join(""); }
function unlock(k) { if (got[k]) return; got[k] = Date.now(); try { localStorage.perfmonAch = JSON.stringify(got); } catch {}
  achRender(k); const a = ACH.find(x => x[0] === k); setTimeout(() => toast("Achievement unlocked", `${a[2]}: ${a[3]}`, "info"), 400); }
function visit(p) { seen.add(p); if (order().every(x => seen.has(x) || !document.querySelector(`#nav a[data-page="${x}"]`)?.offsetParent)) unlock("explorer");
  if (new Date().getHours() >= 23) unlock("owl"); }
function achTick(s) { const now = s.t || Date.now() / 1000;
  if (s.cpu < 30) { if (!calmRun) calmT = now; calmRun = 1; if (now - calmT >= 3600) unlock("calm"); } else calmRun = 0; }
achRender();

// ---- startup intro (Lumen, once per launch) ----
function intro(force) {
  const el = $("intro");
  if (!force && (!lumen() || !FX.intro || REDUCED || sessionStorage.perfmonIntro || (typeof MINI !== "undefined" && MINI))) return;
  sessionStorage.perfmonIntro = 1; el.classList.remove("gone"); el.hidden = false;
  el.querySelectorAll("circle,path,b").forEach(x => { x.style.animation = "none"; x.getBoundingClientRect(); x.style.animation = ""; });
  setTimeout(() => { el.classList.add("gone"); setTimeout(() => { el.hidden = true; }, 650); }, 1700);
}
try { intro(false); } catch {}

// ---- Settings → Effects ----
function setGlass(v) { FX.glass = v; saveFx(); applyGlass(); syncFx(); }
function syncFx() {
  document.querySelectorAll("#fxGlass button").forEach(b => b.classList.toggle("on", b.dataset.v === FX.glass));
  $("fxMotion").checked = FX.motion; $("fxSound").checked = FX.sound; $("fxAccent").checked = FX.accent; $("fxIntro").checked = FX.intro;
}
document.querySelectorAll("#fxGlass button").forEach(b => b.onclick = () => setGlass(b.dataset.v));
$("fxMotion").onchange = e => { FX.motion = e.target.checked; saveFx(); applyMotion(); };
$("fxSound").onchange = e => { FX.sound = e.target.checked; saveFx(); if (FX.sound) chime("good"); };
$("fxAccent").onchange = e => { FX.accent = e.target.checked; saveFx(); applyAccent(); };
$("fxIntro").onchange = e => { FX.intro = e.target.checked; saveFx(); };
$("fxReplay").onclick = () => intro(true);
syncFx();
// re-apply the accent when the skin changes or once /api/info has arrived
document.querySelectorAll("#setSkin .skin").forEach(b => b.addEventListener("click", () => setTimeout(applyAccent)));
const accWait = setInterval(() => { if (info?.version) { clearInterval(accWait); applyAccent(); } }, 300);
})();
