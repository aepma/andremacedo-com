// scene-steps.js — step through a directed piece the way a visitor does, and
// audit the text on screen in every scene. Shared by mobile-gate.js and
// visitor-floor.js (Andre's order of 2026-11-28: every scene gets checked).
//
// Why: until 2026-11-28 both gates looked only at the opening screen. Scenes two
// to five of a directed piece were never looked at, and the mobile opening of
// the live version (the city walk) shipped a clipped five-stop strip that no
// gate caught.
//
// Stepping is the same as capture_references.py, so the gates and the pictures
// Andre sees cover the same scenes: before each next scene, tap the middle of
// the page on the first step only (so a framed piece gets focus), press the
// right arrow key, scroll one screen, and wait.
//
// textAudit runs inside the page and returns every text problem a visitor can
// see in the current scene:
//   off_screen  text partly inside the viewport and partly outside it
//   clipped     text partly hidden by an ancestor that clips (overflow or clip-path)
//   overlap     two separate pieces of text drawn over each other
//   edge        screen-fixed UI, or a mark it draws, cut by or jammed against
//               the viewport edge (closer than 8px), full-bleed layers excepted
// Text that is wholly outside the viewport, or fully transparent, is another
// scene's text and is not counted. The chat widget, the swarm panel and the
// scene canvas are left out, as the mobile gate always did.

const SCENES = 6;
const SETTLE_MS = 4000;
const STEP_MS = 2600;

async function step(page, viewport, n) {
  // Move from scene n to scene n + 1.
  if (n === 1) {
    await page.mouse.click(Math.floor(viewport.width / 2), Math.floor(viewport.height / 2));
  }
  await page.keyboard.press('ArrowRight');
  await page.mouse.wheel(0, viewport.height);
  await page.waitForTimeout(STEP_MS);
}

// Runs inside the page: keep it self-contained.
function textAudit(vw, vh) {
  const EPS = 2;
  const SKIP_ID = /^(telos-chat-|swarmPanel$|scene-canvas$)/;
  const issues = [];

  function sel(el) {
    if (el.id) return '#' + el.id;
    const cls = (typeof el.className === 'string' ? el.className : '').trim().split(/\s+/).filter(Boolean).slice(0, 2).join('.');
    return el.tagName.toLowerCase() + (cls ? '.' + cls : '');
  }
  function skipped(el) {
    for (let p = el; p; p = p.parentElement) {
      if (p.id && SKIP_ID.test(p.id)) return true;
    }
    return false;
  }
  function shown(el) {
    let op = 1;
    for (let p = el; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (s.display === 'none' || s.visibility === 'hidden') return false;
      op *= parseFloat(s.opacity);
    }
    return op > 0.05;
  }
  function textRect(el) {
    let box = null;
    for (const node of el.childNodes) {
      if (node.nodeType !== 3 || node.textContent.trim().length < 2) continue;
      const r = document.createRange();
      r.selectNodeContents(node);
      for (const q of r.getClientRects()) {
        if (q.width <= 0 || q.height <= 0) continue;
        box = box ? { left: Math.min(box.left, q.left), top: Math.min(box.top, q.top),
                      right: Math.max(box.right, q.right), bottom: Math.max(box.bottom, q.bottom) }
                  : { left: q.left, top: q.top, right: q.right, bottom: q.bottom };
      }
    }
    return box;
  }
  function area(r) { return Math.max(0, r.right - r.left) * Math.max(0, r.bottom - r.top); }
  function meet(a, b) {
    return { left: Math.max(a.left, b.left), top: Math.max(a.top, b.top),
             right: Math.min(a.right, b.right), bottom: Math.min(a.bottom, b.bottom) };
  }
  function opaque(el) {
    const m = getComputedStyle(el).backgroundColor.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
    return !!m && (m[4] === undefined ? 1 : parseFloat(m[4])) > 0.1;
  }
  const view = { left: 0, top: 0, right: vw, bottom: vh };
  const texts = [];
  for (const el of document.body.querySelectorAll('*')) {
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE'].includes(el.tagName)) continue;
    if (skipped(el)) continue;
    const r = textRect(el);
    if (!r || area(meet(r, view)) <= 0 || !shown(el)) continue;
    const words = (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 60);
    texts.push({ el, r, words });
    if (r.left < -EPS || r.top < -EPS || r.right > vw + EPS || r.bottom > vh + EPS) {
      issues.push({ kind: 'off_screen', a: sel(el), text: words,
                    detail: `text box l=${Math.round(r.left)} t=${Math.round(r.top)} r=${Math.round(r.right)} b=${Math.round(r.bottom)} in ${vw}x${vh}` });
      continue;
    }
    for (let p = el; p && p !== document.body; p = p.parentElement) {
      const s = getComputedStyle(p);
      const clips = ['hidden', 'clip', 'scroll', 'auto'];
      const clipsBox = clips.includes(s.overflowX) || clips.includes(s.overflowY) || (s.clipPath && s.clipPath !== 'none');
      if (!clipsBox) continue;
      const pr = p.getBoundingClientRect();
      if (r.left < pr.left - EPS || r.top < pr.top - EPS || r.right > pr.right + EPS || r.bottom > pr.bottom + EPS) {
        issues.push({ kind: 'clipped', a: sel(el), b: sel(p), text: words,
                      detail: `text runs past the edge of ${sel(p)}` });
        break;
      }
    }
  }
  // Screen-fixed UI (a route strip, a dock, a floor box) keeps SAFE px from every
  // edge, its drawn marks (::before / ::after boxes) included. A full-bleed layer
  // that spans both opposite edges is not a mark and is not counted. Found
  // 2026-11-28: the city walk's fifth stop was a ::before box drawn outside its
  // zero-width list item, flush against the phone's right edge.
  const SAFE = 8;
  function fixedUi(el) {
    for (let p = el; p && p !== document.body; p = p.parentElement) {
      const pos = getComputedStyle(p).position;
      if (pos === 'fixed' || pos === 'sticky') return true;
    }
    return false;
  }
  function paints(el, s) {
    const bg = s.backgroundColor.match(/rgba?\((\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\)/);
    return (bg && (bg[4] === undefined ? 1 : parseFloat(bg[4])) > 0.1) || parseFloat(s.borderTopWidth) > 0
      || parseFloat(s.borderLeftWidth) > 0 || textRect(el) !== null;
  }
  function pseudoBoxes(el, r) {
    const out = [];
    for (const which of ['::before', '::after']) {
      const s = getComputedStyle(el, which);
      if (!s.content || s.content === 'none' || s.content === 'normal' || s.display === 'none') continue;
      if (s.position !== 'absolute') continue;
      const w = parseFloat(s.width), h = parseFloat(s.height);
      if (!(w > 0) || !(h > 0)) continue;
      const left = s.left !== 'auto' ? r.left + parseFloat(s.left) : r.right - parseFloat(s.right) - w;
      const top = s.top !== 'auto' ? r.top + parseFloat(s.top) : r.bottom - parseFloat(s.bottom) - h;
      if (!isFinite(left) || !isFinite(top)) continue;
      out.push({ box: { left, top, right: left + w, bottom: top + h }, what: which });
    }
    return out;
  }
  function intoEdge(b) {
    if (area(meet(b, view)) <= 0) return null;
    const spansX = b.left <= SAFE && b.right >= vw - SAFE, spansY = b.top <= SAFE && b.bottom >= vh - SAFE;
    if (!spansX && b.right > vw - SAFE) return 'right';
    if (!spansX && b.left < SAFE) return 'left';
    if (!spansY && b.top < SAFE) return 'top';
    if (!spansY && b.bottom > vh - SAFE) return 'bottom';
    return null;
  }
  for (const el of document.body.querySelectorAll('*')) {
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'CANVAS'].includes(el.tagName)) continue;
    if (skipped(el) || !fixedUi(el) || !shown(el)) continue;
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    const marks = (r.width > 0 && r.height > 0 && paints(el, s)) ? [{ box: r, what: '' }] : [];
    for (const m of marks.concat(pseudoBoxes(el, r))) {
      const edge = intoEdge(m.box);
      if (edge) {
        issues.push({ kind: 'edge', a: sel(el) + m.what, text: (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 40),
                      detail: `screen-fixed mark l=${Math.round(m.box.left)} t=${Math.round(m.box.top)} r=${Math.round(m.box.right)} b=${Math.round(m.box.bottom)} is within ${SAFE}px of the ${edge} edge of ${vw}x${vh}` });
        break;
      }
    }
  }
  for (let i = 0; i < texts.length; i++) {
    for (let j = i + 1; j < texts.length; j++) {
      const a = texts[i], b = texts[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      const small = Math.min(area(a.r), area(b.r));
      if (small <= 0) continue;
      const ratio = area(meet(a.r, b.r)) / small;
      if (ratio > 0.4 && !opaque(a.el) && !opaque(b.el)) {
        issues.push({ kind: 'overlap', a: sel(a.el), b: sel(b.el), text: a.words + ' / ' + b.words,
                      detail: `text overlaps by ${Math.round(ratio * 100)}%` });
      }
    }
  }
  return issues;
}

// Every scene of the page at one viewport: [{scene, issues}], scene 1 first.
// The caller has loaded the page; this waits SETTLE_MS before scene 1.
async function auditScenes(page, viewport, scenes = SCENES) {
  await page.waitForTimeout(SETTLE_MS);
  const out = [];
  for (let n = 1; n <= scenes; n++) {
    const issues = await page.evaluate(`(${textAudit.toString()})(${viewport.width}, ${viewport.height})`);
    out.push({ scene: n, issues });
    if (n < scenes) await step(page, viewport, n);
  }
  return out;
}

function sceneCheck(viewportName, perScene) {
  // One gate check from auditScenes' result.
  const bad = perScene.filter((s) => s.issues.length);
  const first = bad.slice(0, 3).map((s) => `scene ${s.scene}: ` + s.issues.slice(0, 2)
    .map((i) => `${i.kind} ${i.a}${i.b ? ' / ' + i.b : ''} (${JSON.stringify(i.text)}; ${i.detail})`).join('; '));
  return {
    name: 'SCENE_TEXT',
    element: 'page',
    viewport: viewportName,
    timing: 'every-scene',
    passed: bad.length === 0,
    details: bad.length === 0
      ? `${viewportName}: no clipped, overlapping or off-screen text in ${perScene.length} scenes`
      : `${viewportName}: ` + first.join(' | '),
    measured: perScene.map((s) => ({ scene: s.scene, issues: s.issues.slice(0, 5) })),
  };
}

module.exports = { SCENES, SETTLE_MS, STEP_MS, step, textAudit, auditScenes, sceneCheck };
