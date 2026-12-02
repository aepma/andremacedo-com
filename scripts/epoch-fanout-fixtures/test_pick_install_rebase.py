#!/usr/bin/env python3
"""Pick install preserves later live edits via build-time baselines + git merge-file.

Evidence (2026-12-02): run 20261202T112411Z built a Windows-scene candidate from
commit b66e0bf. Before Andre's pick installed, direct edit 926b3a1 landed (lemon
trees in Laura's garden, vault layer wipe). site_pick.install() overwrote
index.html wholesale and silently reverted 926b3a1.

Offline, temp dirs only, no network, no live writes. Exits non-zero on any failure.

Cases:
  1. Baseline capture: make_candidate_tree snapshots every installable file at
     build time; keep_candidate copies changed files' build-time baselines into
     cand<N>/baseline/ and records their hashes even if the live site changes
     before offer time.
  2. Unchanged live: install() performs a plain copy, writes the zero-usage
     result event, marks the offer installing, and sends no Telegram line.
  3. Separate-region live edit: install() three-way merges (base = baseline,
     ours = candidate, theirs = live) with git merge-file; both changes are
     present after install, and settle("reverted") rolls back cleanly via
     install-backup to the exact post-edit live page.
  4. Overlapping live edit: install() returns CONFLICT (4), writes nothing to
     the site (atomic across multiple changed/added files), does not write the
     output event, keeps the pick waiting (status picked), records the reason,
     sends Andre one plain line through telegram_line, avoids duplicate sends
     on an unchanged conflict, and epoch_fanout.build_or_install stops with
     NOTHING_TO_INSTALL (4) without building new candidates.
  5. Edge cases (fail-closed): binary clash conflicts safely; delete-vs-live-edit
     conflicts safely without deleting the live file; corrupted baseline raises
     PickError without touching the site; legacy offer without baseline copies
     as before.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.dont_write_bytecode = True
ROOT = tempfile.mkdtemp(prefix="pick-rebase-", dir=os.environ.get("TMPDIR") or None)
os.environ["ANDREMACEDO_PICKS_ROOT"] = os.path.join(ROOT, "picks")
sys.path.insert(0, SCRIPTS)
import epoch_fanout as ep  # noqa: E402
import site_pick as sp  # noqa: E402

RESULTS = []
RUN = "20261202T112411Z"

BASE_INDEX = "\n".join([
    "<!doctype html>",
    "<html><body>",
    "<!-- SCENE 1: LAURA GARDEN -->",
    "<section id='garden'>",
    "  <p>Generic green trees in the courtyard.</p>",
    "  <p>Warm sunlight across the stone wall.</p>",
    "</section>",
    "<!-- SCENE 2: VAULT -->",
    "<section id='vault'>",
    "  <script>/* tracked box wipe */ clearTrackedBox();</script>",
    "  <p>Blued steel door standing open.</p>",
    "</section>",
    "<!-- SCENE 3: WINDOWS -->",
    "<section id='windows'>",
    "  <p>Glass office towers in the mist.</p>",
    "  <p>Dim reflections across the skyline.</p>",
    "</section>",
    "</body></html>",
    "",
])

CAND_INDEX = BASE_INDEX.replace(
    "  <p>Glass office towers in the mist.</p>\n  <p>Dim reflections across the skyline.</p>",
    "  <p>Brick apartment buildings with stone trim, balconies and fire escapes.</p>\n"
    "  <p>12 windows lit blue and purple with someone at a screen.</p>",
)

LIVE_DISJOINT_INDEX = (
    BASE_INDEX
    .replace(
        "  <p>Generic green trees in the courtyard.</p>",
        "  <p>Real lemon trees with glossy citrus leaves and hanging lemons.</p>",
    )
    .replace(
        "  <script>/* tracked box wipe */ clearTrackedBox();</script>",
        "  <script>/* full layer wipe */ clearWholeVaultLayer();</script>",
    )
)

LIVE_OVERLAP_INDEX = BASE_INDEX.replace(
    "  <p>Glass office towers in the mist.</p>\n  <p>Dim reflections across the skyline.</p>",
    "  <p>Warm sandstone towers with brass shutters at dusk.</p>\n"
    "  <p>Lantern light glowing behind tall arched windows.</p>",
)


def check(name, cond, detail=""):
    RESULTS.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def write_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def make_site(name, index_html=BASE_INDEX, extra_files=None):
    site = os.path.join(ROOT, name)
    shutil.rmtree(site, ignore_errors=True)
    write(os.path.join(site, "index.html"), index_html)
    write(os.path.join(site, "state", "generation-meta.json"), '{"summary": "live baseline"}')
    write(os.path.join(site, "assets", "extra.css"), "/* baseline extra */\nbody { color: #111; }\n")
    write(os.path.join(site, "experiments", "old.html"), "<p>old experiment</p>\n")
    write(os.path.join(site, "data", "external.json"), '{"v": 1}\n')
    for rel, content in (extra_files or {}).items():
        p = os.path.join(site, rel)
        if isinstance(content, bytes):
            write_bytes(p, content)
        else:
            write(p, content)
    return site


def build_picked_offer(site, run_id, mutate_tree, mutate_live_before_keep=None):
    """Run make_candidate_tree -> mutate candidate tree -> keep_candidate -> picked offer."""
    shutil.rmtree(sp.PICKS, ignore_errors=True)
    work = os.path.join(ROOT, f"build-{run_id}-{time.time_ns()}")
    tree = os.path.join(work, "tree")
    bdir = os.path.join(work, "baseline")
    shots_dir = os.path.join(work, "shots")
    os.makedirs(shots_dir)
    baseline = ep.make_candidate_tree(site, tree, baseline_dir=bdir)
    mutate_tree(tree)
    write(os.path.join(tree, "state", "generation-meta.json"), '{"summary": "cand1 windows"}')
    if mutate_live_before_keep is not None:
        mutate_live_before_keep(site)
    desk = os.path.join(shots_dir, "desktop.jpg")
    mob = os.path.join(shots_dir, "mobile.jpg")
    scene1 = os.path.join(shots_dir, "desktop-1.jpg")
    for p in (desk, mob, scene1):
        write_bytes(p, b"\xff\xd8\xff\xd9")
    cand = {
        "slot": 1,
        "tree": tree,
        "baseline": baseline,
        "baseline_dir": bdir,
        "now": ep.tree_hashes(tree, ep.INSTALL_DIRS, ep.INSTALL_FILES),
        "shots": (desk, mob, [scene1]),
        "result_event": {"type": "result", "result": "GENERATION_VERDICT: OK", "usage": {"output_tokens": 11}},
        "scores": {"craft_min": 8.5},
        "summary": "Windows brick apartments",
    }
    os.makedirs(sp.offer_dir(run_id), exist_ok=True)
    entry = sp.keep_candidate(site, run_id, cand)
    now = time.time()
    sp.write_offer({
        "run_id": run_id,
        "created_at": sp.iso(now),
        "expires_at": sp.iso(now + 3600),
        "expires_at_s": now + 3600,
        "status": "picked",
        "choice": 1,
        "slot": 1,
        "picked_at": sp.iso(now),
        "queued": True,
        "messages": [],
        "candidates": [entry],
    })
    shutil.rmtree(work, ignore_errors=True)
    return entry


class Sent:
    def __init__(self):
        self.lines = []

    def __call__(self, text):
        self.lines.append(text)
        return True


def main():
    try:
        # ── Case 1: Baseline capture survives live edits during build ─────
        site1 = make_site("site1")
        entry1 = build_picked_offer(
            site1, RUN,
            mutate_tree=lambda t: write(os.path.join(t, "index.html"), CAND_INDEX),
            mutate_live_before_keep=lambda s: write(os.path.join(s, "index.html"), LIVE_DISJOINT_INDEX),
        )
        base_copy = os.path.join(sp.offer_dir(RUN), "cand1", "baseline", "index.html")
        check("case1: offer entry records baseline hash for changed index.html",
              entry1.get("baseline", {}).get("index.html") == sha_bytes(BASE_INDEX.encode("utf-8")),
              str(entry1.get("baseline")))
        check("case1: baseline copy preserves build-time bytes even after live changed before keep_candidate",
              os.path.isfile(base_copy) and read(base_copy) == BASE_INDEX)
        check("case1: generation-meta.json is excluded from baseline (always fresh candidate metadata)",
              os.path.join("state", "generation-meta.json") not in entry1.get("baseline", {}))

        # ── Case 2: Unchanged live -> plain copy ──────────────────────────
        site2 = make_site("site2")
        build_picked_offer(
            site2, RUN,
            mutate_tree=lambda t: write(os.path.join(t, "index.html"), CAND_INDEX),
        )
        out2 = os.path.join(ROOT, "out2.jsonl")
        sent2 = Sent()
        rc2 = sp.install(site2, out2, send=sent2)
        o2 = sp.read_offer(RUN)
        check("case2: unchanged live installs cleanly (exit 0, installing)",
              rc2 == 0 and o2["status"] == "installing" and o2.get("merged_files") == [],
              f"rc={rc2} status={o2.get('status')} merged={o2.get('merged_files')}")
        check("case2: unchanged live gets exact candidate index.html via plain copy",
              read(os.path.join(site2, "index.html")) == CAND_INDEX)
        check("case2: zero-usage result event written and no Telegram message sent",
              os.path.isfile(out2) and json.loads(read(out2))["usage"]["output_tokens"] == 0 and not sent2.lines)

        # ── Case 3: Separate-region live edit -> clean 3-way merge + rollback ─
        site3 = make_site("site3")
        build_picked_offer(
            site3, RUN,
            mutate_tree=lambda t: write(os.path.join(t, "index.html"), CAND_INDEX),
        )
        # Direct edit lands on live page after candidate was built (separate regions)
        write(os.path.join(site3, "index.html"), LIVE_DISJOINT_INDEX)
        out3 = os.path.join(ROOT, "out3.jsonl")
        sent3 = Sent()
        rc3 = sp.install(site3, out3, send=sent3)
        o3 = sp.read_offer(RUN)
        merged_html = read(os.path.join(site3, "index.html"))
        check("case3: disjoint live edit merges cleanly (exit 0, installing, merged_files names index.html)",
              rc3 == 0 and o3["status"] == "installing" and o3.get("merged_files") == ["index.html"]
              and not sent3.lines,
              f"rc={rc3} status={o3.get('status')} merged={o3.get('merged_files')} sent={sent3.lines}")
        check("case3: merged page keeps candidate's Windows scene change",
              "Brick apartment buildings with stone trim" in merged_html
              and "12 windows lit blue and purple" in merged_html)
        check("case3: merged page keeps later live Garden lemon trees and Vault full layer wipe",
              "Real lemon trees with glossy citrus leaves" in merged_html
              and "clearWholeVaultLayer()" in merged_html
              and "clearTrackedBox()" not in merged_html
              and "<<<<<<<" not in merged_html)
        # Rollback via existing install-backup path restores exact post-edit live page
        rev_sent = Sent()
        rc_rev = sp.settle("reverted", "gate failed on merged page", site=site3, send=rev_sent)
        check("case3: settle(reverted) restores exact post-edit live page from install-backup",
              rc_rev == 0 and read(os.path.join(site3, "index.html")) == LIVE_DISJOINT_INDEX
              and sp.read_offer(RUN)["status"] == "picked")

        # ── Case 4: Overlapping edit -> conflict (installs nothing, waits, 1 line) ─
        site4 = make_site("site4")
        def mutate_multi(t):
            write(os.path.join(t, "index.html"), CAND_INDEX)
            write(os.path.join(t, "assets", "extra.css"), "/* candidate extra */\nbody { color: #999; }\n")
            write(os.path.join(t, "assets", "new.css"), "/* brand new from candidate */\n")
        build_picked_offer(site4, RUN, mutate_tree=mutate_multi)
        # Overlapping live edit on the exact same Windows scene lines
        write(os.path.join(site4, "index.html"), LIVE_OVERLAP_INDEX)
        extra_before = read(os.path.join(site4, "assets", "extra.css"))
        # Drive the real telegram_line path through ANDREMACEDO_TG_SEND stub
        tg_stub = os.path.join(ROOT, "tg-stub.sh")
        tg_log = os.path.join(ROOT, "tg-conflict.log")
        write(tg_stub, "#!/bin/bash\nprintf '%s\\n' \"$*\" >> \"$TG_STUB_LOG\"\necho '{\"ok\":true}'\n")
        os.chmod(tg_stub, 0o755)
        old_tg_send = sp.TG_SEND
        sp.TG_SEND = tg_stub
        os.environ["TG_STUB_LOG"] = tg_log
        out4 = os.path.join(ROOT, "out4.jsonl")
        try:
            rc4 = sp.install(site4, out4)
            rc4_again = sp.install(site4, out4)
        finally:
            sp.TG_SEND = old_tg_send
        o4 = sp.read_offer(RUN)
        tg_lines = [l for l in read(tg_log).splitlines() if l.strip()] if os.path.isfile(tg_log) else []
        check("case4: overlapping edit returns CONFLICT (4) and leaves pick waiting (status picked)",
              rc4 == sp.CONFLICT and rc4_again == sp.CONFLICT and o4["status"] == "picked"
              and not o4.get("attempts"),
              f"rc4={rc4} status={o4.get('status')} attempts={o4.get('attempts')}")
        check("case4: conflict installs nothing (index.html, extra.css, new.css, output untouched)",
              read(os.path.join(site4, "index.html")) == LIVE_OVERLAP_INDEX
              and read(os.path.join(site4, "assets", "extra.css")) == extra_before
              and not os.path.exists(os.path.join(site4, "assets", "new.css"))
              and not os.path.exists(out4))
        check("case4: conflict reason and clashing file recorded on offer",
              "index.html" in (o4.get("conflict_reason") or "")
              and (o4.get("install_conflict") or {}).get("files") == ["index.html"]
              and (o4.get("install_conflict") or {}).get("notified") is True,
              json.dumps(o4.get("install_conflict")))
        check("case4: Andre receives exactly one plain line via telegram_line (no duplicate on retry)",
              len(tg_lines) == 1
              and "your picked version clashes with a later edit; nothing changed" in tg_lines[0].lower(),
              repr(tg_lines))

        # epoch_fanout.build_or_install stops with NOTHING_TO_INSTALL on conflict (never rebuilds)
        dummy_args = argparse.Namespace(
            output=out4, wall=60, root=os.path.join(ROOT, "fanout-unused"),
            input_jsonl=os.path.join(ROOT, "unused.jsonl"), judge=None,
        )
        old_tg_send2 = sp.TG_SEND
        sp.TG_SEND = tg_stub
        try:
            rc_fan = ep.build_or_install(site4, dummy_args, "weekly", "20261202T160000Z", None)
        finally:
            sp.TG_SEND = old_tg_send2
        check("case4: epoch_fanout.build_or_install returns NOTHING_TO_INSTALL (4) on conflict without building",
              rc_fan == ep.NOTHING_TO_INSTALL and not os.path.exists(dummy_args.root),
              f"rc_fan={rc_fan}")

        # ── Case 5: Edge cases (binary clash, delete-vs-edit, corrupt baseline, legacy) ─
        # 5a. Binary clash
        site5a = make_site("site5a", extra_files={"assets/logo.bin": b"\x00\x01\x02BASE"})
        build_picked_offer(
            site5a, RUN,
            mutate_tree=lambda t: (
                write(os.path.join(t, "index.html"), CAND_INDEX),
                write_bytes(os.path.join(t, "assets", "logo.bin"), b"\x00\x01\x02CAND"),
            ),
        )
        write_bytes(os.path.join(site5a, "assets", "logo.bin"), b"\x00\x01\x02LIVE")
        sent5a = Sent()
        rc5a = sp.install(site5a, os.path.join(ROOT, "out5a.jsonl"), send=sent5a)
        check("case5a: binary file changed on both sides conflicts cleanly without touching site",
              rc5a == sp.CONFLICT
              and open(os.path.join(site5a, "assets", "logo.bin"), "rb").read() == b"\x00\x01\x02LIVE"
              and read(os.path.join(site5a, "index.html")) == BASE_INDEX
              and sp.read_offer(RUN)["status"] == "picked"
              and len(sent5a.lines) == 1)

        # 5b. Candidate deleted a file that was edited on live -> conflict, file survives
        site5b = make_site("site5b")
        build_picked_offer(
            site5b, RUN,
            mutate_tree=lambda t: (
                write(os.path.join(t, "index.html"), CAND_INDEX),
                os.remove(os.path.join(t, "experiments", "old.html")),
            ),
        )
        write(os.path.join(site5b, "experiments", "old.html"), "<p>edited on live after build</p>\n")
        sent5b = Sent()
        rc5b = sp.install(site5b, os.path.join(ROOT, "out5b.jsonl"), send=sent5b)
        check("case5b: candidate delete vs live edit conflicts without deleting live file",
              rc5b == sp.CONFLICT
              and read(os.path.join(site5b, "experiments", "old.html")) == "<p>edited on live after build</p>\n"
              and sp.read_offer(RUN)["status"] == "picked"
              and len(sent5b.lines) == 1)

        # 5c. Corrupted baseline fails closed (PickError)
        site5c = make_site("site5c")
        build_picked_offer(
            site5c, RUN,
            mutate_tree=lambda t: write(os.path.join(t, "index.html"), CAND_INDEX),
        )
        write(os.path.join(sp.offer_dir(RUN), "cand1", "baseline", "index.html"), "tampered")
        failed_closed = False
        try:
            sp.install(site5c, os.path.join(ROOT, "out5c.jsonl"), send=Sent())
        except sp.PickError:
            failed_closed = True
        check("case5c: corrupted baseline copy fails closed with PickError and leaves site untouched",
              failed_closed and read(os.path.join(site5c, "index.html")) == BASE_INDEX)

        # 5d. Legacy offer (no baseline key) still copies cleanly
        site5d = make_site("site5d")
        build_picked_offer(
            site5d, RUN,
            mutate_tree=lambda t: write(os.path.join(t, "index.html"), CAND_INDEX),
        )
        o_leg = sp.read_offer(RUN)
        o_leg["candidates"][0].pop("baseline", None)
        sp.write_offer(o_leg)
        rc5d = sp.install(site5d, os.path.join(ROOT, "out5d.jsonl"), send=Sent())
        check("case5d: legacy offer without baseline copies as before",
              rc5d == 0 and read(os.path.join(site5d, "index.html")) == CAND_INDEX)
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)

    passed = sum(RESULTS)
    total = len(RESULTS)
    print(f"{passed}/{total} passed", flush=True)
    return 0 if RESULTS and all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
