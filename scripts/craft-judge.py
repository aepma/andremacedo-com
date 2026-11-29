#!/usr/bin/env python3
"""craft-judge.py — DUAL adversarial craft judge for andremacedo.com (taste layer).

Fresh-eyes verification of CRAFT, the external/adversarial counterpart to the
agent's (untrusted) self-reported craft_check. Two INDEPENDENT critics from
DIFFERENT model families judge the same rendered screenshot(s) against the same
rubric — the point is uncorrelated blind spots, not raw capability:

  Critic A = the claude-opus family
  Critic B = the grok family           (different family, by design)
             fallback to a gemini model ONLY if B is slow/flaky (never
             gemini-2.5-pro, deprecated)

Neither critic's exact model id is pinned in this file. Ids are retired under it
without warning — grok-4-1-fast-reasoning was, and until 2026-09-02 the fallback
silently absorbed that and let a model nobody chose judge the site. Each critic
declares an ordered candidate list and the id is resolved at RUNTIME against the
proxy's live model list. Nothing resolves means the judge fails closed and names
what it looked for.

Combination is fail-closed with a MARGIN RULE: SHIP if BOTH critics return
not-slop AND each clears the base threshold (both_passed), OR if exactly ONE
critic passes and its overall clears the higher --margin (margin_override — a
lone STRONG pass overrides the other critic's slop veto). It FAILS when both
flag slop, when the sole passing critic is below the margin, or when a critic
cannot be scored at all (ERROR is never overridden). A FAILED verdict at the
runner gate reverts the working tree and keeps the previous deploy live,
exactly like a contrast failure.

Both judge the SCREENSHOT — never the agent's stated intentions. Model IDs are
verified against the live proxy (GET /v1/models) on every run, never assumed from
memory and never assumed from this file.

The two critics run CONCURRENTLY: they are independent by construction, and run
serially their budgets summed past any sane wrapper bound. The wall-clock bound a
wrapper must allow is derived here from the live budgets (--print-wall-budget)
and asserted here when the wrapper hands it back (--wall-budget), so the two
numbers can never drift apart again.

Exit codes:  0 = PASS (both critics cleared)
             1 = FAIL (either critic flagged slop or scored below threshold)
             2 = ERROR (a critic could not be obtained, or the wrapper's wall
                 bound is below this judge's worst case — fail-closed at the gate)

Any OTHER exit means this judge never reached emit(): it was killed or it
crashed, and --json-out was never written. epoch_review.py treats that as a run
that produced no verdict and no scores.
"""
import argparse, base64, concurrent.futures, json, math, os, sys, urllib.request

DEFAULT_URL = "http://localhost:4000/v1/chat/completions"

# Everything outside the per-request timeouts: interpreter start, reading and
# base64-encoding two screenshots, proxy connect, JSON parse, writing --json-out.
CRITIC_OVERHEAD_SECONDS = 30.0

# The per-critic budgets, in ONE place, because the wrapper's wall bound is
# derived from them (see wall_budget_seconds) and the two must never drift.
#
# Critic A's budget was 120s. Measured 2026-09-02, judging the known-good fixture
# through the local proxy, claude-opus-4-8-oauth took 152.4s to return: the
# budget had become smaller than the work, so critic A could only ever time out
# and the gate could only ever fail closed. Raised to 240s, which is headroom
# over that measurement rather than a fit to it. Read the latency again before
# tightening this: the failure mode of too-tight is a discarded weekly cycle,
# the failure mode of too-loose is a slower gate.
TIMEOUT_A_DEFAULT = 240.0
TIMEOUT_B_DEFAULT = 90.0        # grok reasoning can be slower; beyond this -> fallback
RETRIES_DEFAULT = 2             # attempts, not extra tries


def proxy_api_key():
    """Bearer key for the local litellm proxy (master-key auth activated
    2026-07-24, quota-governor phase 2). Prefer ~/.telos/.env (canonical,
    current) over the process env, which can carry a stale key."""
    env_file = os.path.expanduser("~/.telos/.env")
    try:
        with open(env_file) as f:
            for line in f:
                line = line.strip()
                if line.startswith("LITELLM_MASTER_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return os.environ.get("LITELLM_MASTER_KEY")
# ── critic wiring ────────────────────────────────────────────────────
# Model ids are NOT stable infrastructure. They are retired under this file
# without warning, and a retired id does not announce itself: the proxy answers
# HTTP 400 "Invalid model name", the judge's fallback catches the exception, and
# a different model quietly judges the site while the record still names the
# configured one.
#
# That is not hypothetical. Measured 2026-09-02 against the live proxy,
# grok-4-1-fast-reasoning — critic B as configured since this file was written —
# no longer exists. Every craft run since had been judged by the gemini fallback,
# and gemini-3.5-flash scores the known-good fixture 6.0 against a 7.0 threshold,
# so the gate could not pass on craft grounds at all. The two-independent-families
# property the judge claims in its own docstring was silently false.
#
# So critic ids are resolved at RUNTIME against the proxy's live model list
# (resolve_critic), never trusted from this file. Each critic declares an ORDERED
# candidate list, most-preferred first, and the first id the proxy actually
# serves wins. When no candidate resolves, the judge fails CLOSED and says which
# ids it looked for — it never substitutes a model nobody chose.
CRITIC_A_CANDIDATES = ("claude-opus-4-8-oauth", "claude-opus-5-oauth",
                       "claude-opus-4-7-oauth", "claude-opus-4-7")
# Critic B must stay a DIFFERENT model family from critic A: the point of the
# second critic is uncorrelated blind spots, not more capability. The retired id
# was a "fast" grok variant, and grok-4.20-fast is its closest live analogue —
# measured 5.8s and 8.0 on the known-good fixture on 2026-09-02, where grok-4.6
# did not answer inside 90s.
CRITIC_B_CANDIDATES = ("grok-4.20-fast", "grok-4.5", "grok-4.3", "grok-4.6")
# Last resort only, when no grok resolves at all: a third family, still not
# critic A's. Never gemini-2.5-pro (deprecated).
CRITIC_B_FALLBACK_CANDIDATES = ("gemini-3.6-flash", "gemini-3.5-flash")

# Kept as the argparse defaults so --critic-a/--critic-b still name one model
# each; the resolver replaces an id that the proxy does not serve.
CRITIC_A = CRITIC_A_CANDIDATES[0]
CRITIC_B = CRITIC_B_CANDIDATES[0]
CRITIC_B_FALLBACK = CRITIC_B_FALLBACK_CANDIDATES[0]

# The model-list GET. It is one small request and it lives inside
# CRITIC_OVERHEAD_SECONDS, so it does not widen the wall budget.
MODEL_LIST_TIMEOUT = 10.0
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RUBRIC = os.path.join(HERE, "craft-rubric.md")
DEFAULT_TONE_RUBRIC = os.path.join(HERE, "tone-rubric.md")
# Andre's order of 2026-11-27: examples replace rules. references/ holds notes and
# screenshots of sites he likes and every version he picked; both critics get them
# as the target. A missing folder is an error, never a silent rubric-only verdict.
DEFAULT_REFERENCES = os.path.join(os.path.dirname(HERE), "references")
MAX_REFERENCE_IMAGES = 4
# 2026-11-28 (Andre's order): with --scenes both critics see every scene of the
# directed piece, at desktop and phone size, and score each one. A critic's
# overall can sit at most SCENE_SLACK above its weakest scene, so one weak later
# scene lowers the score.
# 2026-11-29 (Andre's order, run 20261128T225019Z): a critic that leaves out its
# scene scores, or sends the wrong count or unreadable values, is asked once more
# for them alone, with the same pictures (rescore_scenes). Still missing, its own
# reported overall is the cap: a formatting omission is not a quality failure.
# A scene a critic actually scored low still caps the score.
SCENE_SLACK = 1.0
MIN_SCENE_IMAGES = 2
SCENE_REASK_ATTEMPTS = 1

AXES = ["type_scale", "spacing_system", "focal_hierarchy", "restraint",
        "hero", "composition", "type_craft", "color", "stranger_test"]

# rubric_version 2 (2026-09-06): axis 9, stranger_test, is a FLOOR. Any critic
# scoring it under STRANGER_FLOOR is a FAILED verdict regardless of the other
# axes, the overall, or the margin rule. andremacedo.com is a business surface.
STRANGER_AXIS = "stranger_test"
STRANGER_FLOOR = 7.0

# Optional tenth axis (--tone), scored against scripts/tone-rubric.md. It is used
# to rank candidate epoch openings (epoch_fanout.py) and is reported beside the
# craft scores; it never enters overall and never changes the gate rule.
TONE_AXIS = "tone"

SYSTEM = (
    "You are an adversarial design-engineering critic with fresh eyes and zero "
    "stake in this page. Assume it is mediocre, default-grade AI slop until the "
    "pixels prove otherwise. Your job is to find what is generic, safe, "
    "derivative, or template-grade and name it specifically. You judge ONLY the "
    "rendered screenshot — never any stated intent, caption, or description. "
    "Vague praise is worthless. 'Clean and inoffensive' is itself the slop and "
    "must FAIL. Be stingy: a high score must be earned by a visible, decisive "
    "aesthetic move a templated generator would not make. Output JSON only — no "
    "prose before or after, no code fences."
)


def proxy_models(url=DEFAULT_URL, timeout=MODEL_LIST_TIMEOUT):
    """The set of model ids the proxy serves RIGHT NOW.

    Read at runtime, never assumed from this file: the ids in it are retired
    under us (grok-4-1-fast-reasoning was, before 2026-09-02) and a stale id
    fails as a silent substitution rather than as an error.

    Raises on any failure. The caller fails closed on that: an unreadable model
    list is not permission to guess which critic is live.
    """
    assert timeout > 0, "model-list timeout must be positive"
    endpoint = url.split("/v1/")[0].rstrip("/") + "/v1/models"
    headers = {}
    key = proxy_api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(endpoint, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = json.loads(r.read().decode("utf-8"))
    ids = {m.get("id") for m in (body.get("data") or []) if m.get("id")}
    if not ids:
        raise RuntimeError(f"{endpoint} returned no model ids")
    return ids


def resolve_critic(candidates, available, requested=None):
    """The first candidate the proxy actually serves, or None.

    `requested` is an explicitly passed --critic-* id. An explicit request is
    honoured when it is live, and is otherwise treated as the head of the
    candidate list rather than silently discarded: the operator asked for it, so
    it is tried first, but a dead id never becomes a silent substitution.
    """
    assert candidates, "a critic must declare at least one candidate model"
    ordered = list(candidates)
    if requested:
        ordered = [requested] + [c for c in ordered if c != requested]
    for model in ordered:
        if model in available:
            return model
    return None


def wall_budget_seconds(timeout_a, timeout_b, retries, overhead=CRITIC_OVERHEAD_SECONDS):
    """The wall-clock bound a wrapper must allow this judge, derived from the same
    numbers the judge actually runs on.

    Worst case per critic, with every retry exhausted:

        critic A : retries * timeout_a
                 + timeout_a                      (one scene re-ask)
        critic B : retries * timeout_b            (grok)
                 + retries * timeout_a            (fallback, run at A's budget)
                 + timeout_a                      (the fallback's scene re-ask)

    The scene re-ask (rescore_scenes) is one attempt at the answering critic's
    own budget. A failed grok call never reaches its re-ask, so B's worst path
    is the fallback's.

    The two critics run CONCURRENTLY (see main), so the pair costs max(A, B),
    not their sum, plus `overhead`.

    This function exists because the relationship was previously a hardcoded 240
    in runner.sh against per-critic budgets summing to 660, and on 2026-08-31 it
    killed the weekly run at 240s before the judge reached a verdict. The wrapper
    now reads this number at runtime (--print-wall-budget) and hands it back
    (--wall-budget) so the judge asserts the relationship instead of trusting it.
    """
    assert timeout_a > 0, "critic A budget must be positive"
    assert timeout_b > 0, "critic B budget must be positive"
    assert retries >= 1, "retries is an attempt count and must be at least 1"
    assert overhead >= 0, "overhead must not be negative"
    a_path, b_path = _critic_paths(timeout_a, timeout_b, retries)
    return int(math.ceil(max(a_path, b_path) + overhead))


def _critic_paths(timeout_a, timeout_b, retries):
    reask = SCENE_REASK_ATTEMPTS * timeout_a
    return (retries * timeout_a + reask,
            retries * timeout_b + retries * timeout_a + reask)


def wall_budget_derivation(timeout_a, timeout_b, retries, overhead=CRITIC_OVERHEAD_SECONDS):
    """Human-readable arithmetic behind wall_budget_seconds, for stderr and logs."""
    a_path, b_path = _critic_paths(timeout_a, timeout_b, retries)
    return ("critic A worst case {r}x{ta}s + scene re-ask {ta}s = {a}s; critic B worst "
            "case {r}x{tb}s + fallback {r}x{ta}s + scene re-ask {ta}s = {b}s; critics "
            "run concurrently so the pair costs "
            "max({a}, {b}) = {m}s; + {o}s overhead = {total}s".format(
                r=retries, ta=timeout_a, tb=timeout_b, a=a_path, b=b_path,
                m=max(a_path, b_path), o=overhead,
                total=wall_budget_seconds(timeout_a, timeout_b, retries, overhead)))


def b64_data_url(path):
    with open(path, "rb") as f:
        raw = f.read()
    ext = os.path.splitext(path)[1].lower()
    mime = "image/png" if ext == ".png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def load_references(ref_dir):
    """(notes text, [(label, image path)]) from references/. Raises when the folder
    or its README is missing. Images: the newest pick (desktop, mobile), then the
    liked-site screenshots, at most MAX_REFERENCE_IMAGES."""
    readme = os.path.join(ref_dir, "README.md")
    if not os.path.isfile(readme):
        raise FileNotFoundError(f"references README missing: {readme}")
    notes = []
    for name in sorted(os.listdir(ref_dir)):
        if name.endswith(".md"):
            with open(os.path.join(ref_dir, name), encoding="utf-8") as f:
                notes.append(f"--- {name} ---\n" + f.read().strip())
    images = []
    picks = os.path.join(ref_dir, "picks", "picks.jsonl")
    if os.path.isfile(picks):
        with open(picks, encoding="utf-8") as f:
            rows = [json.loads(l) for l in f if l.strip()]
        if rows:
            last = rows[-1]
            for kind in ("desktop", "mobile"):
                path = os.path.join(ref_dir, "picks", last.get(kind) or "")
                if os.path.isfile(path):
                    images.append((f"Andre's latest pick ({kind})", path))
    for name in sorted(os.listdir(ref_dir)):
        if name.lower().endswith((".jpg", ".jpeg", ".png")):
            images.append((f"liked site {name}", os.path.join(ref_dir, name)))
    return "\n\n".join(notes), images[:MAX_REFERENCE_IMAGES]


def scene_images(scene_dir):
    """[(scene number, kind, path)] from a capture_references.py scenes folder,
    desktop-N.jpg and mobile-N.jpg, in scene order, desktop before phone. Raises
    when the folder holds fewer than MIN_SCENE_IMAGES pictures."""
    found = []
    for name in os.listdir(scene_dir):
        stem, ext = os.path.splitext(name)
        kind, _, num = stem.partition("-")
        if ext.lower() in (".jpg", ".jpeg", ".png") and kind in ("desktop", "mobile") and num.isdigit():
            found.append((int(num), 0 if kind == "desktop" else 1, kind, os.path.join(scene_dir, name)))
    found.sort()
    if len(found) < MIN_SCENE_IMAGES:
        raise ValueError(f"{scene_dir} holds {len(found)} scene pictures, need at least {MIN_SCENE_IMAGES}")
    return [(n, kind, path) for n, _, kind, path in found]


def scene_count(scenes):
    return len({n for n, _, _ in scenes}) if scenes else 0


def build_user_content(rubric, desktop, mobile, tone_rubric=None, references=None, scenes=None):
    tone_text = ""
    if tone_rubric is not None:
        tone_text = (
            "\n\nALSO score the tenth axis `tone` against the TONE RUBRIC below and "
            "report it as axes.tone. `tone` must NOT enter `overall`, which stays the "
            "craft overall over the 9 craft axes.\n\n===== TONE RUBRIC =====\n"
            + tone_rubric + "\n===== END TONE RUBRIC =====")
    parts = [{
        "type": "text",
        "text": (
            "Judge this andremacedo.com generation against the rubric below. "
            "andremacedo.com is Andre Macedo's personal site. Its job: within 10 "
            "seconds a stranger understands who Andre is and what he does, and wants "
            "to contact him. The AI that rebuilds it every week is the twist, not the "
            "subject. It is NOT a SaaS landing page; SaaS-landing shapes are slop "
            "here. Primary "
            "judgment is the DESKTOP render. If a mobile render follows, confirm "
            "the craft holds responsively (do not let mobile alone rescue a weak "
            "desktop).\n\nScore every axis 0-10, be stingy, and set is_slop=true "
            "if ANY cardinal slop state in the rubric is present. Return JSON "
            "EXACTLY matching the output contract — keys: axes (the 9 named axes), "
            "overall (number), is_slop (boolean), findings (array of specific "
            "strings), what_works (array, may be empty), reasoning (string).\n\n"
            "===== RUBRIC =====\n" + rubric + "\n===== END RUBRIC ====="
            + tone_text + "\n\nDESKTOP render follows:"
        ),
    }]
    parts.append({"type": "image_url", "image_url": {"url": b64_data_url(desktop)}})
    if mobile and os.path.isfile(mobile):
        parts.append({"type": "text", "text": "MOBILE render follows:"})
        parts.append({"type": "image_url", "image_url": {"url": b64_data_url(mobile)}})
    if scenes:
        n = scene_count(scenes)
        parts.append({"type": "text", "text": (
            f"\n===== EVERY SCENE ({n} scenes) =====\nThe home page is a directed piece "
            "that plays as a run of scenes. The renders above are only its opening. The "
            "pictures below are every scene, in the order a visitor sees them, each at "
            "desktop and phone size. Score the WHOLE set: the page is only as good as its "
            "weakest scene. Look hard at the later scenes and at the phone pictures: "
            "clipped or cut-off elements, text running off screen, overlapping text and "
            "stray line fragments are craft failures. ALSO return `scene_scores`: a list "
            f"of exactly {n} numbers 0-10, one per scene in order, and `weakest_scene`: "
            "the 1-based number of the weakest scene. Name the weakest scene's flaws in "
            "findings. Your `overall` may be at most "
            f"{SCENE_SLACK:g} above your weakest scene score.")})
        for num, kind, path in scenes:
            parts.append({"type": "text", "text": f"SCENE {num} of {n}, {kind}:"})
            parts.append({"type": "image_url", "image_url": {"url": b64_data_url(path)}})
    if references is not None:
        notes, images = references
        parts.append({"type": "text", "text": (
            "\n===== REFERENCES (the target) =====\nAndre chose these as the target: "
            "sites he likes and the versions he picked. Score every axis against them: "
            "a page below their craft scores lower, whatever the rubric alone would "
            "give. Credit learned technique; a page that copies a reference's code, "
            "text or look outright is slop.\n\n" + notes + "\n===== END REFERENCES =====")})
        for label, path in images:
            parts.append({"type": "text", "text": f"REFERENCE image: {label}"})
            parts.append({"type": "image_url", "image_url": {"url": b64_data_url(path)}})
    return parts


def call_proxy(url, model, system, user_content, timeout, retries, follow=None):
    """One critic call. `follow` appends turns after the first user turn: the
    critic's own first answer and a follow-up question, so a re-ask sends the
    same pictures to the same model."""
    payload = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user_content}] + list(follow or []),
        "temperature": 0.2,
    }).encode("utf-8")
    last = None
    for _ in range(retries):
        try:
            headers = {"Content-Type": "application/json"}
            key = proxy_api_key()
            if key:
                headers["Authorization"] = f"Bearer {key}"
            req = urllib.request.Request(
                url, data=payload, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
            return body["choices"][0]["message"]["content"]
        except Exception as e:  # noqa: BLE001 — proxy/network/parse all fail-closed
            last = e
    raise RuntimeError(f"{model}: proxy call failed after {retries} attempt(s): {last}")


def extract_json(text):
    t = text.strip()
    if t.startswith("```"):
        t = t.split("```", 2)[1]
        if t.lstrip().lower().startswith("json"):
            t = t.lstrip()[4:]
    try:
        return json.loads(t)
    except Exception:
        pass
    start = t.find("{")
    if start < 0:
        raise ValueError("no JSON object in model output")
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                return json.loads(t[start:i + 1])
    raise ValueError("unbalanced JSON in model output")


def scene_scores(v, scenes):
    """The critic's per-scene scores when usable: a list of exactly `scenes`
    finite numbers, each clamped to 0-10. Anything else (missing, the wrong
    count, a value that is not a number) is None: unusable, never a 0."""
    assert scenes > 0, "scene scores need at least one scene"
    raw = v.get("scene_scores") if isinstance(v, dict) else v
    if not isinstance(raw, list) or len(raw) != scenes:
        return None
    out = []
    for x in raw:
        if isinstance(x, bool) or not isinstance(x, (int, float, str)):
            return None
        try:
            f = float(x)
        except ValueError:
            return None
        if not math.isfinite(f):
            return None
        out.append(max(0.0, min(10.0, f)))
    return out


def scene_reask_prompt(scenes):
    assert scenes > 0, "a scene re-ask needs at least one scene"
    return (f"Your answer above has no usable `scene_scores`. Using the same pictures, "
            f"return ONLY a JSON object {{\"scene_scores\": [...]}} with exactly {scenes} "
            "numbers 0-10, one per scene in the order shown. Do not change your other "
            "scores. JSON only, no prose, no code fences.")


def rescore_scenes(v, scenes, ask, critic, candidate, log=None):
    """Make sure a critic's verdict carries usable scene scores before it is
    normalized. Scores present: kept as given. Missing, the wrong count or
    unreadable: `ask(prompt)` asks that same critic once more for the per-scene
    scores only and returns its raw text. Still missing: scene_scores is None, so
    normalize caps with the critic's own reported overall instead of zero, and one
    plain line names the critic and the candidate. Returns a new dict."""
    assert isinstance(v, dict), "rescore_scenes needs a parsed critic answer"
    assert scenes > 0, "rescore_scenes needs at least one scene"
    assert callable(ask), "rescore_scenes needs a way to ask the critic again"
    log = log if log is not None else sys.stderr
    first = scene_scores(v, scenes)
    if first is not None:
        return dict(v, scene_scores=first, scene_scores_source="first_answer")
    why = ""
    second = None
    for _ in range(SCENE_REASK_ATTEMPTS):
        try:
            second = scene_scores(extract_json(ask(scene_reask_prompt(scenes))), scenes)
        except Exception as e:  # noqa: BLE001 — a failed re-ask is still "missing"
            why = f" ({str(e)[:160]})"
        if second is not None:
            return dict(v, scene_scores=second, scene_scores_source="second_ask")
    line = (f"craft-judge: critic {critic} gave no usable scene scores for {candidate}, "
            f"even when asked again{why}; its own overall {v.get('overall')} is the cap")
    print(line, file=log, flush=True)
    # The fan-out discards the judge's stderr; the line also rides in the verdict file.
    return dict(v, scene_scores=None, scene_scores_source="missing", scene_scores_note=line)


def normalize(v, tone=False, scenes=0):
    axes = {a: float(v.get("axes", {}).get(a, 0) or 0) for a in AXES}
    overall = v.get("overall")
    overall = float(overall) if overall is not None else round(sum(axes.values()) / len(axes), 2)
    per_scene = None
    if scenes:
        # Usable scores cap the overall at the weakest scene plus SCENE_SLACK.
        # None (still missing after rescore_scenes) caps with the critic's own
        # reported overall, which is the overall itself.
        per_scene = scene_scores(v, scenes)
        reported = overall
        if per_scene is not None:
            overall = round(min(overall, min(per_scene) + SCENE_SLACK), 2)
    if tone:
        # Added after overall is derived, so a missing overall never averages tone
        # in. A missing tone normalizes to 0: an unscored axis is not a pass.
        axes[TONE_AXIS] = float(v.get("axes", {}).get(TONE_AXIS, 0) or 0)
    return {
        "axes": axes,
        "overall": overall,
        "is_slop": bool(v.get("is_slop", True)),  # default-slop if model omits it
        "findings": [str(x) for x in (v.get("findings") or [])],
        "what_works": [str(x) for x in (v.get("what_works") or [])],
        "reasoning": str(v.get("reasoning", "")),
        **({"scene_scores": per_scene,
            "weakest_scene": per_scene.index(min(per_scene)) + 1 if per_scene else None,
            "scene_scores_source": v.get("scene_scores_source",
                                         "first_answer" if per_scene is not None else "missing"),
            "overall_reported": reported} if scenes else {}),
        **({"scene_scores_note": str(v["scene_scores_note"])} if v.get("scene_scores_note") else {}),
    }


def judge_one(url, model, content, timeout, retries, tone=False, scenes=0,
              critic=None, candidate="this candidate", call=None):
    """Run a single critic; returns a normalized verdict or raises. With scenes,
    a missing scene score list is asked for once more (rescore_scenes)."""
    call = call or call_proxy
    first_text = call(url, model, SYSTEM, content, timeout, retries)
    v = extract_json(first_text)
    if scenes:
        def ask(prompt):
            follow = [{"role": "assistant", "content": first_text},
                      {"role": "user", "content": [{"type": "text", "text": prompt}]}]
            return call(url, model, SYSTEM, content, timeout, SCENE_REASK_ATTEMPTS, follow=follow)
        v = rescore_scenes(v, scenes, ask, f"{critic or model} ({model})" if critic else model, candidate)
    return normalize(v, tone=tone, scenes=scenes)


def combined_score(v):
    """Per-critic craft+tone score used to rank fan-out candidates: the mean of
    the craft overall and the tone axis. Asserts tone was requested and scored."""
    assert TONE_AXIS in v["axes"], "combined score needs a --tone verdict"
    return round((float(v["overall"]) + float(v["axes"][TONE_AXIS])) / 2.0, 3)


def stranger_floor_failed(v):
    """True iff this critic scored the stranger_test axis under STRANGER_FLOOR.

    A missing axis normalizes to 0 and therefore fails: a critic that did not
    score the floor did not verify it (fail-closed)."""
    return float(v["axes"].get(STRANGER_AXIS, 0) or 0) < STRANGER_FLOOR


def critic_passed(v, threshold):
    """A critic passes iff it did NOT flag slop AND cleared the base threshold
    AND did not score the stranger_test axis under its floor."""
    return (not v["is_slop"]) and v["overall"] >= threshold and not stranger_floor_failed(v)


def decide_gate(a, b, threshold, margin):
    """Pure, testable combination rule (the 'margin rule').

    a / b are normalized critic verdicts, or None if a critic could not be
    obtained. Returns a dict: {passed, gate_rule[, override_label, override_overall]}.

      - both_passed    : both critics pass (unchanged happy path)      -> SHIP
      - margin_override: exactly one critic passed AND its overall is   -> SHIP
                         at/above the margin (a lone STRONG pass beats
                         the other critic's slop veto)
      - stranger_floor : EITHER critic scored stranger_test < 7        -> FAIL
                         (absolute; never overridden by the margin)
      - failed         : anything else                                 -> FAIL

    Fail-closed: if EITHER critic is unobtainable (None), the gate fails and is
    NEVER overridden by the other critic's pass — an ERROR is not a veto that a
    margin can beat, it is an inability to verify craft at all.
    """
    if a is None or b is None:
        return {"passed": False, "gate_rule": "failed"}
    if stranger_floor_failed(a) or stranger_floor_failed(b):
        # The visitor floor is absolute: no margin override, no other axis rescues it.
        return {"passed": False, "gate_rule": "stranger_floor"}
    a_pass = critic_passed(a, threshold)
    b_pass = critic_passed(b, threshold)
    if a_pass and b_pass:
        return {"passed": True, "gate_rule": "both_passed"}
    if a_pass ^ b_pass:  # exactly one passed
        label, v = ("A", a) if a_pass else ("B", b)
        if v["overall"] >= margin:
            return {"passed": True, "gate_rule": "margin_override",
                    "override_label": label, "override_overall": v["overall"]}
    return {"passed": False, "gate_rule": "failed"}


def build_parser():
    """The judge's CLI contract, built where a test can inspect it."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--desktop")
    ap.add_argument("--mobile")
    ap.add_argument("--rubric", default=DEFAULT_RUBRIC)
    ap.add_argument("--url", default=DEFAULT_URL)
    # Default None, not the candidate head: it is the only way to tell an
    # OPERATOR'S explicit choice from the shipped default. An explicit id that
    # the proxy does not serve is refused outright — quietly judging with a
    # different model than the one asked for is the exact defect this resolution
    # exists to remove, and it does not become acceptable just because a human
    # typed the dead id.
    ap.add_argument("--critic-a", default=None,
                    help=f"override critic A; default resolves {CRITIC_A_CANDIDATES}")
    ap.add_argument("--critic-b", default=None,
                    help=f"override critic B; default resolves {CRITIC_B_CANDIDATES}")
    ap.add_argument("--critic-b-fallback", default=None,
                    help="override critic B's fallback; default resolves "
                         f"{CRITIC_B_FALLBACK_CANDIDATES}")
    ap.add_argument("--threshold", type=float, default=7.0)
    ap.add_argument("--margin", type=float, default=7.3,
                    help="a lone passing critic must clear this (> threshold) to "
                         "override the other critic's slop veto and ship")
    ap.add_argument("--timeout-a", type=float, default=TIMEOUT_A_DEFAULT)
    ap.add_argument("--timeout-b", type=float, default=TIMEOUT_B_DEFAULT)
    ap.add_argument("--retries", type=int, default=RETRIES_DEFAULT)
    ap.add_argument("--wall-budget", type=float, default=None,
                    help="the wrapper's wall-clock bound in seconds; the judge "
                         "refuses to start if it is below its own worst case")
    ap.add_argument("--print-wall-budget", action="store_true",
                    help="print the required wall bound (integer seconds) to "
                         "stdout, the arithmetic to stderr, and exit")
    ap.add_argument("--scenes", default=None,
                    help="folder of scene pictures (desktop-N.jpg, mobile-N.jpg): every scene is judged")
    ap.add_argument("--json-out")
    ap.add_argument("--candidate", default=None,
                    help="the candidate's name in log lines; default from --json-out "
                         "(judge-cand2.json reads as cand2)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--tone", action="store_true",
                    help="also score the tone axis (see --tone-rubric); reported per "
                         "critic with a craft+tone combined score, gate rule unchanged")
    ap.add_argument("--tone-rubric", default=DEFAULT_TONE_RUBRIC)
    ap.add_argument("--references", default=DEFAULT_REFERENCES,
                    help="references folder sent to both critics as the target")
    return ap


def candidate_label(args):
    """The candidate named in log lines: --candidate, else the --json-out file
    name without its judge- prefix, else the desktop picture's folder."""
    if args.candidate:
        return args.candidate
    if args.json_out:
        stem = os.path.splitext(os.path.basename(args.json_out))[0]
        return stem[len("judge-"):] if stem.startswith("judge-") and len(stem) > 6 else stem
    return os.path.basename(os.path.dirname(os.path.abspath(args.desktop or "."))) or "this candidate"


def main():
    ap = build_parser()
    args = ap.parse_args()

    # The wrapper bound and the per-critic budgets are reconciled HERE, from the
    # live arguments, so the relationship survives anyone editing either number.
    required_wall = wall_budget_seconds(args.timeout_a, args.timeout_b, args.retries)
    if args.print_wall_budget:
        print(required_wall)
        print(wall_budget_derivation(args.timeout_a, args.timeout_b, args.retries),
              file=sys.stderr)
        sys.exit(0)

    def emit(verdict, code):
        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8") as f:
                json.dump(verdict, f, indent=2, ensure_ascii=False)
        if not args.quiet:
            print(json.dumps(verdict, indent=2, ensure_ascii=False))
        sys.exit(code)

    # Fail closed BEFORE spending a critic call: a bound below the worst case
    # means a run where both critics answer inside their own budgets can still be
    # killed, which is how a passing weekly generation was discarded on
    # 2026-08-31. Refusing to start reverts and skips the deploy, which is the
    # same outcome as the kill, but it says why.
    if args.wall_budget is not None and args.wall_budget < required_wall:
        emit({"verdict": "ERROR", "is_slop": True,
              "error": (f"wrapper wall budget {args.wall_budget:g}s is below this "
                        f"judge's worst case {required_wall}s — "
                        + wall_budget_derivation(args.timeout_a, args.timeout_b,
                                                 args.retries))}, 2)

    if not args.desktop:
        emit({"verdict": "ERROR", "is_slop": True,
              "error": "--desktop is required for every path that judges a render"}, 2)
    if not os.path.isfile(args.desktop):
        emit({"verdict": "ERROR", "is_slop": True, "error": f"desktop screenshot missing: {args.desktop}"}, 2)
    try:
        rubric = open(args.rubric, encoding="utf-8").read()
    except Exception as e:
        emit({"verdict": "ERROR", "is_slop": True, "error": f"rubric unreadable: {e}"}, 2)
    tone_rubric = None
    if args.tone:
        try:
            tone_rubric = open(args.tone_rubric, encoding="utf-8").read()
        except Exception as e:
            emit({"verdict": "ERROR", "is_slop": True,
                  "error": f"tone rubric unreadable: {e}"}, 2)

    try:
        references = load_references(args.references)
    except (OSError, ValueError) as e:
        emit({"verdict": "ERROR", "is_slop": True, "error": f"references unreadable: {e}"}, 2)
    scenes = None
    if args.scenes is not None:
        try:
            scenes = scene_images(args.scenes)
        except (OSError, ValueError) as e:
            emit({"verdict": "ERROR", "is_slop": True, "error": f"scene pictures unreadable: {e}"}, 2)
    n_scenes = scene_count(scenes)
    candidate = candidate_label(args)
    content = build_user_content(rubric, args.desktop, args.mobile, tone_rubric, references, scenes)

    # Resolve every critic against the proxy's LIVE model list before spending a
    # single call. A retired id used to surface as an exception inside the critic
    # worker, where critic B's fallback swallowed it and quietly substituted
    # another model for the rest of the run; critic A had no fallback and simply
    # burned its whole budget failing. Resolving up front makes a dead id a named,
    # immediate, fail-closed error instead.
    try:
        available = proxy_models(args.url)
    except Exception as e:  # noqa: BLE001 — an unreadable model list is fail-closed
        emit({"verdict": "ERROR", "is_slop": True,
              "error": f"could not read the proxy's model list: {e}"}, 2)

    # An explicitly requested id must exist. No fall-through, no substitution.
    for flag, requested in (("--critic-a", args.critic_a),
                            ("--critic-b", args.critic_b),
                            ("--critic-b-fallback", args.critic_b_fallback)):
        if requested and requested not in available:
            emit({"verdict": "ERROR", "is_slop": True,
                  "error": (f"{flag} {requested} is not served by the proxy; "
                            "refusing to substitute a model that was not asked for")}, 2)

    critic_a_model = resolve_critic(CRITIC_A_CANDIDATES, available, args.critic_a)
    if critic_a_model is None:
        emit({"verdict": "ERROR", "is_slop": True,
              "error": ("critic A unobtainable: none of its candidate models are "
                        "served by the proxy — looked for "
                        + ", ".join(CRITIC_A_CANDIDATES))}, 2)
    critic_b_model = resolve_critic(CRITIC_B_CANDIDATES, available, args.critic_b)
    critic_b_fallback_model = resolve_critic(CRITIC_B_FALLBACK_CANDIDATES, available,
                                             args.critic_b_fallback)
    if critic_b_model is None and critic_b_fallback_model is None:
        emit({"verdict": "ERROR", "is_slop": True,
              "error": ("critic B unobtainable: neither its candidates nor its "
                        "fallbacks are served by the proxy — looked for "
                        + ", ".join(dict.fromkeys(list(CRITIC_B_CANDIDATES)
                                                  + list(CRITIC_B_FALLBACK_CANDIDATES))))}, 2)
    critic_b_degraded = None
    if critic_b_model is None:
        # No grok family member is live. The fallback still judges, but this is a
        # degraded configuration, not the designed one, and it is recorded as such
        # rather than passing for the model the config names.
        critic_b_degraded = ("no candidate in critic B's designed family is served "
                             "by the proxy (" + ", ".join(CRITIC_B_CANDIDATES)
                             + "); judged by the fallback " + critic_b_fallback_model)
        critic_b_model = critic_b_fallback_model
        critic_b_fallback_model = None
    # Two critics from the SAME model are one critic with extra steps; the whole
    # design is uncorrelated blind spots.
    if critic_b_model == critic_a_model:
        emit({"verdict": "ERROR", "is_slop": True,
              "error": (f"critic A and critic B both resolved to {critic_a_model}; "
                        "two critics from one model cannot be independent")}, 2)
    args.critic_a = critic_a_model
    args.critic_b = critic_b_model
    args.critic_b_fallback = critic_b_fallback_model
    if not args.quiet:
        print(f"critics resolved: A={args.critic_a} B={args.critic_b} "
              f"fallback={args.critic_b_fallback}", file=sys.stderr)

    # The two critics are INDEPENDENT — that is the whole point of using two
    # model families — so they run concurrently. Serially their budgets summed to
    # 660s worst case against a 240s wrapper bound; concurrently the pair costs
    # the slower path, which is what wall_budget_seconds() bounds. Both calls are
    # blocking socket I/O, so threads are the right shape here.

    # Critic A — no fallback; if it cannot be obtained, we cannot verify craft.
    def run_critic_a():
        return judge_one(args.url, args.critic_a, content, args.timeout_a, args.retries,
                         tone=args.tone, scenes=n_scenes, critic="A", candidate=candidate)

    # Critic B — grok; fall back to another family ONLY if grok is slow/flaky.
    # The fallback runs INSIDE this worker so the pair stays bounded by one path.
    # Both ids were resolved against the live model list above, so reaching the
    # fallback now means the model was there and did not answer — a real
    # flakiness signal — rather than an id that never existed.
    def run_critic_b():
        try:
            v = judge_one(args.url, args.critic_b, content, args.timeout_b, args.retries,
                          tone=args.tone, scenes=n_scenes, critic="B", candidate=candidate)
            return v, args.critic_b, None
        except Exception as e_b:  # noqa: BLE001
            if not args.critic_b_fallback:
                raise RuntimeError(f"{args.critic_b} -> {e_b}; "
                                   "no live fallback model to try") from e_b
            try:
                v = judge_one(args.url, args.critic_b_fallback, content,
                              args.timeout_a, args.retries, tone=args.tone, scenes=n_scenes,
                              critic="B", candidate=candidate)
                return v, args.critic_b_fallback, f"{args.critic_b} ({e_b})"
            except Exception as e_fb:  # noqa: BLE001
                raise RuntimeError(
                    f"{args.critic_b} -> {e_b}; "
                    f"fallback {args.critic_b_fallback} -> {e_fb}") from e_fb

    a = b = None
    a_error = b_error = None
    b_model, b_fell_back_from = None, None
    with concurrent.futures.ThreadPoolExecutor(max_workers=2,
                                               thread_name_prefix="critic") as pool:
        future_a = pool.submit(run_critic_a)
        future_b = pool.submit(run_critic_b)
        try:
            a = future_a.result()
        except Exception as exc:  # noqa: BLE001
            a_error = exc
        try:
            b, b_model, b_fell_back_from = future_b.result()
        except Exception as exc:  # noqa: BLE001
            b_error = exc

    # Emitted only after the pool has closed, so no critic thread outlives the
    # process. ERROR is fail-closed and is never overridden by the other critic.
    a_model = args.critic_a
    if a_error is not None:
        emit({"verdict": "ERROR", "is_slop": True,
              "error": f"critic A ({args.critic_a}) unobtainable: {a_error}"}, 2)
    if b_error is not None:
        emit({"verdict": "ERROR", "is_slop": True,
              "error": f"critic B unobtainable: {b_error}"}, 2)

    a_pass, b_pass = critic_passed(a, args.threshold), critic_passed(b, args.threshold)
    # MARGIN RULE: ship if BOTH clear, OR exactly one clears at/above --margin.
    decision = decide_gate(a, b, args.threshold, args.margin)
    passed = decision["passed"]
    gate_rule = decision["gate_rule"]

    def fail_desc(label, model, v):
        if stranger_floor_failed(v):
            why = "stranger_test {}<{} (visitor floor)".format(
                v["axes"].get(STRANGER_AXIS), STRANGER_FLOOR)
        elif v["is_slop"]:
            why = "slop"
        else:
            why = "{}<{}".format(v["overall"], args.threshold)
        return "{}/{}({})".format(label, model, why)

    failers = []
    if not a_pass:
        failers.append(fail_desc("A", a_model, a))
    if not b_pass:
        failers.append(fail_desc("B", b_model, b))

    if gate_rule == "both_passed":
        reason = "both critics cleared"
    elif gate_rule == "margin_override":
        ov_label = decision["override_label"]
        ov_model = a_model if ov_label == "A" else b_model
        reason = ("margin override: critic {}/{} overall {} >= margin {} ships "
                  "despite the other critic's veto ({})".format(
                      ov_label, ov_model, decision["override_overall"],
                      args.margin, ", ".join(failers)))
    elif gate_rule == "stranger_floor":
        reason = "visitor floor failed: " + ", ".join(failers)
    else:
        reason = "failed: " + ", ".join(failers)

    verdict = {
        "verdict": "PASS" if passed else "SLOP",
        "gate_rule": gate_rule,
        "is_slop": a["is_slop"] or b["is_slop"],
        "threshold": args.threshold,
        "margin": args.margin,
        "overall_min": min(a["overall"], b["overall"]),
        "reason": reason,
        "critics": {
            "A": {"model": a_model, "passed": a_pass, **a},
            "B": {"model": b_model, "fell_back_from": b_fell_back_from,
                  "passed": b_pass, **b},
        },
    }
    if args.tone:
        # Ranking inputs for epoch_fanout.py. Reported only; the gate above is
        # decided exactly as without --tone.
        for label, v in (("A", a), ("B", b)):
            verdict["critics"][label]["combined"] = combined_score(v)
        verdict["tone_axis"] = True
        verdict["combined_min"] = min(verdict["critics"]["A"]["combined"],
                                      verdict["critics"]["B"]["combined"])
    if n_scenes:
        verdict["scenes_judged"] = n_scenes
    if critic_b_degraded:
        # A verdict reached without the designed second family is still a verdict,
        # but it must never read as the designed configuration having passed.
        verdict["critic_b_degraded"] = critic_b_degraded
    if gate_rule == "margin_override":
        # Audit trail: make it obvious to a human why a slop-flagged page shipped.
        verdict["margin_override"] = {
            "critic": decision["override_label"],
            "model": a_model if decision["override_label"] == "A" else b_model,
            "overall": decision["override_overall"],
            "margin": args.margin,
        }
    emit(verdict, 0 if passed else 1)


if __name__ == "__main__":
    main()
