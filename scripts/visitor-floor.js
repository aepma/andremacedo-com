#!/usr/bin/env node
// Visitor-floor gate for andremacedo.com (SOUL.md "Visitor floor", INV-17).
// Usage: node scripts/visitor-floor.js <path/to/index.html | https://url>
// Output: JSON to stdout (same shape as mobile-gate.js: {gate, checks, summary})
// Since 2026-12-25 (Andre's order): the floor shows on the opening page (first
// paint and 3s of page time, interaction-free) and on the last scene, and in no
// scene between them. Every unique scene's text is still audited (scene-steps.js).
// Exit: 0 = every check passed at both viewports, 1 = any check failed, 2 = script error
//
// Three elements are law: data-floor="name" (text "André Macedo"), data-floor="role"
// (one line under 90 chars), data-floor="contact" (<a href="mailto:me@andremacedo.com">
// with visible text me@andremacedo.com). Each must be visible in the first viewport
// with NO interaction of any kind (no scroll, click, hover, key) at 390x844 and at
// 1280x800, at first paint and still at three seconds of page time: fully inside the
// viewport, effective opacity 1, not clipped, font size >= 14px at phone width, and
// contrast >= 4.5:1 measured against the rendered pixels behind the element.
//
// In later scenes (stepped via scene-steps.js), the gate finds the last scene by
// tracking each scene's signature (body[data-scene] or visible non-floor text and
// scroll position) and stopping when a step wraps back to an earlier scene or clamps
// on the current scene. A page still on the current scene right after a step may only
// be slow (a WebGL transition in flight) or may have ignored a key that landed inside
// one, so nextScene() waits and retries once before it calls the scene the last one
// (2026-12-25: middle rooms were being graded as the last scene).
// The last scene must pass every floor check; every middle
// scene between the opening and the last scene must show none of the three floor
// elements (FLOOR_HIDDEN).
//
// Timing independence (2026-12-25): Playwright's virtual clock is installed and
// paused before navigation so slow screenshot readback on a loaded machine cannot
// push the 3s sample past 3 seconds of page time. The 3s check advances page JS
// time deterministically to 3000ms and ensures at least 3000ms of wall time for
// CSS animations while JS time stays pinned at 3000ms.
//
// Pixel sampling: like audit-contrast.js, the background is read from rendered
// pixels via canvas readback. Here the readback source is a real viewport
// screenshot drawn into an in-page canvas, taken with the element's text colour
// set to transparent so the samples are the pixels BEHIND the glyphs, not the
// glyphs themselves. The element's style is restored immediately afterwards.
// Visibility on screen is proven the same way: the normal screenshot and the
// text-transparent screenshot must differ inside the element's box.

const { chromium } = require('playwright');
const path = require('path');
const scenes = require('./scene-steps.js');

const VIEWPORTS = [
  { name: 'phone', width: 390, height: 844 },
  { name: 'desktop', width: 1280, height: 800 },
];
const TIMINGS = [
  { name: 'first-paint', settleMs: 0 },
  { name: '3s', settleMs: 3000 },
];
const WCAG_THRESHOLD = 4.5;
const MIN_FONT_PX_PHONE = 14;
const ROLE_MAX_CHARS = 90;
const MAILTO = 'mailto:me@andremacedo.com';
const EMAIL = 'me@andremacedo.com';
const NAME = 'André Macedo';
const FLOOR_KEYS = ['name', 'role', 'contact'];
const SAMPLE_GRID = { cols: 9, rows: 3 };
const FRAME_STEP_MS = 50; // >= 2 animation frames at 60Hz

function usageTarget() {
  const arg = process.argv[2];
  if (!arg) {
    throw new Error('usage: visitor-floor.js <path/to/index.html | https://url>');
  }
  if (/^https?:\/\//i.test(arg)) return { url: arg, label: arg };
  const abs = path.resolve(arg);
  return { url: 'file://' + abs, label: abs };
}

function relativeLuminance([r, g, b]) {
  const ch = (v) => {
    const s = v / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b);
}

function contrastRatio(a, b) {
  const l1 = relativeLuminance(a);
  const l2 = relativeLuminance(b);
  const hi = Math.max(l1, l2);
  const lo = Math.min(l1, l2);
  return (hi + 0.05) / (lo + 0.05);
}

function parseColor(str) {
  const m = String(str).match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
  if (!m) throw new Error('unparseable computed color: ' + str);
  return { rgb: [+m[1], +m[2], +m[3]], alpha: m[4] === undefined ? 1 : parseFloat(m[4]) };
}

function hex(rgb) {
  return '#' + rgb.map((v) => Math.round(v).toString(16).padStart(2, '0')).join('');
}

// Runs inside the page. Returns a DOM-level report per floor key.
function domReport(vw, vh) {
  const keys = ['name', 'role', 'contact'];
  const out = {};
  for (const key of keys) {
    const nodes = document.querySelectorAll('[data-floor="' + key + '"]');
    const r = { count: nodes.length };
    if (nodes.length !== 1) { out[key] = r; continue; }
    const el = nodes[0];
    r.tag = el.tagName.toLowerCase();
    r.text = (el.textContent || '').replace(/\s+/g, ' ').trim();
    r.href = el.getAttribute('href');
    const cs = getComputedStyle(el);
    r.color = cs.color;
    r.fontSize = parseFloat(cs.fontSize);
    r.display = cs.display;
    r.visibility = cs.visibility;
    const rect = el.getBoundingClientRect();
    r.rect = { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
               width: rect.width, height: rect.height };
    // Effective opacity: product over the ancestor chain. Also collect
    // display:none / visibility:hidden on any ancestor, and clipping by any
    // ancestor whose overflow is not visible or that carries a clip-path.
    let opacity = parseFloat(cs.opacity);
    let hidden = cs.display === 'none' || cs.visibility === 'hidden';
    let clipped = null;
    if (cs.clipPath && cs.clipPath !== 'none') clipped = 'self clip-path ' + cs.clipPath;
    let p = el.parentElement;
    while (p) {
      const ps = getComputedStyle(p);
      opacity *= parseFloat(ps.opacity);
      if (ps.display === 'none' || ps.visibility === 'hidden') hidden = true;
      if (ps.clipPath && ps.clipPath !== 'none') clipped = clipped || (sel(p) + ' clip-path');
      const clips = ['hidden', 'clip', 'scroll', 'auto'];
      if (clips.includes(ps.overflowX) || clips.includes(ps.overflowY)) {
        const pr = p.getBoundingClientRect();
        const eps = 0.5;
        if (rect.left < pr.left - eps || rect.top < pr.top - eps ||
            rect.right > pr.right + eps || rect.bottom > pr.bottom + eps) {
          clipped = clipped || (sel(p) + ' overflow ' + ps.overflowX + '/' + ps.overflowY);
        }
      }
      p = p.parentElement;
    }
    r.effectiveOpacity = opacity;
    r.hidden = hidden;
    r.clipped = clipped;
    out[key] = r;
  }
  function sel(el) {
    if (el.id) return '#' + el.id;
    const cls = (typeof el.className === 'string' ? el.className : '').trim().split(/\s+/).filter(Boolean).slice(0, 2).join('.');
    return el.tagName.toLowerCase() + (cls ? '.' + cls : '');
  }
  return { vw, vh, report: out };
}

// Runs inside the page. Identifies the current scene so stepping can detect when
// the piece wraps back to an earlier scene or clamps at its last scene.
function sceneSignature(vw, vh) {
  const dataScene = document.body ? document.body.getAttribute('data-scene') : null;
  const parts = [];
  if (document.body) {
    for (const el of document.body.querySelectorAll('*')) {
      if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName)) continue;
      let skip = false;
      let op = 1;
      for (let p = el; p; p = p.parentElement) {
        if (p.hasAttribute && p.hasAttribute('data-floor')) { skip = true; break; }
        if (p.id && /^(telos-chat-|swarmPanel$|scene-canvas$)/.test(p.id)) { skip = true; break; }
        const s = getComputedStyle(p);
        if (s.display === 'none' || s.visibility === 'hidden') { skip = true; break; }
        op *= parseFloat(s.opacity);
      }
      if (skip || op <= 0.05) continue;
      for (const node of el.childNodes) {
        if (node.nodeType !== 3) continue;
        const t = node.textContent.replace(/\s+/g, ' ').trim();
        if (!t) continue;
        const r = document.createRange();
        r.selectNodeContents(node);
        const rc = r.getBoundingClientRect();
        if (rc.width > 0 && rc.height > 0 && rc.right > 0 && rc.bottom > 0 && rc.left < vw && rc.top < vh) {
          parts.push(t);
        }
      }
    }
  }
  return {
    dataScene: dataScene === '' ? null : dataScene,
    scrollY: Math.round(window.scrollY || 0),
    text: parts.join(' | ').slice(0, 500),
  };
}

function sameScene(a, b) {
  if (!a || !b) return false;
  if (a.dataScene !== null && b.dataScene !== null) {
    return a.dataScene === b.dataScene;
  }
  return a.scrollY === b.scrollY && a.text === b.text;
}

// One step forward from the current scene. Returns { sig, outcome }:
//   'new'      sig is a scene not seen before
//   'wrapped'  the piece went back to an earlier scene, so the current one is the last
//   'clamped'  still on the current scene after the step, a bounded wait, one more
//              ArrowRight and a second bounded wait, so the current one is the last
// A scene that arrives late gets the same STEP_MS to settle that every other scene
// gets, so it is never sampled halfway through its transition.
const CHANGE_WAIT_MS = 4000;
const CHANGE_POLL_MS = 200;

async function nextScene(page, vp, n, seenSigs) {
  const current = seenSigs[seenSigs.length - 1];
  const read = () => page.evaluate(([w, h]) => window.__floorSceneSignature(w, h), [vp.width, vp.height]);
  const changedWithin = async (ms) => {
    for (let waited = 0; waited < ms; waited += CHANGE_POLL_MS) {
      await page.waitForTimeout(CHANGE_POLL_MS);
      if (!sameScene(current, await read())) {
        await page.waitForTimeout(scenes.STEP_MS);
        return true;
      }
    }
    return false;
  };

  await scenes.step(page, vp, n - 1);
  let sig = await read();
  if (sameScene(current, sig)) {
    if (!(await changedWithin(CHANGE_WAIT_MS))) {
      await page.keyboard.press('ArrowRight');
      await changedWithin(scenes.STEP_MS + CHANGE_WAIT_MS);
    }
    sig = await read();
  }
  if (sameScene(current, sig)) return { sig, outcome: 'clamped' };
  const wrapped = seenSigs.slice(0, -1).some((prev) => sameScene(prev, sig));
  return { sig, outcome: wrapped ? 'wrapped' : 'new' };
}

async function screenshotPixels(page, pngBuffer, width, height) {
  // Draw the screenshot into an in-page canvas and return the RGBA byte array
  // (deviceScaleFactor is 1, so screenshot pixels map 1:1 onto CSS pixels).
  const dataUrl = 'data:image/png;base64,' + pngBuffer.toString('base64');
  const arr = await page.evaluate(async ([src, w, h]) => {
    const img = new Image();
    await new Promise((res, rej) => { img.onload = res; img.onerror = rej; img.src = src; });
    const c = document.createElement('canvas');
    c.width = w; c.height = h;
    const ctx = c.getContext('2d');
    ctx.drawImage(img, 0, 0);
    return Array.from(ctx.getImageData(0, 0, w, h).data);
  }, [dataUrl, width, height]);
  if (arr.length !== width * height * 4) {
    throw new Error('screenshot readback size mismatch: ' + arr.length);
  }
  return Uint8ClampedArray.from(arr);
}

function pixelAt(data, width, x, y) {
  const i = (y * width + x) * 4;
  return [data[i], data[i + 1], data[i + 2]];
}

async function setTextTransparent(page, on) {
  await page.evaluate((flag) => {
    for (const el of document.querySelectorAll('[data-floor]')) {
      if (flag) {
        el.__floorPrev = { color: el.style.color, shadow: el.style.textShadow, deco: el.style.textDecorationColor };
        el.style.color = 'transparent';
        el.style.textShadow = 'none';
        el.style.textDecorationColor = 'transparent';
      } else if (el.__floorPrev) {
        el.style.color = el.__floorPrev.color;
        el.style.textShadow = el.__floorPrev.shadow;
        el.style.textDecorationColor = el.__floorPrev.deco;
        delete el.__floorPrev;
      }
    }
  }, on);
}

// The floor boxes are read from the DOM and the two screenshots are taken after,
// as separate round trips. On a loaded machine those can land seconds apart, and
// an opening animation (the name plate sliding in) can move the boxes in between:
// the contrast samples then land on pixels the text was never over (run
// 20261130T230142Z, options 1 and 3). So the boxes are read again after the
// blank screenshot, and when any moved the whole sample is taken again.
// A sample whose boxes held still is a true sample: a real low-contrast floor
// fails exactly as before. If the boxes never hold still within the attempts,
// the last sample is judged as before and its movement is recorded.
const STABLE_ATTEMPTS = 4;
const STABLE_EPS_PX = 1;

function boxShift(a, b) {
  let worst = 0;
  for (const key of FLOOR_KEYS) {
    const ra = a.report[key], rb = b.report[key];
    if (ra.count !== rb.count) return Infinity;
    if (ra.count !== 1) continue;
    for (const side of ['left', 'top', 'right', 'bottom']) {
      worst = Math.max(worst, Math.abs(ra.rect[side] - rb.rect[side]));
    }
  }
  return worst;
}

async function sample(page, vp, floorOnly) {
  const { width, height } = vp;
  const dom = await page.evaluate(([w, h]) => window.__floorDomReport(w, h), [width, height]);
  // In the later scenes (floorOnly, 2026-11-28) pixels are read only inside the
  // union of the floor boxes: no check reads a pixel outside a floor box, and
  // reading the whole viewport back for every scene made the gate take minutes.
  // The opening measurements keep the full-viewport capture: its timing decides
  // which frame of an opening animation first paint samples, and a faster
  // capture changed that frame (measured 2026-11-28 on the city walk).
  const boxes = FLOOR_KEYS.map((k) => dom.report[k]).filter((r) => r.count === 1).map((r) => r.rect);
  const ux0 = Math.max(0, Math.floor(Math.min(...boxes.map((b) => b.left), width)));
  const uy0 = Math.max(0, Math.floor(Math.min(...boxes.map((b) => b.top), height)));
  const ux1 = Math.min(width, Math.ceil(Math.max(...boxes.map((b) => b.right), 0)));
  const uy1 = Math.min(height, Math.ceil(Math.max(...boxes.map((b) => b.bottom), 0)));
  const U = !floorOnly ? { x: 0, y: 0, width, height }
    : (ux1 > ux0 && uy1 > uy0) ? { x: ux0, y: uy0, width: ux1 - ux0, height: uy1 - uy0 }
    : { x: 0, y: 0, width: 1, height: 1 };
  const normal = await page.screenshot({ type: 'png', clip: U });
  await setTextTransparent(page, true);
  const blank = await page.screenshot({ type: 'png', clip: U });
  await setTextTransparent(page, false);
  const after = await page.evaluate(([w, h]) => window.__floorDomReport(w, h), [width, height]);
  return { dom, U, normal, blank, shift: boxShift(dom, after) };
}

async function sampleStable(page, vp, floorOnly = false, clockPaused = false) {
  let s = null, attempts = 0;
  for (attempts = 1; attempts <= STABLE_ATTEMPTS; attempts++) {
    s = await sample(page, vp, floorOnly);
    if (s.shift <= STABLE_EPS_PX) break;
    // Let the moving element take at least one more frame before resampling.
    if (clockPaused) {
      await page.clock.runFor(FRAME_STEP_MS);
    } else {
      await page.evaluate(() => new Promise((res) => requestAnimationFrame(() => requestAnimationFrame(res))));
    }
  }
  attempts = Math.min(attempts, STABLE_ATTEMPTS);
  return { ...s, attempts };
}

async function evaluateFloorSample(page, vp, timing, s, labelNote = '') {
  const { width, height } = vp;
  const attempts = s.attempts || 1;
  const stable = s.shift <= STABLE_EPS_PX;
  const { dom, U, normal, blank } = s;
  const stability = { attempts, stable, shiftPx: Number.isFinite(s.shift) ? Math.round(s.shift * 10) / 10 : null };
  const note = stable ? (attempts > 1 ? ` (boxes held still on sample ${attempts})` : '')
    : ` (boxes still moving ${stability.shiftPx}px after ${attempts} samples)`;
  const normalBuf = await screenshotPixels(page, normal, U.width, U.height);
  const blankBuf = await screenshotPixels(page, blank, U.width, U.height);
  const clampX = (x) => Math.min(U.width - 1, Math.max(0, x - U.x));
  const clampY = (y) => Math.min(U.height - 1, Math.max(0, y - U.y));
  const normalPx = { data: normalBuf }, blankPx = { data: blankBuf };
  const at = (px, x, y) => pixelAt(px.data, U.width, clampX(x), clampY(y));

  const checks = [];
  const ctx = `${vp.name} ${width}x${height} @${timing.name}${labelNote}`;
  const add = (element, name, passed, details, measured) =>
    checks.push({ name, element, viewport: vp.name, timing: timing.name, passed, details, measured });

  for (const key of FLOOR_KEYS) {
    const r = dom.report[key];
    if (r.count !== 1) {
      add(key, 'PRESENT_ONCE', false, `${ctx}: data-floor="${key}" found ${r.count} time(s), need exactly 1`, { count: r.count });
      continue;
    }
    add(key, 'PRESENT_ONCE', true, `${ctx}: present once (<${r.tag}>)`, { count: 1, tag: r.tag });

    // Content rules
    if (key === 'name') {
      add(key, 'TEXT', r.text === NAME, `${ctx}: text ${JSON.stringify(r.text)} (need ${JSON.stringify(NAME)})`, { text: r.text });
    } else if (key === 'role') {
      const ok = r.text.length > 0 && r.text.length < ROLE_MAX_CHARS;
      add(key, 'TEXT', ok, `${ctx}: role ${r.text.length} chars (need 1..${ROLE_MAX_CHARS - 1}): ${JSON.stringify(r.text)}`, { text: r.text, chars: r.text.length });
    } else {
      const ok = r.tag === 'a' && r.href === MAILTO && r.text === EMAIL;
      add(key, 'TEXT', ok, `${ctx}: <${r.tag} href=${JSON.stringify(r.href)}> text ${JSON.stringify(r.text)} (need <a href="${MAILTO}"> text "${EMAIL}")`, { tag: r.tag, href: r.href, text: r.text });
    }

    // Geometry: fully inside the viewport, non-degenerate
    const rc = r.rect;
    const inside = rc.width > 0 && rc.height > 0 && rc.left >= 0 && rc.top >= 0 && rc.right <= width && rc.bottom <= height;
    add(key, 'IN_VIEWPORT', inside, `${ctx}: box l=${rc.left.toFixed(1)} t=${rc.top.toFixed(1)} r=${rc.right.toFixed(1)} b=${rc.bottom.toFixed(1)} (viewport ${width}x${height})`, rc);

    // Opacity / display / clipping
    add(key, 'OPACITY', !r.hidden && r.effectiveOpacity >= 0.999, `${ctx}: effective opacity ${r.effectiveOpacity.toFixed(3)}, hidden=${r.hidden}`, { effectiveOpacity: r.effectiveOpacity, display: r.display, visibility: r.visibility });
    add(key, 'NOT_CLIPPED', r.clipped === null, `${ctx}: ${r.clipped === null ? 'no clipping ancestor' : 'clipped by ' + r.clipped}`, { clipped: r.clipped });

    // Font size (enforced at phone width; reported at desktop)
    const fontOk = vp.width > 600 || r.fontSize >= MIN_FONT_PX_PHONE;
    add(key, 'FONT_SIZE', fontOk, `${ctx}: font-size ${r.fontSize}px (min ${MIN_FONT_PX_PHONE}px at phone width)`, { fontSize: r.fontSize });

    if (!inside) continue; // pixel checks need a box inside the buffer

    // Pixel-level: rendered on screen (normal vs text-transparent differ inside the box)
    const x0 = Math.max(0, Math.floor(rc.left)), y0 = Math.max(0, Math.floor(rc.top));
    const x1 = Math.min(width, Math.ceil(rc.right)), y1 = Math.min(height, Math.ceil(rc.bottom));
    let differing = 0, total = 0;
    for (let y = y0; y < y1; y++) {
      for (let x = x0; x < x1; x++) {
        total++;
        const a = at(normalPx, x, y), b = at(blankPx, x, y);
        if (Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) + Math.abs(a[2] - b[2]) > 24) differing++;
      }
    }
    const rendered = differing > 0 && differing / Math.max(1, total) >= 0.01;
    add(key, 'RENDERED', rendered, `${ctx}: ${differing} of ${total} box pixels change when the text is hidden (${(100 * differing / Math.max(1, total)).toFixed(1)}%)${note}`, { stability, differing, total });

    // Contrast: text colour vs the pixels behind the glyphs, worst sample wins
    const fg = parseColor(r.color);
    let worst = Infinity, worstBg = null, sum = 0, n = 0;
    for (let gy = 0; gy < SAMPLE_GRID.rows; gy++) {
      for (let gx = 0; gx < SAMPLE_GRID.cols; gx++) {
        const x = Math.min(width - 1, Math.floor(rc.left + ((gx + 0.5) / SAMPLE_GRID.cols) * rc.width));
        const y = Math.min(height - 1, Math.floor(rc.top + ((gy + 0.5) / SAMPLE_GRID.rows) * rc.height));
        const bg = at(blankPx, x, y);
        // composite a translucent text colour over the sampled background
        const fgc = fg.alpha >= 1 ? fg.rgb : fg.rgb.map((c, i) => c * fg.alpha + bg[i] * (1 - fg.alpha));
        const ratio = contrastRatio(fgc, bg);
        sum += ratio; n++;
        if (ratio < worst) { worst = ratio; worstBg = bg; }
      }
    }
    const wr = Math.round(worst * 100) / 100;
    add(key, 'CONTRAST', worst >= WCAG_THRESHOLD, `${ctx}: worst ${wr}:1 (mean ${(sum / n).toFixed(2)}) fg ${hex(fg.rgb)} vs bg ${hex(worstBg)} over ${n} samples (min ${WCAG_THRESHOLD})${note}`, { stability, worst: wr, mean: Math.round((sum / n) * 100) / 100, fg: hex(fg.rgb), worstBg: hex(worstBg), samples: n });
  }
  return checks;
}

// Middle scenes (between opening and last scene) must show none of the three floor elements.
function checkFloorHidden(vp, timing, s) {
  const { width, height } = vp;
  const checks = [];
  const ctx = `${vp.name} ${width}x${height} @${timing.name}`;
  for (const key of FLOOR_KEYS) {
    const r = s.dom.report[key];
    let passed = false;
    let why = '';
    if (r.count === 0) {
      passed = true;
      why = 'absent from DOM';
    } else if (r.count > 1) {
      passed = false;
      why = `data-floor="${key}" found ${r.count} times in middle scene`;
    } else {
      const rc = r.rect;
      const offscreen = rc.width <= 0 || rc.height <= 0 ||
        rc.right <= 0 || rc.bottom <= 0 || rc.left >= width || rc.top >= height;
      if (r.hidden) {
        passed = true;
        why = `hidden (display=${r.display}, visibility=${r.visibility})`;
      } else if (r.effectiveOpacity <= 0.01) {
        passed = true;
        why = `hidden (effective opacity ${r.effectiveOpacity.toFixed(3)})`;
      } else if (offscreen) {
        passed = true;
        why = `hidden (outside viewport l=${rc.left.toFixed(1)} t=${rc.top.toFixed(1)} r=${rc.right.toFixed(1)} b=${rc.bottom.toFixed(1)})`;
      } else {
        passed = false;
        why = `visible in middle scene (opacity ${r.effectiveOpacity.toFixed(3)}, box l=${rc.left.toFixed(1)} t=${rc.top.toFixed(1)} r=${rc.right.toFixed(1)} b=${rc.bottom.toFixed(1)})`;
      }
    }
    checks.push({
      name: 'FLOOR_HIDDEN',
      element: key,
      viewport: vp.name,
      timing: timing.name,
      passed,
      details: `${ctx}: ${why}`,
      measured: r.count === 1
        ? { effectiveOpacity: r.effectiveOpacity, hidden: r.hidden, rect: r.rect }
        : { count: r.count },
    });
  }
  return checks;
}

async function runGate() {
  const target = usageTarget();
  const browser = await chromium.launch({ args: ['--no-sandbox', '--allow-file-access-from-files'] });
  // --allow-file-access-from-files (2026-11-29, engine-craft-depth): this gate opens the page
  // from a file:// URL, where Chromium refuses import() of the vendored assets/three/ module,
  // so a 3D scene would never load here and only its fallback would be checked.
  const checks = [];
  try {
    for (const vp of VIEWPORTS) {
      const page = await browser.newPage({
        viewport: { width: vp.width, height: vp.height },
        deviceScaleFactor: 1,
      });
      // Pin page JS time before navigation so slow screenshots on a loaded machine
      // never push the 3s sample past 3 seconds of page time.
      const clockStart = Date.now();
      await page.clock.install({ time: clockStart });
      await page.clock.pauseAt(clockStart);
      // No interaction of any kind: no scroll, click, hover, or key is ever sent during opening.
      await page.addInitScript(
        `window.__floorDomReport = ${domReport.toString()};\n` +
        `window.__floorSceneSignature = ${sceneSignature.toString()};`
      );
      try {
        await page.goto(target.url, { waitUntil: 'domcontentloaded', timeout: 30000 });
      } catch (err) {
        throw new Error(`navigation to ${target.url} failed at ${vp.name}: ${err.message}`);
      }
      const wallT0 = Date.now();
      // First paint: two+ animation frames after DOMContentLoaded, nothing more.
      await page.clock.runFor(FRAME_STEP_MS);
      let pageTimeMs = FRAME_STEP_MS;
      for (const timing of TIMINGS) {
        if (timing.settleMs > pageTimeMs) {
          await page.clock.fastForward(timing.settleMs - pageTimeMs);
          await page.clock.runFor(FRAME_STEP_MS);
          pageTimeMs = timing.settleMs + FRAME_STEP_MS;
          // Ensure CSS animations have had at least settleMs of wall time while JS time stays pinned.
          const wallRem = timing.settleMs - (Date.now() - wallT0);
          if (wallRem > 0) await new Promise((res) => setTimeout(res, wallRem));
        }
        const s = await sampleStable(page, vp, false, true);
        checks.push(...(await evaluateFloorSample(page, vp, timing, s)));
      }
      // Let any opening rebuild settle before stepping through later scenes, then resume real time.
      await page.clock.fastForward(scenes.SETTLE_MS);
      await page.clock.runFor(FRAME_STEP_MS);
      await page.clock.resume();

      const seenSigs = [await page.evaluate(([w, h]) => window.__floorSceneSignature(w, h), [vp.width, vp.height])];
      const perScene = [{
        scene: 1,
        issues: await page.evaluate(`(${scenes.textAudit.toString()})(${vp.width}, ${vp.height})`),
      }];
      const laterScenes = [];
      for (let n = 2; n <= scenes.SCENES; n++) {
        const { sig, outcome } = await nextScene(page, vp, n, seenSigs);
        if (outcome !== 'new') break; // the scene before this step was the last one
        seenSigs.push(sig);
        laterScenes.push({ scene: n, sample: await sampleStable(page, vp, true, false) });
        perScene.push({
          scene: n,
          issues: await page.evaluate(`(${scenes.textAudit.toString()})(${vp.width}, ${vp.height})`),
        });
      }
      if (laterScenes.length > 0) {
        for (const mid of laterScenes.slice(0, -1)) {
          checks.push(...checkFloorHidden(vp, { name: 'scene-' + mid.scene }, mid.sample));
        }
        const last = laterScenes[laterScenes.length - 1];
        checks.push(...(await evaluateFloorSample(page, vp, { name: 'scene-' + last.scene }, last.sample, ' (last scene)')));
      }
      checks.push(scenes.sceneCheck(vp.name, perScene));
      await page.close();
    }
    await browser.close();
    return { target: target.label, checks };
  } catch (err) {
    await browser.close().catch(() => {});
    throw err;
  }
}

if (require.main === module) {
  runGate()
    .then(({ target, checks }) => {
      const failed = checks.filter((c) => !c.passed);
      const gate = failed.length === 0 ? 'pass' : 'fail';
      const names = [...new Set(failed.map((c) => `${c.element}:${c.name}@${c.viewport}/${c.timing}`))];
      const summary = gate === 'pass'
        ? `All visitor-floor checks passed (${checks.length} checks, 2 viewports, opening and last scene only, hidden in middle scenes)`
        : 'Failed: ' + names.join(', ');
      console.log(JSON.stringify({ gate, target, checks, summary }, null, 2));
      process.exit(gate === 'pass' ? 0 : 1);
    })
    .catch((err) => {
      console.log(JSON.stringify({ gate: 'error', checks: [], summary: 'Script error: ' + err.message }, null, 2));
      process.exit(2);
    });
}

module.exports = { sameScene, nextScene, checkFloorHidden, boxShift, contrastRatio, parseColor, evaluateFloorSample };
