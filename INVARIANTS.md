# INVARIANTS.md — the building code of andremacedo.com

SOUL.md is the law: it defines what this organism is. This file is the building
code: the minimum set of conditions every generation must satisfy, no matter how
radical the mutation. It derives from SOUL.md's Constraints section and from
incident history; it never overrides SOUL.md. When they conflict, SOUL.md wins.

These are not creative suggestions. Violating any invariant means the build is
rejected before deploy (static checks in `scripts/validate-build.py`) or the
mutation is repaired/reverted by the pipeline (runtime gates). Invariants are
added by amendment to this file — with a rule, a why, and an enforcement — not
by patching after an outage.

Each invariant states: the rule, why it exists, and how it is checked.
Check names refer to functions in `scripts/validate-build.py` unless noted.

---

## INV-1 — Hero visible above the fold on load

**Rule:** The overlay-center hero (your self-introduction and opening line) is
fully visible the moment the page loads. It must not be occluded by canvases,
must not fade out on load, and must carry the stacking lift: its container
declares `position: relative|absolute|sticky` AND `z-index >= 1`. Neither the
hero rule, its inline style, nor the `#overlay` base rule may set initial
opacity below 1 or run an `@keyframes` animation that touches opacity. Only the
scroll handler may fade the overlay at runtime. The overlay-center section must
contain actual readable text, not be empty.

**Why:** Gen 187 (2026-06-12) dropped `position:relative; z-index:5` from the
hero container; the fixed `z-index:0` bench-canvas accumulates rgba black per
frame and blacked out the hero within ~0.5s of load. A first-time visitor saw a
dark screen with particles and no way in.

**Checked by:** `check_hero_visibility` (static). Runtime legibility against
the actual rendered background is covered by INV-9's gates and the
perceptibility gate in SOUL.md (prompt-level).

## INV-2 — First-person self-introduction present

**Rule:** Your first-person self-introduction — naming you as TELOS, Andre's
personal AI that rebuilds this page daily around its obsession — is present and
legible above the fold to a first-time visitor. Wording is yours each
generation; presence is not optional.

**Why:** SOUL.md constraint. Without the one honest opening, the site is an
unexplained dark screen; the hook sentence is what makes it legible to a
stranger.

**Checked by:** Prompt-level only (the wording is generative each generation;
no static check can judge whether prose introduces you). The structural
substrate — overlay-center present, visible, non-empty — is enforced by INV-1.

## INV-3 — Andre's name visible

**Rule:** The literal text "André Macedo" appears in the rendered page markup
(outside scripts, styles, and comments).

**Why:** SOUL.md constraint: "Andre's name and contact show on the opening page and on the last scene." His name on the
site is the entire extent of self-presentation; losing it breaks the premise.

**Checked by:** `check_name_visible` (static).

## INV-4 — One page file plus vendored libraries, no build step

**Rule:** The site is a single self-contained `index.html`: a complete HTML
document (doctype through `</html>`), no bundler/build-tool output references
(`dist/`, `build/`, `node_modules/`, `/src/` module entrypoints), no build
script in `package.json`. A library the page uses is a vendored file under
`assets/`, imported by a path relative to the page and never from a network
address: three.js r187 at `assets/three/` (2026-11-29). The vendored files are
never edited.

**Why:** SOUL.md constraint: "One page file plus vendored libraries in assets/.
No build step. No framework." The body must remain a single self-contained
document the agent regenerates whole each weekly run; a build step would break
the regenerate-from-intent contract and the verbatim frozen-substrate paste. A
vendored library is a fixed file beside the page, not build output.

**Checked by:** `check_single_file` (static).

## INV-5 — Mobile scaffold and interaction invariants: intact on instrument pages, absent elsewhere

**Rule:** A page declares that it carries an instrument with the page-level
attribute `data-instrument="true"` on `<body>`. On a page that declares it, two
protected infrastructure blocks must survive every mutation verbatim: the
mobile scaffold (`<style id="mobile-scaffold">` containing an
`@media (max-width: <=600px)` rule) and the mobile interaction invariants
(`<script id="mobile-interaction-invariants">` containing its three COMPONENT
markers: touch-to-mouse bridge, AudioContext gesture init, virtual keyboard).
These blocks are owned by infrastructure tracks, not by the creative agent. Do
not modify, move, or delete them on an instrument page. On a page that does
NOT declare `data-instrument="true"`, none of the scaffold may be present: no
`<style id="mobile-scaffold">`, no `<script id="mobile-interaction-invariants">`,
no `telos-virtual-keyboard` markup or class, and no Tone.js script tag or
CDN reference. A business-surface page carries no instrument furniture.

**Why:** Mutations repeatedly clobbered the mobile layout and touch
interactions, leaving the site broken on phones — hence under Direction C these
blocks are byte-FROZEN in `scripts/frozen-substrate.html` and pasted verbatim
into every regeneration, never regenerated and hoped. Amended 2026-09-07: the
production page is a business surface without an instrument (Andre's ruling:
restraint). On that page the eight-key keyboard bar, its hint line, and the
eager Tone.js load were the only things outside the art direction, so the
scaffold now applies only where an instrument is declared, and its presence on
a non-instrument page is a rejected build, not a tolerated leftover.

**Checked by:** `check_mobile_scaffold` and `check_mobile_interaction_invariants`
(static). Both branch on `data-instrument="true"`: on an instrument page they
assert the frozen blocks pasted from `scripts/frozen-substrate.html` are intact,
and a regeneration that drops or alters either block is REJECTED — there is no
post-hoc restore net; on a non-instrument page they assert the scaffold, the
keyboard markup, and any Tone.js tag or reference are ABSENT, and a page that
carries them is REJECTED. `mobile-gate.js` (runtime, Playwright) enforces the
structural mobile invariants before deploy; its `MOBILE_INTERACTIVITY` check
runs only on an instrument page and reports `skipped` (never `pass`) on any
other page.

## INV-6 — WebGL swarm panel, when present, is alive

**Rule:** The swarm panel is optional. A page may leave out every swarm block.
When an element `id="swarmPanel"` exists in the markup, it must be referenced
from inline JavaScript (so it is driven, not a dead div).

**Why:** SOUL.md, The form (Andre's ruling, 2026-11-27): the home page is one
full-screen directed piece, and the swarm panel is optional in it. A dead panel
is still a defect.

**Checked by:** `check_swarm_panel` (static; "alive" is proxied by a JS
reference — actual render liveness is prompt-level).

## INV-7 — All inline JavaScript parses

**Rule:** Every inline `<script>` block in `index.html` must parse cleanly
under `node --check`.

**Why:** Gen 107 (2026-05-07): one trailing `}` too many in a generated IIFE
threw an Uncaught SyntaxError that killed the entire main `<script>` block for
about five hours in production.

**Checked by:** `check_inline_scripts` (static).

## INV-8 — First-paint budget

**Rule:** `index.html` stays at or under 900,000 bytes. This is the static
proxy for SOUL.md's "Under 4 seconds to first paint": ~4s on a slow connection
(~1.6 Mbps effective) is roughly 800 KB; a single-file page under 900 KB keeps
the budget honest while leaving the agent room to grow.

**Why:** SOUL.md constraint: "Under 4 seconds to first paint. Mobile
compatible." Unbounded inline growth (sections, SVG, shaders accrete every
generation) silently destroys first paint.

**Checked by:** `check_page_weight` (static, byte-size proxy; true first-paint
timing is prompt-level).

## INV-9 — Communicative text is legible

**Rule:** Text intended to be read can be read against its actual rendered
background. WCAG-grade contrast (>= 4.5:1) for foreground/background pairs.
Decorative text may dissolve; communicative text must communicate.

**Why:** SOUL.md perceptibility gate. Generated palettes repeatedly produced
unreadable text (scoped CSS vars validated against the wrong background). Under
Direction C the mechanical auto-clamp is retired — the agent owns legibility and
a rejecting contrast gate enforces it.

**Checked by:** Runtime gates, not validate-build: the pre-deploy contrast gate
`audit-contrast.js` (local mode, now ALWAYS-ON for regenerations — it REJECTS the
page on critical failure, reverting the working tree; the old auto-clamp is gone)
and `contrast-check.sh` (post-deploy). The dual adversarial craft judge (INV-14)
also weighs legibility. Final judgment of legibility-in-context is prompt-level.

## INV-10 — Deploys go to production branch `main` only

**Rule:** Every `wrangler pages deploy` for this site uses `--branch main`. No
other branch value may appear in `deploy.sh` or `scripts/runner.sh`.

**Why:** Cloudflare Pages' production branch is `main`; any other branch
(including `production`) silently creates a preview URL instead of deploying to
production — the site looks deployed and isn't.

**Checked by:** `check_deploy_branch` (static, over `deploy.sh` and
`scripts/runner.sh`).

## INV-11 — No commercial surface

**Rule:** No ads, no tracking, no forms, no data collection. Statically: no
`<form>` elements, no known tracker scripts (Google Analytics/Tag Manager,
Meta pixel, Hotjar, and similar).

**Why:** SOUL.md constraint: "No commercial content. No ads. No tracking. No
forms. No data collection." The organism is art, not a funnel.

**Checked by:** `check_no_commercial_surface` (static; "no commercial content"
in prose is prompt-level).

## INV-12 — Sound capability present and opt-in

**Rule:** On a page that declares `data-instrument="true"` (INV-5), sound is a
persistent organ: the capability survives epoch death and no generation may
remove it. A page without that declaration carries no sound organ and no audio
loader (amended 2026-09-07, same ruling as INV-5). Wherever sound exists it is
always opt-in — a visitor gesture starts it,
never autoplay — always stoppable, and silent by default; audio code lazy-loads
only on first gesture. Statically: no `autoplay` attribute on `<audio>`/`<video>`
and no script assignment `.autoplay = true`; every inline script block that
constructs an audio source (AudioContext / `new Audio`) also wires at least one
visitor-gesture listener.

**Why:** SOUL.md sound-organ amendment (2026-06-12, Andre-approved): sound has
died twice with its epochs (typography-as-music; the choir/recital interactions
killed through June). It is now a standing instrument like the swarm panel —
but a page that makes noise uninvited is hostile, so opt-in is law, not taste.

**Checked by:** `check_no_autoplay` and `check_audio_behind_gesture` (static
proxies). The gesture-resume substrate is the protected
mobile-interaction-invariants block (INV-5, COMPONENT 2) on instrument pages.
"Capability present" and composing in the register of the living obsession are
prompt-level, and only apply where an instrument is declared.

## INV-13 — The three.js scene is a full instrument, within the perf law

**Rule:** The scene is a full instrument, not a particle dial: geometry,
materials, shaders, lighting, and post-processing are all mutable (surface
enumerated in genome `traits.scene`). The perf law binds every mutation: first
paint under 4 seconds, interaction stays fluid on mobile, and validate-build's
perf gates pass. Scene ambition that fails the gates does not ship.

**Why:** SOUL.md three.js-surface amendment (2026-06-12, Andre-approved):
Fable 5's three.js strength is wasted on SCENE_CONFIG parameter nudges; the
widened surface is granted only behind the gates because wider WebGL freedom
without limits silently destroys first paint and mobile fluidity.

**Checked by:** Panel aliveness by INV-6 (`check_swarm_panel`); the perf
ceiling by INV-8 (`check_page_weight`); shader/JS integrity by INV-7
(`check_inline_scripts`). Judgment of fluidity and scene ambition is
prompt-level (agentic self-verification loop).

## INV-14 — Generated craft clears the dual adversarial judge

**Rule:** Every agentic regeneration's RENDERED screenshot is judged by two
independent adversarial critics from different model families
(`scripts/craft-judge.py`, via the local proxy). The page ships only if BOTH
return not-slop AND clear the craft threshold; either critic flagging slop, a
score below threshold, or a critic that cannot be obtained is a FAILED verdict —
working tree reverted, previous deploy stays live, exactly like a contrast
failure. The maker never grades its own craft (the self-reported `craft_check`
is abolished). The rubric (`scripts/craft-rubric.md`) and the threshold are an
antifragile ratchet: they may only become MORE demanding, never relax.

**Why:** The engine produced default-grade output because craft was self-graded
("a label is not compliance," then trusting the label anyway). Craft is now
externally and adversarially verified — the same law as the screenshot
perceptibility loop. Two uncorrelated critics, not one, because a single judge is
a single blind spot. Paired with it, the Coherence/Novelty fitness axes have
teeth at the same gate: abandoning a live epoch's identity (no declared
transition) is FAILED, not a style choice.

**Checked by:** `craft-judge.py` at the runner verdict gate (runtime,
fail-closed), after `validate-build.py` + `mobile-gate.js` + the contrast gate.
Not a static validate-build check; this invariant is enforced by the runner, and
the rubric content is judged by the generating-class models with fresh eyes.

## INV-15 — Every interaction ships with its affordances

**Rule:** Any interaction you build must be discoverable and reachable, not just
present. Three conditions travel with every interactive piece: (1) a **visible
affordance** — a first-time visitor is told, in your own voice and typographic
system, that the thing responds and roughly how (a quiet hint line, a cursor
change, a hover/focus state — never a modal, tour, or library); (2) **touch
parity** — anything driven by cursor, hover, or keyboard has an equivalent a
finger can reach on a phone (drag for pointer-angle, a tappable control for a
typed word); (3) **reduced-motion respect** — under
`prefers-reduced-motion: reduce`, self-triggered and ambient motion (idle
pulses, looping shaders) is calmed. Keyboard-focusable controls carry a visible
focus outline and, where the element is not natively labelled, an `aria-label`.
A hidden easter egg may stay hidden — but the everyday interactions may not.

**Why:** Gen 229's hero film had five real interactions (cursor drives the
viewing angle, specimen rows retune it, five typed words play it, a triple-click
secret, a 45s idle pulse) and documented none of them; on touch only the
specimen taps were reachable at all. Andre clicked the film expecting a response
and got nothing. The interactions were good; their invisibility was the bug.
Discoverability and reachability are part of the craft, not a later polish pass.

**Checked by:** Prompt-level. Whether an affordance reads as inviting, whether
touch parity is genuine, and whether motion is tastefully calmed are judgments
the generating model and the dual craft judge (INV-14) make with fresh eyes;
no static check can grade them. The structural floor — focusable controls,
`aria-label`s, a `prefers-reduced-motion` branch — is visible in the regenerated
markup and is the maker's responsibility each run.

---

## INV-16 — The live instrument dominates, and its changes reach the visitor

**Rule:** Two conditions travel with the hero instrument every generation.
(1) **Dominance** — the live piece (the film, the scene, whatever the epoch's
instrument is) must *dominate the hero*, not decorate a corner of it: full-bleed
across the hero on both desktop and mobile, occupying the majority of the hero's
visible height, with the title/intro/reading line/affordances sitting compactly
over or beside it and staying legible (a local scrim or opaque text backing is
fair game; shrinking the instrument to a sidebar is not). The overlay's
scroll-fade must stay coherent with the layout. (2) **Perceivable change** — when
a visitor triggers a state change (a retune, a mode switch), the change must be
*perceivable from where the visitor is standing*, not only from a pixel they may
not be looking at. A whole-field acknowledgement — the gen-229 `regimeFlash`
interference sweep is the reference implementation — fires on every regime change
regardless of which surface triggered it (specimen row, tappable word, key), and
is unmissable from the top of the page. Under `prefers-reduced-motion: reduce`
the whole-field event degrades to a quick gentle crossfade — never a strobe.

**Why:** Gen 229 shipped the retune and the film correctly but both failed the
*perception* test. The film tucked into a top-right corner reading as a decorative
wash rather than the subject; Andre reported it occupied too small a share of the
hero. And a retune triggered from a specimen row far down the page changed the
film silently — the acknowledgement was a one-line text pulse a scrolled-away
visitor never saw. Correct state and imperceptible state are the same bug to the
person looking at the page. The instrument is the point of this site; it must
look like the point, and its responses must land where the eye already is.

**Checked by:** Prompt-level. Whether the instrument reads as dominant, whether a
state change genuinely lands from the visitor's vantage, and whether the
reduced-motion degrade is tasteful are judgments the generating model and the dual
craft judge (INV-14) make with fresh eyes. The structural floor — a full-bleed
instrument sized to the majority of the hero, and a whole-field acknowledgement
element (a stable marker token such as `regimeFlash`) fired on every state change
with a `prefers-reduced-motion` branch — is visible in the regenerated markup and
is the maker's responsibility each run.

## INV-17 — Visitor floor: `data-floor` is a reserved attribute

**Rule:** `data-floor` is a reserved attribute. Its three values `name`,
`role`, and `contact` each appear exactly once in the rendered markup (outside
scripts, styles, and comments). The `name` element carries the text
"André Macedo"; the `role` element carries one non-empty line under 90
characters; the `contact` element is an `<a>` whose `href` is
`mailto:me@andremacedo.com` and whose visible text is `me@andremacedo.com`.
Each must be visible in the first viewport with no interaction, at 390x844 and
1280x800, at first paint and at three seconds of page time, unclipped, opacity
1, at least 14px at phone width, and at contrast >= 4.5:1 against the rendered
pixels behind it. In a multi-scene piece, the three floor elements show on the
opening page and on the last scene, and in no scene between them (Andre's order,
2026-12-25): the last scene must pass the same floor checks, and every middle
scene between the opening and the last scene must show none of the three floor
elements.

**Why:** SOUL.md Visitor floor (Andre's ruling, 2026-09-06): the site is a
business surface. The gen-242 page passed every gate and still told a stranger
nothing about who Andre is, what he does, or how to reach him. The gates were
aimed wrong, not missing.

**Checked by:** `check_visitor_floor` (static: presence, uniqueness, text and
href) and `scripts/visitor-floor.js` (runtime, Playwright, both viewports, both
timings, pixel contrast) at the runner's pre-deploy gate, directly after
`mobile-gate.js`. The craft rubric's `stranger_test` axis (INV-14) judges the
same question with fresh eyes.

## INV-18 — Sans-serif only

**Rule:** every font on the page is sans-serif or monospace. No font stack,
CSS custom property, `font` shorthand, SVG `font-family` attribute, script
string or font-service URL may name a serif face (Georgia, Times, Garamond,
Bodoni, Didot, Palatino, Iowan Old Style, Playfair, Fraunces, Lora, any family
whose name carries Serif, Slab, Antiqua or Old Style, and the rest of the list
in `validate-build.py`) or the generic families `serif`, `ui-serif`,
`cursive`, `fantasy` or `fangsong`. Every `font-family` stack whose value is
known ends its fallbacks in `sans-serif`, `monospace`, `system-ui`,
`ui-sans-serif`, `ui-monospace` or `ui-rounded`, so a missing web font never
falls back to the browser's serif default. This binds index.html and every
experiment page left uncommitted in the tree, including one left over from a
failed run: fix or delete it.

**Why:** SOUL.md Sans-serif only (Andre's ruling, 2026-11-26, on live gen
266): stop using serif fonts, and stop looking like a page an AI made by
default. Gen 266 carried Didot and Iowan Old Style display stacks.

**Checked by:** `check_sans_serif_only` in `scripts/validate-build.py`, on
index.html and on each experiment page that differs from git HEAD. The craft
rubric's cardinal failure state "The default AI design" (INV-14) judges the
rendered look, so a serif drawn as an image or the rest of the banned defaults
also fail.

---

## Amendment process

A new invariant enters this file with all three fields (rule, why, checked-by)
and, when statically checkable, a matching enforcement function in
`scripts/validate-build.py` landed in the same commit. If it can only be judged
by the generating model, it is marked "prompt-level" explicitly. Patching the
validator without amending this file — or amending this file without
enforcement — is itself a violation of the contract.

## Amendment log

- 2026-09-07 — INV-5 and INV-12 made conditional on `data-instrument="true"`
  on `<body>`; non-instrument pages must carry none of the mobile scaffold,
  keyboard, or Tone.js. Reason: the production page is a business surface
  without an instrument. INV-6 and INV-17 unchanged.
- 2026-11-26 — INV-18 added: sans-serif only, on index.html and uncommitted
  experiment pages, enforced by `check_sans_serif_only`. Reason: Andre's
  ruling on live gen 266 (SOUL.md, Sans-serif only).
- 2026-11-27 — INV-6 made optional: a page without `#swarmPanel` passes; a
  page with one must still drive it. Reason: Andre's ruling on the directed
  piece (SOUL.md, The form).
- 2026-12-25 — INV-17 updated: the visitor floor shows on the opening page
  (first paint and 3s of page time) and on the last scene, and in no scene
  between them; middle scenes must hide all three floor elements. Reason:
  Andre's order of 2026-12-25 (SOUL.md, The form).
