#!/usr/bin/env python3
"""site_pick.py: Andre picks the weekly andremacedo.com version (order 2026-11-27).

Why this exists: the site had no taste signal from Andre. The feedback ledger
was dark from 2026-09-16 and the engine read silence as approval, so every epoch
threw the last design away on its own judgement. Andre's order of 2026-11-27:
every weekly run builds three clearly different candidates, he sees them and
picks one or none, and only a picked candidate goes live.

The flow, end to end:
  1. epoch_fanout.py builds and gates the candidates, then calls offer(): each
     passing candidate's changed files, screenshots and result event are kept
     under PICKS/<run>/, one contact sheet (desktop and mobile of each) is
     rendered, and ONE Telegram photo goes to Andre through the shared outbound
     gate (scripts/lib/telegram-send.sh, kind requested, request ref
     andre-2026-11-27-site-picks). The pick buttons are attached to that same
     message by a markup edit, so it stays one message. Never a reminder.
  2. A button tap reaches the command bridge as "/sitepick RUN CHOICE" and the
     plug-in bridges/command-bridge/commands.d/sitepick runs `tap`. A pick is
     recorded once, its screenshots join references/picks/, and one site run is
     queued through the Creative run queue (agents_run.start_site_run). "None"
     records the answer and changes nothing.
  3. The queued run is runner.sh --weekly. Its fan-out step calls `install`
     first: a picked, uninstalled candidate is copied into the site and its
     result event is written for the runner, whose every gate then runs on it
     before the deploy. The next run evolves from that page.
  4. The daily pulse calls `daily`: an offer older than OFFER_HOURS with no
     answer expires (its buttons are removed, nothing deploys). The first pick
     run, and a pick that could not be queued at tap time, are queued by a
     detached `queue-when-idle` waiter once the daily runner has exited: the
     run queue and its launcher refuse a run while any runner.sh is alive.

Every scene (Andre's order of 2026-11-28). Each option arrives as its own photo:
one contact sheet of every scene of that version, desktop scenes on top and phone
scenes below, with its own Pick button; the last photo also carries None. The
same one-tap pick, now on the message that shows the version. A run asked for
with a direction (`run --direction TEXT`, or the direction field of a site-run
request) quotes it at the top of the first photo. A direction run closes any
offer still open (supersede): Andre has asked for a new rebuild.

Statuses: offered, held (the gate did not deliver it), picked, declined,
expired, installing, installed, failed.

A pick survives the deploy-cycle gates (proposal andremacedo-pick-survives-gate,
2026-11-30). `install` leaves the offer installing, not installed. The runner
calls `settle --outcome deployed` only after the deploy ran; any other way out of
that run (a gate revert, a crash) calls `settle --outcome reverted --reason R`
from its exit trap. A revert puts the pick's files back, returns the offer to
picked with the failure recorded so the next run retries it, and sends Andre one
Telegram line. After MAX_INSTALL_ATTEMPTS failed attempts the offer reads failed
A pick survives later live edits (proposal site-pick-install-keeps-later-edits,
2026-12-02). When a candidate is built, its baseline copies of installable files
are kept alongside the baseline hashes. At install, any changed file whose live
copy still equals its baseline is copied as before; if the live copy differs, a
three-way merge (base = baseline, ours = candidate, theirs = live) runs via
`git merge-file`. A clean merge installs the merged file; a conflict installs
nothing, keeps the pick waiting (`picked`), records the reason, and sends Andre
one plain line through `telegram_line`. Rollback via `install-backup` is unchanged.

Exit codes: 0 ok; 3 nothing to install; 4 merge conflict with later live edit;
64 usage; 70 a failed invariant. Python 3.9+. Loads no secrets: Telegram sends
go through telegram-send.sh, which resolves its own token.
"""
import argparse, fcntl, hashlib, json, os, shutil, subprocess, sys, time
from datetime import datetime, timezone

SITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TELOS = os.path.join(os.path.expanduser("~"), ".telos")
PICKS = os.environ.get("ANDREMACEDO_PICKS_ROOT") or os.path.join(TELOS, "state", "andremacedo-picks")
OWNER_CHAT = "2040883772"
OFFER_HOURS = 48
PRODUCER = "telegram-gate:andremacedo-site-picks"
REQUEST_REF = "andre-2026-11-27-site-picks"
# Test seam only: the fixture test points this at a recording stub. Every real
# send still goes through the shared outbound primitive and its gate.
TG_SEND = os.environ.get("ANDREMACEDO_TG_SEND") or os.path.join(TELOS, "scripts", "lib", "telegram-send.sh")
SHEET_RENDER = os.path.join(SITE, "scripts", "screenshot-file.sh")
REQUIRED = ("index.html", os.path.join("state", "generation-meta.json"))
METADATA_FILES = (os.path.join("state", "generation-meta.json"),)
NO_INSTALL = 3
CONFLICT = 4
CONFLICT_LINE = "Your picked version clashes with a later edit; nothing changed."
IDLE_WAIT_S = 3 * 3600
IDLE_POLL_S = 30
MAX_INSTALL_ATTEMPTS = 3
STALE_INSTALL_S = 6 * 3600


class PickError(Exception):
    pass


def check(cond, msg):
    if not cond:
        raise PickError(msg)


def iso(ts=None):
    return datetime.fromtimestamp(time.time() if ts is None else ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log(msg):
    print(f"[site-pick {iso()}] {msg}", flush=True)


def offer_dir(run_id):
    check(run_id.replace("-", "").replace("T", "").replace("Z", "").isdigit(), f"bad run id {run_id!r}")
    return os.path.join(PICKS, run_id)


def read_offer(run_id):
    path = os.path.join(offer_dir(run_id), "offer.json")
    with open(path, encoding="utf-8") as f:
        offer = json.load(f)
    check(offer.get("run_id") == run_id, f"offer {run_id} names another run")
    return offer


def write_offer(offer):
    path = os.path.join(offer_dir(offer["run_id"]), "offer.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(offer, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def offers():
    try:
        names = sorted(os.listdir(PICKS))
    except FileNotFoundError:
        return []
    out = []
    for n in names:
        if os.path.isfile(os.path.join(PICKS, n, "offer.json")):
            out.append(read_offer(n))
    return out


class locked:
    """One writer at a time across the bridge plug-in, the runner and the daily pulse."""
    def __enter__(self):
        os.makedirs(PICKS, exist_ok=True)
        self.fh = open(os.path.join(PICKS, ".lock"), "w")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def open_offer(now=None):
    """The offer still waiting for Andre's answer, or None. While one is open no
    new candidates are built: one message per run, never a second one on top."""
    now = time.time() if now is None else now
    for o in reversed(offers()):
        if o["status"] == "offered" and now < o["expires_at_s"]:
            return o
    return None


# ── 1. offer ─────────────────────────────────────────────────────────
def file_hash(path):
    """Hash one file or symlink the same way epoch_fanout.tree_hashes does."""
    if os.path.islink(path):
        return "link:" + os.readlink(path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def keep_candidate(site, run_id, c):
    """Copy what one passing candidate changed (inside the install scope) and its
    build-time baseline copies into the offer, so its scratch tree can be deleted.
    Returns its offer entry."""
    cdir = os.path.join(offer_dir(run_id), f"cand{c['slot']}")
    files = os.path.join(cdir, "files")
    bdir = os.path.join(cdir, "baseline")
    os.makedirs(files)
    os.makedirs(bdir)
    changes, deleted, baseline_kept = [], [], {}
    base_src_root = c.get("baseline_dir")
    for rel in sorted(set(c["baseline"]) | set(c["now"])):
        if c["baseline"].get(rel) == c["now"].get(rel):
            continue
        if rel in c["baseline"]:
            src = os.path.join(base_src_root, rel) if base_src_root else os.path.join(site, rel)
            check(os.path.lexists(src), f"candidate {c['slot']} baseline file missing: {rel}")
            check(file_hash(src) == c["baseline"][rel],
                  f"candidate {c['slot']} baseline hash mismatch for {rel}")
            bdst = os.path.join(bdir, rel)
            os.makedirs(os.path.dirname(bdst), exist_ok=True)
            shutil.copy2(src, bdst, follow_symlinks=False)
            baseline_kept[rel] = c["baseline"][rel]
        if rel in c["now"]:
            dst = os.path.join(files, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(c["tree"], rel), dst, follow_symlinks=False)
            changes.append(rel)
        else:
            deleted.append(rel)
    for rel in REQUIRED:
        check(rel in changes, f"candidate {c['slot']} did not write {rel}")
    for kind, src in zip(("desktop", "mobile"), c["shots"]):
        shutil.copy2(src, os.path.join(cdir, f"{kind}.jpg"))
    scenes = list(c["shots"][2]) if len(c["shots"]) > 2 else []
    check(scenes, f"candidate {c['slot']} has no scene pictures")
    os.makedirs(os.path.join(cdir, "scenes"))
    for src in scenes:
        shutil.copy2(src, os.path.join(cdir, "scenes", os.path.basename(src)))
    with open(os.path.join(cdir, "result.json"), "w", encoding="utf-8") as f:
        json.dump(c["result_event"], f)
    scores = c.get("scores") or {}
    return {"slot": c["slot"], "topic": c.get("topic"), "visual_strategy": c.get("visual_strategy"),
            "summary": c.get("summary"), "changes": changes, "deleted": deleted,
            "baseline": baseline_kept,
            "craft_min": scores.get("craft_min"), "scenes": sorted(os.path.basename(p) for p in scenes)}


def scene_names(entry, kind):
    """The candidate's scene pictures of one kind, in scene order."""
    names = [n for n in entry.get("scenes") or [] if n.startswith(kind + "-")]
    return sorted(names, key=lambda n: int(n.rsplit("-", 1)[1].split(".")[0]))


def sheet_html(offer, i):
    """One option's contact sheet: every desktop scene on top, every phone scene below."""
    c = offer["candidates"][i - 1]
    d = f"cand{c['slot']}/scenes"
    desk = "".join(f'<figure><img src="{d}/{n}"><figcaption>Scene {k}</figcaption></figure>'
                   for k, n in enumerate(scene_names(c, "desktop"), start=1))
    mob = "".join(f'<figure class=m><img src="{d}/{n}"><figcaption>{k}</figcaption></figure>'
                  for k, n in enumerate(scene_names(c, "mobile"), start=1))
    return ("<!doctype html><meta charset=utf-8><style>"
            "body{margin:0;background:#111;font:600 28px/1 Helvetica,Arial,sans-serif;color:#fff;padding:24px}"
            "h1{margin:0 0 20px;font-size:56px}.g{display:grid;gap:16px;margin-bottom:28px}"
            ".d{grid-template-columns:repeat(3,1fr)}.p{grid-template-columns:repeat(6,1fr)}"
            "figure{margin:0}img{width:100%;display:block;border-radius:6px}"
            "figcaption{margin-top:6px;font-size:22px;color:#bbb}"
            f"</style><h1>Version {i}</h1><div class='g d'>{desk}</div><div class='g p'>{mob}</div>")


def render_sheet(offer, i):
    od = offer_dir(offer["run_id"])
    html = os.path.join(od, f"sheet-{i}.html")
    with open(html, "w", encoding="utf-8") as f:
        f.write(sheet_html(offer, i))
    out = os.path.join(od, f"sheet-{i}.jpg")
    cp = subprocess.run(["bash", SHEET_RENDER, html, out], capture_output=True, text=True, timeout=180)
    check(cp.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 0,
          f"contact sheet {i} render failed (exit {cp.returncode}): {cp.stderr.strip()[-200:]}")
    return out


def caption(offer, i):
    """The words under option i's photo. The first carries the heading, the last the close."""
    n = len(offer["candidates"])
    c = offer["candidates"][i - 1]
    lines = []
    if i == 1:
        head = ("Three new versions of andremacedo.com are ready." if n == 3 else
                f"{n} new version{'s' if n != 1 else ''} of andremacedo.com passed the checks.")
        if offer.get("direction"):
            head += f" They follow your direction: \u201c{offer['direction'][:200]}\u201d"
        lines += [head, "Each version comes as one picture: every scene on a computer on top, "
                  "every scene on a phone below.", ""]
    lines.append(f"Version {i}: {(c.get('summary') or c.get('topic') or 'untitled')[:300]}")
    if i == n:
        lines += ["", "Tap Pick under the version you want live, or None to keep today's page. "
                  f"Nothing changes without your pick. This stays open for {OFFER_HOURS} hours."]
    return "\n".join(lines)[:1020]


def markup(offer, i):
    row = [{"text": f"Pick {i}", "callback_data": f"/sitepick {offer['run_id']} {i}"}]
    if i == len(offer["candidates"]):
        row.append({"text": "None", "callback_data": f"/sitepick {offer['run_id']} none"})
    for b in row:
        check(len(b["callback_data"].encode()) <= 64, "callback data too long")
    return {"inline_keyboard": [row]}


def tg_json(stdout):
    for line in reversed(stdout.splitlines()):
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if isinstance(o, dict):
            return o
    return {}


def telegram_photo(offer, sheet, text, i):
    env = dict(os.environ, TG_INTERVENTION_PRODUCER=PRODUCER, TG_INTERVENTION_KIND="requested",
               TG_INTERVENTION_REQUEST_REF=REQUEST_REF,
               TG_INTERVENTION_SUBJECT=f"andremacedo-site-pick-{offer['run_id'].lower()}-v{i}",
               TG_INTERVENTION_EVIDENCE=os.path.join(offer_dir(offer["run_id"]), "offer.json"),
               TELEGRAM_SEND_HISTORY_TEXT=text)
    cp = subprocess.run(["/bin/bash", TG_SEND, "file", "sendPhoto", OWNER_CHAT, "photo", sheet,
                         text], capture_output=True, text=True, timeout=120, env=env)
    resp = tg_json(cp.stdout)
    if resp.get("ok") is True:
        return {"status": "offered", "message_id": (resp.get("result") or {}).get("message_id")}
    return {"status": "held", "detail": (resp.get("status") or cp.stderr.strip()[-200:] or "no response")}


def telegram_markup(message_id, mk):
    cp = subprocess.run(["/bin/bash", TG_SEND, "markup", OWNER_CHAT, str(message_id), json.dumps(mk)],
                        capture_output=True, text=True, timeout=60)
    return cp.returncode == 0


def message_ids(o):
    """Every delivered message of an offer (older offers kept one message_id)."""
    ids = [m["message_id"] for m in o.get("messages") or [] if m.get("message_id")]
    return ids or ([o["message_id"]] if o.get("message_id") else [])


def offer(site, run_id, cands, send_photo=None, send_markup=None, direction=None):
    """Keep every passing candidate, then send one photo per option. Returns the offer."""
    check(cands, "offer needs at least one passing candidate")
    check(len(cands) <= 3, "at most three candidates per offer")
    os.makedirs(offer_dir(run_id))
    entries = [keep_candidate(site, run_id, c) for c in cands]
    now = time.time()
    o = {"run_id": run_id, "created_at": iso(now), "expires_at": iso(now + OFFER_HOURS * 3600),
         "expires_at_s": now + OFFER_HOURS * 3600, "status": "building", "candidates": entries,
         "choice": None, "message_id": None, "messages": [], "direction": direction}
    write_offer(o)
    sheets = [render_sheet(o, i) for i in range(1, len(entries) + 1)]
    held = []
    for i, sheet in enumerate(sheets, start=1):
        sent = (send_photo or telegram_photo)(o, sheet, caption(o, i), i)
        if sent["status"] != "offered":
            held.append(f"version {i}: {sent.get('detail')}")
            continue
        check(sent.get("message_id"), f"delivered pick message {i} has no message id")
        o["messages"].append({"index": i, "slot": entries[i - 1]["slot"], "message_id": sent["message_id"],
                              "buttons": bool((send_markup or telegram_markup)(sent["message_id"], markup(o, i)))})
    o["status"] = "offered" if o["messages"] else "held"
    o["message_id"] = o["messages"][-1]["message_id"] if o["messages"] else None
    o["buttons"] = bool(o["messages"]) and all(m["buttons"] for m in o["messages"])
    o["send_detail"] = "; ".join(held) or None
    write_offer(o)
    log(f"offer {run_id}: {len(entries)} candidate(s), {len(o['messages'])} photo(s) delivered, "
        f"status {o['status']}, buttons {o['buttons']}" + (f", held: {o['send_detail']}" if held else ""))
    return o


def supersede(run_id, by_run, now=None, edit=None):
    """A direction run closes the offer still open: its buttons go, a late tap changes nothing."""
    now = time.time() if now is None else now
    with locked():
        o = read_offer(run_id)
        if o["status"] != "offered":
            return o
        o.update(status="expired", expired_at=iso(now), superseded_by=by_run)
        write_offer(o)
        for mid in message_ids(o):
            (edit or telegram_markup)(mid, {"inline_keyboard": []})
    log(f"offer {run_id} closed by direction run {by_run}")
    return o


# ── 2. tap ───────────────────────────────────────────────────────────
def save_reference(site, o, entry):
    """Every pick joins references/picks/, the target the next run studies."""
    pdir = os.path.join(site, "references", "picks")
    os.makedirs(pdir, exist_ok=True)
    names = {}
    for kind in ("desktop", "mobile"):
        name = f"{o['run_id']}-cand{entry['slot']}-{kind}.jpg"
        shutil.copy2(os.path.join(offer_dir(o["run_id"]), f"cand{entry['slot']}", f"{kind}.jpg"),
                     os.path.join(pdir, name))
        names[kind] = name
    with open(os.path.join(pdir, "picks.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"run_id": o["run_id"], "picked_at": o["picked_at"], "slot": entry["slot"],
                            "topic": entry.get("topic"), "visual_strategy": entry.get("visual_strategy"),
                            "summary": entry.get("summary"), **names}, ensure_ascii=False) + "\n")


def queue_site_run(direction=None):
    """One run through the Creative run queue. Returns None, or why it waits.
    A direction rides on the request; the site run hands it to the fan-out."""
    sys.path.insert(0, os.path.join(TELOS, "scripts", "lib"))
    import agents_run

    class Refused(Exception):
        def __init__(self, msg, *_a, **_k):
            super().__init__(msg)

    try:
        if direction is None:
            agents_run.start_site_run(Refused, Refused)
        else:
            agents_run.start_site_run(Refused, Refused, direction=direction)
    except Refused as e:
        return str(e)
    return None


def tap(run_id, choice, site=SITE, now=None, queue=queue_site_run, edit=telegram_markup):
    """Andre's answer. Returns the one-line reply. Records at most one answer."""
    now = time.time() if now is None else now
    with locked():
        try:
            o = read_offer(run_id)
        except (OSError, ValueError, PickError):
            return "I do not know that set of site versions. Nothing changed."
        if o["status"] in ("picked", "installing", "installed", "failed"):
            return f"You already picked version {o['choice']}. Nothing changed."
        if o["status"] == "declined":
            return "You already chose None. The live page stays as it is."
        if o["status"] == "expired" or now >= o["expires_at_s"]:
            if o["status"] != "expired":
                o["status"] = "expired"
                write_offer(o)
            if o.get("superseded_by"):
                return "This choice closed when you asked for a new rebuild. Nothing changed."
            return f"This choice closed after {OFFER_HOURS} hours. The live page stayed as it is."
        if choice == "none":
            o.update(status="declined", choice="none", answered_at=iso(now))
            write_offer(o)
            for mid in message_ids(o):
                edit(mid, {"inline_keyboard": [[{"text": "None chosen", "callback_data": "/sitepick done"}]]})
            return "Kept the live page as it is. The next run starts from it."
        check(choice.isdigit() and 1 <= int(choice) <= len(o["candidates"]), f"no version {choice}")
        entry = o["candidates"][int(choice) - 1]
        o.update(status="picked", choice=int(choice), slot=entry["slot"], picked_at=iso(now))
        write_offer(o)
        save_reference(site, o, entry)
        for mid in message_ids(o):
            edit(mid, {"inline_keyboard": [[{"text": f"Picked {choice}", "callback_data": "/sitepick done"}]]})
        waits = queue()
        o["queued"] = waits is None
        o["queue_detail"] = waits
        write_offer(o)
    if waits is None:
        return f"Version {choice} picked. It goes live after the usual checks, in about 20 minutes."
    return f"Version {choice} picked. Another site run is going, so it goes live right after it."


# ── 3. install ───────────────────────────────────────────────────────
def pending_pick():
    for o in reversed(offers()):
        if o["status"] == "picked":
            return o
    return None


def _git_bin():
    return shutil.which("git") or "/usr/bin/git"


def merge_file(cand_path, base_path, live_path):
    """Three-way merge (ours=candidate, base=baseline, theirs=live) with git merge-file.
    Returns (True, merged_bytes) on a clean merge, else (False, None)."""
    if any(os.path.islink(p) for p in (cand_path, base_path, live_path)):
        return False, None
    cp = subprocess.run([_git_bin(), "merge-file", "-p", cand_path, base_path, live_path],
                        capture_output=True, timeout=60)
    if cp.returncode == 0:
        return True, cp.stdout
    return False, None


def prepare_install(site, cdir, entry):
    """Plan every file write or delete before touching the site.
    When baseline copies exist, unchanged live files are plain-copied, drifted
    live files are three-way merged (base=baseline, ours=candidate, theirs=live),
    and any conflict leaves the site untouched."""
    base_hashes = entry.get("baseline")
    if base_hashes is None:
        plans = ([("copy", rel, os.path.join(cdir, "files", rel)) for rel in entry["changes"]]
                 + [("delete", rel, None) for rel in entry["deleted"]])
        return plans, [], {}
    check(isinstance(base_hashes, dict), "offer baseline must be a dict")
    bdir = os.path.join(cdir, "baseline")
    plans, conflicts, live_hashes = [], [], {}
    for rel in entry["changes"]:
        cand_path = os.path.join(cdir, "files", rel)
        check(os.path.lexists(cand_path), f"candidate file missing: {rel}")
        live_path = os.path.join(site, rel)
        live_exists = os.path.lexists(live_path)
        if rel in METADATA_FILES:
            plans.append(("copy", rel, cand_path))
            continue
        if rel in base_hashes:
            base_path = os.path.join(bdir, rel)
            check(os.path.lexists(base_path), f"baseline copy missing for {rel}")
            check(file_hash(base_path) == base_hashes[rel], f"baseline hash mismatch for {rel}")
            if not live_exists:
                conflicts.append(rel)
                live_hashes[rel] = "absent"
                continue
            live_h = file_hash(live_path)
            if live_h == base_hashes[rel] or live_h == file_hash(cand_path):
                plans.append(("copy", rel, cand_path))
                continue
            ok, merged = merge_file(cand_path, base_path, live_path)
            if ok:
                plans.append(("write", rel, merged, cand_path))
            else:
                conflicts.append(rel)
                live_hashes[rel] = live_h
        else:
            if not live_exists or file_hash(live_path) == file_hash(cand_path):
                plans.append(("copy", rel, cand_path))
            else:
                conflicts.append(rel)
                live_hashes[rel] = file_hash(live_path)
    for rel in entry["deleted"]:
        live_path = os.path.join(site, rel)
        if not os.path.lexists(live_path):
            plans.append(("delete", rel, None))
            continue
        if rel in base_hashes:
            base_path = os.path.join(bdir, rel)
            check(os.path.lexists(base_path), f"baseline copy missing for {rel}")
            check(file_hash(base_path) == base_hashes[rel], f"baseline hash mismatch for {rel}")
            live_h = file_hash(live_path)
            if live_h == base_hashes[rel]:
                plans.append(("delete", rel, None))
            else:
                conflicts.append(rel)
                live_hashes[rel] = live_h
        else:
            conflicts.append(rel)
            live_hashes[rel] = file_hash(live_path)
    return plans, conflicts, live_hashes


def install(site, output, send=None):
    """Install the picked candidate into the site (three-way merging any file edited
    on live since build time) and write its result event for the runner.
    0 installed, NO_INSTALL when no pick waits, CONFLICT when a later live edit
    clashes (nothing installed, pick stays waiting). Rolls back on I/O failure."""
    with locked():
        o = pending_pick()
        if o is None:
            return NO_INSTALL
        entry = o["candidates"][o["choice"] - 1]
        cdir = os.path.join(offer_dir(o["run_id"]), f"cand{entry['slot']}")
        plans, conflicts, live_hashes = prepare_install(site, cdir, entry)
        if conflicts:
            reason = f"merge conflict with later live edit on {', '.join(conflicts)}"
            prev = o.get("install_conflict") or {}
            already = (prev.get("notified") is True and prev.get("files") == conflicts
                       and prev.get("live_hashes") == live_hashes)
            sent = True if already else bool((send or telegram_line)(CONFLICT_LINE))
            o["conflict_reason"] = reason
            o["install_conflict"] = {"at": iso(), "files": conflicts, "reason": reason,
                                     "live_hashes": live_hashes, "notified": sent}
            write_offer(o)
            log(f"pick {o['run_id']} version {o['choice']} conflict on {', '.join(conflicts)}; "
                "nothing installed, pick stays waiting")
            return CONFLICT
        backup = os.path.join(cdir, "install-backup")
        shutil.rmtree(backup, ignore_errors=True)
        done = []
        merged_files = []
        try:
            for item in plans:
                kind, rel = item[0], item[1]
                dst = os.path.join(site, rel)
                existed = os.path.lexists(dst)
                if existed:
                    os.makedirs(os.path.dirname(os.path.join(backup, rel)), exist_ok=True)
                    shutil.copy2(dst, os.path.join(backup, rel), follow_symlinks=False)
                done.append((rel, existed))
                if os.path.lexists(dst):
                    os.remove(dst)
                if kind == "copy":
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(item[2], dst, follow_symlinks=False)
                elif kind == "write":
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with open(dst, "wb") as f:
                        f.write(item[2])
                    shutil.copymode(item[3], dst)
                    merged_files.append(rel)
        except Exception:
            restore(site, backup, done)
            raise
        with open(os.path.join(cdir, "result.json"), encoding="utf-8") as f:
            event = json.load(f)
        # The offer run already counted these tokens; the install spends none.
        event["usage"] = {"input_tokens": 0, "cache_creation_input_tokens": 0,
                          "cache_read_input_tokens": 0, "output_tokens": 0}
        with open(output, "w", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")
        o.pop("conflict_reason", None)
        o.pop("install_conflict", None)
        o.update(status="installing", installing_at=iso(), installing_at_s=time.time(),
                 install_record=[[rel, existed] for rel, existed in done],
                 merged_files=merged_files,
                 attempts=int(o.get("attempts") or 0) + 1)
        write_offer(o)
    log(f"installed pick {o['run_id']} version {o['choice']} (candidate {entry['slot']}): "
        f"{len(entry['changes'])} file(s) written ({len(merged_files)} merged), "
        f"{len(entry['deleted'])} removed")
    return 0


def restore(site, backup, done):
    """Put the site back as it was before an install: every file the install
    wrote or removed returns to its backup, a file that did not exist goes."""
    for rel, existed in reversed(done):
        dst = os.path.join(site, rel)
        if os.path.lexists(dst):
            os.remove(dst)
        if existed:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(backup, rel), dst, follow_symlinks=False)


def installing_pick():
    for o in reversed(offers()):
        if o["status"] == "installing":
            return o
    return None


def telegram_line(text):
    env = dict(os.environ, TG_INTERVENTION_PRODUCER=PRODUCER, TG_INTERVENTION_KIND="requested",
               TG_INTERVENTION_REQUEST_REF=REQUEST_REF)
    cp = subprocess.run(["/bin/bash", TG_SEND, "text", OWNER_CHAT, text],
                        capture_output=True, text=True, timeout=60, env=env)
    return cp.returncode == 0


def settle(outcome, reason=None, site=SITE, now=None, send=None):
    """The runner's word on an installing pick. deployed: it is live, so it reads
    installed. reverted: the files go back, the pick waits for the next run with
    the failure recorded, and Andre gets one line. NO_INSTALL when none waits."""
    check(outcome in ("deployed", "reverted"), f"bad outcome {outcome!r}")
    now = time.time() if now is None else now
    with locked():
        o = installing_pick()
        if o is None:
            return NO_INSTALL
        entry = o["candidates"][o["choice"] - 1]
        if outcome == "deployed":
            o.update(status="installed", installed_at=iso(now))
            write_offer(o)
            log(f"pick {o['run_id']} version {o['choice']} is live")
            return 0
        cdir = os.path.join(offer_dir(o["run_id"]), f"cand{entry['slot']}")
        restore(site, os.path.join(cdir, "install-backup"),
                [(rel, bool(existed)) for rel, existed in o.get("install_record") or []])
        reason = (reason or "the run stopped before the deploy").strip()[:300]
        failures = list(o.get("failures") or [])
        failures.append({"at": iso(now), "attempt": o.get("attempts"), "reason": reason})
        attempts = int(o.get("attempts") or 0)
        if attempts >= MAX_INSTALL_ATTEMPTS:
            o.update(status="failed", failed_at=iso(now), failures=failures, queued=False)
            text = (f"Version {o['choice']} you picked did not pass the site's final checks after "
                    f"{attempts} tries, so the live page stays as it is. Last reason: {reason}")
        else:
            o.update(status="picked", failures=failures, queued=False, queue_detail=None)
            text = (f"Version {o['choice']} you picked did not go live: the site's final checks "
                    f"stopped it ({reason}). I kept your pick and the next run tries it again.")
        o.pop("install_record", None)
        write_offer(o)
        sent = (send or telegram_line)(text[:1000])
        o["failure_notified"] = bool(sent)
        write_offer(o)
    log(f"pick {o['run_id']} version {o['choice']} reverted ({reason}); status {o['status']}")
    return 0


# ── 4. daily ─────────────────────────────────────────────────────────
def first_run(queue):
    """Andre's order: once this flow is installed, queue one site run so the first
    three candidates reach him without waiting for the weekly schedule. Once only."""
    marker = os.path.join(PICKS, "first-run.json")
    if os.path.exists(marker) or offers():
        return
    waits = queue()
    if waits is None:
        os.makedirs(PICKS, exist_ok=True)
        with open(marker, "w", encoding="utf-8") as f:
            json.dump({"queued_at": iso()}, f)
    log(f"first pick run queued: {waits or 'yes'}")


def queue_due(queue):
    """Queue the first pick run, and a pick that could not be queued at tap time."""
    first_run(queue)
    with locked():
        o = pending_pick()
    if o is not None and not o.get("queued"):
        waits = queue()
        with locked():
            o = read_offer(o["run_id"])
            o["queued"] = waits is None
            o["queue_detail"] = waits
            write_offer(o)
        log(f"pick {o['run_id']} queued: {waits or 'yes'}")


def queue_is_due():
    if not os.path.exists(os.path.join(PICKS, "first-run.json")) and not offers():
        return True
    o = pending_pick()
    return o is not None and not o.get("queued")


def spawn_idle_waiter():
    """The daily pulse runs inside runner.sh, and both the run queue and its
    launcher refuse a new run while any runner.sh is alive (a request made now
    would be refused and used up). So hand the queueing to one detached waiter
    that queues once the runner has exited. It is bounded to IDLE_WAIT_S."""
    os.makedirs(PICKS, exist_ok=True)
    with open(os.path.join(PICKS, "waiter.log"), "a", encoding="utf-8") as lf:
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "queue-when-idle"],
                         stdin=subprocess.DEVNULL, stdout=lf, stderr=lf, start_new_session=True,
                         close_fds=True)
    log("queueing handed to a waiter that starts once this runner has exited")


def queue_when_idle(runner_running=None, sleep=time.sleep, deadline_s=None):
    """Wait until no runner.sh is alive, then queue what is due. 0 queued or nothing
    due; 75 the runner never went idle inside the bound (the next daily retries)."""
    if runner_running is None:
        sys.path.insert(0, os.path.join(TELOS, "scripts", "lib"))
        import agents_run
        runner_running = agents_run.runner_running
    end = time.time() + (IDLE_WAIT_S if deadline_s is None else deadline_s)
    while runner_running():
        if time.time() >= end:
            log("the site runner stayed busy; nothing queued, the next daily pulse retries")
            return 75
        sleep(IDLE_POLL_S)
    queue_due(queue_site_run)
    return 0


def daily(now=None, queue=None, edit=telegram_markup):
    """Expire unanswered offers. With a queue (tests, the idle waiter) queue what
    is due at once; inside runner.sh hand it to the idle waiter."""
    now = time.time() if now is None else now
    if queue is not None:
        first_run(queue)
    stale = installing_pick()
    if stale is not None and now - float(stale.get("installing_at_s") or now) >= STALE_INSTALL_S:
        settle("reverted", "the site run that installed it stopped before the deploy", now=now)
    with locked():
        for o in offers():
            if o["status"] == "offered" and now >= o["expires_at_s"]:
                o.update(status="expired", expired_at=iso(now))
                write_offer(o)
                for mid in message_ids(o):
                    edit(mid, {"inline_keyboard": []})
                log(f"offer {o['run_id']} expired with no pick; the live page stays")
    if queue is not None:
        queue_due(queue)
    elif queue_is_due():
        spawn_idle_waiter()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tap"); t.add_argument("run_id"); t.add_argument("choice")
    i = sub.add_parser("install"); i.add_argument("--site", default=SITE); i.add_argument("--output", required=True)
    st = sub.add_parser("settle", help="the runner's word on an installing pick")
    st.add_argument("--outcome", required=True, choices=("deployed", "reverted"))
    st.add_argument("--reason", default=None); st.add_argument("--site", default=SITE)
    sub.add_parser("daily")
    sub.add_parser("queue-when-idle")
    sub.add_parser("status")
    r = sub.add_parser("run", help="queue one site run, optionally with Andre's direction")
    r.add_argument("--direction", default=None)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "tap":
            print(tap(a.run_id, a.choice.lower()))
            return 0
        if a.cmd == "install":
            return install(os.path.abspath(a.site), a.output)
        if a.cmd == "settle":
            return settle(a.outcome, a.reason, os.path.abspath(a.site))
        if a.cmd == "daily":
            return daily()
        if a.cmd == "queue-when-idle":
            return queue_when_idle()
        if a.cmd == "run":
            waits = queue_site_run(a.direction)
            print(waits or ("Site run queued" + (" with your direction." if a.direction else ".")))
            return 75 if waits else 0
        print(json.dumps([{k: o.get(k) for k in ("run_id", "status", "choice", "created_at", "expires_at")}
                          for o in offers()], indent=2))
        return 0
    except PickError as e:
        print(f"site-pick: {e}", file=sys.stderr)
        return 70


if __name__ == "__main__":
    sys.exit(main())
