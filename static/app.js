// ================= helpers =================
const $ = id => document.getElementById(id);
// apply the saved style before anything reads colours (see "appearance" below)
const SKINS = ["lumen", "aurora", "fluent", "neon", "ember"], DEFAULT_SKIN = "lumen";
document.documentElement.dataset.skin = SKINS.includes(localStorage.perfmonSkin) ? localStorage.perfmonSkin : DEFAULT_SKIN;
if (localStorage.perfmonTheme) document.documentElement.dataset.theme = localStorage.perfmonTheme;
const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const fmtBytes = (b, d = 1) => { if (b == null) return "–"; const u = ["B","KB","MB","GB","TB"]; let i = 0;
  while (Math.abs(b) >= 1000 && i < u.length - 1) { b /= 1024; i++; }
  return `${b.toFixed(!i || b >= 100 ? 0 : d)} ${u[i]}`; };
const fmtRate = b => fmtBytes(b) + "/s";
const pct = v => `${Math.round(v)}%`;
const fmtDur = s => { s = Math.floor(s); const d = Math.floor(s/86400), h = Math.floor(s%86400/3600), m = Math.floor(s%3600/60);
  return d ? `${d}d ${h}h ${m}m` : h ? `${h}h ${m}m` : `${m}m`; };
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;" }[c]));
// memory: Windows routinely sits at 60-75%, so it gets higher thresholds
const memLevel = p => p >= 95 ? ["Critical", "--crit", "gCrit"] : p >= 88 ? ["High", "--serious", "gWarn"]
                    : p >= 75 ? ["Moderate", "--warn", "gAcc"] : ["Normal", "--good", "gAcc"];
// temperature bands (°C) - laptop CPUs throttle around 95-100 °C
const tempLevel = (kind, v, lim) => {
  if (v == null) return ["–", "--ink-3", "gAcc"];
  const [m, h, c] = kind === "cpu" ? [80, 90, 95] : kind === "gpu" ? [75, 83, 90]
    : kind === "disk" ? [60, lim?.warn ?? 70, lim?.crit ?? 75] : [70, 80, 90];
  return v >= c ? ["Critical", "--crit", "gCrit"] : v >= h ? ["Hot", "--serious", "gWarn"]
       : v >= m ? ["Warm", "--warn", "gWarn"] : ["Normal", "--good", "gGood"];
};
let cfg = { units: "C", interval: 1 };   // from /api/settings
const cT = v => cfg.units === "F" ? v * 9 / 5 + 32 : v;
const DEG = () => cfg.units === "F" ? "°F" : "°C";
const fmtT = v => v == null ? "–" : `${Math.round(cT(v))}${DEG()}`;
// actions must carry this header: the server refuses POSTs without it (blocks other websites)
const post = async (url, body = {}) => {
  const r = await fetch(url, { method: "POST", headers: { "X-PerfMon": "1", "Content-Type": "application/json" }, body: JSON.stringify(body) });
  let j = {}; try { j = await r.json(); } catch {}
  return { ok: r.ok, ...j };
};
const getJ = async url => (await fetch(url)).json();
const ago = t => { const s = Date.now() / 1000 - t; return s < 90 ? "just now" : s < 3600 ? `${Math.round(s / 60)} min ago`
  : s < 86400 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} days ago`; };
const when = t => new Date(t * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const level = p => p >= 90 ? ["Critical", "--crit", "gCrit"] : p >= 75 ? ["High", "--serious", "gWarn"]
                 : p >= 50 ? ["Moderate", "--warn", "gAcc"] : ["Normal", "--good", "gAcc"];

// ================= motion =================
// let: lumen.js also turns motion off when the user switches Animations off in Settings
let REDUCED = matchMedia("(prefers-reduced-motion: reduce)").matches;
const easeOut = t => 1 - Math.pow(1 - t, 3);
// Count-up numbers: countTo(el, value, fmt) tweens from what's on screen to the new value.
// One shared rAF loop drives every tween; elements on hidden pages are set straight away.
const TWEENS = new Map(); let tweenRaf = 0;
function tweenFrame(now) {
  for (const [el, w] of TWEENS) {
    const k = Math.min(1, (now - w.t0) / w.dur), v = w.from + (w.to - w.from) * easeOut(k);
    el._shown = v; el[w.html ? "innerHTML" : "textContent"] = w.fmt(v);
    if (k >= 1) TWEENS.delete(el);
  }
  tweenRaf = TWEENS.size ? requestAnimationFrame(tweenFrame) : 0;
}
function countTo(el, v, fmt = pct, { html = false, dur = 700 } = {}) {
  if (v == null || !isFinite(v)) { TWEENS.delete(el); el._shown = el._target = undefined; el.textContent = "–"; return; }
  const from = el._shown;
  el._target = v; el._fmt = fmt; el._html = html;
  if (REDUCED || from === v || !el.offsetParent) {
    TWEENS.delete(el); el._shown = v; el[html ? "innerHTML" : "textContent"] = fmt(v); return; }
  TWEENS.set(el, { from: from ?? 0, to: v, t0: performance.now(), dur, fmt, html });
  if (!tweenRaf) tweenRaf = requestAnimationFrame(tweenFrame);
}
// Replay the intro of a page: numbers count up from zero again, gauges re-sweep, charts re-draw.
function replayIntro(page) {
  if (REDUCED) return;
  for (const el of page.querySelectorAll("*")) {
    if (el._target !== undefined) { el._shown = 0; countTo(el, el._target, el._fmt, { html: el._html, dur: 900 }); }
    if (el._ring) el._ring.replay();
  }
  Object.values(charts).forEach(c => { if (page.contains(c.el)) c.reveal(); });
}

// ================= ring gauge =================
const ringPct = p => `${Math.round(p)}<small>%</small>`;
function ring(el, { size = 112, stroke = 10 } = {}) {
  const r = (size - stroke) / 2, C = 2 * Math.PI * r;
  el.insertAdjacentHTML("afterbegin", `<svg viewBox="0 0 ${size} ${size}">
    <circle class="trk" cx="${size/2}" cy="${size/2}" r="${r}" fill="none" stroke-width="${stroke}"/>
    <circle class="val" cx="${size/2}" cy="${size/2}" r="${r}" fill="none" stroke-width="${stroke}" stroke="url(#gAcc)"
      stroke-dasharray="${C}" stroke-dashoffset="${C}"/></svg><div class="center"><b>–</b></div>`);
  const val = el.querySelector(".val"), center = el.querySelector(".center b");
  const off = p => C * (1 - Math.max(0, Math.min(100, p)) / 100);
  let lastP = 0;
  const api = {
    set(p, html, grad = "gAcc") { lastP = p; val.style.strokeDashoffset = off(p); val.setAttribute("stroke", `url(#${grad})`);
      if (html == null) countTo(center, p, ringPct, { html: true, dur: 800 });
      else if (typeof html === "object") countTo(center, html.n, html.fmt, { html: true, dur: 1200 });  // { n, fmt }: count up to n
      else { TWEENS.delete(center); center._shown = center._target = undefined; center.innerHTML = html; } },
    replay() { val.style.transition = "none"; val.style.strokeDashoffset = C; val.getBoundingClientRect();
      val.style.transition = "stroke-dashoffset 1.1s cubic-bezier(.2,.8,.2,1)"; val.style.strokeDashoffset = off(lastP);
      setTimeout(() => val.style.transition = "", 1150); },
  };
  el._ring = api;
  return api;
}
function gaugeCard(id, label) {
  const el = $(id);
  el.innerHTML = `<div class="ring"></div><div class="g-info"><div class="label">${label}</div><div class="big">–</div><div class="sub">–</div><span class="badge">–</span></div>`;
  const g = ring(el.querySelector(".ring")), big = el.querySelector(".big"), sub = el.querySelector(".sub"), badge = el.querySelector(".badge");
  return { set(p, { big: b, sub: s, badge: bd, grad, color, html }) {
    g.set(p, html, grad); big.textContent = b; sub.textContent = s;
    if (bd) { badge.style.display = ""; badge.textContent = bd; badge.style.setProperty("--c", `var(${color})`); } else badge.style.display = "none"; } };
}

// ================= live chart =================
const WINDOW = 180;
class LineChart {
  // bars: seconds per bar — draws the first series as averaged bars, the newest one highlighted
  constructor(el, { series, max = null, fmt = v => v.toFixed(0), window = WINDOW, xfmt = null, points = false, bars = 0 }) {
    Object.assign(this, { el, series, fixedMax: max, fmt, window, xfmt, points, bars, data: [], hoverX: null,
      raf: 0, slide: null, shownMax: null, revealT0: null });
    this.canvas = document.createElement("canvas"); el.appendChild(this.canvas);
    this.tip = document.createElement("div"); this.tip.className = "tip"; el.appendChild(this.tip);
    this.ctx = this.canvas.getContext("2d");
    new ResizeObserver(() => this.draw()).observe(el);
    el.addEventListener("mousemove", e => { this.hoverX = e.clientX - el.getBoundingClientRect().left; this.schedule(); });
    el.addEventListener("mouseleave", () => { this.hoverX = null; this.schedule(); });
  }
  schedule() { if (!this.raf) this.raf = requestAnimationFrame(() => { this.raf = 0; this.draw(); }); }
  // the line draws itself in from the left
  reveal() { if (!REDUCED) { this.revealT0 = performance.now(); this.schedule(); } }
  push(t, v) {
    const prev = this.data.at(-1)?.t;
    // glide the time axis from where it is on screen to the new sample instead of jumping
    if (prev != null && !REDUCED && !this.xfmt && t > prev) {
      // samples arriving in a burst (history load) just snap; live ones glide
      if (this.slide && performance.now() - this.slide.t0 < 50) this.slide = null;
      else { const from = this.slide ? this.shownNow() : prev;
        this.slide = { from, to: t, t0: performance.now(), dur: Math.min(1500, (t - prev) * 1000) }; }
    }
    this.data.push({ t, v }); const cut = t - this.window - 2;
    while (this.data.length && this.data[0].t < cut) this.data.shift(); this.schedule(); }
  setData(d) { this.data = d; this.slide = null; this.reveal(); this.schedule(); }
  shownNow() { const w = this.slide, k = Math.min(1, (performance.now() - w.t0) / w.dur);
    if (k >= 1) { this.slide = null; return w.to; } return w.from + (w.to - w.from) * k; }
  niceMax(m) {
    if (this.fixedMax) return this.fixedMax;
    if (m <= 0) return 1024;
    const p = Math.pow(1024, Math.floor(Math.log(m) / Math.log(1024)));
    for (const s of [1,2,4,5,8,10,16,20,25,32,50,64,100,128,200,256,500,512,1000,1024]) if (s * p >= m * 1.15) return s * p;
    return m * 1.2;
  }
  draw() {
    const { canvas, ctx, el } = this, dpr = devicePixelRatio || 1, W = el.clientWidth, H = el.clientHeight;
    if (!W || !H) return;
    if (canvas.width !== W * dpr || canvas.height !== H * dpr) { canvas.width = W * dpr; canvas.height = H * dpr; }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
    const pad = { l: 62, r: 6, t: 10, b: 22 }, pw = W - pad.l - pad.r, ph = H - pad.t - pad.b;
    const D = this.data, lastT = D.length ? D.at(-1).t : Date.now() / 1000;
    const now = this.slide ? this.shownNow() : lastT;
    let animating = !!this.slide;
    let t0 = now - this.window, span = this.window;
    if (this.xfmt) { // history chart: fit the runs, with a little margin so end points aren't clipped
      if (D.length <= 1) { t0 = now - 0.5; span = 1; }
      else { const full = now - D[0].t, m = full * 0.04; t0 = D[0].t - m; span = full + 2 * m; } }
    let m = 0; for (const d of D) for (const v of d.v) if (v != null) m = Math.max(m, v);
    const target = this.fixedMax ?? (this.xfmt ? Math.max(100, Math.ceil(m * 1.15 / 100) * 100) : this.niceMax(m));
    // ease the y-scale toward its new top so a rescale doesn't snap
    let max = target;
    if (!REDUCED && this.shownMax != null && Math.abs(this.shownMax - target) > target * 0.005) {
      max = this.shownMax + (target - this.shownMax) * 0.14; animating = true; }
    this.shownMax = max;
    const X = t => pad.l + pw * (t - t0) / span, Y = v => pad.t + ph * (1 - v / max);
    const font = "10px 'Geist Mono', 'Cascadia Mono', Consolas, monospace";
    ctx.font = font; ctx.fillStyle = css("--ink-3"); ctx.textBaseline = "middle"; ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i++) { const v = max * i / 4, y = Math.round(Y(v)) + .5;
      ctx.strokeStyle = i === 0 ? css("--axis") : css("--grid"); ctx.setLineDash(i === 0 ? [] : [3, 4]);
      ctx.beginPath(); ctx.moveTo(pad.l, y); ctx.lineTo(W - pad.r, y); ctx.stroke();
      ctx.textAlign = "right"; ctx.fillText(this.fmt(v), pad.l - 10, y); }
    ctx.setLineDash([]); ctx.textBaseline = "top";
    if (!this.xfmt) for (let s = this.window; s >= 0; s -= 60) { const x = pad.l + pw * (1 - s / this.window);
      const lbl = s === 0 ? "now" : s % 60 === 0 && this.window > 180 ? `${s / 60} min ago` : `${s}s ago`;
      ctx.textAlign = s === 0 ? "right" : s === this.window ? "left" : "center"; ctx.fillText(lbl, x, H - pad.b + 7); }
    else if (D.length) { ctx.textAlign = "left"; ctx.fillText(this.xfmt(D[0].t), pad.l, H - pad.b + 7);
      ctx.textAlign = "right"; ctx.fillText(this.xfmt(D.at(-1).t), W - pad.r, H - pad.b + 7); }

    let rv = 1;
    if (this.revealT0 != null) { const k = (performance.now() - this.revealT0) / 1100;
      if (k >= 1) this.revealT0 = null; else { rv = easeOut(Math.max(0, k)); animating = true; } }
    ctx.save(); ctx.beginPath(); ctx.rect(pad.l, pad.t - 4, pw * rv, ph + 6); ctx.clip();
    if (this.bars) {
      const B = this.bars, buckets = new Map();
      for (const d of D) { const v = d.v[0]; if (v == null) continue; const k = Math.floor(d.t / B);
        const b = buckets.get(k) ?? { s: 0, n: 0 }; b.s += v; b.n++; buckets.set(k, b); }
      const keys = [...buckets.keys()], lastK = keys.at(-1), bw = Math.max(2, pw * B / span * 0.64);
      const hoverK = this.hoverX != null ? Math.round((t0 + (this.hoverX - pad.l) / pw * span) / B) : null;
      const acc = css("--acc-a"), glow = css("--acc-glow"), bar = css("--bar"), barHi = css("--bar-hi");
      for (const k of keys) {
        const b = buckets.get(k), y = Y(b.s / b.n), x = X(k * B) - bw / 2, h = Math.max(2, Y(0) - y), now = k === lastK;
        if (now) { const g = ctx.createLinearGradient(0, Y(0) - h, 0, Y(0));
          g.addColorStop(0, css("--acc-hi")); g.addColorStop(.55, acc); g.addColorStop(1, css("--acc-lo")); ctx.fillStyle = g; }
        else ctx.fillStyle = k === hoverK ? barHi : bar;
        if (now) { ctx.shadowColor = glow; ctx.shadowBlur = 20; }
        ctx.beginPath(); ctx.roundRect(x, Y(0) - h, bw, h, [3, 3, 0, 0]); ctx.fill(); ctx.shadowBlur = 0;
      }
    }
    if (!this.bars) this.series.forEach((s, si) => {
      if (D.length < 2 && !this.points) return;
      const col = css(s.color), pts = D.filter(d => d.v[si] != null).map(d => [X(d.t), Y(d.v[si])]);
      const path = () => { ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]);
        for (let i = 1; i < pts.length; i++) { const [x0, y0] = pts[i-1], [x1, y1] = pts[i], mx = (x0 + x1) / 2;
          ctx.bezierCurveTo(mx, y0, mx, y1, x1, y1); } };
      if (pts.length) {
        path(); ctx.lineTo(pts.at(-1)[0], Y(0)); ctx.lineTo(pts[0][0], Y(0)); ctx.closePath();
        const g = ctx.createLinearGradient(0, pad.t, 0, pad.t + ph);
        g.addColorStop(0, col + (this.series.length > 1 ? "30" : "55")); g.addColorStop(1, col + "00"); ctx.fillStyle = g; ctx.fill();
        path(); ctx.strokeStyle = col; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.lineCap = "round";
        ctx.shadowColor = col + "80"; ctx.shadowBlur = 8; ctx.stroke(); ctx.shadowBlur = 0;
        const last = this.points ? pts : [pts.at(-1)];
        for (const [x, y] of last) { ctx.beginPath(); ctx.arc(x, y, 3.5, 0, 7); ctx.fillStyle = col; ctx.fill();
          ctx.lineWidth = 2; ctx.strokeStyle = css("--panel-solid"); ctx.stroke(); }
      }
    });
    ctx.restore();

    if (this.hoverX != null && D.length && this.hoverX >= pad.l) {
      const t = t0 + (this.hoverX - pad.l) / pw * span;
      let best = D[0]; for (const d of D) if (Math.abs(d.t - t) < Math.abs(best.t - t)) best = d;
      const x = X(best.t);
      ctx.strokeStyle = css("--axis"); ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(x + .5, pad.t); ctx.lineTo(x + .5, pad.t + ph); ctx.stroke(); ctx.setLineDash([]);
      if (!this.bars) this.series.forEach((s, si) => { if (best.v[si] == null) return; ctx.beginPath(); ctx.arc(x, Y(best.v[si]), 5, 0, 7);
        ctx.fillStyle = css(s.color); ctx.fill(); ctx.lineWidth = 2.5; ctx.strokeStyle = css("--panel-solid"); ctx.stroke(); });
      const ago = Math.round(lastT - best.t);
      const head = this.xfmt ? new Date(best.t * 1000).toLocaleString() : `${ago ? ago + "s ago" : "now"} · ${new Date(best.t * 1000).toLocaleTimeString()}`;
      this.tip.innerHTML = `<div class="k">${head}</div>` + this.series.map((s, si) =>
        best.v[si] == null ? "" : `<div><i style="background:var(${s.color})"></i>${s.name}: <b>${this.fmt(best.v[si])}</b></div>`).join("");
      this.tip.style.display = "block"; const tw = this.tip.offsetWidth;
      this.tip.style.left = (x + 14 + tw > W ? x - tw - 14 : x + 14) + "px"; this.tip.style.top = "6px";
    } else this.tip.style.display = "none";
    if (animating) this.schedule();
  }
}

// ================= setup =================
const charts = {
  cpu: new LineChart($("cCpu"), { series: [{ name: "CPU", color: "--s1" }], max: 100, fmt: pct, bars: 5 }),
  mem: new LineChart($("cMem"), { series: [{ name: "RAM", color: "--s1" }, { name: "Page file", color: "--s2" }], max: 100, fmt: pct }),
  disk: new LineChart($("cDisk"), { series: [{ name: "Read", color: "--s1" }, { name: "Write", color: "--s2" }], fmt: fmtRate }),
  net: new LineChart($("cNet"), { series: [{ name: "Download", color: "--s1" }, { name: "Upload", color: "--s2" }], fmt: fmtRate }),
  hist: new LineChart($("cHist"), { series: [{ name: "Score", color: "--s1" }], fmt: v => v.toFixed(0), points: true,
    xfmt: t => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }) }),
};
const gauges = { cpu: gaugeCard("gCpu", "Processor"), mem: gaugeCard("gMem", "Memory"),
                 third: gaugeCard("gThird", "Drive C:"), bat: gaugeCard("gBat", "Battery") };
const redrawAll = () => Object.values(charts).forEach(c => c.draw());

// navigation
function go(page) {
  if (page === "ask") { openAsk(true); page = document.querySelector(".page.on")?.id.slice(2) || "overview"; }  // old #ask links open the chat
  if (!document.getElementById("p-" + page)) page = "overview";
  history.replaceState(null, "", "#" + page);
  document.querySelectorAll("#nav a").forEach(a => { const on = a.dataset.page === page; a.classList.toggle("on", on);
    on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"); });
  moveNavInd(!go.booted);
  const prev = document.querySelector(".page.on"), el = $("p-" + page);
  el.querySelectorAll(".card").forEach((c, i) => c.style.setProperty("--i", i));
  document.querySelectorAll(".page").forEach(p => p.classList.toggle("on", p === el));
  requestAnimationFrame(redrawAll);
  if (prev !== el || !go.booted) requestAnimationFrame(() => replayIntro(el));
  go.booted = true;
  if (typeof onPage === "function") onPage(page);
}
// "PERFMON / PAGE" eyebrow above each page title
document.querySelectorAll(".page").forEach(pg => { const h = pg.querySelector(".page-head h1"); if (!h) return;
  const name = document.querySelector(`#nav a[data-page="${pg.id.slice(2)}"]`)?.childNodes;
  const label = name ? [...name].filter(n => n.nodeType === 3).map(n => n.textContent).join("").trim() : h.textContent;
  h.insertAdjacentHTML("beforebegin", `<div class="crumb">PerfMon / <b>${esc(label)}</b></div>`); });
// ---- sliding tab indicators ----
const navEl = $("nav");
navEl.classList.add("js-ind");
navEl.insertAdjacentHTML("afterbegin", `<div class="nav-ind hover"></div><div class="nav-ind active"></div>`);
const [navHover, navActive] = navEl.querySelectorAll(".nav-ind");
const placeInd = (ind, a) => { if (!a || !a.offsetParent) return false;
  ind.style.transform = `translateY(${a.offsetTop}px)`; ind.style.height = a.offsetHeight + "px"; return true; };
function moveNavInd(instant) {
  if (instant || REDUCED) navActive.style.transition = "none";
  placeInd(navActive, navEl.querySelector("a.on"));
  if (instant || REDUCED) { navActive.offsetWidth; navActive.style.transition = ""; }
}
navEl.addEventListener("pointerover", e => { const a = e.target.closest("a"); if (!a) return;
  if (!navHover.classList.contains("show")) { navHover.style.transition = "none"; placeInd(navHover, a); navHover.offsetWidth; navHover.style.transition = ""; }
  placeInd(navHover, a); navHover.classList.add("show"); });
navEl.addEventListener("pointerleave", () => navHover.classList.remove("show"));
// segmented controls: one thumb slides to whichever button has .on (works whatever code sets it)
function syncThumb(seg, instant) {
  const on = seg.querySelector("button.on"), th = seg.querySelector(".thumb");
  if (!on || !on.offsetParent) return;
  if (instant || REDUCED) th.style.transition = "none";
  th.style.width = on.offsetWidth + "px"; th.style.transform = `translateX(${on.offsetLeft}px)`;
  if (instant || REDUCED) { th.offsetWidth; th.style.transition = ""; }
}
document.querySelectorAll(".seg").forEach(seg => {
  seg.classList.add("js-thumb"); seg.insertAdjacentHTML("afterbegin", `<span class="thumb"></span>`);
  new MutationObserver(() => syncThumb(seg)).observe(seg, { subtree: true, attributes: true, attributeFilter: ["class"] });
  new ResizeObserver(() => syncThumb(seg, true)).observe(seg);   // also fires when its page becomes visible
});
addEventListener("resize", () => moveNavInd(true));
document.fonts?.ready.then(() => { moveNavInd(true); redrawAll(); });
// card spotlight follows the cursor
addEventListener("pointermove", e => { const c = e.target.closest?.(".card"); if (!c || REDUCED) return;
  const r = c.getBoundingClientRect(); c.style.setProperty("--mx", `${e.clientX - r.left}px`); c.style.setProperty("--my", `${e.clientY - r.top}px`); });
// page links get a real href so Tab and Enter reach them (WCAG 2.1.1); go() still does the switching
document.querySelectorAll("#nav a, [data-goto]").forEach(a => { const pg = a.dataset.page || a.dataset.goto;
  if (a.tagName === "A") a.href = "#" + pg;
  a.onclick = e => { e.preventDefault(); go(pg); }; });
addEventListener("hashchange", () => go(location.hash.slice(1)));

// ================= render =================
const AV_COLORS = ["#4d8dff", "#ff8a3d", "#2fd4a7", "#e0a100", "#e2558b", "#25a244", "#8b6cf0", "#ec4f50"];
// App icon from the server (real exe icon); letters on a colour as the fallback.
// Icons that loaded once render as icons straight away, so rows refreshed every second don't flicker.
const ICON_OK = new Set(), ICON_BAD = new Set(), ICON_BY_NAME = {};
function iconLoaded(img, k) { ICON_OK.add(k); img.parentNode.classList.add("ic"); }
function iconFailed(img, k) { ICON_BAD.add(k); img.remove(); }
const avatar = (n, icon) => { let h = 0; for (const c of n) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  if (icon) ICON_BY_NAME[n.toLowerCase()] = icon; else icon = ICON_BY_NAME[n.toLowerCase()];
  const img = icon && !ICON_BAD.has(icon)
    ? `<img src="/api/icon/${icon}.png" alt="" onload="iconLoaded(this,'${icon}')" onerror="iconFailed(this,'${icon}')">` : "";
  return `<span class="av${img && ICON_OK.has(icon) ? " ic" : ""}" style="background:${AV_COLORS[h % AV_COLORS.length]}">${esc(n.replace(/\.exe$/i, "").slice(0, 2).toUpperCase())}${img}</span>`; };
const cleanName = n => n.replace(/\.exe$/i, "");

let last = null, paused = false, procSort = "cpu", procFilter = "", info = {};
function render(s) {
  last = s;
  if (MINI) return renderMini(s);
  charts.cpu.push(s.t, [s.cpu]);
  charts.mem.push(s.t, [s.mem.percent, s.swap.percent]);
  charts.disk.push(s.t, [s.disk_io.read, s.disk_io.write]);
  charts.net.push(s.t, [s.net.rx, s.net.tx]);

  // gauges
  let [l, c, g] = level(s.cpu);
  gauges.cpu.set(s.cpu, { big: s.freq ? `${(s.freq / 1000).toFixed(2)} GHz` : "–", sub: `${s.cores.length} threads`, badge: l, color: c, grad: g });
  [l, c, g] = memLevel(s.mem.percent);
  gauges.mem.set(s.mem.percent, { big: `${fmtBytes(s.mem.used)} used`, sub: `of ${fmtBytes(s.mem.total)} · ${fmtBytes(s.mem.available)} free`, badge: l, color: c, grad: g });
  if (s.gpu) {
    [l, c, g] = level(s.gpu.util);
    $("gThird").querySelector(".label").textContent = "Graphics";
    gauges.third.set(s.gpu.util, { big: fmtT(s.gpu.temp), sub: `${(s.gpu.mem_used/1024).toFixed(1)} / ${(s.gpu.mem_total/1024).toFixed(1)} GB VRAM`, badge: l, color: c, grad: g });
  } else if (s.partitions && s.partitions.length) {
    const d = s.partitions[0]; [l, c, g] = level(d.percent);
    $("gThird").querySelector(".label").textContent = `Drive ${d.mount.replace(/\\$/, "")}`;
    gauges.third.set(d.percent, { big: `${fmtBytes(d.total - d.used)} free`, sub: `of ${fmtBytes(d.total)}`, badge: d.percent >= 75 ? "Getting full" : "Plenty free", color: c, grad: g });
  }
  if (s.battery) {
    const b = s.battery, low = b.percent < 20;
    gauges.bat.set(b.percent, { big: b.plugged ? "Plugged in" : "On battery",
      sub: b.plugged ? (b.percent >= 99 ? "Fully charged" : "Charging") : b.secsleft ? `${fmtDur(b.secsleft)} remaining` : "Estimating…",
      badge: low ? "Low" : b.plugged ? "Power OK" : "Discharging", color: low ? "--crit" : b.plugged ? "--good" : "--warn", grad: low ? "gCrit" : "gGood" });
  } else gauges.bat.set(0, { big: "No battery", sub: "Desktop power", html: "—" });

  // health
  const ORDER = ["Normal", "Moderate", "High", "Critical"];
  const TMAP = { Normal: "Normal", Warm: "Moderate", Hot: "High", Critical: "Critical", "–": "Normal" };
  const lt = tempLevel("cpu", s.temps?.cpu);
  const cands = [[level(s.cpu), " · CPU"], [memLevel(s.mem.percent), " · memory"], [[TMAP[lt[0]], lt[1]], " · temperature"],
                 ...(s.throttle?.active ? [[["High", "--serious"], " · CPU throttling"]] : [])];
  const top = cands.reduce((a, b) => ORDER.indexOf(b[0][0]) > ORDER.indexOf(a[0][0]) ? b : a);
  [l, c] = top[0];
  const why = l === "Normal" ? "" : top[1];
  const hb = $("healthBadge"); hb.style.setProperty("--c", `var(${c})`);
  hb.textContent = { Normal: "Running smoothly", Moderate: "Busy", High: "Under heavy load", Critical: "Maxed out" }[l] + why;

  // stats
  const cpuVals = charts.cpu.data.map(d => d.v[0]);
  countTo($("sCpuNow"), s.cpu);
  countTo($("sCpuAvg"), cpuVals.reduce((a, b) => a + b, 0) / cpuVals.length);
  countTo($("sCpuPeak"), Math.max(...cpuVals));
  countTo($("sCpuFreq"), s.freq ? s.freq / 1000 : null, v => `${v.toFixed(2)} GHz`);
  countTo($("sRam"), s.mem.percent); countTo($("sSwap"), s.swap.percent);
  // sidebar live meters (visible on every page)
  const sm = (k, v) => { $("sm" + k).style.width = v == null ? "0" : Math.min(100, v) + "%"; $("sm" + k + "V").textContent = v == null ? "–" : pct(v); };
  sm("Cpu", s.cpu); sm("Mem", s.mem.percent); sm("Disk", s.partitions?.[0]?.percent);
  countTo($("sRead"), s.disk_io.read, fmtRate); countTo($("sWrite"), s.disk_io.write, fmtRate);
  countTo($("sRx"), s.net.rx, fmtRate); countTo($("sTx"), s.net.tx, fmtRate);

  // cores
  const coresEl = $("cores");
  if (coresEl.children.length !== s.cores.length)
    coresEl.innerHTML = s.cores.map((_, i) => `<div class="core"><div class="fill"></div><span>Core ${i}</span><b>–</b></div>`).join("");
  s.cores.forEach((v, i) => { const el = coresEl.children[i];
    el.querySelector(".fill").style.height = v + "%"; countTo(el.querySelector("b"), v, pct, { dur: 500 }); el.title = `Core ${i}: ${v}%`; });
  $("coreMeta").textContent = `${s.cores.length} logical processors`;

  // mini lists
  const mini = (list, f) => (list || []).slice(0, 5).map(p => `<div class="row">${avatar(p.name, p.icon)}<span class="nm" title="${esc(p.name)}">${esc(cleanName(p.name))}</span><b>${f(p)}</b></div>`).join("") || `<div class="empty">–</div>`;
  $("miniProcs").innerHTML = mini(s.procs_cpu, p => `${p.cpu.toFixed(1)}%`);
  $("miniMem").innerHTML = mini(s.procs_mem, p => fmtBytes(p.mem));

  renderSpeedLive(); renderSlow(s);
  renderProcs(); renderDrives(); renderNow(); renderTemps(s); renderHardware(s); renderAlertBanner(s); renderNetLive(s);
}

// ================= mini overlay =================
const GAME = location.hash === "#game", MINI = location.hash === "#mini" || GAME;
function renderMini(s) {
  const bar = (id, v, c) => { const e = $(id); e.style.width = Math.min(100, v) + "%"; e.parentElement.style.setProperty("--c", `var(${c})`); };
  $("mvCpu").textContent = pct(s.cpu); bar("mvCpuB", s.cpu, level(s.cpu)[1]);
  $("mvMem").textContent = pct(s.mem.percent); bar("mvMemB", s.mem.percent, memLevel(s.mem.percent)[1]);
  const t = s.temps?.cpu; $("mvTemp").textContent = fmtT(t); $("mvTemp").style.color = t != null ? `var(${tempLevel("cpu", t)[1]})` : "";
  $("mvNet").textContent = `${fmtRate(s.net.rx)} / ${fmtRate(s.net.tx)}`;
  if (GAME) {
    const g = s.game || {}, gpu = (s.temps?.gpus || [])[0] || {};
    $("mvGame").textContent = g.name ? cleanName(g.name) : "FPS";
    $("mvFps").textContent = g.fps != null ? Math.round(g.fps) : "–";
    $("mvLow").textContent = g.fps_ok === false ? "FPS needs admin" : g.low1 != null ? `1% low ${Math.round(g.low1)}` : "";
    $("mvGpu").textContent = gpu.load != null ? pct(gpu.load) : "–";
    $("mvGpuT").textContent = gpu.temp != null ? fmtT(gpu.temp) : "";
  }
}

// ================= alert banner (Overview) =================
function renderAlertBanner(s) {
  const a = (s.alerts || []).find(x => Date.now() / 1000 - x.t < 1800), el = $("alertBanner");
  el.hidden = !a;
  if (a && el.dataset.t !== String(a.t)) {
    el.dataset.t = a.t;
    el.innerHTML = `<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="var(--warn)" stroke-width="2.2" stroke-linecap="round"><path d="M12 3 2 20h20L12 3zM12 10v4M12 17.5v.5"/></svg>
      <div class="grow" style="flex:1"><b>${esc(a.title)}</b><span class="muted">${esc(a.text)} · ${ago(a.t)}</span></div>
      <a class="muted" style="cursor:pointer" onclick="go('settings')">Alert settings →</a>`;
  }
}

// ================= hardware: GPU, power, battery, drive health =================
const fmtW = v => v == null ? "–" : `${v < 10 ? v.toFixed(1) : Math.round(v)} W`;
const fmtMB = mb => mb == null ? "–" : fmtBytes(mb * 1024 * 1024);
const fmtGB = gb => gb == null ? "–" : gb >= 1000 ? `${(gb / 1000).toFixed(1)} TB` : `${Math.round(gb)} GB`;
const kv = rows => rows.filter(([, v]) => v != null && v !== "–").map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
const HEALTH = { Good: "--good", Fair: "--warn", Critical: "--crit" };
let powerChart = null, powerKeys = null, gpuGauges = [], batGauge = null;

function renderHardware(s) {
  const t = s.temps || {}, lhm = t.source === "lhm";
  document.querySelectorAll(".hw-on").forEach(e => e.hidden = !lhm);
  document.querySelectorAll(".hw-off").forEach(e => e.hidden = lhm || (t.gpus || []).length > 0);

  // ---- GPUs ----
  const gpus = t.gpus || [], wrap = $("gpuCards");
  if (wrap.children.length !== gpus.length) {
    wrap.innerHTML = gpus.map((g, i) => `<div class="card ${gpus.length > 1 ? "c6" : "c12"}">
      <div class="card-h"><h3>${esc(g.name)}</h3><span class="muted">${g.integrated ? "Integrated graphics" : "Dedicated graphics"}</span></div>
      <div class="hw-split"><div class="gauge-card" id="gGpu${i}"></div><dl class="kv" id="gpuKv${i}"></dl></div></div>`).join("");
    gpuGauges = gpus.map((_, i) => gaugeCard(`gGpu${i}`, "GPU load"));
  }
  gpus.forEach((g, i) => {
    const [l, c, gr] = level(g.load ?? 0);
    const mem = g.mem_total ? `${fmtMB(g.mem_used)} / ${fmtMB(g.mem_total)}` : null;
    gpuGauges[i].set(g.load ?? 0, { big: g.temp != null ? fmtT(g.temp) : g.clock ? `${(g.clock / 1000).toFixed(2)} GHz` : "–",
      sub: mem ? `${mem} ${g.mem_shared ? "shared memory" : "VRAM"}` : "", badge: g.load == null ? null : l, color: c, grad: gr });
    $(`gpuKv${i}`).innerHTML = kv([["Core clock", g.clock ? `${Math.round(g.clock)} MHz` : null],
      ["Memory clock", g.mem_clock ? `${Math.round(g.mem_clock)} MHz` : null],
      ["Temperature", g.temp != null ? fmtT(g.temp) : null], ["Power", g.power != null ? fmtW(g.power) : null],
      ["Fan", g.fan != null ? `${Math.round(g.fan)} RPM` : null],
      [g.mem_shared ? "Shared memory" : "Video memory", mem]]) || `<dt>Details</dt><dd class="muted">Not reported</dd>`;
  });

  if (!lhm) { renderDriveHealth([]); return; }

  // ---- Power ----
  const p = t.power || {}, bat = t.battery_hw;
  if (!powerChart) {
    powerKeys = [["cpu", "CPU package", "--s1"], ["gpu", "Graphics", "--s3"], ["battery", "Battery", "--s2"]].filter(([k]) => p[k] != null);
    powerChart = new LineChart($("cPower"), { series: powerKeys.map(([, name, color]) => ({ name, color })), fmt: v => `${v.toFixed(v < 10 ? 1 : 0)} W` });
    charts.power = powerChart;
  }
  powerChart.push(s.t, powerKeys.map(([k]) => p[k]));
  const batLbl = bat ? (bat.charging ? "Charging at" : s.battery?.plugged ? "Battery" : "Battery drain") : null;
  $("powerStats").innerHTML = [["CPU package", p.cpu, "--s1"], ["CPU cores", p.cores], ["Whole platform", p.platform],
    ["Graphics", p.gpu, "--s3"], [batLbl, p.battery, "--s2"]].filter(([n, v]) => n && v != null).map(([n, v, c]) =>
    `<div class="stat"><div class="label">${c ? `<i style="--c:var(${c})"></i>` : ""}${n}</div><div class="v">${fmtW(v)}</div></div>`).join("");

  // ---- Battery health ----
  $("batCard").hidden = !bat;
  if (bat) {
    if (!batGauge) batGauge = gaugeCard("gBatHealth", "Capacity left");
    const health = bat.design && bat.full ? bat.full / bat.design * 100 : bat.wear != null ? 100 - bat.wear : null;
    const [l, c, gr] = health == null ? ["–", "--ink-3", "gAcc"] : health >= 80 ? ["Good", "--good", "gGood"]
                     : health >= 60 ? ["Worn", "--warn", "gWarn"] : ["Replace soon", "--crit", "gCrit"];
    batGauge.set(health ?? 0, { big: bat.full ? `${(bat.full / 1000).toFixed(1)} Wh` : "–",
      sub: bat.design ? `of ${(bat.design / 1000).toFixed(1)} Wh when new` : "", badge: null, color: c, grad: gr });
    const bb = $("batBadge"); bb.textContent = l; bb.style.setProperty("--c", `var(${c})`);
    $("batInfo").innerHTML = kv([["Wear", bat.wear != null ? `${bat.wear.toFixed(1)}%` : null],
      ["Charge", bat.level != null ? `${Math.round(bat.level)}%` + (bat.remaining ? ` · ${(bat.remaining / 1000).toFixed(1)} Wh` : "") : null],
      [bat.charging ? "Charge rate" : "Discharge rate", bat.rate != null ? fmtW(bat.rate) : null],
      ["Time left", !bat.charging && bat.time_left ? fmtDur(bat.time_left) : null],
      ["Voltage", bat.voltage != null ? `${bat.voltage.toFixed(2)} V` : null], ["Model", esc(bat.name || "")]]);
  }

  // ---- throttling ----
  const th = s.throttle || {};
  const chip = $("thrChip");
  chip.textContent = !th.known ? "Unknown" : th.active ? "Throttling" : "Full speed";
  chip.style.setProperty("--c", `var(${!th.known ? "--ink-3" : th.active ? "--serious" : "--good"})`);
  const ghz = v => v ? `${(v / 1000).toFixed(2)} GHz` : "–";
  $("thrStats").innerHTML = [["Average core clock", ghz(th.clock)], ["Best under load", ghz(th.ref)], ["Speed", th.pct ? `${th.pct}%` : "–"]]
    .map(([k, v]) => `<div class="stat"><div class="label">${k}</div><div class="v">${v}</div></div>`).join("");
  // clock vs. the best seen under load: throttling shows as the blue line falling well below the green one
  if (!charts.clock) charts.clock = new LineChart($("cClock"), { series: [{ name: "Core clock (GHz)", color: "--s1" },
    { name: "Best under load (GHz)", color: "--s3" }], fmt: v => `${v.toFixed(1)} GHz` });
  if (th.clock) charts.clock.push(s.t, [th.clock / 1000, th.ref ? th.ref / 1000 : null]);
  $("thrNote").textContent = th.active
    ? `The CPU is running well below its normal speed under load, most likely because of ${th.reason}.` +
      (th.reason === "heat" ? " Check the vents aren't blocked and use the laptop on a hard surface." : th.reason === "battery power saving" ? " Plug in the charger for full speed." : "")
    : "PerfMon compares the clock speed under load with the best it has seen this session. A big drop while busy means throttling.";

  // ---- fans & voltages ----
  const fv = [...(t.fans || []).map(f => [f.name, f.hw, `${Math.round(f.rpm)} RPM`]), ...(t.voltages || []).map(v => [v.name, v.hw, `${v.v.toFixed(3)} V`])];
  $("fvMeta").textContent = `${(t.fans || []).length} fans · ${(t.voltages || []).length} voltages`;
  $("fvRows").innerHTML = fv.map(([n, h, v]) => `<tr><td>${esc(n)}</td><td class="muted">${esc(h || "–")}</td><td class="n"><b>${v}</b></td></tr>`).join("")
    || `<tr><td colspan="3" class="empty">This PC doesn't report fan speeds or voltages.</td></tr>`;
  if (!(t.fans || []).length && fv.length) $("fvMeta").textContent += " · this laptop doesn't report its fans";

  renderDriveHealth(t.drives || []);
}

function renderDriveHealth(drives) {
  $("healthHead").hidden = !drives.length;
  const wrap = $("driveHealth");
  if (wrap.children.length !== drives.length)
    wrap.innerHTML = drives.map(d => `<div class="card ${drives.length > 1 ? "c6" : "c12"}"><div class="card-h"><h3>${esc(d.name)}</h3><span class="chip"></span></div>
      <div class="life"></div><dl class="kv" style="margin-top:14px"></dl></div>`).join("");
  drives.forEach((d, i) => {
    const el = wrap.children[i], chip = el.querySelector(".chip");
    chip.textContent = d.status ?? "No health data"; chip.style.setProperty("--c", `var(${HEALTH[d.status] ?? "--ink-3"})`);
    el.querySelector(".life").innerHTML = d.life == null ? "" :
      `<div class="health-meter"><span>Life remaining</span><b>${Math.round(d.life)}%</b></div>
       <div class="meter"><i style="width:${d.life}%;background:var(${HEALTH[d.status] ?? "--good"})"></i></div>`;
    const tempLim = d.warn ? ` (warning at ${fmtT(d.warn)})` : "";
    el.querySelector(".kv").innerHTML = kv([["Temperature", d.temp != null ? fmtT(d.temp) + tempLim : null],
      ["Powered on", d.hours != null ? `${Math.round(d.hours).toLocaleString()} hours (${(d.hours / 24).toFixed(0)} days)` : null],
      ["Power cycles", d.cycles != null ? Math.round(d.cycles).toLocaleString() : null],
      ["Data written", fmtGB(d.written_gb)], ["Data read", fmtGB(d.read_gb)],
      ["Spare blocks", d.spare != null ? `${Math.round(d.spare)}%` + (d.spare_min != null ? ` (minimum ${Math.round(d.spare_min)}%)` : "") : null],
      ["Capacity", fmtGB(d.size_gb)]]);
  });
}

// ================= temperatures =================
let tempCharts = null, tempSeries = null, tempGauges = null, sessionMax = {}, setupShown = null, lastSetupCheck = 0;
function buildTempCharts(t) {
  tempSeries = [["cpu", "CPU", "--s1"], ["disk", "SSD", "--s2"], ["gpu", "GPU", "--s3"]].filter(([k]) => t[k] != null);
  const series = tempSeries.map(([, name, color]) => ({ name, color }));
  const opts = { series, fmt: v => `${Math.round(cT(v))}°`, max: 100 };
  tempCharts = [new LineChart($("cTemp"), opts), new LineChart($("cTemp2"), { ...opts, window: 300 })];
  const stat = id => tempSeries.map(([k, name, color]) =>
    `<div class="stat"><div class="label"><i style="--c:var(${color})"></i>${name}</div><div class="v" id="${id}-${k}">–</div></div>`).join("");
  $("tempStats").innerHTML = stat("ts"); $("thermStats").innerHTML = stat("ts2");
  tempGauges = { mini: gaugeCard("gTemp", "CPU package"), cpu: gaugeCard("gtCpu", "Processor"),
                 disk: gaugeCard("gtDisk", "SSD"), third: gaugeCard("gtThird", t.gpu != null ? "Graphics" : "Hottest core") };
}
function setupCard(st) {
  const btn = st?.running ? "" : st?.installed
    ? `<button class="cta" onclick="startLhm(this)">${st.task ? "Start temperature sensors" : "Start LibreHardwareMonitor"}</button>`
    : `<a class="cta" href="https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases" target="_blank">Get LibreHardwareMonitor</a>`;
  const steps = st?.running
    ? `<ol><li>Open LibreHardwareMonitor from the system tray.</li><li>Turn on <b>Options → Remote Web Server → Run</b> (port <code>8085</code>).</li><li>PerfMon picks it up within a few seconds.</li></ol>`
    : st?.task
    ? `<ol><li>Click <b>Start temperature sensors</b>. LibreHardwareMonitor, installed with PerfMon, starts in the background.</li><li>It also starts automatically every time you sign in.</li></ol>`
    : st?.installed
    ? `<ol><li>Click <b>Start</b> and approve the Windows prompt (it needs admin rights to read sensors).</li><li>If temperatures still don't appear, turn on <b>Options → Remote Web Server → Run</b> in it.</li></ol>`
    : `<ol><li>Install it, or run <code>winget install LibreHardwareMonitor.LibreHardwareMonitor</code>.</li><li>Start it, then turn on <b>Options → Remote Web Server → Run</b> (port <code>8085</code>).</li></ol>`;
  return `<div class="setup"><div class="ic"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round"><path d="M14 14.8V5a2 2 0 1 0-4 0v9.8a4 4 0 1 0 4 0z"/></svg></div>
    <div style="flex:1;min-width:280px"><h3>Turn on temperature monitoring</h3>
    <p>Windows doesn't let apps read CPU temperature directly. PerfMon reads it from the free, open-source <b>LibreHardwareMonitor</b>, which runs in the background.</p>${steps}</div>${btn}</div>`;
}
async function startLhm(b) {
  const label = b.textContent; b.disabled = true; b.textContent = "Starting…";
  try { const r = await post("/api/temps/start-lhm");
        if (r.via === "direct") b.textContent = "Approve the Windows prompt…"; } catch {}
  setTimeout(() => { b.disabled = false; b.textContent = label; }, 8000);
}
async function refreshSetup() {
  lastSetupCheck = Date.now();
  let st = null; try { st = await (await fetch("/api/temps/status")).json(); } catch {}
  const key = JSON.stringify(st);
  if (key !== setupShown) { setupShown = key; $("tempSetupOverview").innerHTML = $("tempSetupPage").innerHTML = setupCard(st); }
}
const TEMP_WORDS = { Normal: "Running cool", Warm: "Warm", Hot: "Running hot", Critical: "Too hot!" };
function tempGauge(gauge, kind, v, sub, lim) {
  const [l, c, gr] = tempLevel(kind, v, lim);
  gauge.set(v ?? 0, { html: v == null ? "–" : `${Math.round(cT(v))}<small>${DEG()}</small>`,
    big: v == null ? "No sensor" : TEMP_WORDS[l], sub, badge: v == null ? null : l, color: c, grad: gr });
}
function renderTemps(s) {
  const t = s.temps, on = !!t && t.source !== "none" && (t.cpu != null || t.gpu != null || t.disk != null);
  document.querySelectorAll(".temps-on").forEach(e => e.hidden = !on);
  document.querySelectorAll(".temps-off").forEach(e => e.hidden = on);
  if (!on) {
    if (Date.now() - lastSetupCheck > 5000 && !info.remote) refreshSetup();
    $("thermBadge").textContent = "Not connected"; $("thermBadge").style.setProperty("--c", "var(--ink-3)");
    return;
  }
  if (!tempCharts) buildTempCharts(t);
  tempCharts.forEach(c => c.push(s.t, tempSeries.map(([k]) => t[k])));
  tempSeries.forEach(([k]) => {
    if (t[k] != null) sessionMax[k] = Math.max(sessionMax[k] ?? 0, t[k]);
    $(`ts-${k}`).textContent = $(`ts2-${k}`).textContent = fmtT(t[k]);
  });

  const diskSensor = t.sensors.find(x => x.kind === "disk"), lim = diskSensor?.limits;
  const cores = t.sensors.filter(x => x.kind === "cpu" && /core #/i.test(x.name));
  const hottest = cores.reduce((a, b) => (b.value > (a?.value ?? -1) ? b : a), null);
  tempGauge(tempGauges.mini, "cpu", t.cpu, `Highest this session: ${fmtT(sessionMax.cpu)}`);
  tempGauge(tempGauges.cpu, "cpu", t.cpu, `CPU package · peak ${fmtT(sessionMax.cpu)}`);
  tempGauge(tempGauges.disk, "disk", t.disk, lim?.warn ? `Warning at ${fmtT(lim.warn)} · peak ${fmtT(sessionMax.disk)}` : `Peak ${fmtT(sessionMax.disk)}`, lim);
  if (t.gpu != null) tempGauge(tempGauges.third, "gpu", t.gpu, `Peak ${fmtT(sessionMax.gpu)}`);
  else tempGauge(tempGauges.third, "cpu", hottest?.value, hottest ? hottest.name : "No per-core sensors");

  $("tempSrc").textContent = t.source === "lhm" ? "via LibreHardwareMonitor" : "via NVIDIA driver";
  const row = (n, v, kind, l2) => { const [l, c] = tempLevel(kind, v, l2);
    return `<div class="row"><span>${esc(n)}</span><span style="display:flex;gap:10px;align-items:center"><span class="chip" style="--c:var(${c})">${l}</span><b>${fmtT(v)}</b></span></div>`; };
  $("tempMini").innerHTML = (hottest ? row(`Hottest core (${hottest.name})`, hottest.value, "cpu") : "") +
    (t.disk != null ? row("SSD", t.disk, "disk", lim) : "") + (t.gpu != null ? row("GPU", t.gpu, "gpu") : "");

  // Thermals page
  const lc = tempLevel("cpu", t.cpu ?? t.gpu), tb = $("thermBadge");
  tb.textContent = { Normal: "All temperatures normal", Warm: "Running warm", Hot: "Running hot", Critical: "Overheating", "–": "–" }[lc[0]];
  tb.style.setProperty("--c", `var(${lc[1]})`);
  renderThermHero(t, s);
  // per-core tiles: tint grows from cool to the core's status colour
  const ct = $("coreTemps");
  if (ct.children.length !== cores.length)
    ct.innerHTML = cores.map(() => `<div class="ctile"><span></span><b>–</b></div>`).join("");
  cores.forEach((x, i) => {
    const el = ct.children[i], [, c] = tempLevel("cpu", x.value);
    el.style.setProperty("--c", `var(${c})`); el.style.setProperty("--k", Math.max(.15, Math.min(1, (x.value - 30) / 65)).toFixed(2));
    el.querySelector("span").textContent = x.name.replace(/^CPU\s*/i, "").replace(/#/, ""); el.querySelector("b").textContent = fmtT(x.value);
    el.title = `${x.name}: ${fmtT(x.value)} (peak ${fmtT(x.max)})`;
  });
  const vals = cores.map(x => x.value), avg = vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null;
  $("coreSum").innerHTML = vals.length ? `<div>Average<b>${fmtT(avg)}</b></div><div>Hottest<b>${fmtT(Math.max(...vals))}</b></div>` +
    `<div>Spread<b>${Math.round(cT(Math.max(...vals)) - cT(Math.min(...vals)))}°</b></div>` : "";
  $("coreSum").hidden = !vals.length;
  $("coreTempMeta").textContent = cores.length ? `${cores.length} sensors` : "not reported";
  renderSensorSheet(t);
}

// ---- thermals: verdict, and the grouped sensor sheet ----
const tempLimit = (kind, lim) => kind === "cpu" ? 95 : kind === "gpu" ? 90 : kind === "disk" ? (lim?.crit ?? 75) : 90;
const SENS_GROUPS = [["cpu", "Processor"], ["gpu", "Graphics"], ["disk", "Storage"], ["board", "Motherboard"], ["ram", "Memory"], ["battery", "Battery"], ["other", "Other"]];
let sensKind = "all", sensQuery = "";
function renderThermHero(t, s) {
  const hot = t.sensors.reduce((a, x) => { const h = tempLimit(x.kind, x.limits) - x.value; return !a || h < a.h ? { x, h } : a; }, null);
  const [l, c] = tempLevel("cpu", t.cpu ?? t.gpu), card = $("thermHero");
  card.classList.toggle("ok", l === "Normal"); card.style.setProperty("--c", `var(${c})`);
  $("thermHead").textContent = { Normal: "All temperatures are normal", Warm: "Running warm, but within limits", Hot: "Running hot", Critical: "Overheating: let it cool down", "–": "–" }[l];
  $("thermSub").textContent = hot ? `Closest to its limit: ${hot.x.name}${hot.x.hw ? ` (${hot.x.hw})` : ""} at ${fmtT(hot.x.value)}, ` +
    `${Math.max(0, Math.round(cT(hot.x.value + hot.h) - cT(hot.x.value)))}° below critical.` : "";
  const th = s.throttle;
  $("thermChips").innerHTML = (th?.known ? `<span class="chip" style="--c:var(${th.active ? "--serious" : "--good"})">${th.active ? "Throttling" : "Full speed"}</span>` : "") +
    `<span class="chip" style="--c:var(--ink-3)">Peak ${fmtT(Math.max(...Object.values(sessionMax).filter(v => v != null), 0) || null)}</span>` +
    `<span class="chip" style="--c:var(--ink-3)">${t.sensors.length} sensors</span>`;
}
function renderSensorSheet(t) {
  const q = sensQuery.toLowerCase();
  const known = new Set(["cpu", "gpu", "disk"]);
  const list = t.sensors.filter(x => (sensKind === "all" || (sensKind === "other" ? !known.has(x.kind) : x.kind === sensKind)) &&
    (!q || `${x.name} ${x.hw}`.toLowerCase().includes(q)));
  $("sensorCount").textContent = list.length === t.sensors.length ? `${t.sensors.length} sensors` : `${list.length} of ${t.sensors.length} sensors`;
  let html = "";
  for (const [kind, label] of SENS_GROUPS) {
    // group by hardware within each kind
    const byHw = {};
    for (const x of list.filter(x => (SENS_GROUPS.some(([k]) => k === x.kind) ? x.kind : "other") === kind)) (byHw[x.hw || label] ??= []).push(x);
    for (const [hw, xs] of Object.entries(byHw)) {
      xs.sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }));  // stable order, rows don't jump
      html += `<tr class="grp"><td colspan="6"><b>${esc(hw)}</b><span>${label} · ${xs.length} sensor${xs.length > 1 ? "s" : ""} · hottest ${fmtT(Math.max(...xs.map(x => x.value)))}</span></td></tr>`;
      html += xs.map(x => { const [l, c] = tempLevel(x.kind, x.value, x.limits), lim = tempLimit(x.kind, x.limits), head = lim - x.value;
        return `<tr style="--c:var(${c})"><td class="nm">${esc(x.name)}</td>
          <td><span class="tb"><i style="width:${Math.max(3, Math.min(100, x.value / lim * 100))}%"></i></span></td>
          <td class="n"><b>${fmtT(x.value)}</b></td><td class="n muted">${fmtT(x.max)}</td>
          <td class="n head">${head > 0 ? `${Math.round(cT(lim) - cT(x.value))}° left` : "at limit"}</td>
          <td class="n"><span class="chip" style="--c:var(${c})">${l}</span></td></tr>`; }).join("");
    }
  }
  $("sensorRows").innerHTML = html || `<tr><td colspan="6" class="empty">No sensors match.</td></tr>`;
}
document.querySelectorAll("#sensSeg button").forEach(b => b.onclick = () => { sensKind = b.dataset.k;
  document.querySelectorAll("#sensSeg button").forEach(x => x.classList.toggle("on", x === b)); if (last?.temps) renderSensorSheet(last.temps); });
$("sensSearch").oninput = e => { sensQuery = e.target.value; if (last?.temps) renderSensorSheet(last.temps); };

// per-app speeds need PerfMon to run as administrator (see features.AppNet); otherwise connection counts
const netCell = p => last?.app_net_ok && (p.net_rx || p.net_tx) ? `${fmtRate((p.net_rx || 0) + (p.net_tx || 0))} · ${p.conns || 0}` : (p.conns || "–");
function renderProcs() {
  if (!last) return;
  let list = ({ cpu: last.procs_cpu, mem: last.procs_mem, io: last.procs_io, net: last.procs_net, gpu: last.procs_gpu })[procSort] || [];
  if (procFilter) list = list.filter(p => p.name.toLowerCase().includes(procFilter));
  const maxMem = Math.max(1, ...(last.procs_mem || []).map(p => p.mem));
  const io = p => (p.io_r || 0) + (p.io_w || 0);
  $("procs").innerHTML = list.map(p => `<tr><td><div class="pname">${avatar(p.name, p.icon)}${esc(cleanName(p.name))}</div></td><td class="n muted">${p.pid}</td>
    <td class="n"><div class="bar-cell"><div class="b"><i style="width:${Math.min(100, p.cpu)}%;background:var(--s1)"></i></div><span>${p.cpu.toFixed(1)}%</span></div></td>
    <td class="n"><div class="bar-cell"><div class="b"><i style="width:${p.mem / maxMem * 100}%;background:var(--s3)"></i></div><span>${fmtBytes(p.mem)}</span></div></td>
    <td class="n">${p.gpu ? `<div class="bar-cell"><div class="b"><i style="width:${Math.min(100, p.gpu)}%;background:var(--s2)"></i></div><span>${p.gpu.toFixed(1)}%</span></div>` : `<span class="muted">–</span>`}</td>
    <td class="n muted" title="read ${fmtRate(p.io_r || 0)} · write ${fmtRate(p.io_w || 0)}">${io(p) ? fmtRate(io(p)) : "–"}</td>
    <td class="n muted" title="${last.app_net_ok ? `download ${fmtRate(p.net_rx || 0)} · upload ${fmtRate(p.net_tx || 0)}` : ""}">${netCell(p)}</td>
    <td class="n act">${p.pid <= 4 ? "" : `<button class="small danger" onclick="endTask(${p.pid}, '${esc(cleanName(p.name)).replace(/'/g, "\\'")}')">End task</button>`}</td></tr>`).join("")
    || `<tr><td colspan="8" class="empty">${procSort === "gpu" ? (last.gpu_procs_ok === false ? "GPU usage per app isn't available on this PC (needs Windows 10 1709+ and a WDDM 2 graphics driver)" : "No app is using the GPU right now") : "No matching processes in the top 15"}</td></tr>`;
  $("navProcs").textContent = last.proc_count ?? "";
  $("procMeta").textContent = `${last.proc_count ?? "–"} processes running · showing the top 15 ` +
    ({ cpu: "by CPU", mem: "by memory", io: "by disk & network I/O", net: "with open internet connections", gpu: "by GPU" })[procSort];
}
document.querySelectorAll("#procSeg button").forEach(b => b.onclick = () => { procSort = b.dataset.sort;
  document.querySelectorAll("#procSeg button").forEach(x => x.classList.toggle("on", x === b)); renderProcs(); });
$("procSearch").oninput = e => { procFilter = e.target.value.trim().toLowerCase(); renderProcs(); };
async function endTask(pid, name) {
  if (!confirm(`End ${name}?\n\nUnsaved work in this app will be lost.`)) return null;
  const r = await post("/api/proc/kill", { pid });
  $("procMeta").textContent = r.message || (r.ok ? "Done." : "Couldn't end the app.");
  return r;
}

const driveRings = {};
function renderDrives() {
  if (!last || !last.partitions) return;
  const wrap = $("drives");
  for (const d of last.partitions) {
    let el = wrap.querySelector(`[data-m="${CSS.escape(d.mount)}"]`);
    if (!el) { wrap.insertAdjacentHTML("beforeend", `<div class="card drive" data-m="${esc(d.mount)}"><div class="ring"></div>
      <div style="flex:1"><div class="g-info"><div class="label">Drive ${esc(d.mount.replace(/\\$/, ""))} · ${esc(d.fs)}</div>
      <div class="big"></div><div class="sub"></div></div><div class="meter"><i></i></div></div></div>`);
      el = wrap.lastElementChild; driveRings[d.mount] = ring(el.querySelector(".ring"), { size: 96, stroke: 9 }); }
    const [, c, g] = level(d.percent);
    driveRings[d.mount].set(d.percent, null, g);
    el.querySelector(".big").textContent = `${fmtBytes(d.total - d.used)} free`;
    el.querySelector(".sub").textContent = `${fmtBytes(d.used)} used of ${fmtBytes(d.total)}`;
    const m = el.querySelector(".meter i"); m.style.width = d.percent + "%"; m.style.background = `var(${c})`;
  }
}
function renderNow() {
  if (!last) return; const s = last;
  $("sysnow").innerHTML = [["Uptime", fmtDur(s.uptime)], ["Processes", s.proc_count ?? "–"],
    ["CPU clock", s.freq ? `${(s.freq/1000).toFixed(2)} GHz` + (s.freq_max ? ` (base ${(s.freq_max/1000).toFixed(2)} GHz)` : "") : "–"],
    ["RAM available", fmtBytes(s.mem.available)], ["Page file", `${fmtBytes(s.swap.used)} of ${fmtBytes(s.swap.total)}`],
    ["Power", s.battery ? `${pct(s.battery.percent)} · ${s.battery.plugged ? "plugged in" : "on battery"}` : "AC"],
    ...(s.gpu ? [["GPU", s.gpu.name]] : [])].map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}

// ================= connection =================
function setLive(state) {
  const dot = $("liveDot"); dot.className = "pulse" + (state === "off" ? " off" : state === "paused" ? " paused" : "");
  $("liveText").textContent = { live: `Live · every ${cfg.interval} s`, off: "Reconnecting…", paused: "Paused" }[state];
}
function connect() {
  const es = new EventSource("/stream");
  es.onopen = () => setLive(paused ? "paused" : "live");
  es.onmessage = e => { if (!paused) render(JSON.parse(e.data)); };
  es.onerror = () => setLive("off");
}
$("pauseBtn").onclick = () => { paused = !paused; $("pauseBtn").querySelector("span").textContent = paused ? "Resume" : "Pause"; setLive(paused ? "paused" : "live"); };
// ---- appearance: light/dark theme + style (skin); both kept in this PC's localStorage ----
const syncLook = () => { const r = document.documentElement.dataset;
  document.querySelectorAll("#setTheme button").forEach(b => b.classList.toggle("on", b.dataset.v === r.theme));
  document.querySelectorAll("#setSkin .skin").forEach(b => { const on = b.dataset.v === r.skin; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); }); };
// colour the native Windows title bar to match (no-op in a browser tab)
const syncTitleBar = () => post("/api/titlebar", { bg: css("--bg"), fg: css("--ink"),
  dark: document.documentElement.dataset.theme !== "light" }).catch(() => {});
const setTheme = t => { document.documentElement.dataset.theme = t; localStorage.perfmonTheme = t; syncLook(); syncTitleBar(); redrawAll(); };
const setSkin = s => { if (!SKINS.includes(s)) s = DEFAULT_SKIN;
  document.documentElement.dataset.skin = s; localStorage.perfmonSkin = s; syncLook(); syncTitleBar(); redrawAll(); };
$("themeBtn").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
document.querySelectorAll("#setTheme button").forEach(b => b.onclick = () => setTheme(b.dataset.v));
document.querySelectorAll("#setSkin .skin").forEach(b => b.onclick = () => setSkin(b.dataset.v));
syncLook(); syncTitleBar();

// ================= benchmark =================
const STAGES = ["CPU single-core", "CPU multi-core", "Memory bandwidth", "Disk write", "Disk read"];
const scoreRing = ring($("scoreRing"), { size: 190, stroke: 14 });
scoreRing.set(0, `–<br><small>score</small>`);
const REF = { cpu_single_mbs: 1500, cpu_multi_mbs: 10000, mem_copy_gbs: 10, disk_write_mbs: 1500, disk_read_mbs: 3000 };
const METRICS = [
  ["cpu_single_mbs", "CPU · single-core", "MB/s hashed", "How fast one core works — matters for everyday apps"],
  ["cpu_multi_mbs", "CPU · all cores", "MB/s hashed", "Total power when every core works together"],
  ["mem_copy_gbs", "Memory speed", "GB/s copied", "How quickly data moves around in RAM"],
  ["disk_write_mbs", "Disk write", "MB/s", "Saving files, installing apps"],
  ["disk_read_mbs", "Disk read", "MB/s", "Opening files and apps"],
];
function renderSteps(st) {
  const idx = st.running ? STAGES.indexOf(st.stage) : (st.result ? STAGES.length : -1);
  $("steps").innerHTML = STAGES.map((n, i) => {
    const cls = i < idx ? "done" : i === idx && st.running ? "active" : "";
    return `<div class="step ${cls}"><span class="ic">${cls === "done" ? "✓" : ""}</span>${n}</div>`; }).join("");
}
function renderResult(r, when) {
  const sc = r.score, p = Math.min(100, sc / 15);
  scoreRing.set(p, { n: sc, fmt: v => `${Math.round(v)}<br><small>score</small>` }, sc >= 1000 ? "gGood" : "gAcc");
  $("benchWhen").textContent = `Last run ${new Date(when * 1000).toLocaleString()}` + (r.plugged === false ? " · on battery" : "");
  $("benchMetrics").innerHTML = METRICS.map(([k, label, unit, note]) => {
    const v = r[k], w = Math.min(100, v / REF[k] * 100);
    return `<div class="bm"><div class="label">${label}</div><div class="v">${v.toLocaleString()} <small>${unit}</small></div>
      <div class="meter"><i style="width:${w}%;background:linear-gradient(90deg,var(--acc-hi),var(--acc-a),var(--acc-lo))"></i></div><div class="note">${k === "disk_read_mbs" && r.disk_read_cached !== false ? "May be boosted by Windows' file cache" : note}</div></div>`;
  }).join("");
}
async function loadBenchHistory() {
  const h = await (await fetch("/api/benchmark/history")).json();
  charts.hist.setData(h.map(r => ({ t: r.t, v: [r.score] })));
  $("histMeta").textContent = h.length ? `${h.length} run${h.length > 1 ? "s" : ""} · best ${Math.max(...h.map(r => r.score))}` : "No runs yet";
  if (h.length && !$("benchMetrics").innerHTML) { renderResult(h.at(-1), h.at(-1).t); renderSteps({ result: true }); }
}
async function pollBench() {
  const st = await (await fetch("/api/benchmark")).json();
  $("benchBtn").disabled = st.running; $("benchBtn").textContent = st.running ? "Running…" : "Run benchmark";
  renderSteps(st);
  if (st.running) { scoreRing.set(Math.max(4, STAGES.indexOf(st.stage) / STAGES.length * 100), `<small>testing</small>`); setTimeout(pollBench, 400); }
  else if (st.result) { renderResult(st.result, Date.now() / 1000); loadBenchHistory(); }
  else if (st.error) $("benchWhen").textContent = "Error: " + st.error;
}
$("benchBtn").onclick = async () => { const r = await post("/api/benchmark");
  if (!r.ok) { $("benchWhen").textContent = "Wait for the stress test to finish first."; return; } pollBench(); };

// ================= updates =================
function showUpdate(info) {
  if (!info) return;
  const pill = $("updPill"), btn = $("updInstall"), notes = $("updNotes");
  if (!info.ok) { $("updTitle").textContent = `PerfMon ${info.current}`; $("updText").textContent = info.error + ". You can try again later."; btn.hidden = true; return; }
  notes.hidden = !info.notes_url; notes.href = info.notes_url || "#";
  if (info.available) {
    pill.hidden = false; $("updPillText").textContent = `Update to v${info.latest}`;
    $("updTitle").textContent = `PerfMon ${info.latest} is available`;
    const size = info.asset?.size ? ` · ${fmtBytes(info.asset.size)}` : "";
    $("updText").textContent = info.can_install
      ? `You have ${info.current}. The installer is downloaded from GitHub, checked against its SHA-256 and the PerfMon release signature${size}, then PerfMon restarts on the new version (approve the Windows prompt).`
      : `You have ${info.current}. Download the new installer from the release page.`;
    btn.hidden = false; btn.textContent = info.can_install ? `Download & install v${info.latest}` : "Open download page";
  } else {
    pill.hidden = true; btn.hidden = true;
    $("updTitle").textContent = "You're up to date";
    $("updText").textContent = `PerfMon ${info.current} is the latest version.`;
  }
}
async function checkUpdates(force) {
  $("updCheck").disabled = true; if (force) $("updText").textContent = "Checking for updates…";
  try { showUpdate(await (await fetch(`/api/update/check${force ? "?force=1" : ""}`)).json()); } catch {}
  $("updCheck").disabled = false;
}
async function pollInstall() {
  const st = await (await fetch("/api/update/status")).json();
  const m = $("updMeter"), bar = $("updBar"), t = $("updText");
  if (st.phase === "downloading") { m.hidden = false; bar.style.width = (st.total ? st.done / st.total * 100 : 5) + "%";
    t.textContent = `Downloading… ${fmtBytes(st.done)}${st.total ? " of " + fmtBytes(st.total) : ""}`; }
  else if (st.phase === "verifying") t.textContent = "Verifying the download (SHA-256 and signature)…";
  else if (st.phase === "launching" || st.phase === "closing") { bar.style.width = "100%";
    t.textContent = "Starting the installer. Approve the Windows prompt; PerfMon will close and reopen on the new version."; return; }
  else if (st.phase === "error") { m.hidden = true; t.textContent = "Update failed: " + st.error; $("updInstall").disabled = false; return; }
  setTimeout(pollInstall, 400);
}
$("updCheck").onclick = () => checkUpdates(true);
$("updInstall").onclick = async () => {
  const info = await (await fetch("/api/update/check")).json();
  if (!info.can_install) { if (info.notes_url) window.open(info.notes_url, "_blank"); return; }
  $("updInstall").disabled = true;
  await post("/api/update/install"); pollInstall();
};
// first check a few seconds after launch (the server also re-checks every 6 h)
setTimeout(() => !info.remote && !MINI && checkUpdates(false), 10000);
setInterval(() => !info.remote && !MINI && checkUpdates(false), 3600 * 1000);

// ================= network =================
const pingChart = new LineChart($("cPing"), { series: [{ name: "Internet", color: "--s1" }, { name: "Router", color: "--s3" }],
  fmt: v => `${Math.round(v)} ms`, window: 300 });
const VERDICT = { Good: "--good", Slow: "--warn", Unstable: "--serious", Offline: "--crit" };
function renderNetLive(s) {   // the parts that come with every sample
  const appRow = (p, right) => `<div class="li">${avatar(p.name, p.icon)}<span class="grow ellip">${esc(cleanName(p.name))}</span><b>${right}</b></div>`;
  $("netApps").innerHTML = (s.procs_net || []).slice(0, 8).map(p => appRow(p, s.app_net_ok ? `↓ ${fmtRate(p.net_rx || 0)} · ↑ ${fmtRate(p.net_tx || 0)}` : `${p.conns}`)).join("") || `<div class="empty">No apps online</div>`;
  $("ioApps").innerHTML = (s.procs_io || []).filter(p => p.io_r + p.io_w > 0).slice(0, 8)
    .map(p => appRow(p, `${fmtRate(p.io_r)} / ${fmtRate(p.io_w)}`)).join("") || `<div class="empty">Nothing reading or writing</div>`;
}
async function loadNetwork() {
  const n = await getJ("/api/network"), w = n.wifi;
  const b = $("netBadge"); b.textContent = n.verdict ? `Connection: ${n.verdict}` : "Measuring…";
  b.style.setProperty("--c", `var(${VERDICT[n.verdict] || "--ink-3"})`);
  $("wifiSsid").textContent = w ? (w.connected ? w.ssid : "Not connected") : "No Wi-Fi adapter";
  $("wifiSignal").innerHTML = w?.connected ? `<div class="health-meter"><span>Signal</span><b>${w.signal}%</b></div>
    <div class="meter"><i style="width:${w.signal}%;background:var(${w.signal >= 60 ? "--good" : w.signal >= 35 ? "--warn" : "--crit"})"></i></div>` : "";
  $("wifiKv").innerHTML = w ? kv([["Speed", w.rx_rate ? `${w.rx_rate} Mbps down · ${w.tx_rate} Mbps up` : null], ["Band", w.band && `${w.band} · channel ${w.channel}`],
    ["Standard", w.radio], ["Security", w.auth], ["Router", n.gateway_ip], ["Adapter", esc(w.adapter || "")]]) : kv([["Router", n.gateway_ip]]);
  const st = (lbl, x, f) => `<div class="stat"><div class="label">${lbl}</div><div class="v">${x == null ? "–" : f(x)}</div></div>`;
  const ms = v => `${Math.round(v)} ms`, i = n.internet, g = n.gateway;
  $("pingStats").innerHTML = st(`Internet (${esc(n.host || "off")})`, i?.avg, ms) + st("Router", g?.avg, ms) +
    st("Packet loss", (i || g)?.loss, v => `${v}%`) + st("Jitter", (i || g)?.jitter, ms);
  const pts = [...(i?.series || []).map(([t, v]) => ({ t, v: [v, null] })), ...(g?.series || []).map(([t, v]) => ({ t, v: [null, v] }))].sort((a, b) => a.t - b.t);
  pingChart.setData(pts);
}

// ================= what's slowing my PC? =================
// Picks the single biggest reason from the live sample; a new reason must hold for 3 samples
// before the card switches, so it doesn't flicker around a threshold.
const SLOW_IC = {
  ok: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  cpu: '<rect x="6" y="6" width="12" height="12" rx="2"/><path d="M10 10h4v4h-4zM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
  mem: '<rect x="3" y="7" width="18" height="10" rx="2"/><path d="M7 7v10M11 7v10M15 7v10M3 20h18"/>',
  temp: '<path d="M14 14.8V5a2 2 0 1 0-4 0v9.8a4 4 0 1 0 4 0z"/><path d="M12 11v6"/>',
  disk: '<ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6"/>',
};
function diagnose(s) {
  const nm = p => cleanName(p.name);
  const P = (s.procs_cpu || []).filter(p => !/idle/i.test(p.name)), topC = P[0], topM = (s.procs_mem || [])[0], topIO = (s.procs_io || [])[0];
  const out = [];
  if (s.throttle?.active) out.push({ key: "throttle", sev: 3, ic: "cpu", c: "--serious", head: "Your CPU is slowing itself down",
    sub: "It's throttling, usually because of heat or a power limit. Plug in the charger, check the vents, or close heavy apps.", proc: topC?.cpu >= 15 ? topC : null });
  const t = s.temps?.cpu, tl = tempLevel("cpu", t);
  if (t != null && (tl[0] === "Hot" || tl[0] === "Critical")) out.push({ key: "temp", sev: tl[0] === "Critical" ? 4 : 3, ic: "temp", c: tl[1],
    head: `The processor is running hot (${fmtT(t)})`, proc: topC?.cpu >= 10 ? topC : null,
    sub: topC?.cpu >= 10 ? `${nm(topC)} is the biggest load at ${topC.cpu.toFixed(0)}% CPU.` : "Make sure the vents aren't blocked and the fan can breathe." });
  if (s.cpu >= 60) {
    if (topC?.cpu >= 15) out.push({ key: "cpu:" + topC.name, sev: s.cpu >= 90 ? 4 : 2, ic: "cpu", c: level(s.cpu)[1], proc: topC,
      head: `${nm(topC)} is using ${topC.cpu.toFixed(0)}% of your CPU`, sub: `Total CPU is at ${Math.round(s.cpu)}%. ${nm(topC)} is also using ${fmtBytes(topC.mem)} of memory.` });
    else out.push({ key: "cpu-many", sev: 2, ic: "cpu", c: level(s.cpu)[1], head: `Many apps together are using ${Math.round(s.cpu)}% CPU`,
      sub: topC ? `No single app stands out. The busiest is ${nm(topC)} at ${topC.cpu.toFixed(0)}%.` : "No single app stands out." });
  }
  if (s.mem.percent >= 85 && topM) out.push({ key: "mem:" + topM.name, sev: s.mem.percent >= 95 ? 4 : 2, ic: "mem", c: memLevel(s.mem.percent)[1], proc: topM,
    head: `Memory is almost full (${Math.round(s.mem.percent)}%)`, sub: `${nm(topM)} is using the most: ${fmtBytes(topM.mem)}. Closing it frees memory for other apps.` });
  const io = topIO ? topIO.io_r + topIO.io_w : 0;
  if (io >= 50e6) out.push({ key: "io:" + topIO.name, sev: 1, ic: "disk", c: "--warn", proc: topIO,
    head: `${nm(topIO)} is reading and writing ${fmtRate(io)}`, sub: "Heavy disk activity can make other apps slow to open." });
  const d = (s.partitions || [])[0];
  if (d && d.percent >= 95) out.push({ key: "disk", sev: 2, ic: "disk", c: "--serious",
    head: `Drive ${d.mount.replace(/\\$/, "")} is almost full (${Math.round(d.percent)}%)`,
    sub: `Only ${fmtBytes(d.total - d.used)} free. Windows slows down when the system drive is full. Try Tools → Cleanup.` });
  if (!out.length) return { key: "ok", sev: 0, ic: "ok", c: "--good", head: "Nothing is slowing your PC down",
    sub: topC ? `Busiest app right now: ${nm(topC)} at ${topC.cpu.toFixed(1)}% CPU.` : "All quiet." };
  return out.sort((a, b) => b.sev - a.sev)[0];
}
let slowCur = null, slowPend = null, slowN = 0, slowProc = null;
function renderSlow(s) {
  const d = diagnose(s);
  if (!slowCur || d.key === slowCur.key) slowCur = d;
  else if (slowPend === d.key && ++slowN >= 3) { slowCur = d; slowPend = null; }
  else if (slowPend !== d.key) { slowPend = d.key; slowN = 1; }
  if (slowPend && slowCur.key === d.key) slowPend = null;
  const x = slowCur, card = $("slowCard"), txt = $("slowTxt");
  if (card.dataset.key !== x.key) {
    card.dataset.key = x.key; txt.classList.remove("swap"); txt.offsetWidth; if (!REDUCED) txt.classList.add("swap");
    $("slowIc").innerHTML = `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${SLOW_IC[x.ic]}</svg>`;
  }
  card.classList.toggle("ok", x.key === "ok"); card.style.setProperty("--c", `var(${x.c})`);
  $("slowHead").textContent = x.head; $("slowSub").textContent = x.sub;
  const [ml, mc] = memLevel(s.mem.percent);
  $("slowChips").innerHTML = `<span class="chip" style="--c:var(${level(s.cpu)[1]})">CPU ${Math.round(s.cpu)}%</span>` +
    `<span class="chip" style="--c:var(${mc})">Memory ${Math.round(s.mem.percent)}%</span>` +
    (s.temps?.cpu != null ? `<span class="chip" style="--c:var(${tempLevel("cpu", s.temps.cpu)[1]})">${fmtT(s.temps.cpu)}</span>` : "");
  slowProc = x.proc || null;
  const b = $("slowEnd"); b.hidden = !slowProc;
  if (slowProc) b.textContent = `End ${cleanName(slowProc.name)}`;
}
$("slowEnd").onclick = async () => { const p = slowProc; if (!p) return;
  const r = await endTask(p.pid, cleanName(p.name));
  if (r) $("slowSub").textContent = r.message || (r.ok ? `${cleanName(p.name)} was closed.` : "Couldn't end the app."); };

// ================= internet speed =================
// live: bits per second from the sampler's byte rates; test: Cloudflare speed test run by the server
const fmtMbps = m => m == null ? "–" : m === 0 ? "0" : m >= 100 ? m.toFixed(0) : m >= 10 ? m.toFixed(1) : m >= 1 ? m.toFixed(2) : m.toFixed(3);
const mbpsHtml = m => `${fmtMbps(m)}<small>Mbps</small>`;
function spark(svg, vals) {
  const W = 200, H = 38, n = vals.length; if (!n) return;
  const max = Math.max(...vals, 1e-6), bw = W / n;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = vals.map((v, i) => { const h = Math.max(1.5, v / max * (H - 2));
    return `<rect x="${(i * bw + bw * .18).toFixed(1)}" y="${(H - h).toFixed(1)}" width="${(bw * .64).toFixed(1)}" height="${h.toFixed(1)}" rx="1.2"
      fill="${i === n - 1 ? "url(#gBar)" : "var(--bar-hi)"}"${i === n - 1 ? ' style="filter:drop-shadow(0 0 4px var(--acc-glow))"' : ""}/>`; }).join("");
}
function renderSpeedLive() {
  const D = charts.net.data.slice(-40); if (!D.length) return;
  const down = D.map(d => (d.v[0] ?? 0) * 8 / 1e6), up = D.map(d => (d.v[1] ?? 0) * 8 / 1e6);
  const all = charts.net.data, pk = i => Math.max(...all.map(d => (d.v[i] ?? 0) * 8 / 1e6));
  countTo($("kDown"), down.at(-1), mbpsHtml, { html: true, dur: 600 });
  countTo($("kUp"), up.at(-1), mbpsHtml, { html: true, dur: 600 });
  $("kDownSub").textContent = `Peak ${fmtMbps(pk(0))} Mbps · last 3 min`;
  $("kUpSub").textContent = `Peak ${fmtMbps(pk(1))} Mbps · last 3 min`;
  spark($("kDownSpark"), down); spark($("kUpSpark"), up);
}
const stRing = ring($("stRing"), { size: 128, stroke: 10 });
const stScale = m => [10, 25, 50, 100, 250, 500, 1000, 2500].find(x => m <= x) ?? 10000;  // gauge full-scale, Mbps
const ST_WORDS = { ping: "Measuring ping…", download: "Testing download…", upload: "Testing upload…" };
let stTimer = 0;
function renderSpeedTest(st) {
  const running = st.phase in ST_WORDS, r = st.result;
  $("stBtn").disabled = running; $("stBtn").textContent = running ? "Testing…" : r ? "Test again" : "Test speed";
  $("sthRun").disabled = running; $("sthRun").textContent = running ? "Testing…" : "Test now";
  if (stWasRunning && !running && curPage === "network") loadSpeedHistory().catch(() => {});
  stWasRunning = running;
  $("stBar").style.width = running ? `${(["ping", "download", "upload"].indexOf(st.phase) + st.progress) / 3 * 100}%` : "0%";
  if (running) {
    const m = st.live || 0, lbl = st.phase === "ping" ? "ping" : st.phase;
    stRing.set(st.phase === "ping" ? 3 : m / stScale(m) * 100, { n: m, fmt: v => `${fmtMbps(v)}<small>${lbl} · Mbps</small>` },
      st.phase === "upload" ? "gGood" : "gAcc");
    $("stNote").textContent = ST_WORDS[st.phase];
  } else if (r) {
    stRing.set(r.down / stScale(r.down) * 100, { n: r.down, fmt: v => `${fmtMbps(v)}<small>Mbps down</small>` });
    $("stNote").textContent = st.phase === "error" ? st.error : "Measured against Cloudflare (speed.cloudflare.com). Uses about 35 MB.";
  } else {
    stRing.set(0, `–<small>Mbps</small>`);
    if (st.phase === "error") $("stNote").textContent = st.error;
  }
  if (r) {
    countTo($("stDown"), r.down, mbpsHtml, { html: true }); countTo($("stUp"), r.up, mbpsHtml, { html: true });
    countTo($("stPing"), r.ping, v => `${Math.round(v)}<small>ms</small>`, { html: true });
    $("stWhen").textContent = `Last test ${ago(r.t)}`;
  }
}
async function pollSpeedTest() {
  clearTimeout(stTimer);
  const st = await getJ("/api/speedtest"); renderSpeedTest(st);
  // fast while running; otherwise every 30 s so automatic tests show up too
  stTimer = setTimeout(pollSpeedTest, st.phase in ST_WORDS ? 300 : 30000);
}
const startSpeedTest = async () => { $("stBtn").disabled = $("sthRun").disabled = true; await post("/api/speedtest"); pollSpeedTest(); };
$("stBtn").onclick = startSpeedTest; $("sthRun").onclick = startSpeedTest;

// ---- speed-test history (Network page) ----
let sthDays = 30, stWasRunning = false;
const speedHist = new LineChart($("cSpeedHist"), { series: [{ name: "Download", color: "--s1" }, { name: "Upload", color: "--s2" }],
  fmt: v => `${fmtMbps(v)} Mbps`, points: true,
  xfmt: t => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }) });
charts.speedh = speedHist;
async function loadSpeedHistory() {
  const h = await getJ(`/api/speedtest/history?days=${sthDays}`);
  speedHist.setData(h.map(r => ({ t: r.t, v: [r.down, r.up] })));
  const avg = k => h.length ? h.reduce((a, r) => a + r[k], 0) / h.length : null;
  const best = h.length ? Math.max(...h.map(r => r.down)) : null, autoN = h.filter(r => r.auto).length;
  const stat = (k, v, c) => `<div class="stat" style="min-width:110px"><div class="label">${c ? `<i style="--c:var(${c})"></i>` : ""}${k}</div><div class="v">${v}</div></div>`;
  $("sthStats").innerHTML = h.length ? [stat("Avg download", mbpsHtml(avg("down")), "--s1"), stat("Avg upload", mbpsHtml(avg("up")), "--s2"),
    stat("Avg ping", `${Math.round(avg("ping"))}<small style="font-size:12px;color:var(--ink-3)"> ms</small>`), stat("Best download", mbpsHtml(best))].join("")
    : `<div class="empty" style="padding:6px 0;text-align:left">No speed tests in this period yet. Run one, or turn on automatic tests below.</div>`;
  const last = h.at(-1), a = avg("down");
  $("sthMeta").textContent = !h.length ? "–" : `${h.length} test${h.length > 1 ? "s" : ""}${autoN ? ` · ${autoN} automatic` : ""}` +
    (h.length > 1 && a ? ` · latest ${Math.abs(Math.round((last.down / a - 1) * 100))}% ${last.down >= a ? "above" : "below"} average` : "");
  seg("sthAuto", cfg.speedtest_auto ?? 0);
}
document.querySelectorAll("#sthRange button").forEach(b => b.onclick = () => { sthDays = +b.dataset.d;
  document.querySelectorAll("#sthRange button").forEach(x => x.classList.toggle("on", x === b)); loadSpeedHistory(); });
document.querySelectorAll("#sthAuto button").forEach(b => b.onclick = async () => { seg("sthAuto", +b.dataset.v); await saveCfg({ speedtest_auto: +b.dataset.v }); });

// ================= history =================
let histHours = 24;
const hx = t => new Date(t * 1000).toLocaleString(undefined, histHours > 24 ? { month: "short", day: "numeric" } : { hour: "2-digit", minute: "2-digit" });
const hCharts = {
  cpu: new LineChart($("cHCpu"), { series: [{ name: "CPU", color: "--s1" }, { name: "Memory", color: "--s3" }, { name: "Throttling", color: "--s2" }], max: 100, fmt: pct, xfmt: hx }),
  temp: new LineChart($("cHTemp"), { series: [{ name: "CPU", color: "--s1" }, { name: "SSD", color: "--s2" }, { name: "GPU", color: "--s3" }], max: 100, fmt: v => `${Math.round(cT(v))}°`, xfmt: hx }),
  bat: new LineChart($("cHBat"), { series: [{ name: "Battery", color: "--s3" }, { name: "CPU power (W)", color: "--s2" }], max: 100, fmt: v => v.toFixed(0), xfmt: hx }),
};
hCharts.cap = new LineChart($("cBatCap"), { series: [{ name: "Capacity left", color: "--s3" }], max: 100, fmt: pct,
  xfmt: t => new Date(t * 1000).toLocaleDateString(undefined, { month: "short", day: "numeric" }) });
async function loadBatteryReport() {
  const b = await getJ(`/api/battery?hours=${Math.max(histHours, 24)}`);
  const has = b.sessions.length || b.capacity.length;
  $("batReportCard").hidden = !has && !last?.battery;
  if ($("batReportCard").hidden) return;
  const st = (k, v, sub = "") => `<div class="stat"><div class="label">${k}</div><div class="v">${v}</div>${sub ? `<div class="muted" style="font-size:12px">${sub}</div>` : ""}</div>`;
  const h = b.on_battery_secs / 3600;
  $("batRepMeta").textContent = `last ${Math.max(histHours, 24) >= 48 ? Math.round(Math.max(histHours, 24) / 24) + " days" : "24 hours"}`;
  $("batRepStats").innerHTML = st("Time on battery", b.on_battery_secs ? fmtDur(b.on_battery_secs) : "–")
    + st("Drain", b.per_hour ? `${b.per_hour.toFixed(1)}%/h` : "–", "average while unplugged")
    + st("Full charge lasts", b.full_runtime_h ? `~${b.full_runtime_h.toFixed(1)} h` : "–", "at that drain")
    + st("Power while unplugged", b.watts ? `${b.watts.toFixed(1)} W` : "–");
  $("batSessions").innerHTML = b.sessions.slice(0, 8).map(x => `<div class="li"><span class="grow">${new Date(x.start * 1000).toLocaleString(undefined, { weekday: "short", hour: "2-digit", minute: "2-digit" })} · ${fmtDur(x.secs)}</span>
    <span class="muted">${Math.round(x.from)}% → ${Math.round(x.to)}%</span><b style="margin-left:10px">${x.per_hour.toFixed(1)}%/h</b></div>`).join("")
    || `<div class="empty">${h ? "" : "No time on battery recorded yet"}</div>`;
  hCharts.cap.setData(b.capacity.filter(c => c.full && c.design).map(c => ({ t: new Date(c.day + "T12:00").getTime() / 1000, v: [c.full / c.design * 100] })));
}
Object.assign(charts, { ping: pingChart, ...Object.fromEntries(Object.entries(hCharts).map(([k, v]) => ["h" + k, v])) });
let healthGauge = null;
async function loadHistory() {
  loadHeatmap();
  loadSpikes().catch(() => {});
  loadBatteryReport().catch(() => {});
  const [r, s] = await Promise.all([getJ(`/api/history/range?hours=${histHours}`), getJ(`/api/summary?hours=${histHours}`)]);
  const ix = Object.fromEntries(r.cols.map((c, i) => [c, i]));
  const col = (row, c) => row[ix[c]];
  const anyThr = r.rows.some(x => col(x, "throttle"));
  hCharts.cpu.setData(r.rows.map(x => ({ t: x[0], v: [col(x, "cpu"), col(x, "mem"), anyThr ? (col(x, "throttle") ? 100 : 0) : null] })));
  hCharts.temp.setData(r.rows.map(x => ({ t: x[0], v: [col(x, "cpu_temp"), col(x, "disk_temp"), col(x, "gpu_temp")] })));
  hCharts.bat.setData(r.rows.map(x => ({ t: x[0], v: [col(x, "battery"), col(x, "power_cpu")] })));

  if (!healthGauge) healthGauge = gaugeCard("gHealth", "Health score");
  const h = s.health, [l, c, g] = h.score >= 85 ? ["Healthy", "--good", "gGood"] : h.score >= 65 ? ["Needs attention", "--warn", "gWarn"] : ["Poor", "--crit", "gCrit"];
  healthGauge.set(h.score, { html: `${h.score}`, big: l, sub: h.tips.length ? `${h.tips.length} thing${h.tips.length > 1 ? "s" : ""} to look at` : "Nothing to fix", badge: null, color: c, grad: g });
  $("healthTips").innerHTML = h.tips.map(x => `<li>${esc(x.text)}</li>`).join("");

  const f = (v, u = "%") => v == null ? "–" : `${Math.round(v)}${u}`;
  const hrs = s.covered_mins / 60;
  $("sumMeta").textContent = s.samples ? `${hrs >= 1 ? hrs.toFixed(1) + " h" : s.covered_mins + " min"} of data recorded` : "No data yet. PerfMon records while it's running.";
  $("sumStats").innerHTML = [["CPU average", f(s.cpu_avg)], ["CPU peak", f(s.cpu_max)], ["Memory average", f(s.mem_avg)],
    ["Hottest CPU", fmtT(s.cpu_temp_max)], ["Throttled", `${s.throttle_mins} min`], ["CPU over 90%", `${s.cpu_busy_mins} min`],
    ["Memory over 90%", `${s.mem_full_mins} min`], ["Downloaded", fmtBytes(s.net_rx)], ["Uploaded", fmtBytes(s.net_tx)], ["Average ping", f(s.ping_avg, " ms")]]
    .map(([k, v]) => `<div class="stat" style="min-width:120px"><div class="label">${k}</div><div class="v">${v}</div></div>`).join("");
  const maxA = Math.max(1, ...s.apps.map(a => a.cpu));
  $("sumApps").innerHTML = s.apps.map(a => `<div class="li">${avatar(a.name)}<span class="grow ellip">${esc(cleanName(a.name))}</span>
    <div class="b" style="width:120px;height:6px;border-radius:3px;background:var(--track);overflow:hidden"><i style="display:block;height:100%;width:${a.cpu / maxA * 100}%;background:var(--s1)"></i></div>
    <b style="width:56px;text-align:right">${a.cpu.toFixed(1)}%</b></div>`).join("") || `<div class="empty">Not enough data yet</div>`;
  $("sumEvMeta").textContent = `${s.events.length} in this period`;
  $("sumEvents").innerHTML = s.events.map(e => `<div class="li"><span class="chip" style="--c:var(${e.kind === "alert" ? "--warn" : "--good"})">${e.kind}</span>
    <span class="grow">${esc(e.text)}</span><span class="t">${when(e.t)}</span></div>`).join("") || `<div class="empty">No alerts. All quiet.</div>`;
}
// ---- "what happened?": high-load stretches with the apps that were busy ----
const dur = s => s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
async function loadSpikes() {
  const sp = await getJ(`/api/spikes?hours=${histHours}`);
  $("spikeMeta").textContent = sp.length ? `${sp.length} busy moment${sp.length === 1 ? "" : "s"} in this period` : "times the CPU or memory ran high, and which apps were busy";
  $("spikeList").innerHTML = sp.map(x => `<details class="li spike"><summary>
      <span class="chip" style="--c:var(${x.kind === "cpu" ? "--serious" : "--warn"})">${x.kind === "cpu" ? `CPU ${Math.round(x.cpu_max)}%` : `RAM ${Math.round(x.mem_max)}%`}</span>
      <span class="grow"><b>${when(x.start)}</b> <span class="muted">for ${dur(x.secs)}${x.apps[0] ? ` · mostly ${esc(cleanName(x.apps[0].name))}` : ""}</span></span></summary>
      <div class="spike-body">${x.apps.map(a => `<div class="row"><span class="grow">${esc(cleanName(a.name))}</span><span class="muted">${a.cpu.toFixed(1)}% CPU · ${fmtBytes(a.mem)}</span></div>`).join("")
        || `<div class="muted">No app details were saved for this moment.</div>`}
        ${x.events.map(e => `<div class="row muted">${esc(e.text)}</div>`).join("")}</div></details>`).join("")
    || `<div class="empty">No busy moments. CPU stayed under 85% and memory under 90%.</div>`;
}
$("weeklyBtn").onclick = async () => { $("weeklyBtn").textContent = "Building…";
  const r = await post("/api/export", { kind: "weekly" }); $("weeklyBtn").textContent = r.ok ? "Opened in your browser" : "Couldn't build it";
  setTimeout(() => $("weeklyBtn").textContent = "Weekly report", 4000); };
// ---- activity heatmap: average load per day × hour ----
let heatMetric = "cpu", heatKey = "";
const heatLevel = v => v == null ? "" : v >= 75 ? "l4" : v >= 50 ? "l3" : v >= 25 ? "l2" : v >= 5 ? "l1" : "";
async function loadHeatmap() {
  const days = histHours > 168 ? 30 : 7;
  const r = await getJ(`/api/heatmap?days=${days}`);
  const m = heatMetric, by = {};
  for (const c of r.cells) by[`${c.d} ${c.h}`] = c;
  const dayKeys = [], today = new Date();
  for (let i = days - 1; i >= 0; i--) { const d = new Date(today); d.setDate(d.getDate() - i);
    dayKeys.push([`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`, d]); }
  const nowH = today.getHours(), name = m === "cpu" ? "CPU" : "memory";
  let html = "";
  dayKeys.forEach(([k, d], y) => {
    const lbl = days > 7 ? d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) : d.toLocaleDateString(undefined, { weekday: "short", day: "numeric" });
    html += `<div class="dl">${esc(lbl)}</div>`;
    for (let h = 0; h < 24; h++) { const c = by[`${k} ${h}`], v = c?.[m];
      const tip = c ? `${lbl} · ${String(h).padStart(2, "0")}:00 — ${Math.round(v)}% ${name} average (${c.mins} min recorded)` : `${lbl} · ${String(h).padStart(2, "0")}:00 — no data`;
      html += `<div class="cell ${heatLevel(v)}${y === days - 1 && h === nowH ? " now" : ""}" style="--x:${h};--y:${y}" title="${esc(tip)}"></div>`; }
  });
  html += `<div></div>` + Array.from({ length: 24 }, (_, h) => `<div class="hl">${h % 3 === 0 ? String(h).padStart(2, "0") : ""}</div>`).join("");
  const el = $("heat"), key = `${days}|${m}`;
  el.innerHTML = html;
  // animate the grid in only when it's new (first load, or range/metric changed), not on the 60 s refresh
  if (key !== heatKey && !REDUCED) { el.classList.remove("anim"); el.offsetWidth; el.classList.add("anim"); heatKey = key; }
  else el.classList.remove("anim");

  const cells = r.cells.filter(c => c[m] != null), mins = cells.reduce((a, c) => a + c.mins, 0);
  const avg = mins ? cells.reduce((a, c) => a + c[m] * c.mins, 0) / mins : null;
  countTo($("heatBig"), avg, v => `${Math.round(v)}%<small>avg ${name}</small>`, { html: true });
  $("heatMeta").textContent = `${days} days · ${name} average per hour`;
  // insight: busiest hour of the day vs the quietest, from hours with enough data
  const perHour = Array.from({ length: 24 }, (_, h) => { const cs = cells.filter(c => c.h === h && c.mins >= 5);
    const n = cs.reduce((a, c) => a + c.mins, 0); return n ? cs.reduce((a, c) => a + c[m] * c.mins, 0) / n : null; });
  const known = perHour.map((v, h) => [v, h]).filter(([v]) => v != null);
  const ins = $("heatInsight");
  if (known.length >= 3) {
    const [hiV, hiH] = known.reduce((a, b) => b[0] > a[0] ? b : a), [loV, loH] = known.reduce((a, b) => b[0] < a[0] ? b : a);
    const hh = h => `${String(h).padStart(2, "0")}:00`;
    $("heatInsB").textContent = `Busiest around ${hh(hiH)} · ${Math.round(hiV)}% ${name}`;
    $("heatInsS").textContent = `Quietest around ${hh(loH)} at ${Math.round(loV)}%. Schedule heavy jobs then.`;
    ins.hidden = false;
  } else ins.hidden = true;
}
document.querySelectorAll("#heatSeg button").forEach(b => b.onclick = () => { heatMetric = b.dataset.m;
  document.querySelectorAll("#heatSeg button").forEach(x => x.classList.toggle("on", x === b)); loadHeatmap(); });
document.querySelectorAll("#rangeSeg button").forEach(b => b.onclick = () => { histHours = +b.dataset.h;
  document.querySelectorAll("#rangeSeg button").forEach(x => x.classList.toggle("on", x === b)); loadHistory(); });

// ================= startup & events =================
async function loadStartup(force) {
  const [ev, su] = await Promise.all([getJ("/api/events" + (force ? "?force=1" : "")), getJ("/api/startup")]);
  const b = ev.boots.filter(x => x.to_logon != null);
  // median, so one slow start (e.g. after a crash) doesn't skew it
  const sorted = b.map(x => x.to_logon).sort((x, y) => x - y), avg = sorted.length ? sorted[Math.floor(sorted.length / 2)] : null;
  const sec = v => v == null ? "–" : v >= 90 ? `${Math.floor(v / 60)} min ${Math.round(v % 60)} s` : `${Math.round(v)} s`;
  $("bootStats").innerHTML = [["Last startup", sec(b[0]?.to_logon)], ["Typical", sec(avg)], ["Running for", fmtDur(Date.now() / 1000 - ev.boot_time)]]
    .map(([k, v]) => `<div class="stat"><div class="label">${k}</div><div class="v">${v}</div></div>`).join("");
  $("bootList").innerHTML = ev.boots.slice(0, 6).map(x => `<div class="li"><span class="grow">${when(x.t)}</span><b>${sec(x.to_logon)}</b></div>`).join("");
  $("evList").innerHTML = ev.events.map(e => `<div class="li"><span class="chip" style="--c:var(--crit)">${e.kind === "bsod" ? "Blue screen" : "Unexpected shutdown"}</span>
    <span class="grow">${esc(e.text)}</span><span class="t">${when(e.t)}</span></div>`).join("") || `<div class="empty">No crashes. 👍</div>`;
  $("crashRows").innerHTML = ev.app_crashes.slice(0, 12).map(a => `<tr><td>${esc(cleanName(a.name))}</td><td class="muted">${a.kind === "hang" ? "Froze" : "Crashed"}</td>
    <td class="n">${a.count}</td><td class="n muted">${ago(a.last)}</td></tr>`).join("") || `<tr><td colspan="4" class="empty">None</td></tr>`;
  const high = su.filter(x => x.enabled && x.impact === "High").length;
  $("suMeta").textContent = `${su.filter(x => x.enabled).length} of ${su.length} turned on` + (high ? ` · ${high} with high impact` : "");
  const IMP = { High: "--crit", Medium: "--warn", Low: "--good", "Not measured": "--ink-3" };
  $("suRows").innerHTML = su.map(x => `<tr><td><div class="pname">${avatar(x.name, x.icon)}<span class="ellip" title="${esc(x.command)}">${esc(x.name)}</span></div></td>
    <td>${x.enabled || x.impact !== "Not measured" ? `<span class="chip" style="--c:var(${IMP[x.impact]})">${x.impact}</span>` : `<span class="muted">–</span>`}</td>
    <td class="muted" style="white-space:nowrap">${x.all_users ? "All users" : "You"}</td><td class="n muted">${x.running ? (x.mem ? fmtBytes(x.mem) : "Yes") : "–"}</td>
    <td class="n"><label class="switch act"><input type="checkbox" ${x.enabled ? "checked" : ""} data-id="${esc(x.id)}"><i></i></label></td></tr>`).join("")
    || `<tr><td colspan="5" class="empty">No startup apps</td></tr>`;
  document.querySelectorAll("#suRows input").forEach(inp => inp.onchange = async () => {
    const r = await post("/api/startup", { id: inp.dataset.id, enabled: inp.checked });
    $("suMsg").textContent = r.ok ? `Saved. ${inp.checked ? "It will start" : "It won't start"} next time you sign in.` : r.message;
    if (!r.ok) inp.checked = !inp.checked;
  });
}
$("evRefresh").onclick = () => loadStartup(true);

// ================= tools =================
async function loadCleanup() {
  const st = await getJ("/api/cleanup");
  if (!st.items.length && !st.running) { await post("/api/cleanup", { scan: true }); return setTimeout(loadCleanup, 800); }
  const total = st.items.reduce((a, x) => a + x.size, 0);
  $("clMeta").textContent = st.running ? "Scanning…" : `${fmtBytes(total)} can be freed`;
  const prev = new Set([...document.querySelectorAll("#clList input:checked")].map(i => i.value));
  const first = !$("clList").children.length;
  $("clList").innerHTML = st.items.map(x => `<label class="li" style="cursor:pointer"><input type="checkbox" value="${x.key}" ${x.size && (first ? x.key !== "recycle" : prev.has(x.key)) ? "checked" : ""} ${x.size ? "" : "disabled"}>
    <span class="grow">${esc(x.label)}<span class="t" style="display:block">${x.files.toLocaleString()} file${x.files === 1 ? "" : "s"}${x.path ? " · " + esc(x.path) : ""}</span></span><b>${fmtBytes(x.size)}</b></label>`).join("");
  $("clRun").disabled = st.running || !total; $("clScan").disabled = st.running;
  clSafe = st.items.filter(x => x.size && x.key !== "recycle");
  const safe = clSafe.reduce((a, x) => a + x.size, 0);
  $("clOne").disabled = st.running || !safe; $("clOne").textContent = safe ? `One-click clean (${fmtBytes(safe)})` : "One-click clean";
  if (st.running) setTimeout(loadCleanup, 1500);
}
let clSafe = [];
async function runClean(keys, ask) {
  if (!keys.length || !confirm(ask)) return;
  $("clRun").disabled = $("clOne").disabled = true; $("clMsg").textContent = "Cleaning…";
  const r = await post("/api/cleanup", { keys });
  $("clMsg").textContent = `Freed ${fmtBytes(r.freed)}.` + (r.skipped ? ` ${r.skipped} files were in use and skipped.` : "");
  setTimeout(loadCleanup, 800);
}
$("clOne").onclick = () => runClean(clSafe.map(x => x.key), "Delete these files?\n\n" +
  clSafe.map(x => `• ${x.label}: ${fmtBytes(x.size)}`).join("\n") + "\n\nThe Recycle Bin isn't touched. Close your browser first to clear more of its cache.");
$("clScan").onclick = async () => { await post("/api/cleanup", { scan: true }); loadCleanup(); };
$("clRun").onclick = () => { const keys = [...document.querySelectorAll("#clList input:checked")].map(i => i.value);
  runClean(keys, "Delete the selected files? This can't be undone" + (keys.includes("recycle") ? " (the Recycle Bin will be emptied)." : ".")); };
async function loadPlans() {
  const plans = await getJ("/api/power-plans");
  $("ppList").innerHTML = plans.map(p => `<label class="li" style="cursor:pointer"><input type="radio" name="pp" value="${p.guid}" ${p.active ? "checked" : ""}>
    <span class="grow">${esc(p.name)}</span>${p.active ? `<span class="chip" style="--c:var(--good)">Active</span>` : ""}</label>`).join("") || `<div class="empty">No power plans found</div>`;
  document.querySelectorAll("#ppList input").forEach(i => i.onchange = async () => { await post("/api/power-plans", { guid: i.value }); loadPlans(); });
}
$("expCsv").onclick = async () => { const r = await post("/api/export", { kind: "csv", hours: +$("expRange").value });
  $("expMsg").textContent = r.ok ? `Saved ${r.path}` : (r.message || "Export failed."); };
$("expReport").onclick = async () => { $("expMsg").textContent = "Building the report…"; const r = await post("/api/export", { kind: "report" });
  $("expMsg").textContent = r.ok ? `Saved ${r.path} and opened it in your browser.` : (r.message || "Export failed."); };
$("miniBtn").onclick = () => post("/api/overlay");

// ---- auto troubleshooter ----
const TS_C = { bad: "--crit", warn: "--warn", ok: "--good", skip: "--ink-3" };
const TS_L = { bad: "Problem", warn: "Check", ok: "OK", skip: "Skipped" };
async function runTroubleshooter() {
  $("tsRun").disabled = true; $("tsVerdict").textContent = "Checking…";
  try {
    const r = await getJ("/api/troubleshoot");
    $("tsVerdict").textContent = r.verdict;
    $("tsList").innerHTML = r.checks.map((c, i) => `<div class="li ts-${c.status}"><span class="chip" style="--c:var(${TS_C[c.status]})">${TS_L[c.status]}</span>
      <span class="grow"><b>${esc(c.title)}</b><br><span class="muted">${esc(c.detail)}</span></span>
      ${c.fix ? `<button data-i="${i}">${esc(c.fix.label)}</button>` : ""}</div>`).join("");
    $("tsList").querySelectorAll("button").forEach(b => b.onclick = async () => {
      const f = r.checks[+b.dataset.i].fix;
      if (f.kind === "page") return go(f.page);
      if (await endTask(f.pid, f.name)) runTroubleshooter();
    });
  } catch { $("tsVerdict").textContent = "The troubleshooter couldn't run. Try again."; }
  $("tsRun").disabled = false;
}
$("tsRun").onclick = runTroubleshooter;

const stressChart = new LineChart($("cStress"), { series: [{ name: "CPU temp", color: "--s2" }, { name: "CPU load", color: "--s1" }], max: 100,
  fmt: v => v.toFixed(0), xfmt: t => `${Math.round(t)} s` });
charts.stress = stressChart;
async function pollStress() {
  const st = await getJ("/api/stress");
  $("stStart").hidden = st.running; $("stStop").hidden = !st.running; $("stMin").disabled = st.running;
  $("stProg").textContent = st.running ? `Running… ${Math.round(st.elapsed)} s of ${st.minutes * 60} s` : "";
  stressChart.setData(st.samples.map(x => ({ t: x.t, v: [x.temp, x.cpu] })));
  const r = st.result, chip = $("stChip");
  chip.hidden = !r;
  if (r) {
    chip.textContent = r.verdict; chip.style.setProperty("--c", `var(${r.verdict === "Cooling is fine" ? "--good" : r.verdict === "Overheating" ? "--crit" : "--warn"})`);
    const ghz = v => v ? `${(v / 1000).toFixed(2)} GHz` : "–";
    $("stStats").innerHTML = [["Peak temperature", fmtT(r.peak_temp)], ["Temperature at the end", fmtT(r.avg_temp)], ["Clock at start", ghz(r.clock_start)],
      ["Clock at the end", ghz(r.clock_end)], ["Speed lost", r.clock_drop == null ? "–" : `${Math.max(0, r.clock_drop).toFixed(0)}%`], ["Throttled", `${r.throttled_s} s`]]
      .map(([k, v]) => `<div class="stat"><div class="label">${k}</div><div class="v">${v}</div></div>`).join("") + (r.note ? `<p class="note">${esc(r.note)}</p>` : "");
  }
  if (st.running) setTimeout(pollStress, 2000);
}
$("stStart").onclick = async () => {
  const r = await post("/api/stress", { minutes: +$("stMin").value });
  if (!r.ok) $("stProg").textContent = "Can't start while a benchmark is running."; else { $("stChip").hidden = true; $("stStats").innerHTML = ""; }
  pollStress();
};
$("stStop").onclick = () => post("/api/stress", { stop: true });

async function pollLarge() {
  const st = await getJ("/api/largefiles");
  $("lfScan").disabled = st.running; $("lfScan").textContent = st.files.length || st.done_at ? "Scan again" : "Find large files";
  $("lfProg").textContent = st.running ? `Scanning… ${st.scanned.toLocaleString()} files checked` : st.done_at ? `Checked ${st.scanned.toLocaleString()} files ${ago(st.done_at)}` : "";
  if (st.root) $("lfMeta").textContent = `in ${st.root}`;
  const maxF = Math.max(1, ...st.folders.map(f => f.size));
  $("lfFolders").innerHTML = st.folders.slice(0, 12).map(f => `<div class="li"><span class="grow ellip">${esc(f.name)}
    <div class="meter" style="margin-top:5px;height:5px"><i style="width:${f.size / maxF * 100}%;background:var(--s1)"></i></div></span><b>${fmtBytes(f.size)}</b></div>`).join("");
  $("lfRows").innerHTML = st.files.slice(0, 40).map(f => `<tr><td><div class="ellip" style="max-width:640px" title="${esc(f.path)}">${esc(f.name)}
    <span class="t muted" style="display:block;font-size:11.5px">${esc(f.path)}</span></div></td><td class="n"><b>${fmtBytes(f.size)}</b></td>
    <td class="n"><button class="small" data-p="${esc(f.path)}">Show</button></td></tr>`).join("") || (st.running ? "" : `<tr><td colspan="3" class="empty">Click "Find large files" to scan.</td></tr>`);
  document.querySelectorAll("#lfRows button").forEach(b => b.onclick = () => post("/api/reveal", { path: b.dataset.p }));
  if (st.running) setTimeout(pollLarge, 2000);
}
$("lfScan").onclick = async () => { await post("/api/largefiles"); pollLarge(); };

// ================= other PCs =================
async function loadFound() {
  const f = await getJ("/api/peers/found");
  $("foundCard").hidden = !f.length;
  $("foundList").innerHTML = f.map(p => `<div class="li"><span class="grow"><b>${esc(p.name)}</b> <span class="muted">${esc(p.ip)} · PerfMon ${esc(p.version)}</span></span><span class="muted">${ago(p.seen)}</span></div>`).join("");
}
async function loadPeers() {
  loadFound().catch(() => {});
  const peers = await getJ("/api/peers");
  $("peerCards").innerHTML = peers.map((p, i) => {
    const head = `<div class="card-h"><h3>${esc(p.name)}</h3><button class="small danger" onclick="removePeer(${i})">Remove</button></div>`;
    if (!p.ok) return `<div class="card c4 peer">${head}<div class="empty">Offline or unreachable (${esc(p.error || "?")})</div></div>`;
    const st = (k, v, c) => `<div class="stat"><div class="label">${k}</div><div class="v" ${c ? `style="color:var(${c})"` : ""}>${v}</div></div>`;
    return `<div class="card c4 peer">${head}<p class="muted" style="margin:-6px 0 12px">${esc(p.host)} · ${esc(p.cpu_name || "")}</p>
      <div class="stats">${st("CPU", p.cpu == null ? "–" : pct(p.cpu), level(p.cpu ?? 0)[1])}${st("Memory", p.mem == null ? "–" : pct(p.mem), memLevel(p.mem ?? 0)[1])}
      ${st("CPU temp", fmtT(p.temp), p.temp != null ? tempLevel("cpu", p.temp)[1] : null)}${st("Health", p.health == null ? "–" : Math.round(p.health))}</div>
      <dl class="kv" style="grid-template-columns:110px 1fr">${kv([["Battery", p.battery ? `${Math.round(p.battery.percent)}% · ${p.battery.plugged ? "plugged in" : "on battery"}` : null],
        ["Running for", p.uptime ? fmtDur(p.uptime) : null], ["Drives", (p.disk || []).map(d => `${esc(d.mount)} ${Math.round(d.percent)}% full`).join(" · ")],
        ["PerfMon", p.version == null ? null : esc(p.version)]])}</dl><p class="note"><a href="${esc(p.url)}" target="_blank">Open its dashboard →</a></p></div>`;
  }).join("") || `<div class="card c12 empty">No other PCs yet.</div>`;
}
async function removePeer(i) { await post("/api/peers", { remove: i }); loadPeers(); }
$("peerAdd").onclick = async () => {
  $("peerMsg").textContent = "Connecting…";
  const r = await post("/api/peers", { url: $("peerUrl").value, name: $("peerName").value.trim() });
  $("peerMsg").textContent = r.ok ? "Added." : r.message;
  if (r.ok) { $("peerUrl").value = $("peerName").value = ""; loadPeers(); }
};

// ================= settings =================
async function loadCfg() { cfg = { units: "C", interval: 1, ...await getJ("/api/settings") }; return cfg; }
async function saveCfg(patch) { await post("/api/settings", patch); await loadCfg(); loadSettings(); redrawAll(); setLive(paused ? "paused" : "live"); }
const seg = (id, val) => document.querySelectorAll(`#${id} button`).forEach(b => b.classList.toggle("on", b.dataset.v === String(val)));
async function loadSettings() {
  if (document.body.classList.contains("remote")) return;
  const c = cfg.alerts ? cfg : await loadCfg();
  seg("setUnits", c.units); seg("setInterval", c.interval); seg("setDays", c.history_days);
  $("setTray").checked = c.close_to_tray; if (document.activeElement !== $("setPing")) $("setPing").value = c.ping_host;
  const a = c.alerts;
  $("alEnabled").checked = a.enabled; $("alThrottle").checked = a.throttle;
  [["alCpuTemp", "cpu_temp"], ["alCpuLoad", "cpu_load"], ["alCpuMins", "cpu_load_mins"], ["alMem", "mem"], ["alDisk", "disk_free_gb"], ["alBat", "battery_low"]]
    .forEach(([id, k]) => { if (document.activeElement !== $(id)) $(id).value = a[k]; });
  $("setWeekly").checked = c.weekly_report;
  $("setWidget").checked = c.widget.on_start; $("setGame").checked = c.game_mode; $("setAgent").checked = c.agent;
  renderRules(c.rules || []);
  $("remEnabled").checked = c.remote.enabled;
  $("remUrls").innerHTML = c.remote.enabled
    ? (c.remote.running ? c.remote.urls.map(u => `<div class="li"><span class="mono grow">${esc(u)}</span><button class="small" onclick="navigator.clipboard.writeText('${esc(u)}');this.textContent='Copied'">Copy</button></div>`).join("")
       || `<p class="muted">No network connection found.</p>` : `<p class="muted" style="color:var(--crit)">Couldn't start: port ${c.remote.port} is in use.</p>`)
    : "";
  const al = await getJ("/api/alerts");
  $("alRecent").innerHTML = al.map(x => `<div class="li"><span class="grow"><b>${esc(x.title)}</b> <span class="muted">${esc(x.text)}</span></span><span class="t">${ago(x.t)}</span></div>`).join("")
    || `<div class="empty">No alerts yet</div>`;
}
document.querySelectorAll("#setUnits button").forEach(b => b.onclick = () => saveCfg({ units: b.dataset.v }));
document.querySelectorAll("#setInterval button").forEach(b => b.onclick = () => saveCfg({ interval: +b.dataset.v }));
document.querySelectorAll("#setDays button").forEach(b => b.onclick = () => saveCfg({ history_days: +b.dataset.v }));
$("setTray").onchange = e => saveCfg({ close_to_tray: e.target.checked });
$("setPing").onchange = e => saveCfg({ ping_host: e.target.value.trim() });
$("alEnabled").onchange = e => saveCfg({ alerts: { enabled: e.target.checked } });
$("alThrottle").onchange = e => saveCfg({ alerts: { throttle: e.target.checked } });
[["alCpuTemp", "cpu_temp"], ["alCpuLoad", "cpu_load"], ["alCpuMins", "cpu_load_mins"], ["alMem", "mem"], ["alDisk", "disk_free_gb"], ["alBat", "battery_low"]]
  .forEach(([id, k]) => $(id).onchange = e => saveCfg({ alerts: { [k]: +e.target.value } }));
$("alTest").onclick = async () => { await post("/api/alerts/test"); $("alTest").textContent = "Sent. Check your notifications"; };
$("setWidget").onchange = e => saveCfg({ widget: { on_start: e.target.checked } });
$("setGame").onchange = e => saveCfg({ game_mode: e.target.checked });
$("setAgent").onchange = e => { if (!e.target.checked || confirm("Agent mode: next time PerfMon starts on this PC it won't open a window, and other PCs on your network with the link can watch it (read-only). Turn it on?")) saveCfg({ agent: e.target.checked }); else e.target.checked = false; };
$("setWeekly").onchange = e => saveCfg({ weekly_report: e.target.checked });
const RULE_U = { cpu: "%", mem: "%", app_cpu: "%", cpu_temp: "°C", gpu_temp: "°C", app_mem: "GB" };
function ruleLabel(r) {
  const what = { cpu: "Total CPU", mem: "Total memory", cpu_temp: "CPU temperature", gpu_temp: "GPU temperature",
    app_cpu: `${r.app} CPU`, app_mem: `${r.app} memory` }[r.metric];
  return `${what} above ${r.value}${RULE_U[r.metric] === "%" ? "" : " "}${RULE_U[r.metric]}${r.mins ? ` for ${r.mins} min` : ""}`;
}
let rules = [];
function renderRules(list) {
  rules = list;
  $("ruleMeta").textContent = list.length ? `${list.length} of 20` : "";
  $("ruleList").innerHTML = list.map((r, i) => `<div class="li"><span class="grow">${esc(ruleLabel(r))}</span><button class="small" data-i="${i}">Remove</button></div>`).join("")
    || `<div class="empty">No alerts of your own yet. Add one below.</div>`;
  $("ruleList").querySelectorAll("button").forEach(b => b.onclick = () => saveCfg({ rules: rules.filter((_, j) => j !== +b.dataset.i) }));
}
const ruleAppShown = () => { $("ruleApp").hidden = !$("ruleMetric").value.startsWith("app_"); };
$("ruleMetric").onchange = () => { ruleAppShown(); $("ruleValue").value = { app_mem: 4, app_cpu: 50, cpu: 90, mem: 90, cpu_temp: 90, gpu_temp: 85 }[$("ruleMetric").value]; };
$("ruleAdd").onclick = async () => {
  const r = { metric: $("ruleMetric").value, app: $("ruleApp").value.trim(), value: +$("ruleValue").value, mins: +$("ruleMins").value };
  if (r.metric.startsWith("app_") && !r.app) { $("ruleMsg").textContent = "Type the app's name, for example chrome.exe."; return; }
  if (r.metric.startsWith("app_") && !/\.exe$/i.test(r.app)) r.app += ".exe";
  await saveCfg({ rules: [...rules, r] });
  $("ruleMsg").textContent = rules.length > 0 && rules.some(x => ruleLabel(x) === ruleLabel(r)) ? `Added: ${ruleLabel(r)}.` : "That alert couldn't be added. Check the numbers.";
};
$("remEnabled").onchange = e => saveCfg({ remote: { enabled: e.target.checked } });
$("remNew").onclick = () => { if (confirm("Make a new link? Phones and PCs using the old link will lose access.")) saveCfg({ remote: { new_token: true } }); };

// page loaders + light polling for the page on screen
// ---- data allowance ----
async function loadDataCap() {
  if (document.body.classList.contains("remote")) return;
  const d = await getJ("/api/data-usage");
  $("capMeta").textContent = `since ${new Date(d.since * 1000).toLocaleDateString(undefined, { day: "numeric", month: "short" })}`;
  $("capStats").innerHTML = [["Downloaded", fmtBytes(d.rx)], ["Uploaded", fmtBytes(d.tx)], ["Total", fmtBytes(d.used)],
    ["Allowance", d.cap_gb ? `${Math.round(d.pct)}% of ${d.cap_gb} GB` : "Off"]]
    .map(([k, v]) => `<div class="stat"><div class="label">${k}</div><div class="v">${v}</div></div>`).join("");
  $("capMeter").hidden = !d.cap_gb;
  if (d.cap_gb) { $("capBar").style.width = Math.min(100, d.pct) + "%"; $("capBar").style.background = `var(${d.pct >= 100 ? "--crit" : d.pct >= 80 ? "--warn" : "--good"})`; }
  $("capApps").innerHTML = d.apps.map(a => `<div class="li"><span class="grow">${esc(cleanName(a.name))}</span><b>${fmtBytes(a.rx + a.tx)}</b></div>`).join("")
    || `<div class="empty">${last?.app_net_ok === false ? "Run PerfMon as administrator to see data per app." : "No data per app yet."}</div>`;
  if (document.activeElement !== $("capGb")) $("capGb").value = d.cap_gb;
  if (document.activeElement !== $("capDay")) $("capDay").value = d.day;
}
$("capGb").onchange = async e => { await post("/api/settings", { data_cap: { gb: +e.target.value } }); loadDataCap(); };
$("capDay").onchange = async e => { await post("/api/settings", { data_cap: { day: +e.target.value } }); loadDataCap(); };

// ---- drive early warnings ----
const LV = { crit: "--crit", warn: "--warn", ok: "--good", info: "--ink-3" };
async function loadDiskWin(force) {
  if (document.body.classList.contains("remote")) return;
  $("dhWinMeta").textContent = "Checking…";
  const ds = await getJ("/api/disk-health" + (force ? "?force=1" : ""));
  $("dhWinMeta").textContent = "from Windows' drive reliability counters";
  $("dhWin").innerHTML = ds.map(d => `<div class="li"><span class="grow"><b>${esc(d.name || "Drive")}</b> <span class="muted">${esc(d.media || "")}${d.size ? " · " + fmtBytes(d.size, 0) : ""}${d.hours != null ? ` · ${d.hours.toLocaleString()} hours on` : ""}${d.wear != null ? ` · ${d.wear}% of life used` : ""}${d.temp ? ` · ${d.temp} °C` : ""}</span>
    ${d.warnings.map(([l, t]) => `<span style="display:block;color:var(${LV[l]})">${esc(t)}</span>`).join("") || `<span style="display:block;color:var(--good)">No warning signs.</span>`}</span>
    <span class="chip" style="--c:var(${d.warnings.some(w => w[0] === "crit") ? "--crit" : d.warnings.length ? "--warn" : "--good"})">${esc(d.health || "–")}</span></div>`).join("")
    || `<div class="empty">Windows didn't report any drives.</div>`;
}
$("dhWinRefresh").onclick = () => loadDiskWin(true);

// ---- Windows updates & drivers ----
async function loadUpdates(start) {
  if (start) await post("/api/updates");
  const st = await getJ("/api/updates"), r = st.result;
  $("wuCheck").disabled = st.running;
  $("wuMeta").textContent = st.running ? "Checking… this can take a minute" : st.done_at ? `checked ${ago(st.done_at)}` : "not checked yet";
  if (r) {
    $("wuFind").innerHTML = r.findings.map(f => `<div class="li"><span class="chip" style="--c:var(${LV[f.level]})">${{ crit: "Important", warn: "Check", ok: "OK", info: "Note" }[f.level]}</span><span class="grow">${esc(f.text)}</span></div>`).join("");
    $("wuPending").innerHTML = r.pending.map(u => `<div class="li"><span class="grow">${esc(u.title)}</span>${u.severity ? `<span class="chip" style="--c:var(--warn)">${esc(u.severity)}</span>` : ""}</div>`).join("") || `<div class="empty">Nothing waiting</div>`;
    $("wuDrivers").innerHTML = r.old_drivers.map(d => `<div class="li"><span class="grow">${esc(d.name)}<span class="t" style="display:block">${esc(d.maker || "")} · ${esc(d.version || "")}</span></span><b>${d.years} yrs</b></div>`).join("") || `<div class="empty">None</div>`;
  }
  if (st.running) setTimeout(() => loadUpdates(false), 3000);
}
$("wuCheck").onclick = () => loadUpdates(true);
$("wuOpen").onclick = () => post("/api/open-settings", { page: "windowsupdate" });

const PAGE_LOAD = { network: () => { loadSpeedHistory().catch(() => {}); loadDataCap().catch(() => {}); return loadNetwork(); },
  storage: () => loadDiskWin(false).catch(() => {}), system: () => loadUpdates(false).catch(() => {}), history: loadHistory, startup: () => loadStartup(false),
  tools: () => { loadCleanup(); loadPlans(); pollStress(); pollLarge(); }, pcs: loadPeers, settings: loadSettings };
const PAGE_POLL = { network: [loadNetwork, 5000], history: [loadHistory, 60000], pcs: [loadPeers, 5000], settings: [loadSettings, 15000] };
let pollTimer = null, curPage = "overview";
function onPage(page) {
  curPage = page; clearInterval(pollTimer);
  PAGE_LOAD[page]?.()?.catch?.(e => console.error(e));
  const p = PAGE_POLL[page]; if (p) pollTimer = setInterval(() => !paused && p[0]().catch?.(() => {}), p[1]);
}

// ================= boot =================
(async () => {
  if (MINI) { document.body.classList.add("mini"); if (GAME) document.body.classList.add("game"); await loadCfg().catch(() => {}); return connect(); }
  info = await (await fetch("/api/info")).json();
  if (info.remote) { document.body.classList.add("remote"); moveNavInd(true); }
  await loadCfg().catch(() => {});
  $("ver").textContent = `v${info.version} · ${info.hostname}`;
  $("hostLine").textContent = `${info.cpu} · ${fmtBytes(info.ram_total, 0)} RAM · live, every second`;
  const hr = new Date().getHours();
  $("greet").textContent = hr < 12 ? "Good morning" : hr < 18 ? "Good afternoon" : "Good evening";
  $("sysinfo").innerHTML = [["Computer name", info.hostname], ["Operating system", info.os], ["Processor", info.cpu],
    ["Cores", `${info.physical_cores} physical · ${info.logical_cores} logical`], ["Memory", fmtBytes(info.ram_total)],
    ["PerfMon version", info.version]].map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
  const hist = await (await fetch("/api/history")).json();
  hist.forEach(render);
  connect();
  if (!info.remote) { renderSteps({}); pollBench(); loadBenchHistory(); pollSpeedTest(); }
  go(location.hash.slice(1) || "overview");
})();

// ================= Ask PerfMon (local AI chat via Ollama) =================
const ASK = { msgs: [], busy: false, abort: null, status: null };
const TOOL_LABEL = { get_live_status: "Checking live readings", get_top_apps: "Looking at the busiest apps",
  get_history: "Reading history", get_health: "Checking the health score", get_crashes: "Reading the Windows event log",
  get_startup_apps: "Looking at startup apps", get_storage: "Checking drives" };
// tiny, safe markdown: escape everything first, then bold, inline code and bullet/numbered lists
function askMd(text) {
  const inline = t => esc(t).replace(/`([^`]+)`/g, "<code>$1</code>").replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*\w])[*_](?=\S)([^*_]+?)[*_](?![*\w])/g, "$1<i>$2</i>");
  let html = "", list = null;
  text = String(text).replace(/<think>[\s\S]*?(<\/think>|$)/g, "");  // older Ollama: a reasoning model's notes
  for (const raw of text.split("\n")) {
    const line = raw.trim(), m = line.match(/^(?:[-*•]|(\d+)[.)])\s+(.*)$/);
    const want = m ? (m[1] ? "ol" : "ul") : null;
    if (list && want !== list) { html += `</${list}>`; list = null; }
    if (m) { if (!list) { html += `<${want}>`; list = want; } html += `<li>${inline(m[2])}</li>`; }
    else if (line.match(/^#{1,4}\s+/)) html += `<p><b>${inline(line.replace(/^#+\s+/, ""))}</b></p>`;
    else if (line) html += `<p>${inline(line)}</p>`;
  }
  return html + (list ? `</${list}>` : "");
}
function askBubble(role, html) {
  $("askHello").hidden = true;
  const el = document.createElement("div");
  el.className = `ask-msg ${role}`; el.innerHTML = html;
  $("askLog").appendChild(el); $("askLog").scrollTop = $("askLog").scrollHeight;
  return el;
}
const ASK_HINT = { "qwen3:1.7b": " · fastest", "llama3.2:3b": " · fast", "qwen3:4b": " · better, needs a graphics card", "qwen3:8b": " · best, needs a graphics card" };
async function askStatus() {
  let st; try { st = await getJ("/api/ask/status"); } catch {
    if (!$("askModel").options.length && cfg.assistant) $("askModel").innerHTML = `<option>${esc(cfg.assistant.model)}</option>`;
    return; }
  ASK.status = st;
  const sel = $("askModel"), opts = [...new Set([st.model, ...st.models, ...st.suggested])];
  sel.innerHTML = opts.map(m => `<option value="${esc(m)}"${m === st.model ? " selected" : ""}>${esc(m)}${ASK_HINT[m] || ""}${st.models.includes(m) || (!m.includes(":") && st.models.includes(m + ":latest")) ? "" : " (not downloaded)"}</option>`).join("");
  const box = $("askSetup");
  if (!st.running) {
    box.hidden = false;
    box.innerHTML = `<div class="card-h"><h3>Set up the AI (one time)</h3><span class="chip" style="--c:var(--warn)">Ollama not running</span></div>
      <ol class="ask-steps"><li>Install <b>Ollama</b>, a free app that runs AI models on your PC: <a href="https://ollama.com/download/windows" target="_blank" rel="noopener">ollama.com/download</a></li>
      <li>Open Ollama once. It keeps running in the system tray.</li><li>Come back here and press <b>Check again</b>.</li></ol>
      <div class="toolbar" style="margin:10px 0 0"><button class="cta" onclick="askStatus()">Check again</button></div>`;
  } else if (!st.has_model) {
    box.hidden = false;
    box.innerHTML = `<div class="card-h"><h3>Download the AI model</h3><span class="chip" style="--c:var(--warn)">${esc(st.model)} not downloaded</span></div>
      <p class="muted" style="margin:0 0 10px">Ollama is running. Ask PerfMon needs the <b>${esc(st.model)}</b> model (a few GB, downloaded once). A PC with 8 GB of RAM or more works best.</p>
      <div class="toolbar" style="margin:0"><button class="cta" id="askPull">Download ${esc(st.model)}</button><span class="muted" id="askPullMsg"></span></div>
      <div class="ask-bar" hidden id="askPullBar"><i></i></div>`;
    $("askPull").onclick = askPull;
  } else box.hidden = true;
  $("askSend").disabled = !(st.running && st.has_model);
}
async function askPull() {
  const b = $("askPull"), msg = $("askPullMsg"), bar = $("askPullBar");
  b.disabled = true; bar.hidden = false; msg.textContent = "Starting…";
  try {
    await askStream("/api/ask/pull", {}, ev => {
      if (ev.type === "progress") {
        const p = ev.total ? ev.completed / ev.total : null;
        msg.textContent = p != null ? `${ev.status} · ${fmtBytes(ev.completed)} of ${fmtBytes(ev.total)}` : ev.status;
        if (p != null) bar.firstChild.style.width = `${Math.round(p * 100)}%`;
      } else if (ev.type === "error") { msg.textContent = `Couldn't download: ${ev.message}`; b.disabled = false; }
    });
  } catch (e) { msg.textContent = `Couldn't download: ${e.message}`; b.disabled = false; }
  askStatus();
}
// POST and read a stream of JSON lines, calling onEvent for each
async function askStream(url, body, onEvent, signal) {
  const r = await fetch(url, { method: "POST", signal, headers: { "X-PerfMon": "1", "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok || !r.body) throw new Error(`HTTP ${r.status}`);
  const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
  for (;;) {
    const { value, done } = await rd.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let i; while ((i = buf.indexOf("\n")) >= 0) { const line = buf.slice(0, i).trim(); buf = buf.slice(i + 1); if (line) onEvent(JSON.parse(line)); }
  }
}
async function askSend(q) {
  q = (q ?? $("askInput").value).trim();
  if (!q || ASK.busy) return;
  if (ASK.status && !(ASK.status.running && ASK.status.has_model)) { await askStatus(); if (!ASK.status?.has_model) return; }
  $("askInput").value = ""; askGrow();
  ASK.msgs.push({ role: "user", content: q });
  askBubble("user", `<p>${esc(q)}</p>`);
  const out = askBubble("bot", "");
  let facts = [], factsSi = false, removed = 0;
  // the key numbers PerfMon worked out itself, shown above the model's answer
  const steps = [], stepsHtml = () => steps.map(s => `<div class="ask-step">✓ ${esc(s)}</div>`).join("") +
    (facts.length ? `<div class="ask-facts-h">${factsSi ? "PerfMon දත්ත (නිවැරදි අංක)" : "From PerfMon's data (exact)"}</div><ul class="ask-facts">${facts.map(f => `<li>${esc(f)}</li>`).join("")}</ul>` : "");
  let text = "", final = null;
  ASK.busy = true; ASK.abort = new AbortController();
  $("askSend").hidden = true; $("askStop").hidden = false;
  // an elapsed-time counter: on a PC without a graphics card an answer can take a few minutes
  const t0 = Date.now(), clock = () => { const s = Math.floor((Date.now() - t0) / 1000); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
  const slowNote = () => Date.now() - t0 > 45000 ? `<div class="ask-slow">Still working. Without a graphics card the AI runs on the processor, so an answer can take a few minutes. A smaller model (top right) is faster.</div>` : "";
  const paint = live => { out.innerHTML = stepsHtml() + (text ? (facts.length ? `<div class="ask-facts-h">AI summary (can be wrong)</div>` : "") + askMd(text) + (removed ? `<p class="muted ask-removed">PerfMon removed ${removed} sentence${removed === 1 ? "" : "s"} with numbers that didn't match its data.</p>` : "") : "") +
    (live ? `<div class="ask-steps-live"><span class="ask-dots"><i></i><i></i><i></i></span><span>${esc(live)}</span><span class="ask-time">${clock()}</span></div>${slowNote()}` : "");
    $("askLog").scrollTop = $("askLog").scrollHeight; };
  paint("Thinking…");
  const ticker = setInterval(() => { const t = out.querySelector(".ask-time"); if (t) t.textContent = clock();
    if (!out.querySelector(".ask-slow") && out.querySelector(".ask-steps-live") && Date.now() - t0 > 45000) out.querySelector(".ask-steps-live").insertAdjacentHTML("afterend", slowNote()); }, 1000);
  try {
    await askStream("/api/ask", { messages: ASK.msgs }, ev => {
      if (ev.type === "tool") { text = ""; steps.push(TOOL_LABEL[ev.name] || ev.name); paint("Thinking…"); }
      else if (ev.type === "facts") { facts = ev.items; factsSi = !!ev.sinhala; paint("Thinking…"); }
      else if (ev.type === "token") { text += ev.text; paint("Writing…"); }
      else if (ev.type === "reset") { text = ""; paint("Thinking…"); }
      else if (ev.type === "done") { removed = ev.removed || 0; final = ev.text || text; text = final; paint(); }
      else if (ev.type === "error") { out.classList.add("err"); out.innerHTML = stepsHtml() + `<p>${esc(ev.message)}</p>`; askStatus(); }
    }, ASK.abort.signal);
  } catch (e) {
    if (e.name === "AbortError") { final = text ? text + "\n\n(stopped)" : null; paint(); if (!text) out.innerHTML = stepsHtml() + `<p class="muted">Stopped.</p>`; }
    else { out.classList.add("err"); out.innerHTML = `<p>Couldn't reach PerfMon: ${esc(e.message)}</p>`; }
  }
  clearInterval(ticker);
  if (final) ASK.msgs.push({ role: "assistant", content: final });
  else ASK.msgs.pop();  // keep the chat history clean for the next question
  ASK.busy = false; ASK.abort = null;
  $("askSend").hidden = false; $("askStop").hidden = true; $("askInput").focus();
}
function askGrow() { const t = $("askInput"); t.style.height = "auto"; t.style.height = Math.min(t.scrollHeight, 160) + "px"; }
$("askForm").onsubmit = e => { e.preventDefault(); askSend(); };
$("askInput").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); askSend(); } });
$("askInput").addEventListener("input", askGrow);
$("askStop").onclick = () => ASK.abort?.abort();
document.querySelectorAll(".ask-chips button").forEach(b => b.onclick = () => askSend(b.dataset.q));
$("askClear").onclick = e => { e.preventDefault(); if (ASK.busy) return; ASK.msgs = [];
  $("askLog").querySelectorAll(".ask-msg").forEach(x => x.remove()); $("askHello").hidden = false; };
// A themed drop-down over a hidden native <select>: the native list ignores the app's colours in WebView2
function fancySelect(sel) {
  const wrap = document.createElement("div"); wrap.className = "fsel";
  wrap.innerHTML = `<button type="button" class="fsel-btn" aria-haspopup="listbox" aria-expanded="false"><span></span><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M6 9l6 6 6-6"/></svg></button><div class="fsel-list" role="listbox" hidden></div>`;
  sel.after(wrap); sel.hidden = true; wrap.prepend(sel);
  const btn = wrap.querySelector(".fsel-btn"), list = wrap.querySelector(".fsel-list");
  btn.setAttribute("aria-label", sel.getAttribute("aria-label") || "");
  const render = () => {
    btn.firstChild.textContent = sel.selectedOptions[0]?.textContent || "–";
    list.innerHTML = [...sel.options].map((o, i) => { const [name, ...rest] = o.textContent.split(/ (?=· |\()/);
      return `<div class="fsel-opt${o.selected ? " on" : ""}" role="option" tabindex="-1" aria-selected="${o.selected}" data-i="${i}"><b>${esc(name)}</b><span>${esc(rest.join(" ").replace(/^· /, ""))}</span></div>`; }).join("");
  };
  const close = () => { list.hidden = true; btn.setAttribute("aria-expanded", "false"); };
  const pick = i => { if (sel.selectedIndex !== i) { sel.selectedIndex = i; sel.dispatchEvent(new Event("change")); } render(); close(); btn.focus(); };
  btn.onclick = () => { if (!list.hidden) return close(); render(); list.hidden = false; btn.setAttribute("aria-expanded", "true");
    (list.querySelector(".on") || list.firstChild)?.focus(); };
  list.onclick = e => { const o = e.target.closest(".fsel-opt"); if (o) pick(+o.dataset.i); };
  list.onkeydown = e => { const o = document.activeElement.closest?.(".fsel-opt"); if (!o) return;
    if (e.key === "ArrowDown") { e.preventDefault(); o.nextElementSibling?.focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); o.previousElementSibling?.focus(); }
    else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(+o.dataset.i); }
    else if (e.key === "Escape") { close(); btn.focus(); } };
  document.addEventListener("click", e => { if (!wrap.contains(e.target)) close(); });
  new MutationObserver(render).observe(sel, { childList: true });
  render();
}
fancySelect($("askModel"));
$("askModel").onchange = async e => { await post("/api/settings", { assistant: { model: e.target.value } }); askStatus(); };
// Ask PerfMon opens as a floating chat over any page (the round button, bottom right)
function openAsk(on = $("askPanel").hidden) {
  if (document.body.classList.contains("remote")) return;
  $("askPanel").hidden = !on; document.body.classList.toggle("ask-open", on);
  $("askFab").setAttribute("aria-expanded", String(on));
  if (on) { askStatus(); setTimeout(() => $("askInput").focus(), 50); } else $("askFab").focus();
}
$("askFab").onclick = () => openAsk();
$("askClose").onclick = () => openAsk(false);
addEventListener("keydown", e => { if (e.key === "Escape" && !$("askPanel").hidden) openAsk(false); });
