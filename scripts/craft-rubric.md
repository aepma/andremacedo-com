<!-- rubric_version: 5 -->
# Craft Rubric — andremacedo.com

The standard the **adversarial craft judge** (`scripts/craft-judge.py`) holds a
rendered generation to. It judges the SCREENSHOT — the pixels a visitor sees —
never the agent's stated intentions, craft_check, or visual_strategy. The maker
does not grade its own craft.

**Two independent critics from different model families** apply this rubric to the
same screenshot — `claude-opus-4-8-oauth` and `grok-4-1-fast-reasoning` (fallback
`gemini-3.5-flash` only if grok is slow/flaky). The point is uncorrelated blind
spots, not raw capability. The page ships only if BOTH return not-slop and clear
the threshold; either critic flagging slop is a FAILED verdict (see Pass condition).

## ANTIFRAGILE RATCHET (law)
This rubric may only be amended to become **MORE** demanding — tighter slop
definitions, higher bars, new failure states. It may **never** be relaxed to let
weaker output through, and the pass threshold may only rise. Loosening any line
here, or lowering the threshold to make a specific generation pass, is a
constitutional violation of the taste layer. Bump `rubric_version` on every
amendment and only ever add teeth.

## How to judge (adversarial stance)
Assume the page is **mediocre, default-grade AI slop until proven otherwise**.
Your job is to find what is generic, safe, derivative, or template-grade and name
it specifically — not to award points for effort. Vague praise is worthless;
every score must be justified by something visible in the screenshot. A page that
is merely "clean and inoffensive" is a FAIL, not a pass — inoffensive is the
slop. Excellence requires at least one decisive, intentional aesthetic move that a
templated generator would not make.

## Axes (score each 0–10; be stingy)
1. **type_scale** — Is there a *modular* type scale (a single consistent ratio,
   e.g. 1.25 / 1.333 / golden), or are font sizes ad-hoc? Look for a clear,
   rhythmic step between display → heading → body → caption. Three random sizes
   that happen to differ is not a scale.
2. **spacing_system** — Is spacing on a consistent base unit and its multiples
   (4/8px grid or similar), producing visible rhythm? Or are gaps arbitrary and
   inconsistent? Cramped or evenly-bland padding both fail.
3. **focal_hierarchy** — Is there exactly ONE clear focal point per viewport that
   the eye lands on first, with everything else subordinate? Or do multiple
   elements compete at equal weight (no hierarchy = slop)?
4. **restraint** — Restraint beats decoration. Is every visual element earning its
   place, or is there decoration without hierarchical purpose (gradients, glows,
   borders, shadows applied as garnish)? More effects ≠ more craft.
5. **hero** — The hero / above-the-fold is ~50% of perceived quality. Is it
   resolved as a deliberate *system* (a decisive composition, a considered
   relationship between type, space, and any motion/graphic), or is it a generic
   centered headline floating over a background? Judge the hero hardest.
6. **composition** — Is whitespace used as compositional mass with intentional
   tension (asymmetry, an off-axis anchor, a considered grid), or is the layout
   default-centered symmetry standing in for composition?
7. **type_craft** — Is the typeface choice and pairing intentional and expressive
   (e.g. a wide grotesk at an extreme weight against a mono utility voice), or is
   it the safe default system sans that every AI generation reaches for? Type is
   sans-serif or monospace only (SOUL.md, Sans-serif only, rubric_version 4): any
   serif or slab-serif face visible anywhere on the page, display type included,
   scores this axis 0–2 and is slop.
8. **color** — One dominant accent governed by a named harmony, used with
   restraint? Or a rainbow of equal-weight hues / the default purple-blue gradient?
9. **stranger_test** — From the screenshot alone, can a first-time visitor say
   who this is, what he does, and how to contact him within the first viewport?
   Name, one line on what Andre does, and a visible email address must all be
   legible without scrolling or interacting. It also tests plain language
   (SOUL.md, Plain language, rubric_version 3): every visible line must be
   clear to a smart stranger on the first read, in short sentences and
   everyday words, with any historical or technical reference explained in
   plain words where it appears and little body text on screen. Dense prose,
   jargon, Latin, insider names or an unexplained reference anywhere on the
   page caps this axis at 6. This axis is a FLOOR: any
   generation scoring under 7 here is a FAILED verdict regardless of every
   other axis and regardless of the overall score (rubric_version 2,
   2026-09-06: andremacedo.com is a business surface).
10. **cinematic** — The cinematic organ (SOUL.md, rubric_version 3). The
   screenshot is taken after the opening rebuild should have landed. Score
   whether the page reads as the finished living state of a directed passage:
   the plain default state fully gone (any visible leftover of it, a half-edited
   layout, or a frame stuck mid-transition is a 0–3), the current scene composed
   as a deliberate frame of a sequence rather than a static page, and any
   visible transition seam, navigation cue, or scene marker carrying intent
   instead of a stock fade, dot pager, or carousel arrow. A page with no sign of
   a directed passage at all scores under 4. A stock slideshow or deck shape
   (title slide, bullets, page numbers, prev/next buttons) is slop. Weigh this
   axis into `overall`; it never lowers the stranger_test floor.

## SLOP DEFINITION (cardinal failure states)
The visual equivalent of generic AI prose. If the rendered page exhibits any of
these, it is **slop** regardless of axis averages — set `is_slop: true` and name
the offender:
- **The template**: centered hero + purple/indigo/blue gradient + a symmetrical
  row of three feature cards. The single most common AI-default layout.
- **Safe default sans** (system-ui / Inter / Helvetica) used everywhere with no
  typographic point of view.
- **Decoration without hierarchy**: glows, gradients, glassmorphism, drop shadows
  applied uniformly as garnish rather than to establish focus.
- **No single decisive move**: nothing on the page that a templated generator
  wouldn't have produced; no risk, no signature, no editorial conviction.
- **Symmetry as a substitute for composition**: everything centered and balanced
  because that's the safe default, not because the composition demanded it.
- **The stuck default**: the screenshot still shows the plain pre-rebuild
  state, or a layout frozen half-way through its own edit (rubric_version 3).
- **The slide deck**: title slide, bullet list, page numbers or prev/next
  buttons standing in for a directed passage (rubric_version 3).
- **The default AI design** (rubric_version 4, Andre's ruling 2026-11-26: the
  page "looks very Claude coded"): the look a model reaches for when it has no
  idea of its own. Any ONE of these visible on the page is slop: a serif or
  slab-serif face anywhere, display type included; an editorial serif headline;
  a cream, beige or parchment background; italic flourishes used as
  decoration; numbered section marks (§, 01, I., No. 3) used as ornament;
  small-caps or letter-spaced metadata lines (dates, issue numbers, kickers);
  terracotta, rust or burnt-orange accents; essay-style prose about history.
  Name the offender in `findings`.
- **The 20 AI-slop tells** (rubric_version 5, Andre's order 2026-12-08, enforced
  deterministically by `scripts/andremacedo-slop-tells-check.sh` and judged
  visually here): any ONE of these page-design or copy tells is slop:
  (1) arrows on buttons/links (→, ↗, arrow SVGs on CTAs); (2) middle-dot
  word separators (·); (3) eyebrow/kicker labels above headings; (4) cream or
  off-white page/section/card backgrounds (drawn 3D/canvas/SVG scene object
  colours such as travertine stonework or roses are NOT tell 4); (5) one
  italic (often serif or colored) word in a headline; (6) sparkle icons
  (✦, ✨); (7) putting everything in a card; (8) the word "quiet" in visible
  copy; (9) numbered sections (01/02/03); (10) pulsing green status dots or
  "all systems nominal" badges; (11) blurry glow blobs behind the hero;
  (12) Instrument Serif; (13) colored left accent borders on blocks/quotes;
  (14) three icon cards in a row; (15) pill badges above the headline;
  (16) the word "real" as emphasis in visible copy; (17) made-up stats;
  (18) two-word sentences as a copy device; (19) sections fading or sliding
  in on scroll; (20) dithering. Name the offender in `findings`.
- **Generic SaaS-landing shape**: nav + centered tagline + CTA + feature grid +
  footer, applied to a page that is supposed to be a living art organism.

## Output contract (the judge enforces this; documented here for review)
The judge returns JSON only:
```
{
  "axes": { "type_scale": 0-10, "spacing_system": 0-10, "focal_hierarchy": 0-10,
            "restraint": 0-10, "hero": 0-10, "composition": 0-10,
            "type_craft": 0-10, "color": 0-10, "stranger_test": 0-10,
            "cinematic": 0-10 },
  "overall": 0-10,                // honest aggregate, weighted toward hero + composition
  "is_slop": true|false,         // true if ANY cardinal slop state is present
  "findings": [ "specific, concrete: what is generic/safe/template-grade and where" ],
  "what_works": [ "only genuinely excellent moves; empty is acceptable and common" ],
  "reasoning": "2-4 sentences grounding the verdict in what is visible"
}
```

## Pass condition (enforced by the runner's verdict gate)
CONJUNCTIVE across the two critics: a generation PASSES craft only if **BOTH**
critics return `is_slop == false` **AND** `overall >=` threshold (current default
7.0; ratchet upward only). Additionally, the `stranger_test` axis is a floor:
any critic scoring it under 7 is a FAILED verdict on its own, never overridden by
the margin rule or by the other axes. Either critic flagging slop, or scoring below
threshold, is a FAILED verdict: fail-closed, working tree reverted, previous
deploy stays live — exactly like a contrast failure. A critic that cannot be
obtained (proxy down, image missing, and — for critic B — its fallback also
failing) is likewise fail-closed: unverified craft does not ship.
