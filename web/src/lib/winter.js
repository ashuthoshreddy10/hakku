// Winter effects for the public landing page: falling snow that drifts away from the pointer,
// and a wordmark that collects snow on the tops of its letters. Plain canvas, no dependencies.
// Both stop when off screen or in a hidden tab, and draw a still frame under reduced motion.

// Motion follows the device's "reduce motion" setting unless the visitor chose otherwise with
// the snow switch on the landing page; that choice is kept in this browser only.
const KEY = "hakku-motion";
export const MOTION_EVENT = "hakku-motion";
const osReduced = () =>
  typeof window !== "undefined" && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
function choice() {
  try { return window.localStorage.getItem(KEY); } catch { return null; }
}
export const reducedMotion = () => {
  if (typeof window === "undefined") return true;
  const c = choice();
  return c === "off" || (c !== "on" && osReduced());
};
export function applyMotion() {
  document.documentElement.classList.toggle("still", reducedMotion());
}
export function setMotion(on) {
  try { window.localStorage.setItem(KEY, on ? "on" : "off"); } catch { /* private mode: this page only */ }
  applyMotion();
  window.dispatchEvent(new Event(MOTION_EVENT));
}
export function watchMotion(fn) {
  const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
  const on = () => { applyMotion(); fn(reducedMotion()); };
  window.addEventListener(MOTION_EVENT, on);
  mq?.addEventListener?.("change", on);
  return () => { window.removeEventListener(MOTION_EVENT, on); mq?.removeEventListener?.("change", on); };
}

function fitCanvas(canvas) {
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const { width, height } = canvas.getBoundingClientRect();
  canvas.width = Math.max(1, Math.round(width * dpr));
  canvas.height = Math.max(1, Math.round(height * dpr));
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return { ctx, width, height };
}

// Runs `frame(dt)` on animation frames only while the canvas is on screen and the tab is visible.
function loop(canvas, frame) {
  let raf = 0, last = 0, onScreen = true;
  const tick = (now) => {
    const dt = Math.min(0.05, last ? (now - last) / 1000 : 0.016);
    last = now;
    frame(dt);
    raf = requestAnimationFrame(tick);
  };
  const start = () => { if (!raf && onScreen && !document.hidden) { last = 0; raf = requestAnimationFrame(tick); } };
  const stop = () => { cancelAnimationFrame(raf); raf = 0; };
  const io = new IntersectionObserver(([e]) => { onScreen = e.isIntersecting; onScreen ? start() : stop(); });
  io.observe(canvas);
  const vis = () => (document.hidden ? stop() : start());
  document.addEventListener("visibilitychange", vis);
  start();
  return () => { stop(); io.disconnect(); document.removeEventListener("visibilitychange", vis); };
}

export function startSnowfall(canvas, { density = 1, track = "parent", max = 220 } = {}) {
  let { ctx, width, height } = fitCanvas(canvas);
  const pointer = { x: -1e4, y: -1e4 };
  const make = (anywhere) => ({
    x: Math.random() * width,
    y: anywhere ? Math.random() * height : -10,
    r: 0.8 + Math.random() * 2.4,
    vy: 18 + Math.random() * 38,
    sway: 8 + Math.random() * 18,
    phase: Math.random() * Math.PI * 2,
    push: 0,
    o: 0.35 + Math.random() * 0.55,
  });
  const count = () => Math.min(max, Math.round((width * height) / 7000 * density));
  let flakes = Array.from({ length: count() }, () => make(true));

  const draw = () => {
    ctx.clearRect(0, 0, width, height);
    for (const f of flakes) {
      ctx.globalAlpha = f.o;
      ctx.beginPath();
      ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
      ctx.fillStyle = "#ffffff";
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  };

  if (reducedMotion()) { draw(); return () => {}; }

  const move = (e) => {
    const b = canvas.getBoundingClientRect();
    pointer.x = e.clientX - b.left;
    pointer.y = e.clientY - b.top;
  };
  const leave = () => { pointer.x = pointer.y = -1e4; };
  const host = track === "window" ? window : canvas.parentElement;
  host.addEventListener("pointermove", move);
  host.addEventListener("pointerdown", move);
  host.addEventListener("pointerleave", leave);
  const resize = () => { ({ ctx, width, height } = fitCanvas(canvas)); flakes = Array.from({ length: count() }, () => make(true)); };
  const ro = new ResizeObserver(resize);
  ro.observe(canvas);

  const stop = loop(canvas, (dt) => {
    for (const f of flakes) {
      f.phase += dt * 1.3;
      const dx = f.x - pointer.x, dy = f.y - pointer.y, d2 = dx * dx + dy * dy;
      if (d2 < 110 * 110) {  // drift away from the pointer, more strongly when closer
        const d = Math.sqrt(d2) || 1;
        f.push += (dx / d) * (1 - d / 110) * 220 * dt;
        f.y += (dy / d) * (1 - d / 110) * 60 * dt;
      }
      f.push *= 0.94;
      f.x += (Math.sin(f.phase) * f.sway + f.push) * dt;
      f.y += f.vy * dt;
      if (f.y > height + 10 || f.x < -20 || f.x > width + 20) Object.assign(f, make(false));
    }
    draw();
  });
  return () => { stop(); ro.disconnect(); host.removeEventListener("pointermove", move); host.removeEventListener("pointerdown", move); host.removeEventListener("pointerleave", leave); };
}

// A wordmark drawn on canvas; snow falls on it and settles on the top edge of each letter.
export function startSnowCap(canvas, { text = "Hakku", color = "#9fc4e4", snow = "#ffffff", maxPile, spawn = 1, autoWidth = false } = {}) {
  let ctx, width, height, surface, pile, fontPx, cap, flakes = [];
  const font = () => `800 ${fontPx}px "Noto Sans", "Noto Sans Telugu", "Noto Sans Devanagari", system-ui, sans-serif`;

  const layout = () => {
    if (autoWidth) {  // size the canvas to the word, so any language's name fits
      const h = canvas.getBoundingClientRect().height;
      const m = document.createElement("canvas").getContext("2d");
      fontPx = Math.round(h * 0.72);
      m.font = font();
      canvas.style.width = `${Math.ceil(m.measureText(text).width + 6)}px`;
    }
    ({ ctx, width, height } = fitCanvas(canvas));
    fontPx = Math.round(height * 0.72);
    cap = maxPile ?? Math.max(2, height * 0.05);
    // Find the top edge of the letters, column by column, from an offscreen render.
    const off = document.createElement("canvas");
    off.width = Math.max(1, Math.round(width));
    off.height = Math.max(1, Math.round(height));
    const o = off.getContext("2d");
    o.font = font();
    o.textBaseline = "alphabetic";
    o.fillText(text, 0, height * 0.88);
    const img = o.getImageData(0, 0, off.width, off.height).data;
    surface = new Float32Array(off.width).fill(Infinity);
    for (let x = 0; x < off.width; x++) {
      for (let y = 0; y < off.height; y++) {
        if (img[(y * off.width + x) * 4 + 3] > 140) { surface[x] = y; break; }
      }
    }
    pile = new Float32Array(off.width);
    // Start with a light dusting so the caps show at once; under reduced motion, a settled layer.
    const start = reducedMotion() ? 0.6 : 0.3;
    for (let x = 0; x < pile.length; x++) if (surface[x] !== Infinity) pile[x] = cap * start * (0.7 + 0.3 * Math.sin(x / 9));
    settle(4);
  };

  // Let piles slump: snow moves to a neighbour that sits lower, but only along the same letter top.
  const settle = (passes = 1) => {
    for (let p = 0; p < passes; p++) {
      for (let x = 1; x < pile.length - 1; x++) {
        for (const n of [x - 1, x + 1]) {
          if (surface[n] === Infinity || Math.abs(surface[n] - surface[x]) > 3) continue;
          const here = surface[x] - pile[x], there = surface[n] - pile[n];
          if (there - here < -1.2) { const m = 0.25 * (here - there); pile[x] += m; pile[n] -= m; }
        }
      }
    }
  };

  const draw = () => {
    ctx.clearRect(0, 0, width, height);
    ctx.font = font();
    ctx.textBaseline = "alphabetic";
    const g = ctx.createLinearGradient(0, height * 0.2, 0, height * 0.9);
    g.addColorStop(0, "#d8ebf8"); g.addColorStop(1, color);
    ctx.fillStyle = g;
    ctx.fillText(text, 0, height * 0.88);
    ctx.shadowColor = "rgba(10, 20, 36, 0.45)"; ctx.shadowBlur = 3; ctx.shadowOffsetY = 1;
    ctx.fillStyle = snow;
    ctx.beginPath();
    for (let x = 0; x < pile.length; x++) {
      if (pile[x] > 0.3 && surface[x] !== Infinity) ctx.rect(x, surface[x] - pile[x], 1.2, pile[x] + 1);
    }
    ctx.fill();
    ctx.shadowColor = "transparent"; ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
    ctx.fillStyle = "#ffffff";
    for (const f of flakes) { ctx.beginPath(); ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2); ctx.fill(); }
  };

  layout();
  if (reducedMotion()) { draw(); return () => {}; }
  const ro = new ResizeObserver(() => { layout(); draw(); });
  ro.observe(canvas);

  const stop = loop(canvas, (dt) => {
    if (flakes.length < 28 * spawn && Math.random() < 0.25 * spawn) {
      flakes.push({ x: Math.random() * width, y: -4, r: (1 + Math.random() * 1.6) * Math.min(1, height / 100), vy: 26 + Math.random() * 30, ph: Math.random() * 6 });
    }
    for (let i = flakes.length - 1; i >= 0; i--) {
      const f = flakes[i];
      f.ph += dt * 2;
      f.x += Math.sin(f.ph) * 10 * dt;
      f.y += f.vy * dt;
      const xi = Math.round(f.x);
      if (xi >= 0 && xi < pile.length && surface[xi] !== Infinity && f.y >= surface[xi] - pile[xi]) {
        for (let k = -2; k <= 2; k++) {  // land as a small mound, never above the cap height
          const j = xi + k;
          if (j >= 0 && j < pile.length && surface[j] !== Infinity && Math.abs(surface[j] - surface[xi]) <= 3) {
            pile[j] = Math.min(cap, pile[j] + f.r * (k === 0 ? 0.5 : 0.22));
          }
        }
        flakes.splice(i, 1);
      } else if (f.y > height + 6) {
        flakes.splice(i, 1);
      }
    }
    settle();
    draw();
  });
  return () => { stop(); ro.disconnect(); };
}

// Adds the class "in" to an element the first time it scrolls into view.
export function reveal(el, { threshold = 0.2 } = {}) {
  if (!el) return () => {};
  if (reducedMotion() || typeof IntersectionObserver === "undefined") { el.classList.add("in"); return () => {}; }
  const io = new IntersectionObserver((entries) => {
    for (const e of entries) if (e.isIntersecting) { e.target.classList.add("in"); io.unobserve(e.target); }
  }, { threshold });
  io.observe(el);
  return () => io.disconnect();
}
