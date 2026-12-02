#!/usr/bin/env python3
"""A pick is installed only once the deploy ran (proposal andremacedo-pick-survives-gate).

Evidence: on 2026-11-30 Andre picked version 3 of run 20261130T131643Z;
site_pick.install marked it installed as soon as the files were copied, the
visitor-floor gate in runner.sh then reverted index.html, and the pick was
dropped without a trace. No model, no Telegram, no network: a scratch picks
root, a scratch site and a recording stub for the one Telegram line.

Cases:
  1. install leaves the offer installing (not installed), with the attempt counted.
  2. settle reverted: every file the install wrote goes back (index.html, the
     record, a file the pick added is removed), the offer reads picked again with
     the failure recorded and queued false, and Andre gets exactly one line that
     says the pick is kept and retried. The next install picks it up again.
  3. settle deployed: installed, no message.
  4. After MAX_INSTALL_ATTEMPTS reverts the offer reads failed, the line says the
     live page stays, and nothing is left to install.
  5. A tap on an installing offer changes nothing.
  6. The daily pass settles an installing offer older than STALE_INSTALL_S as
     reverted (a run killed before its exit trap).
  7. runner.sh: the REAL _on_exit trap, extracted from the patched runner and run
     in bash with a gate's PICK_REVERT_REASON set, settles the pick as reverted;
     with PICK_SETTLED=1 it does nothing. Static order: PICK_INSTALLING=1 follows
     the fan-out step, the visitor-floor gate sets a reason, and settle deployed
     follows pages_deploy.
  8. settle with nothing installing exits NO_INSTALL (3) and changes nothing.
Fail-closed: exit 1 if any assertion fails.
"""
import json, os, re, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.dont_write_bytecode = True
ROOT = tempfile.mkdtemp(prefix="pick-gate-")
os.environ["ANDREMACEDO_PICKS_ROOT"] = os.path.join(ROOT, "picks")
sys.path.insert(0, SCRIPTS)
import site_pick as sp  # noqa: E402

RESULTS = []
RUN = "20261130T131643Z"


def check(name, cond, detail=""):
    RESULTS.append(bool(cond))
    print(("PASS  " if cond else "FAIL  ") + name + (f"  [{detail}]" if detail and not cond else ""), flush=True)


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def make_site():
    site = os.path.join(ROOT, "site")
    shutil.rmtree(site, ignore_errors=True)
    write(os.path.join(site, "index.html"), "<!-- live page -->")
    write(os.path.join(site, "state", "generation-meta.json"), '{"summary": "live"}')
    return site


def make_offer(status="picked"):
    shutil.rmtree(sp.PICKS, ignore_errors=True)
    cdir = os.path.join(sp.PICKS, RUN, "cand3")
    write(os.path.join(cdir, "files", "index.html"), "<!-- picked version 3 -->")
    write(os.path.join(cdir, "files", "state", "generation-meta.json"), '{"summary": "v3"}')
    write(os.path.join(cdir, "files", "assets", "v3.css"), "body{}")
    write(os.path.join(cdir, "result.json"), json.dumps({"type": "result", "result": "GENERATION_VERDICT: OK",
                                                         "usage": {"output_tokens": 9}}))
    now = time.time()
    sp.write_offer({"run_id": RUN, "created_at": sp.iso(now), "expires_at": sp.iso(now + 3600),
                    "expires_at_s": now + 3600, "status": status, "choice": 1, "slot": 3,
                    "picked_at": sp.iso(now), "queued": True, "messages": [],
                    "candidates": [{"slot": 3, "changes": ["assets/v3.css", "index.html",
                                                           os.path.join("state", "generation-meta.json")],
                                    "deleted": [], "scenes": []}]})


class Sent:
    def __init__(self):
        self.lines = []

    def __call__(self, text):
        self.lines.append(text)
        return True


def main():
    out = os.path.join(ROOT, "event.jsonl")

    # 1-2. install, then a gate revert
    site = make_site()
    make_offer()
    rc = sp.install(site, out)
    o = sp.read_offer(RUN)
    check("case1: install exits 0 and the offer reads installing", rc == 0 and o["status"] == "installing", o["status"])
    check("case1: the attempt is counted and the install recorded",
          o.get("attempts") == 1 and len(o.get("install_record") or []) == 3, json.dumps(o.get("install_record")))
    check("case1: the pick's files are in the site", read(os.path.join(site, "index.html")) == "<!-- picked version 3 -->")
    sent = Sent()
    rc = sp.settle("reverted", "your name, role or email was not readable on first view", site=site, send=sent)
    o = sp.read_offer(RUN)
    check("case2: settle reverted exits 0, the offer reads picked again", rc == 0 and o["status"] == "picked", o["status"])
    check("case2: the failure is recorded with its reason and attempt",
          len(o.get("failures") or []) == 1 and o["failures"][0]["attempt"] == 1
          and "not readable" in o["failures"][0]["reason"], json.dumps(o.get("failures")))
    check("case2: queued is false, so the daily pass queues the retry run",
          o.get("queued") is False and sp.queue_is_due())
    check("case2: the site is back as it was before the install",
          read(os.path.join(site, "index.html")) == "<!-- live page -->"
          and read(os.path.join(site, "state", "generation-meta.json")) == '{"summary": "live"}'
          and not os.path.exists(os.path.join(site, "assets", "v3.css")))
    check("case2: Andre gets exactly one line, saying the pick is kept and retried",
          len(sent.lines) == 1 and "next run tries it again" in sent.lines[0] and o.get("failure_notified") is True,
          json.dumps(sent.lines))
    check("case2: the line carries no gate jargon", not re.search(r"CONTRAST|@desktop|visitor-floor|gate", sent.lines[0]),
          sent.lines[0])
    check("case2: the next run installs the same pick again",
          sp.install(site, out) == 0 and sp.read_offer(RUN)["attempts"] == 2)

    # 3. deploy settles installed
    sent = Sent()
    rc = sp.settle("deployed", site=site, send=sent)
    o = sp.read_offer(RUN)
    check("case3: settle deployed reads installed, no message",
          rc == 0 and o["status"] == "installed" and o.get("installed_at") and not sent.lines, o["status"])
    check("case3: the pick's files stay in the site", read(os.path.join(site, "index.html")) == "<!-- picked version 3 -->")

    # 4. attempts exhausted
    site = make_site()
    make_offer()
    sent = Sent()
    for _ in range(sp.MAX_INSTALL_ATTEMPTS):
        check("case4: install", sp.install(site, out) == 0)
        sp.settle("reverted", "the design quality check failed", site=site, send=sent)
    o = sp.read_offer(RUN)
    check("case4: after the last attempt the offer reads failed",
          o["status"] == "failed" and len(o["failures"]) == sp.MAX_INSTALL_ATTEMPTS, o["status"])
    check("case4: one line per attempt, the last says the live page stays",
          len(sent.lines) == sp.MAX_INSTALL_ATTEMPTS and "live page stays as it is" in sent.lines[-1], json.dumps(sent.lines))
    check("case4: nothing is left to install", sp.install(site, out) == sp.NO_INSTALL)

    # 5. a tap on an installing offer
    site = make_site()
    make_offer()
    sp.install(site, out)
    reply = sp.tap(RUN, "1", site=site, queue=lambda: None, edit=lambda *a: True)
    check("case5: a tap on an installing offer changes nothing",
          "already picked" in reply and sp.read_offer(RUN)["status"] == "installing", reply)

    # 6. stale installing
    sent_lines = []
    orig = sp.telegram_line
    sp.telegram_line = lambda text: sent_lines.append(text) or True
    try:
        sp.daily(now=time.time() + sp.STALE_INSTALL_S + 60, queue=lambda: None, edit=lambda *a: True)
    finally:
        sp.telegram_line = orig
    o = sp.read_offer(RUN)
    check("case6: the daily pass settles a stale installing offer as reverted",
          o["status"] == "picked" and len(sent_lines) == 1 and "stopped before the deploy" in o["failures"][0]["reason"],
          o["status"])

    # 7. runner.sh: the real exit trap, and the static order of the hooks
    runner = read(os.path.join(SCRIPTS, "runner.sh"))
    m = re.search(r"^_on_exit\(\) \{\n.*?^\}\n", runner, re.S | re.M)
    check("case7: runner.sh defines _on_exit", m is not None)
    stub = os.path.join(ROOT, "tg-stub.sh")
    write(stub, "#!/bin/bash\necho \"$@\" >> \"$TG_STUB_LOG\"\necho '{\"ok\":true}'\n")
    tg_log = os.path.join(ROOT, "tg.log")

    def trap(extra):
        site = make_site()
        make_offer()
        sp.install(site, out)
        script = ("set -e\nlog_error(){ echo \"ERR $*\" >&2; }\nrecord_failure(){ :; }\n" + m.group(0)
                  + f"SCRIPT_DIR={SCRIPTS!r}\nSITE_DIR={site!r}\nLOG_FILE={os.path.join(ROOT, 'runner.log')!r}\n"
                  + "DEPLOY_SUCCEEDED=1\nPICK_INSTALLING=1\n" + extra + "trap _on_exit EXIT\nexit 0\n")
        env = dict(os.environ, ANDREMACEDO_TG_SEND=stub, TG_STUB_LOG=tg_log, PYTHONDONTWRITEBYTECODE="1")
        cp = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60)
        return cp, sp.read_offer(RUN), site

    if m:
        cp, o, site = trap('PICK_REVERT_REASON="your name, role or email was not readable on first view"\n')
        check("case7: the exit trap after a visitor-floor revert settles the pick as reverted",
              cp.returncode == 0 and o["status"] == "picked"
              and o["failures"][-1]["reason"] == "your name, role or email was not readable on first view"
              and read(os.path.join(site, "index.html")) == "<!-- live page -->", cp.stderr[-300:])
        check("case7: the trap's one line went through the Telegram sender",
              os.path.exists(tg_log) and read(tg_log).count("text 2040883772") == 1, read(tg_log) if os.path.exists(tg_log) else "")
        cp, o, _ = trap("PICK_SETTLED=1\n")
        check("case7: with PICK_SETTLED=1 the trap leaves the offer alone", o["status"] == "installing", o["status"])
    i_fan = runner.find('python3 "$SCRIPT_DIR/epoch_fanout.py" run')
    i_set = runner.find("PICK_INSTALLING=1")
    i_floor = runner.find('PICK_REVERT_REASON="your name, role or email')
    i_deploy = runner.find('if ! pages_deploy "$PULSE_TYPE"')
    i_settle = runner.find("settle --outcome deployed")
    check("case7: hooks sit in order (fan-out, installing, floor reason, deploy, settle deployed)",
          0 < i_fan < i_set < i_floor < i_deploy < i_settle, f"{i_fan} {i_set} {i_floor} {i_deploy} {i_settle}")

    # 8. nothing installing
    make_offer(status="installed")
    check("case8: settle with nothing installing exits NO_INSTALL",
          sp.settle("reverted", "x", site=make_site(), send=Sent()) == sp.NO_INSTALL
          and sp.read_offer(RUN)["status"] == "installed")

    shutil.rmtree(ROOT, ignore_errors=True)
    print(f"{sum(RESULTS)}/{len(RESULTS)} passed")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
