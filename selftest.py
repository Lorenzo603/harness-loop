#!/usr/bin/env python3
"""Self-test for the task runner: does it demand tests and loop on a task whose tests fail?

It builds a throwaway repo (own git repo, a fake `pi`, a fake test command), runs the real
runner.py against it, and asserts what the runner recorded. Nothing in the real repo, its
tasks, sessions or logs is touched.

Run from the harness checkout:

    python selftest.py

Scenarios:
  01 claims DONE with no test while the test command is red -> the SAME task is retried, the
     next session is handed the failing output, and only the green attempt archives it
  02 claims DONE while the test command stays red -> retried up to max_attempts, then
     status failed, never archived
  03 docs-only change -> exempt from the test requirement, archived in one attempt
  04 source change backed by a test -> archived in one attempt
  05 --no-verify --no-require-tests -> the STATUS line alone decides (escape hatch)
  06 STATUS: BLOCKED -> no retry, the task waits for a human
  07 frontmatter whose closing `---` an older runner dropped, and `depends_on: nothing`
  14 depends_on queues a task after its prerequisite in the same run instead of skipping it
  08 live-view colours: one colour per action kind, transcript/log text stays free of them
  09 end to end: --color always paints the console run, --no-color and a piped run stay plain,
     and the per-attempt log file never contains escape codes
  10 commit=true: the harness stages and commits after a verified DONE
  11 --no-commit: HEAD stays unchanged after DONE
  12 commit=true on a failing task: HEAD does not advance
  13 max_turns: the session ends at a turn boundary and the task fails like any failure
  15 external data dir (--repo/--data-dir): tasks, sessions, logs and the archive all land
     outside the repo; no harness state dirs appear in the repo or the install
  16 registry resolution (--project KEY): repo+data resolved through the sibling-default
     registry and through an explicit --registry; unknown key and --project+--repo exit 2
  17 absolute task reference: @<data>/tasks/<slug>.md is absolute when the task file lives
     in the external data dir (a relative path cannot leave the repo)
  20 review stage FAIL: the findings go back to the implement session verbatim, the task
     returns to todo, a later REVIEW: PASS archives it, and review sessions never add
     attempts
  21 review gating + tools: the review invocation carries the read-only --tools allowlist
     and the stage rules file, the default pipeline spawns the generic review session
     (and no named-review sessions), and a review PASS never skips verify
  27 generic `review` stage: accepted as a stage and part of the default pipeline after
     verify, with its own session id/log name, rules-review-code.md appended and the
     read-only+bash allowlist; coexists with named reviews in listed order, and a
     frontmatter `pipeline:` override can exclude it
  28 generic review FAIL: the findings ride the prior_note retry mechanism verbatim and
     a later PASS archives it, without inflating attempts
  29 the 3-rejection human-intervention guard: BLOCKED at 3 generic-review rejections even
     when attempts remain, FAILED when max_attempts exhausts first, BLOCKED wins when both
     trip at the same time
  30 working-tree-change enforcement: a reviewer-caused repo change is an automatic FAIL;
     gitignored build artifacts do not count
  18 delivery pr happy path (fake GitLab, no network): harness/<slug> branch + commit +
     push, exactly one MR creation with the right source/target branches, the run log
     carries the MR web URL, the task archives, the on_done hook runs with its tokens
     substituted, and no token material leaks into config, logs or console output; the
     token falls back to the registry's top-level gitlab_token when the env var is unset
     (the env var wins when both are set; a config.json gitlab_token is ignored with a
     warning); afterwards the repo is back on its original branch
  19 delivery pr failure: a 401 from the API fails the task (never archived) with the
     failure named in the run log and no token material; delivery direct + commit still
     behaves exactly like scenario 10 (regression)
  22 agent selection: the config `agent` key and per-agent blocks, the --agent override,
     an invalid value warns and falls back to pi, legacy flat Pi keys keep working, and
     unknown-key validation accepts the new shape; claude context: 1m -> the [1m] model
     variant, --context overrides it, 200k/1m set/clear CLAUDE_CODE_DISABLE_1M_CONTEXT
     for the session, an invalid --context exits 2, pi ignores it with a note
  23 claude end to end (fake claude, offline): a red verify retries with the prior note
     and bounded attempts, the green attempt archives, STATUS is parsed from the result
     event, every session is fresh (--no-session-persistence) and bypassing, the task
     file is inlined into the prompt, and the logs stay plain text
  24 claude review sessions: the read-only --tools allowlist, no bypass permissions, a
     fresh session, the stage rules file via --append-system-prompt (file variant when a
     build has one), and the task file inlined into the review prompt
  25 claude max_turns: enforced runner-side at a safe tool boundary (there is no CLI
     flag), failing the task like any other timeout
  26 claude live view: the stream-json events render with the runner's colours and a
     plain transcript, thinking hides with stream_thinking off, and an end-to-end run
     stays escape-free in --no-color and the logs
  31 copilot agent selection: the copilot block, --agent copilot, an invalid value
     falls back to pi, unknown-key validation accepts the block, --copilot-bin (the
     other agents' bin flags ignored with a note), thinking -> --reasoning-effort
     (off -> none), the Pi-only notes, project_trust -> --trust-folder, flag probing,
     context -> --context <tier> (block, --context override, invalid values)
  32 copilot end to end (fake copilot, offline): a red verify retries with the prior
     note and bounded attempts, the green attempt archives, STATUS comes from the last
     non-empty assistant.message, every attempt is a new session with --allow-all and
     --no-ask-user, task + rules inlined on stdin, prompt_mode arg is a single-line -p
     plus --add-dir, and the logs stay plain text
  33 copilot review sessions: named stages get --available-tools=view,grep,glob and no
     --allow-all, the generic review adds the shell tool plus --allow-all (never
     create/edit), and the review rules are inlined
  34 copilot max_turns: enforced runner-side at a safe boundary (top-level
     assistant.turn_start count), failing the task like any other timeout
  35 copilot live view: colours per kind and a plain transcript, thinking hidden when
     off, no duplicated text, full messages without deltas rendered, housekeeping and
     unknown events ignored, the session-id note, escape-free end-to-end runs
  36 multi-repo registry: `repos` + `workspace` resolve and the startup line lists every
     repo, the workspace defaults to the primary repo, the legacy `repo` line is
     unchanged; repo+repos, empty/non-object repos, an invalid name and a missing repo or
     workspace dir exit 2
  37 per-repo config: repo blocks apply, default_branch inherits, the repo-specific keys
     never inherit, top-level verify is workspace-level; unknown repos and project-level
     or unknown keys in a repo block (and a repos block in a single-repo project) warn
  38 verify covers all repos: every repo's and the workspace's commands run with the
     right cwd for a `repos: api` task, an untouched red repo fails the attempt, every
     failure note names its repo and reaches the retry; the Repositories prompt block
  39 test presence per repo: the repo whose source changed without a test is named
  40 atomic gate (direct, commit+push): web red -> no commit or push in either repo;
     green -> exactly one commit per repo, pushed
  41 atomic gate (pr): a red repo -> no branch, push or MR request anywhere; a preflight
     failure (no token) writes nothing and logs every repo's preflight result; direct
     mode with push fails the preflight for a branch without an upstream
  42 local-phase rollback: a failing commit in web soft-resets api's commit, keeps its
     changes and checks its original branch out again; nothing pushed, no MR; the retry
     delivers the rolled-back work in both repos
  43 pr delivery across repos: one harness branch per changed repo, pushes after every
     commit, one MR per repo (project id, target branch), sibling links via PUT,
     mr[<repo>]= run-log entries, {{mr_urls}}, nothing for an unchanged repo (even one
     already dirty before the task), no token
  44 idempotent retry: a failed MR after both pushes fails the task; the retry adds no
     duplicate commit and resolves the 409 to the existing MR's URL
  45 task scope: a change outside `repos:` is a retried check problem; an all-unknown
     `repos:` fails without starting the agent
  46 generic review across repos: a reviewer change in web is the auto FAIL (web/<path>)
  47 prompts + commands: --add-dir for in-scope repos outside the workspace (Claude and
     Copilot, implement and review), the review Repositories block, single-repo plain
  48 single-repo pr retry: a lost MR answer after the push fails the task; the retry
     adds no commit and resolves the 409 to the existing MR with one GET lookup
  49 gitlab_client glab (fake glab -> the stub): `glab api --include --hostname`, the
     token only as GITLAB_TOKEN, HTTP status parsing incl. the 409 retry; without a
     token glab's login is checked first (not logged in -> failed, no API call); a
     missing glab binary is named
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "runner.py"

FAKE_PI_PY = r'''"""Stand-in for pi: claims DONE and mutates the fake repo according to the task slug."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(".").resolve()
argv = " ".join(sys.argv[1:])

# `pi --help` tells the runner which flags this build supports; list every flag the
# runner may pass so the recorded invocations (and the review-session assertions) see
# them instead of the runner skipping unsupported flags.
if "--help" in sys.argv:
    print("fake pi: --print --no-session --session-id ID --session-dir DIR "
          "--append-system-prompt FILE --model M --provider P --thinking T "
          "--tools LIST --modulator-role ROLE --modulator-witness MODELS "
          "--offline --approve --no-approve --mode json")
    sys.exit(0)

text = sys.stdin.read() if not sys.stdin.isatty() else ""
match = re.search(r"tasks/([0-9A-Za-z._-]+)\.md", argv + " " + text)
slug = match.group(1) if match else "?"
retry = "Previous attempt" in text

state = ROOT / "state"
state.mkdir(exist_ok=True)
counter = state / (slug + ".count")
calls = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(calls + 1))
print("task=%s call=%d retry_note=%s" % (slug, calls + 1, "yes" if retry else "no"))


def flag_value(name):
    """Value of a --flag VALUE pair in this invocation ('' when absent)."""
    parts = sys.argv[1:]
    for i, part in enumerate(parts):
        if part == name and i + 1 < len(parts):
            return parts[i + 1]
    return ""


def put(rel, text):
    """Write a file relative to the session cwd (the workspace of a multi-repo project)."""
    path = ROOT / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# Multi-repo scenarios (slugs m-*): keep every prompt this fake received, so the
# scenarios can assert the Repositories block and the retry notes.
if slug.startswith("m-"):
    with open(state / (slug + ".prompts"), "a", encoding="utf-8") as fh:
        fh.write("===== CALL %d %s =====\n%s\nARGV %s\n"
                 % (calls + 1, "review" if "-review-" in argv else "implement", text, argv))


# Review session (session id "<slug>-review-<stage>-run<N>", or "<slug>-review-run<N>"
# for the bare generic `review` stage): record the invocation the scenario asserts on,
# then answer with the REVIEW verdict protocol. Driven by the slug like every other
# branch: 19-revfail fails its first review round, everything else passes.
if "-review-" in argv:
    rev = (re.search(r"-review-([a-z]+)-run", argv)
           or re.search(r"rules-review-([a-z]+)\.md", argv))
    stage = rev.group(1) if rev else "?"
    print("review_invocation slug=%s stage=%s tools=%s rules=%s session=%s"
          % (slug, stage, flag_value("--tools"),
             flag_value("--append-system-prompt"), flag_value("--session-id")))
    rcounter = state / (slug + "-review-" + stage + ".count")
    rcalls = int(rcounter.read_text()) if rcounter.exists() else 0
    rcounter.write_text(str(rcalls + 1))
    if slug == "19-revfail" and rcalls == 0:
        print("REVIEW: FAIL")
        print("- src/main/Vuln.kt:7 - high - SQL built by string concatenation - "
              "use parameterised queries")
    elif slug == "29-revfind" and rcalls == 0:
        # Generic-review retry scenario: the first code-review round fails with a
        # finding, every later round passes.
        print("REVIEW: FAIL")
        print("- docs/29-revfind.md:1 - med - the docs page misses the edge-case list - "
              "add the boundary cases from the task file")
    elif slug == "31-revblock":
        # The 3-rejection guard scenario: every generic review round rejects.
        print("REVIEW: FAIL")
        print("- docs/31-revblock.md:1 - high - the change regresses the retry guard - "
              "rework the handling")
    elif slug == "32-revedit" and rcalls == 0:
        # Simulated reviewer-caused repo change: the harness working-tree snapshot
        # must turn this REVIEW: PASS into an automatic FAIL.
        (ROOT / "docs").mkdir(parents=True, exist_ok=True)
        (ROOT / "docs" / "reviewer-artifact.txt").write_text(
            "the reviewer touched the repo\n", encoding="utf-8")
        print("REVIEW: PASS")
    elif slug == "33-revignore" and rcalls == 0:
        # A gitignored build artifact (build/ is in the seeded .gitignore): it must
        # NOT count as a repo change, so the PASS stands.
        (ROOT / "build").mkdir(parents=True, exist_ok=True)
        (ROOT / "build" / "artifact.log").write_text("build output\n", encoding="utf-8")
        print("REVIEW: PASS")
    elif slug == "m-revedit" and rcalls == 0:
        # Multi-repo: a reviewer-caused change in the SECOND repo (web) must turn this
        # PASS into the automatic FAIL with a web/<path> finding.
        put("web/docs/reviewer-artifact.txt", "the reviewer touched web\n")
        print("REVIEW: PASS")
    else:
        print("REVIEW: PASS")
    sys.exit(0)

main_dir = ROOT / "src" / "main"
test_dir = ROOT / "src" / "test"

def colour_events(answer):
    """Pi-shaped JSONL session events: one block per kind of action."""
    return [
        {"type": "turn_start"},
        {"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta",
                                                            "delta": "planning the change"}},
        {"type": "tool_execution_start", "toolName": "bash", "args": {"command": "ls"}},
        {"type": "tool_execution_end", "toolName": "bash", "isError": False, "durationMs": 5,
         "result": {"content": [{"type": "text", "text": "docs"}]}},
        {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": answer}},
        {"type": "message_end", "message": {"role": "assistant",
                                           "content": [{"type": "text", "text": answer}]}},
        {"type": "turn_end"},
        {"type": "agent_end", "messages": []},
        {"type": "agent_settled", "aborted": False},
    ]


if slug == "01-alpha":
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Foo.kt").write_text("fun foo() = 1", encoding="utf-8")
    if retry:
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "FooTest.kt").write_text("fun testFoo() = true", encoding="utf-8")
        (ROOT / "green.flag").write_text("ok", encoding="utf-8")
        print("STATUS: DONE added Foo.kt and FooTest.kt, tests green")
    else:
        print("STATUS: DONE added Foo.kt (no test yet)")
elif slug == "02-beta":
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Bar.kt").write_text("fun bar() = 2", encoding="utf-8")
    print("STATUS: DONE added Bar.kt but the test command still fails")
elif slug == "03-gamma":
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / "notes.md").write_text("notes", encoding="utf-8")
    print("STATUS: DONE changed docs only")
elif slug == "04-delta":
    main_dir.mkdir(parents=True, exist_ok=True)
    test_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Delta.kt").write_text("fun delta() = 4", encoding="utf-8")
    (test_dir / "DeltaTest.kt").write_text("fun testDelta() = true", encoding="utf-8")
    print("STATUS: DONE changed Delta.kt plus DeltaTest.kt")
elif slug in ("08-color", "09-plain", "10-default"):
    # Emits Pi's JSONL session events so the runner's live view has one block per action kind.
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("colour notes", encoding="utf-8")
    for event in colour_events("STATUS: DONE changed docs/" + slug + ".md"):
        print(json.dumps(event))
elif slug == "05-eps":
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Eps.kt").write_text("fun eps() = 5", encoding="utf-8")
    print("STATUS: DONE changed Eps.kt and trusted my own STATUS line")
elif slug == "06-eta":
    main_dir.mkdir(parents=True, exist_ok=True)
    test_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Eta.kt").write_text("fun eta() = 6", encoding="utf-8")
    (test_dir / "EtaTest.kt").write_text("fun testEta() = true", encoding="utf-8")
    print("STATUS: DONE changed Eta.kt plus EtaTest.kt")
elif slug == "14-maxturn":
    # Emit one complete JSONL turn so the max_turns guard can be exercised.
    for event in colour_events("STATUS: DONE max turns test"):
        print(json.dumps(event))
elif slug in ("11-commit-pass", "12-commit-off"):
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("commit test notes", encoding="utf-8")
    print("STATUS: DONE added docs/" + slug + ".md")
elif slug == "13-commit-fail":
    print("STATUS: FAILED cannot complete this task")
elif slug == "19-revfail":
    # Review-retry scenario: source + test + green flag so verify stays green; the
    # review stage (driven above by the review counter) decides the outcome.
    main_dir.mkdir(parents=True, exist_ok=True)
    test_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Vuln.kt").write_text("fun vuln() = 19", encoding="utf-8")
    (test_dir / "VulnTest.kt").write_text("fun testVuln() = true", encoding="utf-8")
    (ROOT / "green.flag").write_text("ok", encoding="utf-8")
    print("STATUS: DONE added Vuln.kt plus VulnTest.kt")
elif slug in ("20-revgate", "22-revnone", "21-revgate", "23-revcli",
              "27-revcode", "28-revex", "29-revfind", "31-revblock",
              "32-revedit", "33-revignore", "34-revco"):
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("gate notes", encoding="utf-8")
    print("STATUS: DONE added docs/" + slug + ".md")
elif slug in ("24-prmr", "25-prfail", "26-prdirect", "27-prfm", "28-prcli", "48-prretry"):
    # Delivery scenarios (18/19): a docs change keeps the test requirement exempt, and the
    # scenarios pre-create green.flag so the verify command is green before delivery runs.
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("delivery notes", encoding="utf-8")
    print("STATUS: DONE added docs/" + slug + ".md")
elif slug == "m-verify":
    # Multi-repo verify (scoped `repos: api`): only api changes; the retry turns the
    # untouched web repo and the workspace-level check green.
    put("api/docs/verify.md", "api notes")
    if retry:
        put("green-web.flag", "ok")
        put("green-workspace.flag", "ok")
    print("STATUS: DONE changed api/docs/verify.md")
elif slug == "m-tests":
    # Multi-repo test presence: web's production change comes without a web test first.
    put("web/src/main/W.kt", "fun w() = 1")
    put("api/src/main/A.kt", "fun a() = 1")
    put("api/src/test/ATest.kt", "fun testA() = true")
    if retry:
        put("web/src/test/WTest.kt", "fun testW() = true")
    print("STATUS: DONE changed api and web sources")
elif slug in ("m-gate", "m-prgate", "m-rollback", "m-pr", "m-retry"):
    put("api/docs/" + slug + ".md", "api change")
    put("web/docs/" + slug + ".md", "web change")
    print("STATUS: DONE changed api and web docs")
elif slug == "m-scope":
    # Scoped to api: the first attempt strays into web, the retry removes the stray file.
    put("api/docs/scope.md", "api change")
    stray = ROOT / "web" / "docs" / "stray.md"
    if retry:
        if stray.exists():
            stray.unlink()
    else:
        put("web/docs/stray.md", "outside the task scope")
    print("STATUS: DONE changed api/docs/scope.md")
elif slug == "m-revedit":
    put("api/docs/revedit.md", "api change")
    print("STATUS: DONE changed api/docs/revedit.md")
else:
    print("STATUS: BLOCKED I need a decision from a human")
'''

CHECK_PY = '''"""Stand-in for the project test command: red until the fake agent makes it green."""
import pathlib
import sys

if pathlib.Path("green.flag").exists():
    print("checks passed")
    sys.exit(0)
print("checks failed")
print("1 test completed, 1 failed")
sys.exit(1)
'''

FAKE_CLAUDE_PY = r'''"""Stand-in for claude: emits canned stream-json events and mutates the fake repo.

The same offline pattern as fake_pi_launcher: no network, no real agent. Every
invocation is recorded in state/<slug>.args so the scenarios can assert on the
flags the runner passed (fresh session, bypass permissions, streaming, ...).
"""
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(".").resolve()
argv = sys.argv[1:]
joined = " ".join(argv)

# `claude --help` tells the runner which flags this build supports; list every flag
# the runner may pass so the recorded invocations see them instead of the runner
# skipping unsupported flags. --append-system-prompt-file is deliberately absent:
# the installed build (2.1.358) has no file variant, so the runner falls back to
# reading the rules file and passing its text.
if "--help" in argv:
    print("fake claude: -p --print --verbose --output-format F --include-partial-messages "
          "--permission-mode M --allow-dangerously-skip-permissions --no-session-persistence "
          "--session-id UUID --model M --effort L --tools LIST --allowedTools LIST "
          "--disallowedTools LIST --append-system-prompt TEXT --max-budget-usd N")
    sys.exit(0)

text = sys.stdin.read() if not sys.stdin.isatty() else ""
match = re.search(r"tasks/([0-9A-Za-z._-]+)\.md", joined + " " + text)
slug = match.group(1) if match else "?"
retry = "Previous attempt" in text


def flag_value(name):
    """Value of a --flag VALUE pair in this invocation ('' when absent)."""
    for i, part in enumerate(argv):
        if part == name and i + 1 < len(argv):
            return argv[i + 1]
    return ""


def has_flag(name):
    return name in argv


state = ROOT / "state"
state.mkdir(exist_ok=True)


def record(line):
    with open(state / (slug + ".args"), "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def emit(obj):
    print(json.dumps(obj))


def stream(etype, **kw):
    ev = {"type": etype}
    ev.update(kw)
    return {"type": "stream_event", "event": ev}


def emit_all(answer, rounds=2, think="planning the change", delay=0.0):
    """Canned stream-json: `rounds` assistant turns - each but the last a tool call
    with its result (the first also carries thinking), the last the answer - plus
    the final result event carrying the same text. `delay` seconds between turns
    mimics a real session streaming turn by turn."""
    emit({"type": "system", "subtype": "init", "session_id": "fake-session",
          "cwd": str(ROOT), "tools": ["Read", "Edit", "Write", "Bash"]})
    for i in range(rounds):
        if delay:
            time.sleep(delay)
        last = i == rounds - 1
        if last:
            emit(stream("content_block_start", index=0,
                        content_block={"type": "text", "text": ""}))
            emit(stream("content_block_delta", index=0,
                        delta={"type": "text_delta", "text": answer}))
            emit(stream("content_block_stop", index=0))
            emit(stream("message_stop"))
            emit({"type": "assistant", "message": {"role": "assistant",
                                                   "content": [{"type": "text",
                                                                "text": answer}]},
                  "session_id": "fake-session"})
        else:
            tool_id = "toolu_fake_%02d" % (i + 1)
            blocks = []
            if i == 0:
                emit(stream("content_block_start", index=0,
                            content_block={"type": "thinking", "thinking": ""}))
                emit(stream("content_block_delta", index=0,
                            delta={"type": "thinking_delta", "thinking": think}))
                emit(stream("content_block_stop", index=0))
                blocks.append({"type": "thinking", "thinking": think})
            emit(stream("content_block_start", index=1,
                        content_block={"type": "tool_use", "id": tool_id,
                                       "name": "Bash", "input": {}}))
            emit(stream("content_block_delta", index=1,
                        delta={"type": "input_json_delta",
                               "partial_json": json.dumps({"command": "ls"})}))
            emit(stream("content_block_stop", index=1))
            emit(stream("message_stop"))
            blocks.append({"type": "tool_use", "id": tool_id, "name": "Bash",
                           "input": {"command": "ls"}})
            emit({"type": "assistant", "message": {"role": "assistant",
                                                   "content": blocks},
                  "session_id": "fake-session"})
            emit({"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": tool_id,
                 "content": "docs", "is_error": False}]}})
    emit({"type": "result", "subtype": "success", "is_error": False,
          "num_turns": rounds, "session_id": "fake-session", "result": answer})


# Review session: the stdin carries "You are the review:<stage> reviewer" and the
# stage's rules file. Record the invocation the scenario asserts on (read-only tool
# allowlist, no bypass, fresh session, the rules text), then answer with the REVIEW
# verdict protocol through the result event.
if "reviewer for this task" in text:
    stage_m = re.search(r"rules-review-([a-z]+)\.md", text + " " + joined)
    stage = stage_m.group(1) if stage_m else "?"
    record("REVIEW stage=%s tools=%s permission_mode=%s session_persistence=%s "
           "session_id=%s rules_text=%s" % (
               stage,
               flag_value("--tools"),
               flag_value("--permission-mode") or "(none)",
               "no-session-persistence" if has_flag("--no-session-persistence") else "(missing)",
               flag_value("--session-id") or "(none)",
               flag_value("--append-system-prompt").replace("\n", "\\n")[:120],
           ))
    verdict = "REVIEW: PASS"
    emit({"type": "system", "subtype": "init", "session_id": "fake-session",
          "cwd": str(ROOT), "tools": ["Read", "Grep", "Glob", "LS"]})
    emit({"type": "assistant", "message": {"role": "assistant",
                                           "content": [{"type": "text",
                                                        "text": verdict}]},
          "session_id": "fake-session"})
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
          "session_id": "fake-session", "result": verdict})
    sys.exit(0)

counter = state / (slug + ".count")
calls = int(counter.read_text()) if counter.exists() else 0
counter.write_text(str(calls + 1))
record("IMPL call=%d retry=%s model=%s effort=%s permission_mode=%s companion=%s "
       "session_persistence=%s session_id=%s stream=%s verbose=%s partial=%s" % (
           calls + 1, "yes" if retry else "no",
           flag_value("--model") or "(none)",
           flag_value("--effort") or "(none)",
           flag_value("--permission-mode") or "(none)",
           "yes" if has_flag("--allow-dangerously-skip-permissions") else "no",
           "no-session-persistence" if has_flag("--no-session-persistence") else "(missing)",
           flag_value("--session-id") or "(none)",
           flag_value("--output-format") or "(text)",
           "yes" if has_flag("--verbose") else "no",
           "yes" if has_flag("--include-partial-messages") else "no",
       ))

main_dir = ROOT / "src" / "main"
test_dir = ROOT / "src" / "test"

if slug == "40-claudered":
    # Mirrors scenario 01: attempt 1 forgets the test (verify stays red), the retry
    # adds it plus the green flag.
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Foo.kt").write_text("fun foo() = 1", encoding="utf-8")
    if retry:
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "FooTest.kt").write_text("fun testFoo() = true", encoding="utf-8")
        (ROOT / "green.flag").write_text("ok", encoding="utf-8")
        emit_all("STATUS: DONE added Foo.kt and FooTest.kt, tests green")
    else:
        emit_all("STATUS: DONE added Foo.kt (no test yet)")
elif slug == "41-claudefail":
    # Mirrors scenario 02: claims DONE but the test command stays red -> bounded retries.
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Bar.kt").write_text("fun bar() = 2", encoding="utf-8")
    emit_all("STATUS: DONE added Bar.kt but the test command still fails")
elif slug == "42-claudestatus":
    # STATUS must be parsed from the result event alone: no assistant text message.
    emit({"type": "system", "subtype": "init", "session_id": "fake-session",
          "cwd": str(ROOT), "tools": ["Read"]})
    emit({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1,
          "session_id": "fake-session", "result": "STATUS: DONE result-event only"})
elif slug == "44-claudemax":
    # Many turns, streamed slowly, for the runner-side max_turns guard.
    emit_all("STATUS: DONE max turns test", rounds=4, delay=0.15)
else:
    # Default implement branch: a docs change keeps the test requirement exempt.
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("claude notes", encoding="utf-8")
    emit_all("STATUS: DONE changed docs/" + slug + ".md")
'''

FAKE_COPILOT_PY = r'''"""Stand-in for copilot: emits canned --output-format json events and mutates the fake repo.

The same offline pattern as fake_pi_launcher / fake_claude_launcher: no network, no
real agent. The events follow the schema verified on GitHub Copilot CLI 1.0.129
({type, id, timestamp, parentId, data, [ephemeral]}, deltas ephemeral, a closing
`result` event without text). Every invocation is recorded in state/<slug>.args so
the scenarios can assert on the flags and the prompt the runner passed.
"""
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(".").resolve()
argv = sys.argv[1:]

# `copilot --help` tells the runner which flags this build supports; list every flag
# the runner may pass (plus the session-reuse ones it must never pass, as the real
# build has them) so the recorded invocations see them.
if "--help" in argv:
    print("fake copilot: -p, --prompt <text> -s, --silent --output-format <format> "
          "--allow-all --allow-all-tools --allow-all-paths --allow-all-urls --yolo "
          "--no-ask-user --no-color --no-auto-update --trust-folder --model <model> "
          "--reasoning-effort <level> --context <tier> --available-tools [<tools>...] "
          "--excluded-tools [<tools>...] --add-dir <directory> -r, --resume [<value>] "
          "--continue --session-id <id> --connect [<sessionId>] --agent <agent>")
    sys.exit(0)


def flag_value(name):
    """Value of a --flag VALUE pair in this invocation ('' when absent)."""
    for i, part in enumerate(argv):
        if part == name and i + 1 < len(argv):
            return argv[i + 1]
    return ""


def flag_values(name):
    return [argv[i + 1] for i, part in enumerate(argv) if part == name and i + 1 < len(argv)]


def eq_value(name):
    """Value of a single-argument --flag=a,b,c ('(none)' when absent)."""
    for part in argv:
        if part.startswith(name + "="):
            return part.split("=", 1)[1]
    return "(none)"


def has_flag(name):
    return name in argv


prompt_arg = flag_value("-p") or flag_value("--prompt")
stdin_text = sys.stdin.read() if not sys.stdin.isatty() else ""
prompt = prompt_arg or stdin_text
match = re.search(r"tasks/([0-9A-Za-z._-]+)\.md", prompt)
slug = match.group(1) if match else "?"
retry = "Previous attempt" in prompt
silent = has_flag("-s") or has_flag("--silent")

state = ROOT / "state"
state.mkdir(exist_ok=True)


def record(line):
    with open(state / (slug + ".args"), "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def common_record():
    resumed = any(has_flag(f) for f in ("--resume", "-r", "--continue", "--session-id",
                                        "--connect"))
    allow_all = has_flag("--allow-all") or all(
        has_flag(f) for f in ("--allow-all-tools", "--allow-all-paths", "--allow-all-urls"))
    return ("available=%s allow_all=%s no_ask_user=%s resumed=%s copilot_agent=%s "
            "prompt_flag=%s multiline_argv=%s add_dirs=%s no_color=%s no_auto_update=%s "
            "trust_folder=%s output=%s silent=%s" % (
                eq_value("--available-tools"),
                "yes" if allow_all else "no",
                "yes" if has_flag("--no-ask-user") else "no",
                "yes" if resumed else "no",
                "yes" if has_flag("--agent") else "no",
                "yes" if prompt_arg else "no",
                "yes" if any("\n" in part for part in argv) else "no",
                ",".join(flag_values("--add-dir")) or "(none)",
                "yes" if has_flag("--no-color") else "no",
                "yes" if has_flag("--no-auto-update") else "no",
                "yes" if has_flag("--trust-folder") else "no",
                flag_value("--output-format") or "(text)",
                "yes" if silent else "no",
            ))


SEQ = [0]


def emit(etype, data=None, ephemeral=False):
    SEQ[0] += 1
    obj = {"type": etype, "id": "ev-%04d" % SEQ[0],
           "timestamp": "2026-12-31T12:00:00.%03dZ" % (SEQ[0] % 1000),
           "parentId": ("ev-%04d" % (SEQ[0] - 1)) if SEQ[0] > 1 else None,
           "data": data if data is not None else {}}
    if ephemeral:
        obj["ephemeral"] = True
    print(json.dumps(obj), flush=True)


def session_start(session_id):
    emit("session.start", {"sessionId": session_id,
                           "selectedModel": flag_value("--model") or "fake-default-model",
                           "copilotVersion": "1.0.129", "context": {"cwd": str(ROOT)}})
    emit("session.mcp_server_status_changed", {"serverName": "github-mcp-server",
                                               "status": "connected"}, ephemeral=True)
    emit("session.mcp_servers_loaded", {"servers": [{"name": "github-mcp-server"}]},
         ephemeral=True)
    emit("session.skills_loaded", {"skills": [], "errors": [], "warnings": []},
         ephemeral=True)
    emit("session.tools_updated", {"model": "fake"}, ephemeral=True)
    emit("instruction.update", {"name": "AGENTS.md", "content": "agents instructions"})
    # Real Copilot echoes the WHOLE prompt back (including the STATUS protocol text).
    emit("user.message", {"content": prompt, "turnId": "0"})


def finish(session_id, turns):
    emit("session.usage_checkpoint", {"totalPremiumRequests": turns})
    emit("assistant.idle", {}, ephemeral=True)
    print(json.dumps({"type": "result", "sessionId": session_id, "exitCode": 0,
                      "usage": {"premiumRequests": turns, "totalApiDurationMs": 10,
                                "sessionDurationMs": 20}}), flush=True)


def tool_turn(turn, think=None):
    """One model call that runs `ls` through the bash tool."""
    emit("assistant.turn_start", {"turnId": str(turn), "agentMode": "interactive"})
    emit("model.call_start", {"model": "fake", "turnId": str(turn)}, ephemeral=True)
    if think:
        rid = "r-%d" % turn
        emit("assistant.reasoning_delta", {"reasoningId": rid, "deltaContent": think},
             ephemeral=True)
        emit("assistant.reasoning", {"reasoningId": rid, "content": think})
    tool_id = "call-%d" % turn
    emit("assistant.tool_call_delta", {"toolCallId": tool_id, "toolName": "bash",
                                       "inputDelta": "{\"command\""}, ephemeral=True)
    emit("model.call_finished", {"turnId": str(turn)}, ephemeral=True)
    emit("assistant.message", {"messageId": "m-%d" % turn, "content": "",
                               "toolRequests": [{"toolCallId": tool_id, "name": "bash",
                                                 "arguments": {"command": "ls"}}],
                               "turnId": str(turn)})
    emit("tool.execution_start", {"toolCallId": tool_id, "toolName": "bash",
                                  "toolTitle": "Running command",
                                  "arguments": {"command": "ls"}, "turnId": str(turn)})
    emit("tool.execution_complete", {"toolCallId": tool_id, "success": True,
                                     "result": {"content": "docs"}})
    emit("assistant.turn_end", {"turnId": str(turn)})


def answer_turn(turn, answer, deltas=True):
    emit("assistant.turn_start", {"turnId": str(turn), "agentMode": "interactive"})
    mid = "m-%d" % turn
    if deltas:
        emit("assistant.message_start", {"messageId": mid}, ephemeral=True)
        half = len(answer) // 2
        for piece in (answer[:half], answer[half:]):
            emit("assistant.message_delta", {"messageId": mid, "deltaContent": piece},
                 ephemeral=True)
    emit("assistant.message", {"messageId": mid, "content": answer, "toolRequests": [],
                               "turnId": str(turn)})
    emit("assistant.turn_end", {"turnId": str(turn)})


def run_session(answer, rounds=2, think="planning the change", delay=0.0):
    """Canned session: `rounds` turns - each but the last a bash tool call (the first
    with reasoning), the last the streamed answer - framed by the housekeeping events
    and the closing result event (which carries no text). With -s only the answer."""
    if silent:
        print(answer)
        return
    session_id = "fake-copilot-%s-%d" % (slug, calls)
    session_start(session_id)
    for i in range(rounds):
        if delay:
            time.sleep(delay)
        if i == rounds - 1:
            answer_turn(i, answer)
        else:
            tool_turn(i, think if i == 0 else None)
    finish(session_id, rounds)


counter = state / (slug + ".count")
calls = int(counter.read_text()) if counter.exists() else 0
calls += 1
counter.write_text(str(calls))

# Review session: the prompt says "You are the <stage> reviewer". Record the
# invocation the scenario asserts on (tool allowlist, no allow-all, the inlined
# rules), then answer with the REVIEW verdict protocol.
if re.search(r"You are the \S+ reviewer", prompt):
    stage_m = re.search(r"rules-review-([a-z]+)\.md", prompt)
    title_m = re.search(r"# (\w+) review rules", stdin_text)
    record("REVIEW stage=%s rules_title=%s %s" % (
        stage_m.group(1) if stage_m else "?",
        title_m.group(1) if title_m else "(none)",
        common_record()))
    run_session("REVIEW: PASS", rounds=1)
    sys.exit(0)

record("IMPL call=%d retry=%s model=%s effort=%s excluded=%s task_inlined=%s "
       "rules_inlined=%s %s" % (
           calls, "yes" if retry else "no",
           flag_value("--model") or "(none)",
           flag_value("--reasoning-effort") or "(none)",
           eq_value("--excluded-tools"),
           "yes" if "BEGIN TASK FILE" in stdin_text else "no",
           "yes" if "fake rules used by the self-test" in stdin_text else "no",
           common_record()))

main_dir = ROOT / "src" / "main"
test_dir = ROOT / "src" / "test"

if slug == "50-copilotred":
    # Mirrors scenario 01: attempt 1 forgets the test (verify stays red), the retry
    # adds it plus the green flag.
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Foo.kt").write_text("fun foo() = 1", encoding="utf-8")
    if retry:
        test_dir.mkdir(parents=True, exist_ok=True)
        (test_dir / "FooTest.kt").write_text("fun testFoo() = true", encoding="utf-8")
        (ROOT / "green.flag").write_text("ok", encoding="utf-8")
        run_session("STATUS: DONE added Foo.kt and FooTest.kt, tests green")
    else:
        run_session("STATUS: DONE added Foo.kt (no test yet)")
elif slug == "51-copilotfail":
    # Mirrors scenario 02: claims DONE but the test command stays red -> bounded retries.
    main_dir.mkdir(parents=True, exist_ok=True)
    (main_dir / "Bar.kt").write_text("fun bar() = 2", encoding="utf-8")
    run_session("STATUS: DONE added Bar.kt but the test command still fails")
elif slug == "52-copilotstatus":
    # STATUS comes from the last NON-EMPTY assistant.message: an earlier draft message,
    # then the final one (full content only, no deltas), then an empty tool-request
    # message; the result event carries no text at all.
    session_id = "fake-copilot-%s-%d" % (slug, calls)
    session_start(session_id)
    emit("assistant.turn_start", {"turnId": "0"})
    emit("assistant.message", {"messageId": "m-draft",
                               "content": "STATUS: FAILED early draft that must not win",
                               "toolRequests": [], "turnId": "0"})
    emit("assistant.turn_end", {"turnId": "0"})
    answer_turn(1, "STATUS: DONE last-message wins", deltas=False)
    emit("assistant.turn_start", {"turnId": "2"})
    emit("assistant.message", {"messageId": "m-empty", "content": "", "toolRequests": [],
                               "turnId": "2"})
    emit("assistant.turn_end", {"turnId": "2"})
    finish(session_id, 3)
elif slug == "55-copilotnoanswer":
    # The session errors out before any assistant.message (e.g. "issue with the
    # selected model"): only the echoed prompt carries STATUS text, and it must not
    # be mistaken for the model's answer.
    session_id = "fake-copilot-%s-%d" % (slug, calls)
    session_start(session_id)
    emit("session.error", {"errorType": "model", "message": "issue with the selected model"})
    print(json.dumps({"type": "result", "sessionId": session_id, "exitCode": 1,
                      "usage": {"premiumRequests": 0}}), flush=True)
    sys.exit(1)
elif slug == "54-copilotmax":
    # Many turns, streamed slowly, for the runner-side max_turns guard.
    run_session("STATUS: DONE max turns test", rounds=4, delay=0.15)
else:
    # Default implement branch: a docs change keeps the test requirement exempt.
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("copilot notes", encoding="utf-8")
    run_session("STATUS: DONE changed docs/" + slug + ".md")
'''

TASKS_MD = {
    "01-alpha.md":"add a feature (the first pass forgets the test)",
    "02-beta.md": "claim DONE while the test command stays red",
    "03-gamma.md": "documentation only",
    "04-delta.md": "source change with a matching test",
    "07-theta.md": "a task that needs a human decision",
    "08-color.md": "colour the live console output per action kind",
    "14-maxturn.md": "test the max_turns guard",
}


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True)


def fake_pi_launcher(repo: Path) -> str:
    """Executable the runner can invoke instead of `pi` on this platform."""
    if os.name == "nt":
        path = repo / "fakepi.cmd"
        path.write_text('@echo off\r\npython "%~dp0fakepi.py" %*\r\n', encoding="utf-8")
    else:
        path = repo / "fakepi.sh"
        path.write_text('#!/bin/sh\nDIR="$(cd "$(dirname "$0")" && pwd)"\nexec python3 "$DIR/fakepi.py" "$@"\n',
                        encoding="utf-8")
        path.chmod(0o755)
    return str(path)


def fake_claude_launcher(repo: Path) -> str:
    """Executable the runner can invoke instead of `claude` on this platform.

    Same pattern as fake_pi_launcher, but running under the interpreter that runs
    the self-test (this machine may have python3 without a `python` binary).
    """
    if os.name == "nt":
        path = repo / "fakeclaude.cmd"
        path.write_text(f'@echo off\r\n"{sys.executable}" "%~dp0fakeclaude.py" %*\r\n',
                        encoding="utf-8")
    else:
        path = repo / "fakeclaude.sh"
        path.write_text(
            '#!/bin/sh\nDIR="$(cd "$(dirname "$0")" && pwd)"\n'
            f'exec "{sys.executable}" "$DIR/fakeclaude.py" "$@"\n',
            encoding="utf-8")
        path.chmod(0o755)
    return str(path)


def fake_copilot_launcher(repo: Path, name: str = "fakecopilot") -> str:
    """Executable the runner can invoke instead of `copilot` on this platform.

    Same pattern as fake_claude_launcher (the self-test's own interpreter); `name`
    lets a scenario make a second launcher for the --copilot-bin override, both
    running the same fakecopilot.py.
    """
    if os.name == "nt":
        path = repo / f"{name}.cmd"
        path.write_text(f'@echo off\r\n"{sys.executable}" "%~dp0fakecopilot.py" %*\r\n',
                        encoding="utf-8")
    else:
        path = repo / f"{name}.sh"
        path.write_text(
            '#!/bin/sh\nDIR="$(cd "$(dirname "$0")" && pwd)"\n'
            f'exec "{sys.executable}" "$DIR/fakecopilot.py" "$@"\n',
            encoding="utf-8")
        path.chmod(0o755)
    return str(path)


def setup_agent_layout(base: Path, name: str, config, green: bool = False) -> Harness:
    """Throwaway harness install + seeded repo + data dir with a given config.json.

    Carries every fake agent (fake pi, claude and copilot scripts) so a
    scenario can switch backends with the config `agent` key or `--agent`; the
    test command and git seeding match setup(). `config` is a dict or a
    callable taking the repo path (so it can wire up the fake launchers once the
    repo exists). Returns the Harness to run against.
    """
    repo = base / name
    harness = base / f"{name}-harness"
    data = base / f"{name}-data"
    harness.mkdir(parents=True)
    (data / "tasks").mkdir(parents=True, exist_ok=True)
    shutil.copy(str(RUNNER), str(harness / "runner.py"))
    (harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(harness)
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "check.py").write_text(CHECK_PY, encoding="utf-8")
    (repo / "fakepi.py").write_text(FAKE_PI_PY, encoding="utf-8")
    (repo / "fakeclaude.py").write_text(FAKE_CLAUDE_PY, encoding="utf-8")
    (repo / "fakecopilot.py").write_text(FAKE_COPILOT_PY, encoding="utf-8")
    if green:
        (repo / "green.flag").write_text("ok", encoding="utf-8")
    seed_git(repo)
    cfg = config(repo) if callable(config) else dict(config)
    (data / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return Harness(repo=repo, harness=harness, data=data)


def selftest_config(repo: Path) -> dict:
    """The shared test config: fake pi, a red-until-green test command, 2 attempts."""
    return {
        "pi_bin": fake_pi_launcher(repo),
        "timeout_seconds": 120,
        "log_tail_lines": 5,
        "verify_timeout_seconds": 60,
        "max_attempts": 2,
        "verify_commands": [f'"{sys.executable}" check.py'],
        "require_tests": True,
        "source_globs": ["src/main/*"],
        "test_globs": ["src/test/*"],
    }


def write_task_fixtures(tasks_dir: Path) -> None:
    for name, task in TASKS_MD.items():
        (tasks_dir / name).write_text(
            f'---\nstatus: todo\nattempts: 0\ntitle: "{name[3:-3]}"\n---\n\n## Task\n\n{task}\n',
            encoding="utf-8",
        )


def seed_git(repo: Path) -> bool:
    """git init plus a seed commit for a throwaway repo; False when git cannot be used."""
    have_git = git(repo, "init", "-q").returncode == 0
    if have_git:
        git(repo, "config", "user.email", "selftest@example.com")
        git(repo, "config", "user.name", "selftest")
        (repo / "README.md").write_text("fake repo for the runner self-test\n", encoding="utf-8")
        # The fake agents' bookkeeping (state/) and build outputs (build/) are test
        # scaffolding, not repo work product: gitignoring them keeps the generic
        # review's working-tree enforcement (tree_snapshot) from counting them as
        # repo changes, exactly like gitignored build artifacts in a real project.
        (repo / ".gitignore").write_text("state/\nbuild/\n", encoding="utf-8")
        git(repo, "add", "-A")
        commit = git(repo, "commit", "-q", "-m", "seed")
        have_git = commit.returncode == 0
    if not have_git:
        print("note: git unavailable, the test-presence check cannot be exercised")
    return have_git


def write_review_rules(harness: Path) -> None:
    """Copy the harness's review rules files into a throwaway harness install.

    The review stages append them to the review session exactly like rules.md, so the
    self-test harness must carry them for the recorded invocations to name them.
    """
    for name in ("rules-review-code.md", "rules-review-security.md",
                 "rules-review-performance.md"):
        shutil.copy(str(HERE / name), str(harness / name))


# The delivery scenarios (18/19) set this fake personal access token in the environment and
# then grep everything the runner produced for it: it must never appear in config files,
# logs or console output (the stub's own request record is the one place it is expected).
PR_TOKEN = "glpat-selftest-fake-token-000"
PR_MR_URL = "https://gitlab.example/group/project/-/merge_requests/1"


class GitLabStub:
    """stdlib http.server stand-in for the GitLab REST v4 API - no network involved.

    Records every request (method, request path, PRIVATE-TOKEN header, JSON payload) so
    the scenarios can assert what the runner sent. A POST creates a merge request and
    answers with a web_url (status 201) or a configured error status; a second POST for
    the same project + source branch while that MR is open answers 409, like GitLab.
    GET .../merge_requests?source_branch=&state=opened lists the open MRs of a branch,
    PUT .../merge_requests/:iid updates a description. `per_project` gives each project
    its own web_url (.../<project>/-/merge_requests/<iid>) instead of the fixed one, and
    `fail_first_post` names project path segments whose first POST answers 500, and
    `create_then_fail` those whose first POST creates the MR but still answers 500 (a
    lost response: the retry's POST then gets the 409).
    Listens on an ephemeral localhost port for the scenario's lifetime (context manager).
    """

    def __init__(self, status: int = 201, web_url: str = PR_MR_URL,
                 per_project: bool = False, fail_first_post: tuple = (),
                 create_then_fail: tuple = ()):
        self.status = status
        self.web_url = web_url
        self.per_project = per_project
        self.fail_first_post = set(fail_first_post)
        self.create_then_fail = set(create_then_fail)
        self.requests: list[dict] = []
        self.mrs: list[dict] = []  # created MRs: project, iid, source_branch, web_url, description
        self._server = None
        self._thread = None

    def __enter__(self) -> "GitLabStub":
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def _record(self, method: str) -> dict:
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    payload = json.loads(raw.decode("utf-8") or "{}")
                except json.JSONDecodeError:
                    payload = {"_raw": raw.decode("utf-8", errors="replace")}
                stub.requests.append({
                    "method": method,
                    "path": self.path,
                    "token": self.headers.get("PRIVATE-TOKEN", ""),
                    "payload": payload,
                })
                return payload

            def _answer(self, status: int, obj) -> None:
                body = json.dumps(obj).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _project(self) -> str:
                m = re.match(r"^/api/v4/projects/([^/]+)/merge_requests", self.path)
                return m.group(1) if m else ""

            def do_POST(self):
                payload = self._record("POST")
                project = self._project()
                if stub.status != 201:
                    self._answer(stub.status, {"message": f"{stub.status} stub error"})
                    return
                if project in stub.fail_first_post:
                    stub.fail_first_post.discard(project)
                    self._answer(500, {"message": "500 stub error (first call)"})
                    return
                branch = payload.get("source_branch", "")
                if any(mr["project"] == project and mr["source_branch"] == branch
                       for mr in stub.mrs):
                    self._answer(409, {"message": ["Another open merge request already "
                                                   "exists for this source branch"]})
                    return
                iid = 1 + sum(1 for mr in stub.mrs if mr["project"] == project)
                if not stub.per_project:
                    iid = len(stub.requests)
                url = (f"https://gitlab.example/{urllib.parse.unquote(project)}"
                       f"/-/merge_requests/{iid}") if stub.per_project else stub.web_url
                stub.mrs.append({"project": project, "iid": iid, "source_branch": branch,
                                 "web_url": url,
                                 "description": payload.get("description", "")})
                if project in stub.create_then_fail:
                    stub.create_then_fail.discard(project)
                    self._answer(500, {"message": "500 stub error (after creating the MR)"})
                    return
                self._answer(201, {"iid": iid, "web_url": url})

            def do_GET(self):
                self._record("GET")
                project = self._project()
                query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                branch = (query.get("source_branch") or [""])[0]
                found = [{"iid": mr["iid"], "web_url": mr["web_url"]} for mr in stub.mrs
                         if mr["project"] == project and mr["source_branch"] == branch]
                self._answer(200, found)

            def do_PUT(self):
                payload = self._record("PUT")
                project = self._project()
                m = re.search(r"/merge_requests/(\d+)$", self.path)
                for mr in stub.mrs:
                    if m and mr["project"] == project and mr["iid"] == int(m.group(1)):
                        mr["description"] = payload.get("description", mr["description"])
                        self._answer(200, {"iid": mr["iid"], "web_url": mr["web_url"]})
                        return
                self._answer(404, {"message": "404 Not found"})

            def log_message(self, fmt, *args):  # keep the self-test output clean
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc) -> bool:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=10)
        return False

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"


FAKE_GLAB_PY = r'''"""Stand-in for glab (scenario 49): `glab api` forwards to the self-test's GitLab stub
(SELFTEST_GLAB_STUB_URL) and prints like `glab api --include`; `glab auth status` is
logged in iff SELFTEST_GLAB_LOGGED_IN=1. Every call is appended to SELFTEST_GLAB_LOG."""
import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    args = sys.argv[1:]
    with open(os.environ["SELFTEST_GLAB_LOG"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"argv": args, "has_token": bool(os.environ.get("GITLAB_TOKEN")),
                             "no_prompt": os.environ.get("GLAB_NO_PROMPT", "")}) + "\n")
    if args[:2] == ["auth", "status"]:
        return 0 if os.environ.get("SELFTEST_GLAB_LOGGED_IN") == "1" else 1
    if not args or args[0] != "api":
        return 2
    method, endpoint, body, i = "GET", "", None, 1
    while i < len(args):
        arg = args[i]
        if arg in ("--method", "--hostname"):
            method = args[i + 1] if arg == "--method" else method
            i += 2
        elif arg == "--input":
            body = sys.stdin.read().encode("utf-8")
            i += 2
        elif arg.startswith("-"):
            i += 1
        else:
            endpoint, i = arg, i + 1
    token = os.environ.get("GITLAB_TOKEN") or "glab-stored-login"
    request = urllib.request.Request(
        os.environ["SELFTEST_GLAB_STUB_URL"] + "/api/v4/" + endpoint, data=body, method=method,
        headers={"PRIVATE-TOKEN": token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request) as response:
            status, text = response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status, text = exc.code, exc.read().decode("utf-8")
    sys.stdout.write(f"HTTP/1.1 {status} Stub\nContent-Type: application/json\n\n{text}")
    if status >= 400:
        sys.stderr.write(f"glab: stub error (HTTP {status})\n")
        return 1
    return 0


sys.exit(main())
'''


def fake_glab_launcher(where: Path) -> str:
    """Executable the runner can invoke as glab_bin (fakeglab.py, this interpreter)."""
    (where / "fakeglab.py").write_text(FAKE_GLAB_PY, encoding="utf-8")
    if os.name == "nt":
        path = where / "fakeglab.cmd"
        path.write_text(f'@echo off\r\n"{sys.executable}" "%~dp0fakeglab.py" %*\r\n',
                        encoding="utf-8")
    else:
        path = where / "fakeglab.sh"
        path.write_text(
            '#!/bin/sh\nDIR="$(cd "$(dirname "$0")" && pwd)"\n'
            f'exec "{sys.executable}" "$DIR/fakeglab.py" "$@"\n',
            encoding="utf-8")
        path.chmod(0o755)
    return str(path)


def setup_pr_repo(base: Path, name: str, config_extra: dict | None = None) -> tuple:
    """Throwaway repo + harness install + external data dir + bare `origin`, for the pr
    scenarios.

    The repo is seeded like setup()'s, its default branch is pushed to the bare origin,
    green.flag is pre-created so the fake test command is green (delivery runs after a
    verified DONE), and hook.py records the on_done hook's arguments. Returns
    (Harness, default_branch_name); the config carries the shared delivery keys, the
    caller fills in gitlab_url/delivery via config_extra.
    """
    repo = base / name
    harness = base / f"{name}-harness"
    data = base / f"{name}-data"
    harness.mkdir(parents=True)
    (data / "tasks").mkdir(parents=True, exist_ok=True)
    shutil.copy(str(RUNNER), str(harness / "runner.py"))
    (harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(harness)
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "check.py").write_text(CHECK_PY, encoding="utf-8")
    (repo / "fakepi.py").write_text(FAKE_PI_PY, encoding="utf-8")
    (repo / "green.flag").write_text("ok", encoding="utf-8")
    (repo / "hook.py").write_text(
        "import sys\n"
        "with open('hook-args.txt', 'w', encoding='utf-8') as f:\n"
        "    f.write(' '.join(sys.argv[1:]) + '\\n')\n",
        encoding="utf-8",
    )

    seed_git(repo)
    default_branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    origin = base / f"{name}-origin.git"
    git(repo, "init", "--bare", "-q", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "-u", "origin", default_branch)

    config = selftest_config(repo)
    config.update({
        "gitlab_project_id": "group/project",
        "gitlab_token_env": "SELFTEST_GITLAB_TOKEN",
        # The stub speaks plain HTTP: the urllib client; scenario 49 switches to glab.
        "gitlab_client": "api",
        # The MR target is this repo's actual default branch (master or main, depending
        # on the machine's git config); config_extra may still override it.
        "default_branch": default_branch,
    })
    if config_extra:
        config.update(config_extra)
    (data / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    return Harness(repo=repo, harness=harness, data=data), default_branch


MULTI_CHECK_PY = '''"""Stand-in for one repo's (or the workspace's) test command in the multi-repo scenarios.

`mcheck.py <label>` appends "<label> <cwd>" to verify-log.txt next to itself and is green
iff green-<label>.flag exists there (the workspace), so each repo turns red/green alone.
"""
import pathlib
import sys

label = sys.argv[1]
ws = pathlib.Path(__file__).resolve().parent
with open(ws / "verify-log.txt", "a", encoding="utf-8") as fh:
    fh.write(label + " " + pathlib.Path.cwd().resolve().as_posix() + "\\n")
if (ws / ("green-" + label + ".flag")).exists():
    print(label + " checks passed")
    sys.exit(0)
print(label + " checks failed")
print("1 test completed, 1 failed")
sys.exit(1)
'''


class MultiLayout:
    """A multi-repo throwaway layout (see setup_multi)."""

    def __init__(self, ws: Path, repos: dict, harness: Path, data: Path, registry: Path,
                 default_branch: str):
        self.ws = ws
        self.repos = repos
        self.harness = harness
        self.data = data
        self.registry = registry
        self.default_branch = default_branch
        self.seeds = {name: git(path, "rev-parse", "HEAD").stdout.strip()
                      for name, path in repos.items()}
        self.h = Harness(repo=ws, harness=harness, data=data)
        self.h.locate = ["--project", "crm", "--registry", str(registry)]

    def task(self, slug: str, title: str, meta: str = "") -> None:
        (self.h.tasks / f"{slug}.md").write_text(
            f'---\nstatus: todo\nattempts: 0\ntitle: "{title}"\n{meta}---\n\n'
            f"## Task\n\n{title}\n", encoding="utf-8")

    def prompts(self, slug: str, kind: str = "implement") -> list[str]:
        """The prompts the fake pi received for `slug`, one per call of `kind`."""
        path = self.ws / "state" / f"{slug}.prompts"
        if not path.exists():
            return []
        calls = re.split(r"^===== CALL \d+ (implement|review) =====\n",
                         path.read_text(encoding="utf-8"), flags=re.M)
        return [calls[i + 1] for i in range(1, len(calls) - 1, 2) if calls[i] == kind]

    def verify_log(self) -> list[str]:
        path = self.ws / "verify-log.txt"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def setup_multi(base: Path, name: str, repo_names: tuple = ("api", "web"),
                config_extra: dict | None = None, repo_blocks: dict | None = None,
                green: tuple | None = None, workspace: bool = True) -> MultiLayout:
    """A multi-repo throwaway layout: a harness install, a workspace dir holding one git
    repo per name (each seeded and pushed to its own bare `origin`; the first one
    carries an AGENTS.md), a data dir whose config.json has a `repos` block with each
    repo's own verify command (mcheck.py <repo>, red/green per repo through the
    green-<label>.flag files in the workspace) plus a workspace-level one, and a
    registry whose `crm` entry uses `repos` (+ `workspace` unless workspace=False).

    The fake pi runs with cwd = the workspace, so its writes to api/... and web/... land
    in the repos and its state/ bookkeeping stays outside every repo. repo_blocks
    merges into the per-repo config blocks (a None value drops the key); green lists the
    labels whose check starts green (default: every repo and the workspace).
    """
    ws = base / name
    harness = base / f"{name}-harness"
    data = base / f"{name}-data"
    harness.mkdir(parents=True)
    (data / "tasks").mkdir(parents=True, exist_ok=True)
    shutil.copy(str(RUNNER), str(harness / "runner.py"))
    (harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(harness)
    ws.mkdir(parents=True)
    (ws / "mcheck.py").write_text(MULTI_CHECK_PY, encoding="utf-8")
    (ws / "fakepi.py").write_text(FAKE_PI_PY, encoding="utf-8")
    (ws / "hook.py").write_text(
        "import sys\n"
        "with open('hook-args.txt', 'w', encoding='utf-8') as f:\n"
        "    f.write(' '.join(sys.argv[1:]) + '\\n')\n",
        encoding="utf-8",
    )
    repos: dict = {}
    default_branch = ""
    for repo_name in repo_names:
        repo = ws / repo_name
        repo.mkdir()
        if repo_name == repo_names[0]:
            (repo / "AGENTS.md").write_text(f"# {repo_name}: run mcheck\n", encoding="utf-8")
        seed_git(repo)
        default_branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        origin = base / f"{name}-origins" / f"{repo_name}.git"
        origin.parent.mkdir(parents=True, exist_ok=True)
        git(repo, "init", "--bare", "-q", str(origin))
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "push", "-q", "-u", "origin", default_branch)
        repos[repo_name] = repo
    for label in (green if green is not None else (*repo_names, "workspace")):
        (ws / f"green-{label}.flag").write_text("ok", encoding="utf-8")

    check_script = (ws / "mcheck.py").as_posix()
    blocks = {repo_name: {
        "verify_commands": [f'"{sys.executable}" "{check_script}" {repo_name}'],
        "source_globs": ["src/main/*"],
        "test_globs": ["src/test/*"],
        "gitlab_project_id": f"group/crm-{repo_name}",
    } for repo_name in repo_names}
    for repo_name, extra in (repo_blocks or {}).items():
        block = blocks.setdefault(repo_name, {})
        for key, value in extra.items():
            if value is None:
                block.pop(key, None)
            else:
                block[key] = value
    config = {
        "pi_bin": fake_pi_launcher(ws),
        "timeout_seconds": 120,
        "log_tail_lines": 5,
        "verify_timeout_seconds": 60,
        "max_attempts": 2,
        "verify_commands": [f'"{sys.executable}" mcheck.py workspace'],
        "require_tests": True,
        "gitlab_token_env": "SELFTEST_GITLAB_TOKEN",
        "gitlab_client": "api",
        "default_branch": default_branch,
        "repos": blocks,
    }
    config.update(config_extra or {})
    (data / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    entry = {"repos": {n: p.as_posix() for n, p in repos.items()}, "data": data.as_posix()}
    if workspace:
        entry["workspace"] = ws.as_posix()
    registry = base / f"{name}-registry.json"
    registry.write_text(json.dumps({"projects": {"crm": entry}}, indent=2), encoding="utf-8")
    return MultiLayout(ws, repos, harness, data, registry, default_branch)


def setup(base: Path) -> dict:
    """The standard external layout under one temp base, for every scenario.

    harness/   the harness install: runner.py + the rules files
    repo/      a throwaway git repo, seeded
    data/      the external data dir: config.json + tasks/ fixtures
    """
    harness = base / "harness"
    harness.mkdir(parents=True, exist_ok=True)
    shutil.copy(str(RUNNER), str(harness / "runner.py"))
    (harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(harness)

    repo = base / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    config = selftest_config(repo)  # writes the fake pi launcher into repo/
    (repo / "check.py").write_text(CHECK_PY, encoding="utf-8")
    (repo / "fakepi.py").write_text(FAKE_PI_PY, encoding="utf-8")

    data = base / "data"
    (data / "tasks").mkdir(parents=True, exist_ok=True)
    (data / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    write_task_fixtures(data / "tasks")

    seed_git(repo)
    return config


def setup_global(base: Path) -> dict:
    """setup()'s layout plus the registry pieces, for scenarios 15, 16 and 17.

    data2/                            a second data dir, so the explicit --registry run
                                      cannot pass by silently using the default one
    harness-data/projects.json        the registry at the sibling-default convention
                                      (ROOT.parent of the copied harness), so scenario 16
                                      exercises default resolution, not just --registry
    registry-alt.json                 an alternate registry sending `demo` to data2/
    """
    config = setup(base)
    repo = base / "repo"
    data = base / "data"

    data2 = base / "data2"
    (data2 / "tasks").mkdir(parents=True, exist_ok=True)
    (data2 / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    write_task_fixtures(data2 / "tasks")

    registry = {"projects": {"demo": {"repo": repo.as_posix(), "data": data.as_posix()}}}
    (base / "harness-data").mkdir(parents=True, exist_ok=True)
    (base / "harness-data" / "projects.json").write_text(
        json.dumps(registry, indent=2), encoding="utf-8"
    )
    alt_registry = {"projects": {"demo": {"repo": repo.as_posix(), "data": data2.as_posix()}}}
    (base / "registry-alt.json").write_text(json.dumps(alt_registry, indent=2), encoding="utf-8")
    return config


def load_runner(path: Path, name: str):
    """Import runner.py as a module so the self-test can call its pieces directly."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class Harness:
    """One throwaway repo, the harness install that drives it and its external data dir.

    The standard layout: the runner is invoked with --repo <repo> --data-dir <data>, so
    tasks/, archived-tasks/, sessions/, logs/ and config.json all live in the data dir -
    never in the repo and never in the harness install.
    """

    def __init__(self, repo: Path, harness: Path, data: Path):
        self.repo = repo
        self.harness = harness
        self.data = data
        self.tasks = self.data / "tasks"
        self.archived = self.data / "archived-tasks"
        self.logs = self.data / "logs"
        # The location flags every run carries, unless a scenario passes locate=... itself.
        self.locate = ["--repo", str(repo), "--data-dir", str(data)]

    def run(self, slug: str, *extra: str, locate: list | None = None) -> subprocess.CompletedProcess:
        flags = self.locate if locate is None else locate
        proc = subprocess.run(
            [sys.executable, str(self.harness / "runner.py"), "--only", slug, *flags, *extra],
            cwd=str(self.repo), capture_output=True, text=True,
        )
        print(proc.stdout[-1800:])
        if proc.stderr.strip():
            print("STDERR:", proc.stderr[-300:].strip())
        return proc

    def read(self, name: str) -> tuple[str, int, str]:
        path = self.tasks / name if (self.tasks / name).exists() else self.archived / name
        body = path.read_text(encoding="utf-8")
        status = re.search(r"^status:\s*(\S+)", body, re.M).group(1)
        attempts = int(re.search(r"^attempts:\s*(\d+)", body, re.M).group(1))
        return status, attempts, body

    def log(self, name: str) -> str:
        return (self.logs / name).read_text(encoding="utf-8")


# The harness's own state dirs: every one of them must live under DATA, never inside the
# repo or the harness install. The fake pi's own writes (src/, state/, green.flag) are the
# task's work product, not harness state.
_STATE_DIRS = ("tasks", "archived-tasks", "sessions", "logs")


def assert_clean_states(h: Harness) -> None:
    """Regression guard: the runner left no harness state inside the repo or the install.

    Asserts the absence of state dirs where a regressed runner would have written them,
    not just the presence under DATA.
    """
    assert not (h.repo / ".harness-loop").exists(), \
        "the runner must not create .harness-loop/ inside the repo"
    for name in _STATE_DIRS:
        assert not (h.repo / name).exists(), \
            f"the runner must not create {name}/ inside the repo"
        assert not (h.harness / name).exists(), \
            f"the harness install must not gain {name}/"


def main() -> int:
    if not RUNNER.is_file():
        print(f"error: {RUNNER} not found", file=sys.stderr)
        return 2

    # The colour scenarios (09, 26, 35) assert --color behaviour, which an ambient
    # NO_COLOR / FORCE_COLOR from the calling shell would override; keep runs hermetic.
    os.environ.pop("NO_COLOR", None)
    os.environ.pop("FORCE_COLOR", None)

    # .resolve() up front: on macOS the tmpdir lives under the /var -> /private/var symlink
    # and the runner resolves --repo/--data-dir before printing them, so scenarios 17 and 21
    # (which compare these paths) need the resolved spelling everywhere.
    base = Path(tempfile.mkdtemp(prefix="harness-selftest-")).resolve()
    repo = base / "repo"
    print(f"throwaway repo: {repo}")
    # Scenario 16 resolves the registry through the sibling-default convention; a
    # HARNESS_REGISTRY in the environment would shadow it.
    saved_registry = os.environ.pop("HARNESS_REGISTRY", None)
    failures: list[str] = []
    try:
        setup(base)
        h = Harness(repo=repo, harness=base / "harness", data=base / "data")
        git_available = (repo / ".git").is_dir()

        # 02 first: it needs the test command to still be red (scenario 01 makes it green).
        check("02 red tests forever: max_attempts then failed, never archived", scenario_02, h, failures)
        check("01 red tests: retried on the same task, archived when green", scenario_01, h, failures)
        check("03 docs only: exempt from the test requirement", scenario_03, h, failures)
        check("04 source change with a test: accepted at once", scenario_04, h, failures)
        check("05 escape hatch: --no-verify --no-require-tests", scenario_05, h, failures)
        check("06 blocked: no retry, waits for a human", scenario_06, h, failures)
        if git_available:
            check("07 broken frontmatter and 'depends_on: nothing'", scenario_07, h, failures)
        check("14 depends_on: tasks queued in dependency order, not skipped", scenario_14, h, failures)
        check("08 live view colours: one per action kind, logs stay plain", scenario_08, h, failures)
        check("13 max_turns: session ends at a turn boundary", scenario_13, h, failures)
        check("09 colour run end to end: --color always, --no-color, piped default", scenario_09, h, failures)
        if git_available:
            check("10 commit=true: git commit made after verified DONE", scenario_10, h, failures)
            check("11 --no-commit: HEAD unchanged after DONE", scenario_11, h, failures)
            check("12 commit=true on failing task: HEAD unchanged", scenario_12, h, failures)

        # 15, 16 and 17 need the registry-backed layout (setup_global): a second throwaway
        # base with its own harness, repo, data dir and registry. They are git-free (the
        # data-dir mechanics and --dry-run need no git), so they run even when
        # git_available is False.
        gbase = base / "global"
        setup_global(gbase)
        gh = Harness(repo=gbase / "repo", harness=gbase / "harness", data=gbase / "data")
        check("15 external data dir: --repo/--data-dir keep all state outside the repo",
              scenario_15, gh, failures)
        check("16 registry + usage errors: --project resolves repo+data; bad usage exits 2",
              scenario_16, gh, failures)
        check("17 task reference: absolute when the task file lives in the data dir",
              scenario_17, gh, failures)

        # 20 and 21: the review-stage pipeline. They run on the standard layout and rely on
        # the green flag scenario 01 left behind (verify must pass for the reviews to run).
        check("20 review FAIL: findings retried verbatim, PASS archives, no attempt inflation",
              scenario_20, h, failures)
        check("21 review gating + tools: read-only invocation, default pipeline, verify kept",
              scenario_21, h, failures)
        # 27-30: the generic `review` stage (default pipeline after verify), its
        # findings/retry flow, the 3-rejection human-intervention guard and the
        # working-tree-change enforcement. 30 needs git (the tree snapshots).
        check("27 generic review: default pipeline, session/log naming, rules file, tools",
              scenario_27, h, failures)
        check("28 generic review findings: retried verbatim via prior_note",
              scenario_28, h, failures)
        check("29 review-rejection guard: 3 rejections -> BLOCKED, independent of attempts",
              scenario_29, h, failures)
        if git_available:
            check("30 reviewer tree enforcement: repo change -> auto FAIL, gitignored does not",
                  scenario_30, h, failures)
        # 18 and 19: the pr delivery mode against a fake GitLab (stdlib http.server). They
        # need git (branch, commit, push) and their own throwaway repos with a bare origin,
        # so they stay behind the git_available guard like 10/11/12.
        if git_available:
            check("18 pr delivery happy path: harness branch, fake GitLab MR, on_done hook",
                  scenario_18, h, failures)
            check("19 pr delivery failure: 401 fails the task; direct+commit regression",
                  scenario_19, h, failures)

        # 22-26: the Claude Code agent backend, against the fake claude launcher
        # (same offline pattern as the pi scenarios). Each gets its own throwaway
        # layout carrying both fake agents; the configs below wire up the launchers.
        def agent_config(repo: Path, **overrides) -> dict:
            config = {
                "pi_bin": fake_pi_launcher(repo),
                "claude": {"claude_bin": fake_claude_launcher(repo),
                           "model": "claude-test-model"},
                "copilot": {"copilot_bin": fake_copilot_launcher(repo),
                            "model": "copilot-test-model"},
                "timeout_seconds": 120,
                "log_tail_lines": 5,
                "verify_timeout_seconds": 60,
                "max_attempts": 2,
                "verify_commands": [f'"{sys.executable}" check.py'],
                "require_tests": True,
                "source_globs": ["src/main/*"],
                "test_globs": ["src/test/*"],
            }
            config.update(overrides)
            return config

        vh = setup_agent_layout(base, "agent-v", agent_config)
        check("22 agent selection: config blocks, --agent override, invalid falls back to pi",
              scenario_22, vh, failures)
        wh = setup_agent_layout(base, "claude-w", lambda repo: agent_config(repo, agent="claude"))
        check("23 claude end to end: retry with prior_note, bounded attempts, result-event STATUS",
              scenario_23, wh, failures)
        xh = setup_agent_layout(base, "claude-x",
                                lambda repo: agent_config(repo, agent="claude"), green=True)
        check("24 claude review: read-only tool allowlist, no bypass, rules travel",
              scenario_24, xh, failures)
        yh = setup_agent_layout(base, "claude-y", lambda repo: agent_config(repo, agent="claude"))
        check("25 claude max_turns: enforced runner-side at a safe boundary",
              scenario_25, yh, failures)
        zh = setup_agent_layout(base, "claude-z", lambda repo: agent_config(repo, agent="claude"))
        check("26 claude live view: colours per kind, plain transcript, escape-free logs",
              scenario_26, zh, failures)

        # 31-35: the GitHub Copilot CLI agent backend, against the fake copilot
        # launcher (same offline pattern), each on its own throwaway layout.
        ch = setup_agent_layout(base, "copilot-v", agent_config)
        check("31 copilot agent selection: block, --agent copilot, --copilot-bin, effort map",
              scenario_31, ch, failures)
        ch = setup_agent_layout(base, "copilot-w",
                                lambda repo: agent_config(repo, agent="copilot"))
        check("32 copilot end to end: retry with prior_note, last-message STATUS, fresh sessions",
              scenario_32, ch, failures)
        ch = setup_agent_layout(base, "copilot-x",
                                lambda repo: agent_config(repo, agent="copilot"), green=True)
        check("33 copilot review: read-only available-tools, generic shell + allow-all",
              scenario_33, ch, failures)
        ch = setup_agent_layout(base, "copilot-y",
                                lambda repo: agent_config(repo, agent="copilot"))
        check("34 copilot max_turns: enforced runner-side at a safe boundary",
              scenario_34, ch, failures)
        ch = setup_agent_layout(base, "copilot-z",
                                lambda repo: agent_config(repo, agent="copilot"))
        check("35 copilot live view: colours, no duplicated text, housekeeping ignored",
              scenario_35, ch, failures)

        # 50: the modulator role passthrough (pi flags, claude MODULATOR_ROLE env,
        # copilot skipped - no official adapter). Git-free like the dry-run checks.
        mh = setup_agent_layout(base, "mod-v", agent_config)
        check("50 modulator roles: pi flags, claude env role, copilot ignored",
              scenario_50, mh, failures)

        # 36-47: multi-repo projects. Each builds its own throwaway layout (setup_multi:
        # a workspace with api/web git repos, bare origins, per-repo verify commands and
        # a `repos` registry entry); 48 and 49 are single-repo pr scenarios (setup_pr_repo).
        # They all need git.
        if git_available:
            mbase = base / "multi"
            mbase.mkdir()
            for label, fn in (
                ("36 multi-repo registry: repos+workspace, startup line, legacy form, bad shapes exit 2",
                 scenario_36),
                ("37 per-repo config: blocks apply, default_branch inherits, others do not, warnings",
                 scenario_37),
                ("38 verify covers all repos: right cwd, scoped task, untouched red repo, notes",
                 scenario_38),
                ("39 test presence per repo: the repo missing its test is named",
                 scenario_39),
                ("40 atomic gate direct: red web -> no commit/push anywhere; green -> one each",
                 scenario_40),
                ("41 atomic gate pr: red verify -> no branch, push or MR in any repo",
                 scenario_41),
                ("42 local-phase rollback: failed commit in web soft-resets api, branch restored",
                 scenario_42),
                ("43 pr delivery across repos: branches, push-after-commit, MRs, PUT links, hook",
                 scenario_43),
                ("44 idempotent retry: no duplicate commit, 409 resolves to the existing MR",
                 scenario_44),
                ("45 task scope: outside-scope change retried; unknown scope never starts agent",
                 scenario_45),
                ("46 generic review in a multi-repo project: web/<path> change -> auto FAIL",
                 scenario_46),
                ("47 prompts + --add-dir: out-of-workspace repos, review block, single-repo plain",
                 scenario_47),
                ("48 single-repo pr retry: no second commit, 409 -> existing MR via one GET",
                 scenario_48),
                ("49 gitlab_client glab: glab api calls, token via env, login check, 409 retry",
                 scenario_49),
            ):
                check(label, fn, mbase, failures)
    finally:
        shutil.rmtree(str(base), ignore_errors=True)
        if saved_registry is not None:
            os.environ["HARNESS_REGISTRY"] = saved_registry

    if failures:
        print("\nFAILED:")
        for line in failures:
            print("  -", line)
        return 1
    print("\nALL SELF-TESTS PASSED")
    return 0


def check(name: str, fn, h: Harness, failures: list[str]) -> None:
    print(f"\n=== {name} ===")
    try:
        fn(h)
        print(f"ok: {name}")
    except AssertionError as exc:
        failures.append(f"{name}: {exc}")
        print(f"FAIL: {name}: {exc}")
    except Exception as exc:  # noqa: BLE001 - the self-test must report, not crash
        failures.append(f"{name}: {type(exc).__name__}: {exc}")
        print(f"FAIL: {name}: {type(exc).__name__}: {exc}")


def scenario_01(h: Harness) -> None:
    proc = h.run("01-alpha")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert (h.archived / "01-alpha.md").exists(), "must be archived after the green retry"
    status, attempts, body = h.read("01-alpha.md")
    assert (status, attempts) == ("done", 2), (status, attempts)
    assert "status=todo" in body, "a rejected attempt goes back to todo"
    assert "no test file was added or updated" in body, "the missing test must be recorded"
    assert "attempt 1:" in body and "attempt 2:" in body, "both attempts stay in the run log"
    assert body.count("## Run log") == 1, "the run log must not duplicate itself"
    retry = h.log("01-alpha-run2.log")
    assert "Previous attempt" in retry and "src/main/Foo.kt" in retry, \
        "the retry session must be told what failed and how"
    assert "retry_note=yes" in retry, "the fake agent saw the retry note"
    assert (h.repo / "src" / "test" / "FooTest.kt").exists(), "the retry added the test"
    assert not (h.tasks / "01-alpha.md").exists(), "a done task is moved out of tasks/"


def scenario_02(h: Harness) -> None:
    proc = h.run("02-beta")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, body = h.read("02-beta.md")
    assert (status, attempts) == ("failed", 2), (status, attempts)
    assert not (h.archived / "02-beta.md").exists(), "a failed task stays in tasks/"
    assert (h.logs / "02-beta-run1.log").exists() and (h.logs / "02-beta-run2.log").exists()
    assert "check: exited 1" in body, "the red test command is recorded"


def scenario_03(h: Harness) -> None:
    proc = h.run("03-gamma")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("03-gamma.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "03-gamma.md").exists()


def scenario_04(h: Harness) -> None:
    proc = h.run("04-delta")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("04-delta.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "04-delta.md").exists()


def scenario_05(h: Harness) -> None:
    (h.tasks / "05-eps.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "eps"\n---\n\n## Task\n\nunverifiable\n',
        encoding="utf-8",
    )
    proc = h.run("05-eps", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}{proc.stderr[-300:]}"
    status, attempts, _ = h.read("05-eps.md")
    assert (status, attempts) == ("done", 1), (status, attempts)


def scenario_06(h: Harness) -> None:
    proc = h.run("07-theta")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, _ = h.read("07-theta.md")
    assert (status, attempts) == ("blocked", 1), (status, attempts)
    assert not (h.logs / "07-theta-run2.log").exists(), "a blocked task must not be re-run"
    assert not (h.archived / "07-theta.md").exists()


def scenario_07(h: Harness) -> None:
    mod = load_runner(h.harness / "runner.py", "runner_under_test")

    assert mod.split_deps("nothing") == [] and mod.split_deps("none") == []
    assert mod.split_deps("01-alpha, 03-gamma") == ["01-alpha", "03-gamma"]

    mangled = h.tasks / "06-eta.md"
    mangled.write_text(
        '---\nstatus: todo\nattempts: 2\ntitle: "eta"\ndepends_on: nothing\n\n## Task\n\neta\n',
        encoding="utf-8",
    )
    parsed = mod.read_task(mangled)
    assert (parsed.status, parsed.attempts, parsed.depends_on) == ("todo", 2, []), (
        parsed.status, parsed.attempts, parsed.depends_on,
    )
    proc = h.run("06-eta")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "waiting on" not in proc.stdout, "'depends_on: nothing' must not block the task"
    body = (h.archived / "06-eta.md").read_text(encoding="utf-8")
    assert body.count("---") == 2, "the closing frontmatter delimiter is restored\n" + body[:400]
    assert "depends_on: nothing" in body.split("---")[1]


def scenario_14(h: Harness) -> None:
    def task(name: str, deps: str) -> None:
        (h.tasks / f"{name}.md").write_text(
            f'---\nstatus: todo\nattempts: 0\ntitle: "{name}"\ndepends_on: {deps}\n---\n\n## Task\n\n{name}\n',
            encoding="utf-8",
        )

    task("15-dep", "[]")
    task("16-top", "[15-dep]")       # later filename, but it depends on the earlier one
    task("17-orphan", "[99-missing]")  # prerequisite this run can never satisfy

    proc = subprocess.run(
        [sys.executable, str(h.harness / "runner.py"), "--dry-run", "--no-verify",
         "--no-require-tests", *h.locate],
        cwd=str(h.repo), capture_output=True, text=True,
    )
    print(proc.stdout[-1800:])
    if proc.stderr.strip():
        print("STDERR:", proc.stderr[-300:].strip())
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}\n{proc.stderr[-300:]}"
    queue = re.search(r"task\(s\) queued: (.*)", proc.stdout)
    assert queue, "the queue line is missing\n" + proc.stdout[-600:]
    queued = queue.group(1)
    assert queued.index("15-dep") < queued.index("16-top"), (
        "16-top must be queued after its unmet prerequisite 15-dep, not skipped:\n" + queued
    )
    assert "skip  17-orphan" in proc.stdout and "99-missing" in proc.stdout, (
        "a prerequisite that can never be done must still skip the task\n" + proc.stdout[-600:]
    )

    for name in ("15-dep", "16-top", "17-orphan"):
        (h.tasks / f"{name}.md").unlink()


# Events the colour tests feed to the live view (one block per kind of action).
COLOUR_EVENTS = [
    {"type": "turn_start"},
    {"type": "message_update", "assistantMessageEvent": {"type": "thinking_delta", "delta": "planning"}},
    {"type": "tool_execution_start", "toolName": "bash", "args": {"command": "ls"}},
    {"type": "tool_execution_end", "toolName": "bash", "isError": False, "durationMs": 5,
     "result": {"content": [{"type": "text", "text": "docs"}]}},
    {"type": "tool_execution_end", "toolName": "bash", "isError": True,
     "result": {"content": [{"type": "text", "text": "boom"}]}},
    {"type": "message_update", "assistantMessageEvent": {"type": "text_delta", "delta": "the answer"}},
    {"type": "message_end", "message": {"role": "assistant",
                                       "content": [{"type": "text", "text": "the answer"}]}},
]


def render_live_view(mod, color: bool) -> tuple[str, object]:
    """Run the runner's live view over COLOUR_EVENTS and return (console text, view)."""
    import contextlib
    import io

    view = mod.LiveView(color=color)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for event in COLOUR_EVENTS:
            view.event(event)
    return buf.getvalue(), view


def scenario_08(h: Harness) -> None:
    """Colour is decided by the runner, per action kind, and never leaks into the transcript."""
    mod = load_runner(RUNNER, "colour_runner_under_test")

    plain, _ = render_live_view(mod, False)
    assert "\x1b[" not in plain, f"colours off must not emit escape codes: {plain!r}"

    painted, view = render_live_view(mod, True)
    assert "\x1b[" in painted, f"colours on produced no escape codes: {painted!r}"
    expected = {
        "header": "[pi] --- turn 1 ---",
        "thinking": "[thinking] planning",
        "tool": '[tool bash]',
        "tool_result": "    -> bash ok 5ms: docs",
        "error": "    -> bash error: boom",
        "assistant": "[assistant] the answer",
    }
    for key, text in expected.items():
        assert mod.PALETTE[key] + text in painted, \
            f"{text!r} must be painted in the {key} colour: {painted!r}"
    assert mod.RESET in painted, "every coloured block must be closed again"

    kinds = ("thinking", "assistant", "tool", "tool_result", "pi", "prompt", "error", "header", "warning")
    codes = [mod.PALETTE[key] for key in kinds]
    assert len(set(codes)) == len(codes), f"each action kind needs its own colour: {codes}"

    assert all("\x1b" not in line for line in view.transcript), \
        f"the log transcript must stay plain text: {view.transcript}"

    # Decision rules: NO_COLOR wins, --color always/never force, auto needs a real terminal.
    saved_no_color = os.environ.pop("NO_COLOR", None)
    saved_force_color = os.environ.pop("FORCE_COLOR", None)
    original_sys = mod.sys
    try:
        assert mod.color_requested("always") is True
        assert mod.color_requested("never") is False
        os.environ["NO_COLOR"] = "1"
        assert mod.color_requested("always") is False, "NO_COLOR must beat --color always"
        os.environ.pop("NO_COLOR")

        class _Pipe:
            def isatty(self):
                return False

        class _Shim:
            stdout = _Pipe()
            stderr = sys.stderr  # the real one: colour decisions warn here

        mod.sys = _Shim()
        assert mod.color_requested("auto") is False, "auto stays plain when piped or redirected"
        os.environ["FORCE_COLOR"] = "1"
        assert mod.color_requested("auto") is True, "FORCE_COLOR overrides the terminal check"
        os.environ.pop("FORCE_COLOR")
        assert mod.color_requested("bogus") is False, "an unknown mode falls back to auto"
    finally:
        mod.sys = original_sys
        os.environ.pop("FORCE_COLOR", None)
        if saved_no_color is not None:
            os.environ["NO_COLOR"] = saved_no_color
        if saved_force_color is not None:
            os.environ["FORCE_COLOR"] = saved_force_color

    assert mod.check_output_color("1 test completed, 1 failed") == "error"
    assert mod.check_output_color("BUILD SUCCESSFUL in 3s") == "ok"
    assert mod.check_output_color("w: unused variable") == ""


def scenario_09(h: Harness) -> None:
    """End to end: the flag paints the console run, the log file and a plain run stay clean."""
    mod = load_runner(RUNNER, "colour_runner_e2e")

    painted = h.run("08-color", "--no-verify", "--color", "always")
    assert painted.returncode == 0, f"exit {painted.returncode}\n{painted.stdout[-600:]}"
    for key in ("thinking", "tool", "tool_result", "assistant", "header"):
        assert mod.PALETTE[key] in painted.stdout, \
            f"--color always must paint {key}: {painted.stdout[-800:]}"
    assert mod.PALETTE["thinking"] + "[thinking] planning the change" in painted.stdout

    log = h.log("08-color-run1.log")
    assert "\x1b[" not in log, f"the per-attempt log must hold no escape codes: {log[:400]!r}"
    assert "[thinking] planning the change" in log, "the live view is still logged, just plain"
    assert "[tool bash]" in log and "[assistant] STATUS: DONE" in log
    assert (h.archived / "08-color.md").exists()

    (h.tasks / "09-plain.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "plain"\n---\n\n## Task\n\nno colours\n',
        encoding="utf-8",
    )
    plain = h.run("09-plain", "--no-verify", "--no-color")
    assert plain.returncode == 0, f"exit {plain.returncode}\n{plain.stdout[-600:]}"
    assert "\x1b[" not in plain.stdout, f"--no-color must emit no escape codes: {plain.stdout[-600:]}"
    assert "[tool bash]" in plain.stdout, "the live view itself still works without colours"

    # Default `auto` with the runner's stdout captured (this self-test runs it through a pipe).
    (h.tasks / "10-default.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "default"\n---\n\n## Task\n\nauto colours\n',
        encoding="utf-8",
    )
    default = h.run("10-default", "--no-verify")
    assert default.returncode == 0, f"exit {default.returncode}\n{default.stdout[-600:]}"
    assert "\x1b[" not in default.stdout, "auto must stay plain when the output is not a terminal"
    assert "[thinking] planning the change" in default.stdout


def scenario_10(h: Harness) -> None:
    """commit=true: a git commit is made after every verified DONE."""
    (h.tasks / "11-commit-pass.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "Add commit notes"\n---\n\n## Task\n\ncommit test\n',
        encoding="utf-8",
    )
    before = git(h.repo, "rev-parse", "HEAD").stdout.strip()
    proc = h.run("11-commit-pass", "--no-verify", "--no-require-tests", "--commit")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    after = git(h.repo, "rev-parse", "HEAD").stdout.strip()
    assert after != before, "a new commit must be made after a verified DONE"
    log_msg = git(h.repo, "log", "--format=%B", "-1").stdout
    assert "Add commit notes" in log_msg, f"commit must include task title: {log_msg!r}"
    assert "11-commit-pass" in log_msg, f"commit must include task slug: {log_msg!r}"


def scenario_11(h: Harness) -> None:
    """--no-commit: HEAD must stay unchanged even when the task succeeds."""
    (h.tasks / "12-commit-off.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "commit off"\n---\n\n## Task\n\ncommit disabled\n',
        encoding="utf-8",
    )
    before = git(h.repo, "rev-parse", "HEAD").stdout.strip()
    proc = h.run("12-commit-off", "--no-verify", "--no-require-tests", "--no-commit")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    after = git(h.repo, "rev-parse", "HEAD").stdout.strip()
    assert after == before, "no commit must be made when --no-commit is passed"


def scenario_12(h: Harness) -> None:
    """commit=true on a failing task: HEAD must not advance."""
    (h.tasks / "13-commit-fail.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "commit fail"\n---\n\n## Task\n\nalways fails\n',
        encoding="utf-8",
    )
    before = git(h.repo, "rev-parse", "HEAD").stdout.strip()
    proc = h.run("13-commit-fail", "--commit", "--max-attempts", "1")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, _ = h.read("13-commit-fail.md")
    assert status == "failed", f"expected failed, got {status!r}"
    after = git(h.repo, "rev-parse", "HEAD").stdout.strip()
    assert after == before, "no commit must be made when the task fails"


def scenario_13(h: Harness) -> None:
    """max_turns: the runner terminates the session at a turn boundary and marks it failed."""
    proc = h.run("14-maxturn", "--no-verify", "--no-require-tests", "--max-turns", "1")
    assert proc.returncode == 1, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("14-maxturn.md")
    assert (status, attempts) == ("failed", 2), (status, attempts)
    assert "max_turns" in body, "the max-turns reason must be recorded in the task file"
    assert not (h.archived / "14-maxturn.md").exists(), "a failed task stays in tasks/"


def scenario_15(h: Harness) -> None:
    """External data dir via --repo/--data-dir: every piece of mutable state stays out of the repo."""
    slug = "01-alpha"
    assert (h.tasks / f"{slug}.md").exists(), "the task fixture must live in the data dir"
    proc = h.run(slug)  # the standard --repo/--data-dir location flags
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    # The task was read from DATA/tasks; the verified DONE archived into DATA/archived-tasks.
    assert not (h.tasks / f"{slug}.md").exists(), "a done task is moved out of DATA/tasks"
    status, attempts, body = h.read(f"{slug}.md")
    assert (status, attempts) == ("done", 2), (status, attempts)
    assert "attempt 1:" in body and "attempt 2:" in body, "both attempts stay in the run log"
    assert (h.archived / f"{slug}.md").exists(), "a DONE outcome must archive into DATA/archived-tasks"
    # Sessions and the per-attempt logs land under DATA.
    assert (h.data / "sessions").is_dir(), "sessions/ must be created under DATA"
    assert (h.logs / f"{slug}-run1.log").exists() and (h.logs / f"{slug}-run2.log").exists(), \
        "both attempt logs must land under DATA/logs"
    # The repo gained the fake pi's own work (src/), but no harness state anywhere.
    assert (h.repo / "src" / "main" / "Foo.kt").exists(), "the fake pi's work belongs in the repo"
    assert_clean_states(h)


def scenario_16(h: Harness) -> None:
    """Registry resolution: --project KEY finds repo+data; wrong usage exits 2."""
    default_registry = h.harness.parent / "harness-data" / "projects.json"  # the sibling default
    assert default_registry.is_file(), "the registry must sit at the sibling-default convention"

    # Usage errors exit 2 before anything else runs: no target repo at all, --project
    # together with --repo, and --repo without --data-dir.
    proc = h.run("03-gamma", locate=[])
    assert proc.returncode == 2, f"exit {proc.returncode}"
    assert "--project" in proc.stderr and "--repo" in proc.stderr, proc.stderr[-300:]

    proc = h.run("03-gamma", "--project", "demo", "--repo", str(h.repo), locate=[])
    assert proc.returncode == 2, f"exit {proc.returncode}"
    assert "mutually exclusive" in proc.stderr, proc.stderr[-300:]

    proc = h.run("03-gamma", "--repo", str(h.repo), locate=[])
    assert proc.returncode == 2, f"exit {proc.returncode}"
    assert "--data-dir" in proc.stderr, proc.stderr[-300:]

    # An unknown key exits 2 and names the keys the registry does know.
    proc = h.run("03-gamma", "--project", "nosuchkey", locate=[])
    assert proc.returncode == 2, f"exit {proc.returncode}"
    assert "nosuchkey" in proc.stderr and "demo" in proc.stderr, proc.stderr[-300:]

    # Resolution 1: through the sibling-default registry (no --registry flag).
    # --no-verify keeps the run independent of whatever earlier scenarios left in the repo.
    proc = h.run("03-gamma", "--project", "demo", "--no-verify", locate=[])
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("03-gamma.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "03-gamma.md").exists(), "DONE must archive into DATA/archived-tasks"
    assert (h.logs / "03-gamma-run1.log").exists(), "the attempt log must land under DATA/logs"
    assert (h.repo / "docs" / "notes.md").exists(), "the fake pi's work belongs in the repo"
    assert_clean_states(h)

    # Resolution 2: the same key through an explicit --registry file that sends `demo`
    # to the second data dir - a run that ignored the flag would resolve through the
    # default registry's data dir instead and fail these assertions.
    data2 = h.repo.parent / "data2"
    proc = h.run("04-delta", "--project", "demo",
                 "--registry", str(h.harness.parent / "registry-alt.json"), "--no-verify",
                 locate=[])
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    archived2 = data2 / "archived-tasks" / "04-delta.md"
    assert archived2.exists(), "DONE must archive into the registry-resolved data dir"
    assert not (data2 / "tasks" / "04-delta.md").exists(), "the task leaves data2/tasks when done"
    body = archived2.read_text(encoding="utf-8")
    assert "status: done" in body.split("---")[1], "the archived task must record the DONE"
    assert (data2 / "logs" / "04-delta-run1.log").exists(), "the log must land under the data dir"
    assert (data2 / "sessions").is_dir(), "sessions/ must be created under the data dir"
    assert not (h.archived / "04-delta.md").exists(), "the default data dir must not be used"
    assert (h.repo / "src" / "main" / "Delta.kt").exists(), "the fake pi's work belongs in the repo"
    assert_clean_states(h)


def scenario_17(h: Harness) -> None:
    """The @task reference is absolute when the task file lives in the external data dir:
    Pi resolves @file from the repo root, and a relative path cannot leave the repo."""
    slug = "18-qref"
    fixture = (f'---\nstatus: todo\nattempts: 0\ntitle: "qref"\n---\n\n## Task\n\n'
               f"dry-run reference form for {slug}\n")
    (h.tasks / f"{slug}.md").write_text(fixture, encoding="utf-8")
    try:
        proc = h.run(slug, "--dry-run")
        assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
        ref = f"@{h.data.as_posix()}/tasks/{slug}.md"
        assert ref in proc.stdout, (
            f"the dry run must reference the task file absolutely: {ref}\n{proc.stdout[-600:]}"
        )
        assert f"@tasks/{slug}.md" not in proc.stdout, "the reference must not be repo-relative"
    finally:
        (h.tasks / f"{slug}.md").unlink()


# The finding the fake pi reports for 19-revfail's first review round; scenario 20 checks
# it reaches the retry session verbatim.
REVIEW_FINDING = ("- src/main/Vuln.kt:7 - high - SQL built by string concatenation - "
                  "use parameterised queries")


def pi_stdout_section(log_text: str) -> str:
    """The '--- stdout (raw) ---' part of a per-attempt log.

    The review verdict must be read here and not from the whole log: the review prompt
    itself quotes the protocol ("REVIEW: PASS" / "REVIEW: FAIL"), so those strings are
    present in every review log regardless of the verdict the reviewer actually gave.
    """
    marker = "--- stdout (raw) ---"
    return log_text.split(marker, 1)[1] if marker in log_text else ""


def scenario_20(h: Harness) -> None:
    """A review:security FAIL hands its findings to the next implement session verbatim and
    sends the task back to todo; a later REVIEW: PASS archives it. Review sessions add no
    attempts, so two implement rounds end at attempts=2, and the FAIL never delivers."""
    (h.tasks / "19-revfail.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revfail"\n'
        "pipeline: implement,verify,review:security\n---\n\n## Task\n\nreview retry\n",
        encoding="utf-8",
    )
    proc = h.run("19-revfail")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("19-revfail.md")
    assert (status, attempts) == ("done", 2), (
        f"review rounds must not inflate attempts (two implement rounds expected): "
        f"{status}, {attempts}")
    assert "status=todo" in body, "the failed review sends the task back to todo"
    assert "attempt 1:" in body and "attempt 2:" in body, "both rounds stay in the run log"
    assert "review:security review FAIL" in proc.stdout, "the first round must report FAIL"
    assert "review:security review PASS" in proc.stdout, "the second round must report PASS"
    # The findings are handed to the next implement session verbatim (prompt + log).
    assert (h.logs / "19-revfail-run2.log").exists(), "a FAIL review must trigger a retry"
    retry = h.log("19-revfail-run2.log")
    assert REVIEW_FINDING in retry, \
        f"the retry prompt must carry the findings verbatim:\n{retry[-900:]}"
    assert "Previous attempt" in retry, "the retry is labelled as such"
    # Both review rounds ran and recorded their verdict in their own log file (read from
    # the stdout section: the review prompt quotes the protocol strings itself).
    rev1 = pi_stdout_section(h.log("19-revfail-review-security-run1.log"))
    rev2 = pi_stdout_section(h.log("19-revfail-review-security-run2.log"))
    assert "REVIEW: FAIL" in rev1, f"round 1 must record FAIL:\n{rev1[-400:]}"
    assert REVIEW_FINDING in rev1, f"round 1 must record the finding:\n{rev1[-400:]}"
    assert "REVIEW: PASS" in rev2, f"round 2 must record PASS:\n{rev2[-400:]}"
    assert "REVIEW: FAIL" not in rev2, f"round 2 must not record FAIL:\n{rev2[-400:]}"
    # Delivery only happened after the PASS: the task is archived, gone from tasks/.
    assert (h.archived / "19-revfail.md").exists()
    assert not (h.tasks / "19-revfail.md").exists()
    # The frontmatter pipeline override drove the run and write_task() left it untouched.
    archived = (h.archived / "19-revfail.md").read_text(encoding="utf-8")
    assert "pipeline: implement,verify,review:security" in archived, \
        f"write_task must keep the pipeline frontmatter:\n{archived[:300]}"


def scenario_21(h: Harness) -> None:
    """Review gating + tools: the recorded review invocation is read-only and carries the
    stage rules file, the default pipeline spawns the generic review session (and no
    named-review sessions), and a review PASS never skips verify (verify still gates
    delivery)."""
    # 1. Frontmatter pipeline override + the read-only invocation + the stage rules file.
    (h.tasks / "20-revgate.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revgate"\n'
        "pipeline: implement,verify,review:security\n---\n\n## Task\n\nreview gate\n",
        encoding="utf-8",
    )
    proc = h.run("20-revgate")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("20-revgate.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "20-revgate.md").exists()
    rev = h.log("20-revgate-review-security-run1.log")
    assert "tools=read,grep,find,ls" in rev, \
        f"the review must carry the read-only allowlist by default:\n{rev[-700:]}"
    assert f"rules={h.harness.as_posix()}/rules-review-security.md" in rev, \
        f"the review must carry the stage rules file:\n{rev[-700:]}"
    assert "session=20-revgate-review-security-run1" in rev, \
        f"the review needs its own session id:\n{rev[-700:]}"
    assert "REVIEW: PASS" in pi_stdout_section(rev), \
        f"the review must record its PASS verdict:\n{rev[-700:]}"
    # A review PASS never skips verify: the harness checks ran for this very task.
    assert "verification passed" in proc.stdout, \
        f"a review PASS must not skip verify:\n{proc.stdout[-700:]}"

    # 2. The default pipeline now includes the generic `review` stage: it spawns
    #    exactly one generic review session (no stage segment in its id or log
    #    name) and no named-review sessions.
    (h.tasks / "22-revnone.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revnone"\n---\n\n## Task\n\nno reviews\n',
        encoding="utf-8",
    )
    proc = h.run("22-revnone")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("22-revnone.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert not list(h.logs.glob("22-revnone-review-security-*")) \
        and not list(h.logs.glob("22-revnone-review-performance-*")), \
        "the default pipeline must not spawn named-review sessions"
    gen = h.log("22-revnone-review-run1.log")
    assert "stage=code" in gen, \
        f"the default pipeline must run the generic review session:\n{gen[-500:]}"
    assert "session=22-revnone-review-run1" in gen, \
        f"the generic review needs its own session id:\n{gen[-500:]}"
    assert "REVIEW: PASS" in pi_stdout_section(gen), \
        f"the generic review must record its PASS verdict:\n{gen[-500:]}"

    # 3. The --pipeline CLI override adds a review stage for a one-off run, even though
    #    this task carries no pipeline frontmatter (the config default has no reviews).
    (h.tasks / "23-revcli.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revcli"\n---\n\n## Task\n\ncli pipeline\n',
        encoding="utf-8",
    )
    proc = h.run("23-revcli", "--pipeline", "implement,verify,review:security")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("23-revcli.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.logs / "23-revcli-review-security-run1.log").exists(), \
        "--pipeline must add the review stage for this one-off run"
    assert (h.archived / "23-revcli.md").exists()

    # 4. Verify gates delivery even with a review stage configured: an isolated repo
    #    without the green flag keeps the test command red, so the task fails and is
    #    never archived - no review (the fake pi would say PASS) can rescue it, and the
    #    review stage never even runs while verify is red.
    iso = h.repo.parent / "rev-gate-iso"
    iso_harness = iso / "harness"
    iso_harness.mkdir(parents=True)
    shutil.copy(str(RUNNER), str(iso_harness / "runner.py"))
    (iso_harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(iso_harness)
    iso_repo = iso / "repo"
    iso_repo.mkdir(parents=True)
    (iso_repo / "check.py").write_text(CHECK_PY, encoding="utf-8")
    (iso_repo / "fakepi.py").write_text(FAKE_PI_PY, encoding="utf-8")
    iso_data = iso / "data"
    (iso_data / "tasks").mkdir(parents=True)
    (iso_data / "config.json").write_text(
        json.dumps(selftest_config(iso_repo), indent=2), encoding="utf-8")
    (iso_data / "tasks" / "21-revgate.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revgate-iso"\n'
        "pipeline: implement,verify,review:security\n---\n\n## Task\n\nred verify\n",
        encoding="utf-8",
    )
    # No git init and no green.flag: the test command stays red for every attempt.
    ih = Harness(repo=iso_repo, harness=iso_harness, data=iso_data)
    proc = ih.run("21-revgate")
    assert proc.returncode == 1, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, _, body = ih.read("21-revgate.md")
    assert status == "failed", f"a red verify must fail the task, got {status!r}"
    assert not (ih.archived / "21-revgate.md").exists(), "a red verify is never delivered"
    assert not list(ih.logs.glob("21-revgate-review-*")), \
        "the review stage must not run while verify is red"
    assert "exited 1" in body, "the red verify command is recorded"


# The finding the fake pi reports for 29-revfind's first generic review round;
# scenario 28 checks it reaches the retry session verbatim.
REVIEW_FINDING_CODE = ("- docs/29-revfind.md:1 - med - the docs page misses the edge-case list - "
                       "add the boundary cases from the task file")


def scenario_27(h: Harness) -> None:
    """The generic `review` stage: accepted as a stage, part of the default pipeline
    after verify, with its own session/log naming, the read-only+bash allowlist and
    rules-review-code.md appended to the session. Coexists with the named review
    stages in listed order; a frontmatter `pipeline:` override can exclude it."""
    mod = load_runner(h.harness / "runner.py", "generic_review_runner")
    assert "review" in mod.VALID_STAGES, "review must be a known stage"
    assert mod.DEFAULT_CONFIG["pipeline"] == ["implement", "verify", "review"], \
        f"the default pipeline must place review after verify: {mod.DEFAULT_CONFIG['pipeline']}"
    assert mod.review_rules_file("review").name == "rules-review-code.md", \
        "the bare review stage must map to rules-review-code.md"

    # 1. Default pipeline (no frontmatter override): verify passed, then the generic
    #    review ran with its own fresh session id and a unique log name.
    (h.tasks / "27-revcode.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revcode"\n---\n\n## Task\n\n'
        "generic review\n", encoding="utf-8")
    proc = h.run("27-revcode")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("27-revcode.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "27-revcode.md").exists()
    assert "verification passed" in proc.stdout, "verify must run before the review"
    assert "(code review, attempt 1)" in proc.stdout, \
        f"the generic review must announce itself:\n{proc.stdout[-600:]}"
    gen = h.log("27-revcode-review-run1.log")
    assert "stage=code" in gen, \
        f"the generic review must resolve its rules file:\n{gen[-500:]}"
    assert f"rules={h.harness.as_posix()}/rules-review-code.md" in gen, \
        f"rules-review-code.md must be appended to the review session:\n{gen[-500:]}"
    assert "session=27-revcode-review-run1" in gen, \
        f"the generic review needs its own fresh session id:\n{gen[-500:]}"
    assert "tools=read,grep,find,ls,bash" in gen, \
        f"the reviewer keeps the read-only allowlist plus bash (no edit/write):\n{gen[-500:]}"
    assert "REVIEW: PASS" in pi_stdout_section(gen), \
        f"the review must record its PASS verdict:\n{gen[-500:]}"

    # 2. Coexistence and ordering: a task pipeline listing a named review alongside
    #    the generic review runs both, in the listed order.
    (h.tasks / "34-revco.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revco"\n'
        "pipeline: implement,verify,review,review:security\n---\n\n## Task\n\n"
        "coexistence\n", encoding="utf-8")
    proc = h.run("34-revco")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("34-revco.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "34-revco.md").exists()
    assert "(code review, attempt 1)" in proc.stdout
    assert "(review:security review, attempt 1)" in proc.stdout
    assert proc.stdout.index("(code review, attempt 1)") < \
        proc.stdout.index("(review:security review, attempt 1)"), \
        "the listed order must hold: the generic review first, then the named one"
    assert (h.logs / "34-revco-review-security-run1.log").exists(), \
        "the named review stage keeps its own session/log naming"

    # 3. A frontmatter `pipeline:` override can exclude the generic review.
    (h.tasks / "28-revex.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revex"\npipeline: implement,verify\n---\n\n'
        "## Task\n\nno review\n", encoding="utf-8")
    proc = h.run("28-revex")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("28-revex.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert not list(h.logs.glob("28-revex-review*")), \
        "a pipeline override without `review` must spawn no review session"


def scenario_28(h: Harness) -> None:
    """Generic review FAIL: the findings ride the existing prior_note retry mechanism
    back to the implement session verbatim; a later PASS archives it, and review
    rounds never add attempts."""
    (h.tasks / "29-revfind.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revfind"\n---\n\n## Task\n\n'
        "generic review retry\n", encoding="utf-8")
    proc = h.run("29-revfind")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("29-revfind.md")
    assert (status, attempts) == ("done", 2), (
        f"review rounds must not inflate attempts (two implement rounds expected): "
        f"{status}, {attempts}")
    assert "status=todo" in body, "a rejected generic review sends the task back to todo"
    assert "code review FAIL" in proc.stdout, "the first round must report FAIL"
    assert "code review PASS" in proc.stdout, "the second round must report PASS"
    # The findings are handed to the next implement session verbatim (prompt + log).
    retry = h.log("29-revfind-run2.log")
    assert REVIEW_FINDING_CODE in retry, \
        f"the retry prompt must carry the findings verbatim:\n{retry[-900:]}"
    assert "Previous attempt" in retry, "the retry is labelled as such"
    # Both review rounds ran and recorded their verdict in their own log file.
    rev1 = pi_stdout_section(h.log("29-revfind-review-run1.log"))
    rev2 = pi_stdout_section(h.log("29-revfind-review-run2.log"))
    assert "REVIEW: FAIL" in rev1 and REVIEW_FINDING_CODE in rev1, rev1[-400:]
    assert "REVIEW: PASS" in rev2 and "REVIEW: FAIL" not in rev2, rev2[-400:]
    assert (h.archived / "29-revfind.md").exists()


def scenario_29(h: Harness) -> None:
    """The 3-rejection human-intervention guard: BLOCKED at the third generic-review
    rejection even when attempts remain; FAILED when max_attempts exhausts first;
    BLOCKED wins when both trip at the same time. The counter is local to one task
    run and independent of the attempts accounting."""
    slug = "31-revblock"

    def reset_task() -> None:
        (h.tasks / f"{slug}.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "revblock"\n---\n\n## Task\n\nguard\n',
            encoding="utf-8")

    # 1. BLOCKED at 3 rejections even though attempts remain: with max_attempts=5
    #    the three review rounds exhaust the guard but never the attempts budget.
    reset_task()
    proc = h.run(slug, "--max-attempts", "5")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, body = h.read(f"{slug}.md")
    assert status == "blocked", f"3 rejections must block the task, got {status!r}"
    assert attempts == 3, \
        f"exactly three implement rounds, attempts remain unused: {attempts}"
    assert "3 review rejections exhausted" in body, body[-700:]
    assert "human intervention required" in body, body[-700:]
    assert "not retried automatically" in body, body[-700:]
    assert not (h.archived / f"{slug}.md").exists(), "a blocked task is never delivered"
    assert (h.logs / f"{slug}-review-run3.log").exists(), \
        "the third review round must have run"

    # 2. FAILED when max_attempts exhausts first: with max_attempts=2 the attempts
    #    budget runs out before the guard (2 rejections < 3) - today's behaviour.
    reset_task()
    proc = h.run(slug)
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, body = h.read(f"{slug}.md")
    assert status == "failed", f"max_attempts exhaustion must fail the task, got {status!r}"
    assert attempts == 2, (status, attempts)
    assert "3 review rejections exhausted" not in body, \
        "the guard must not trip when max_attempts exhausted first"

    # 3. BLOCKED wins when both trip at the same time: with max_attempts=3 the third
    #    round exhausts the guard and the attempts budget simultaneously.
    reset_task()
    proc = h.run(slug, "--max-attempts", "3")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, body = h.read(f"{slug}.md")
    assert status == "blocked", f"BLOCKED must win over FAILED, got {status!r}"
    assert attempts == 3, (status, attempts)
    assert "3 review rejections exhausted" in body, body[-700:]
    assert "human intervention required" in body, body[-700:]


def scenario_30(h: Harness) -> None:
    """Working-tree-change enforcement for the generic review: a simulated
    reviewer-caused repo change turns a REVIEW: PASS into an automatic FAIL whose
    finding rides the retry note; gitignored build artifacts do not count."""
    # 1. The fake pi writes docs/reviewer-artifact.txt during the first review
    #    round and still prints REVIEW: PASS: the harness snapshot must override
    #    it with an automatic FAIL, the task retries, the clean round delivers.
    (h.tasks / "32-revedit.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revedit"\n---\n\n## Task\n\n'
        "enforcement\n", encoding="utf-8")
    proc = h.run("32-revedit")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("32-revedit.md")
    assert (status, attempts) == ("done", 2), (
        f"the auto-FAIL must retry the task, the clean round must deliver it: "
        f"{status}, {attempts}")
    assert "auto-FAIL" in proc.stdout, \
        f"the enforcement must announce the automatic FAIL:\n{proc.stdout[-600:]}"
    assert (h.repo / "docs" / "reviewer-artifact.txt").exists(), \
        "the simulated reviewer change must really have been made"
    # The run log keeps one summary line per attempt (like every review rejection);
    # the full enforcement finding rides the retry note, as in scenario 20.
    assert "the code review rejected this attempt" in body, body[-700:]
    # The reviewer itself printed PASS; the harness overrode it: the round-1 log
    # records the reviewer's PASS, the enforcement finding rides the retry note.
    rev1 = pi_stdout_section(h.log("32-revedit-review-run1.log"))
    assert "REVIEW: PASS" in rev1, rev1[-400:]
    retry = h.log("32-revedit-run2.log")
    assert "changed repository files" in retry, \
        f"the retry note must carry the enforcement finding:\n{retry[-700:]}"
    assert (h.archived / "32-revedit.md").exists()

    # 2. A gitignored build artifact does not count: the fake pi writes
    #    build/artifact.log (build/ is gitignored in the seeded repo) during the
    #    review round; the PASS stands and the task delivers in one attempt.
    (h.tasks / "33-revignore.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revignore"\n---\n\n## Task\n\n'
        "gitignored artifacts\n", encoding="utf-8")
    proc = h.run("33-revignore")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("33-revignore.md")
    assert (status, attempts) == ("done", 1), \
        f"a gitignored artifact must not reject the review: {status}, {attempts}"
    assert (h.repo / "build" / "artifact.log").exists(), \
        "the reviewer's build artifact must really have been made"
    assert "auto-FAIL" not in proc.stdout, \
        f"a gitignored artifact must not trigger the enforcement:\n{proc.stdout[-600:]}"
    assert "changed repository files" not in \
        pi_stdout_section(h.log("33-revignore-review-run1.log")), \
        "no enforcement finding for a gitignored artifact"
    assert (h.archived / "33-revignore.md").exists()


# --------------------------------------------------------------------------- claude scenarios
#
# 22-26 exercise the Claude Code backend against the fake claude launcher
# (FAKE_CLAUDE_PY): the same offline pattern as the pi scenarios, no network.


def scenario_22(h: Harness) -> None:
    """Agent selection: config blocks, --agent override, invalid value falls back
    to pi, legacy flat Pi keys keep working, unknown-key validation accepts the
    new shape, and the claude context setting."""
    fake_pi = fake_pi_launcher(h.repo)
    fake_claude = fake_claude_launcher(h.repo)
    (h.tasks / "30-agentpick.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "agentpick"\n---\n\n## Task\n\n'
        "INLINE-MARKER-30 pick the agent\n", encoding="utf-8")
    (h.tasks / "04-delta.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "delta"\n---\n\n## Task\n\npi fallback\n',
        encoding="utf-8")
    (h.tasks / "08-color.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "color"\n---\n\n## Task\n\ncli fallback\n',
        encoding="utf-8")

    base_config = {
        # Legacy flat Pi keys: they must keep working untouched by the new shape.
        "pi_bin": fake_pi,
        "model": "legacy-model",
        "thinking": "low",
        # The new per-agent blocks: the claude block wires up the fake claude.
        "claude": {"claude_bin": fake_claude, "model": "claude-test-model"},
        "timeout_seconds": 120,
        "verify_timeout_seconds": 60,
        "max_attempts": 2,
        "verify_commands": [f'"{sys.executable}" check.py'],
        "require_tests": True,
        "source_globs": ["src/main/*"],
        "test_globs": ["src/test/*"],
    }

    def write_config(**overrides) -> None:
        config = dict(base_config)
        config.update(overrides)
        (h.data / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    # 1. agent unset -> pi, with the legacy flat keys applied and the @path form.
    write_config()
    proc = h.run("30-agentpick", "--dry-run", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert fake_pi in proc.stdout, f"the default agent must be pi:\n{proc.stdout[-600:]}"
    assert "--model legacy-model" in proc.stdout, "legacy flat model must apply"
    assert "--thinking low" in proc.stdout, "legacy flat thinking must apply"
    assert f"@{h.data.as_posix()}/tasks/30-agentpick.md" in proc.stdout, \
        f"the pi form is the @path reference:\n{proc.stdout[-600:]}"

    # 2. --agent claude -> the claude command: the claude block's bin + model, the
    #    streaming flags, bypass permissions, a fresh session; the task file is
    #    inlined into the stdin prompt, not @referenced.
    proc = h.run("30-agentpick", "--dry-run", "--agent", "claude", "--no-verify")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert fake_claude in proc.stdout, f"--agent claude must run the claude bin:\n{proc.stdout[-600:]}"
    assert "--model claude-test-model" in proc.stdout, "the claude block's model must apply"
    assert "--permission-mode bypassPermissions" in proc.stdout
    assert "--no-session-persistence" in proc.stdout
    assert "--output-format stream-json" in proc.stdout
    assert "--include-partial-messages" in proc.stdout
    assert "--verbose" in proc.stdout
    assert "INLINE-MARKER-30" in proc.stdout, \
        f"the task file must be inlined into the stdin prompt:\n{proc.stdout[-800:]}"
    assert f"@{h.data.as_posix()}/tasks/30-agentpick.md" not in proc.stdout, \
        "claude must not get the @path form (it does not expand @file)"

    # 2a. claude context: the block's "1m" appends [1m] to the model (once), --context
    #     overrides the block, an invalid --context exits 2, and pi ignores it with a note.
    write_config(claude={"claude_bin": fake_claude, "model": "claude-test-model",
                         "context": "1m"})
    proc = h.run("30-agentpick", "--dry-run", "--agent", "claude", "--no-verify")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "--model claude-test-model[1m] " in proc.stdout, \
        f"context 1m must select the [1m] model variant:\n{proc.stdout[-600:]}"
    proc = h.run("30-agentpick", "--dry-run", "--agent", "claude", "--no-verify",
                 "--context", "200k")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "--model claude-test-model " in proc.stdout and "[1m]" not in proc.stdout, \
        f"--context 200k must override the block's 1m:\n{proc.stdout[-600:]}"
    proc = h.run("30-agentpick", "--dry-run", "--agent", "claude", "--no-verify",
                 "--context", "long_context")
    assert proc.returncode == 2 and "--context for agent=claude must be one of" in proc.stderr, \
        f"an invalid --context must exit 2:\n{proc.stderr[-300:]}"
    proc = h.run("30-agentpick", "--dry-run", "--no-verify", "--no-require-tests",
                 "--context", "1m")
    assert proc.returncode == 0 and "--context has no Pi equivalent" in proc.stderr, \
        proc.stderr[-300:]
    mod = load_runner(h.harness / "runner.py", "claude_context_runner")
    cfg = dict(mod.DEFAULT_CONFIG, claude_model="opus[1m]", claude_context="1m")
    assert mod.claude_model(cfg) == "opus[1m]", "the [1m] suffix must not be doubled"
    # The env var reaches the spawned session: 200k sets it, 1m clears an inherited one.
    mod.LOGS_DIR = h.logs
    mod.WORKSPACE = h.repo
    probe = [sys.executable, "-c",
             "import os; print('DISABLE1M=' + os.environ.get('CLAUDE_CODE_DISABLE_1M_CONTEXT', 'unset'))"]
    os.environ["CLAUDE_CODE_DISABLE_1M_CONTEXT"] = "1"
    try:
        for context, expected in (("200k", "DISABLE1M=1"), ("1m", "DISABLE1M=unset")):
            cfg = dict(mod.DEFAULT_CONFIG, claude_context=context, stream_output=False,
                       use_color=False)
            session = mod.run_agent_session(probe, "", h.logs / f"ctx-{context}.log", cfg,
                                            "claude")
            assert expected in session.output, f"context {context}: {session.output!r}"
    finally:
        os.environ.pop("CLAUDE_CODE_DISABLE_1M_CONTEXT", None)
    write_config()

    # 2b. prompt_mode arg: the claude prompt is a single-line argument (never
    #     multi-line argv), naming the task file for the session to read.
    write_config(prompt_mode="arg")
    proc = h.run("30-agentpick", "--dry-run", "--agent", "claude", "--no-verify")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "Read the task file at" in proc.stdout, \
        f"the arg-mode prompt must name the task file:\n{proc.stdout[-600:]}"
    assert f"{h.data.as_posix()}/tasks/30-agentpick.md" in proc.stdout
    assert "--- stdin ---" not in proc.stdout, \
        "arg mode must not pipe a stdin prompt"
    write_config()

    # 3. An invalid config `agent` value warns and falls back to pi.
    write_config(agent="bogus")
    proc = h.run("04-delta", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "warning: agent must be one of claude, copilot, pi" in proc.stderr, proc.stderr[-300:]
    status, attempts, _ = h.read("04-delta.md")
    assert (status, attempts) == ("done", 1), \
        f"the fallback agent (pi) must have run the task: {status}, {attempts}"

    # 4. An invalid --agent value warns and falls back to pi as well.
    write_config()
    proc = h.run("08-color", "--agent", "bogus", "--no-verify", "--no-require-tests",
                 "--no-color")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "warning: agent must be one of claude, copilot, pi" in proc.stderr, proc.stderr[-300:]
    status, attempts, _ = h.read("08-color.md")
    assert (status, attempts) == ("done", 1), \
        f"the fallback agent (pi) must have run the task: {status}, {attempts}"

    # 5. Unknown-key validation accepts the new shape: the agent key and both
    #    blocks are known; a block key outside its block still warns; the pi block
    #    overrides the legacy flat keys.
    write_config(
        agent="pi",
        pi={"model": "block-model", "nonsense": True},
        bogus_key=1,
    )
    proc = h.run("30-agentpick", "--dry-run", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    unknown = [line for line in proc.stderr.splitlines() if "unknown key" in line]
    assert any("bogus_key" in line for line in unknown), \
        f"a truly unknown top-level key must still warn:\n{proc.stderr[-400:]}"
    assert any("pi block" in line and "nonsense" in line for line in unknown), \
        f"an unknown key inside the pi block must warn:\n{proc.stderr[-400:]}"
    assert not any(line for line in unknown
                   if "config.json: pi" in line or "config.json: claude" in line
                   or "config.json: agent" in line or "config.json: claude_bin" in line), \
        f"the new shape must not trigger unknown-key warnings:\n{proc.stderr[-400:]}"
    assert "--model block-model" in proc.stdout, \
        f"the pi block must override the legacy flat keys:\n{proc.stdout[-600:]}"


def scenario_23(h: Harness) -> None:
    """Claude end to end: a red verify retries with the prior note and bounded
    attempts, the green attempt archives, STATUS is parsed from the result event,
    every session is fresh and bypassing, and the logs stay plain text."""
    (h.tasks / "40-claudered.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "claudered"\n---\n\n## Task\n\n'
        "W-RETRY-MARKER implement with tests\n", encoding="utf-8")
    (h.tasks / "41-claudefail.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "claudefail"\n---\n\n## Task\n\n'
        "stay red\n", encoding="utf-8")
    (h.tasks / "42-claudestatus.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "claudestatus"\n---\n\n## Task\n\n'
        "result-event status\n", encoding="utf-8")

    # 1. Permanently red tests: retried up to max_attempts, then failed, never
    #    archived. This runs FIRST so the test command is still red (scenario 2
    #    below makes it green, like the 02-before-01 order in main()).
    proc = h.run("41-claudefail")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, body = h.read("41-claudefail.md")
    assert (status, attempts) == ("failed", 2), (status, attempts)
    assert not (h.archived / "41-claudefail.md").exists(), "a failed task stays in tasks/"
    assert (h.logs / "41-claudefail-run1.log").exists()
    assert (h.logs / "41-claudefail-run2.log").exists()
    assert "check: exited 1" in body, "the red test command is recorded"

    # 2. Red verify: retried on the same task with the failing output, the green
    #    attempt archives it (the fake claude mirrors scenario 01's behaviour).
    proc = h.run("40-claudered")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("40-claudered.md")
    assert (status, attempts) == ("done", 2), (status, attempts)
    assert "status=todo" in body, "a rejected attempt goes back to todo"
    assert "no test file was added or updated" in body, "the missing test must be recorded"
    assert "attempt 1:" in body and "attempt 2:" in body, "both attempts stay in the run log"
    retry = h.log("40-claudered-run2.log")
    assert "Previous attempt" in retry, "the retry session must be told it is a retry"
    assert "W-RETRY-MARKER" in retry, \
        f"the task file contents must be inlined into the claude prompt:\n{retry[-700:]}"
    assert (h.repo / "src" / "test" / "FooTest.kt").exists(), "the retry added the test"
    assert (h.archived / "40-claudered.md").exists()
    assert not (h.tasks / "40-claudered.md").exists()

    # Every claude implement session: fresh (never persisted, no session id),
    # bypassing the permissions (with the companion flag this build knows),
    # streaming, and the claude block's model applied. The retry note reached the
    # model too. The default pipeline's generic review adds its own REVIEW record:
    # one round (after the green verify - round 1 never reaches the reviews).
    args_lines = (h.repo / "state" / "40-claudered.args").read_text(encoding="utf-8").splitlines()
    impl_lines = [line for line in args_lines if line.startswith("IMPL")]
    review_lines = [line for line in args_lines if line.startswith("REVIEW")]
    assert len(impl_lines) == 2, f"expected exactly two implement sessions: {args_lines}"
    assert "call=1 retry=no" in impl_lines[0] and "call=2 retry=yes" in impl_lines[1], impl_lines
    assert len(review_lines) == 1, f"expected exactly one generic review session: {args_lines}"
    assert "stage=code" in review_lines[0], review_lines[0]
    for line in impl_lines:
        assert "session_persistence=no-session-persistence" in line, line
        assert "session_id=(none)" in line, f"claude must not get a session id: {line}"
        assert "permission_mode=bypassPermissions" in line, line
        assert "companion=yes" in line, \
            f"the bypass companion flag must be passed when the build knows it: {line}"
        assert "stream=stream-json" in line and "verbose=yes" in line \
            and "partial=yes" in line, line
        assert "model=claude-test-model" in line, line

    # The live view rendered the claude events; the log stays plain text.
    run1 = h.log("40-claudered-run1.log")
    assert "\x1b[" not in run1, f"the per-attempt log must hold no escape codes: {run1[:400]!r}"
    assert "[thinking] planning the change" in run1
    assert "[tool Bash]" in run1 and "-> Bash ok: docs" in run1
    assert "[assistant] STATUS: DONE" in run1
    assert "result: success" in run1

    # 3. STATUS parsed from the result event alone (no assistant text message).
    proc = h.run("42-claudestatus", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("42-claudestatus.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert "result-event only" in body, \
        f"the note must come from the result event's text:\n{body[-400:]}"
    log = h.log("42-claudestatus-run1.log")
    assert '"type": "result"' in log, \
        f"the raw stdout section is the JSONL stream:\n{log[-400:]}"


def scenario_24(h: Harness) -> None:
    """Claude review sessions are read-only: the --tools allowlist withholds the
    mutating and code-executing tools, there is no bypass, the session is fresh,
    the stage rules file travels as --append-system-prompt text (this build has no
    file variant), and the review prompt inlines the task file."""
    (h.tasks / "43-clauderev.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "clauderev"\n'
        "pipeline: implement,verify,review:security\n---\n\n## Task\n\n"
        "X-REVIEW-MARKER review this\n", encoding="utf-8")
    proc = h.run("43-clauderev")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("43-clauderev.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "43-clauderev.md").exists()

    args_lines = (h.repo / "state" / "43-clauderev.args").read_text(encoding="utf-8").splitlines()
    review_lines = [line for line in args_lines if line.startswith("REVIEW")]
    assert len(review_lines) == 1, f"exactly one review session: {args_lines}"
    review = review_lines[0]
    assert "stage=security" in review, review
    assert "tools=Read,Grep,Glob,LS" in review, \
        f"the review must carry the read-only allowlist by default:\n{review}"
    assert "permission_mode=(none)" in review, \
        f"the review must not bypass permissions:\n{review}"
    assert "session_persistence=no-session-persistence" in review, review
    assert "session_id=(none)" in review, review
    assert "Security review rules" in review, \
        f"the stage rules file must travel as --append-system-prompt text:\n{review}"

    rev_log = h.log("43-clauderev-review-security-run1.log")
    assert "X-REVIEW-MARKER" in rev_log, \
        f"the review prompt must inline the task file:\n{rev_log[-700:]}"
    assert "You are the review:security reviewer" in rev_log
    assert f"Review rules file (already loaded by Claude): " \
               f"{h.harness.as_posix()}/rules-review-security.md" in rev_log
    assert "REVIEW: PASS" in pi_stdout_section(rev_log), \
        f"the review must record its PASS verdict:\n{rev_log[-700:]}"
    assert "\x1b[" not in rev_log, "the review log must hold no escape codes"

    # The file variant is used when a build has one: probe the command builder
    # directly with a claude_help that lists --append-system-prompt-file.
    mod = load_runner(h.harness / "runner.py", "claude_rules_variant_runner")
    task = mod.Task(path=h.tasks / "43-clauderev.md", slug="43-clauderev", title="t",
                    status="todo", attempts=0, depends_on=[], meta_lines=[], body="", 
                    pipeline=[], delivery="", cloud_id="")
    cfg = dict(mod.DEFAULT_CONFIG)
    cfg.update({
        "agent": "claude",
        "claude_bin": fake_claude_launcher(h.repo),
        "claude_help": "--append-system-prompt-file FILE --append-system-prompt TEXT "
                       "--print --verbose --output-format F --include-partial-messages "
                       "--permission-mode M --tools LIST --allowedTools LIST "
                       "--disallowedTools LIST --no-session-persistence",
    })
    mod.RULES_FILE = h.harness / "rules.md"
    cmd = mod.build_claude_command(task, cfg, 1, "")
    assert "--append-system-prompt-file" in cmd, \
        f"a build with the file variant must get it:\n{cmd}"
    assert cmd[cmd.index("--append-system-prompt-file") + 1].endswith("rules.md"), cmd
    assert "--append-system-prompt" not in cmd, \
        f"the file variant replaces the text variant:\n{cmd}"

    # prompt_mode arg: the claude implement/review prompts are single-line argv
    # (never multi-line), naming the task file for the session to read.
    cfg_arg = dict(cfg)
    cfg_arg["prompt_mode"] = "arg"
    cmd = mod.build_claude_command(task, cfg_arg, 1, "prev note")
    assert cmd[-1].startswith("Read the task file at"), cmd
    assert "\n" not in cmd[-1], "the arg-mode prompt must stay single-line"
    assert "Previous attempt failed: prev note" in cmd[-1], cmd
    cmd = mod.build_claude_review_command(task, cfg_arg, "review:security", 1, ["a.kt"])
    assert cmd[-1].startswith("Read the task file at"), cmd
    assert "You are the review:security reviewer" in cmd[-1], cmd
    assert "\n" not in cmd[-1], "the arg-mode review prompt must stay single-line"

    # The generic `review` stage (default pipeline): Bash joins the read-only
    # allowlist so the reviewer can launch and interact with the app for UI
    # testing - Edit/Write/NotebookEdit stay off it - and the headless permission
    # handling lets the execution proceed. rules-review-code.md travels with it.
    (h.tasks / "47-claudegen.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "claudegen"\n---\n\n## Task\n\n'
        "Y-REVIEW-MARKER generic review\n", encoding="utf-8")
    proc = h.run("47-claudegen")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("47-claudegen.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "47-claudegen.md").exists()
    gen_lines = [line for line in
                 (h.repo / "state" / "47-claudegen.args").read_text(encoding="utf-8").splitlines()
                 if line.startswith("REVIEW")]
    assert len(gen_lines) == 1, gen_lines
    gen = gen_lines[0]
    assert "stage=code" in gen, gen
    gen_tools = gen.split("tools=", 1)[1].split(" ", 1)[0]
    assert "Bash" in gen_tools, \
        f"the generic review needs Bash to run the app for UI testing:\n{gen}"
    for banned in ("Edit", "Write", "NotebookEdit"):
        assert banned not in gen_tools.split(","), \
            f"no edit/write-class tool on a reviewer allowlist:\n{gen}"
    assert "permission_mode=bypassPermissions" in gen, \
        f"the generic review's execution needs the headless permission handling:\n{gen}"
    assert "session_persistence=no-session-persistence" in gen, gen
    assert "Code review rules" in gen, \
        f"rules-review-code.md must travel with the generic review session:\n{gen}"
    gen_log = h.log("47-claudegen-review-run1.log")
    assert "You are the code reviewer for this task" in gen_log, gen_log[-700:]
    assert "REVIEW: PASS" in pi_stdout_section(gen_log), gen_log[-700:]

    # Builder probe: the generic stage keeps the read-only+execution allowlist and
    # the permission handling; the named stages keep the strict read-only set.
    cmd = mod.build_claude_review_command(task, cfg, "review", 1, ["a.kt"])
    tools = cmd[cmd.index("--tools") + 1]
    assert "Bash" in tools, cmd
    assert not any(tool in tools.split(",") for tool in ("Edit", "Write", "NotebookEdit")), cmd
    assert cmd[cmd.index("--permission-mode") + 1] == "bypassPermissions", cmd
    cmd_named = mod.build_claude_review_command(task, cfg, "review:security", 1, ["a.kt"])
    assert cmd_named[cmd_named.index("--tools") + 1] == "Read,Grep,Glob,LS", cmd_named
    assert "--permission-mode" not in cmd_named, \
        f"named review stages keep today's no-bypass behaviour:\n{cmd_named}"


def scenario_25(h: Harness) -> None:
    """max_turns is enforced runner-side for claude (there is no CLI flag): the
    session is terminated at a safe tool boundary and the task fails like any
    other timeout."""
    (h.tasks / "44-claudemax.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "claudemax"\n---\n\n## Task\n\n'
        "many turns\n", encoding="utf-8")
    proc = h.run("44-claudemax", "--no-verify", "--no-require-tests", "--max-turns", "2")
    assert proc.returncode == 1, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("44-claudemax.md")
    assert status == "failed", f"expected failed, got {status!r}"
    assert "max_turns" in body, "the max-turns reason must be recorded in the task file"
    assert not (h.archived / "44-claudemax.md").exists(), "a failed task stays in tasks/"


# Events the claude colour tests feed through the live view (one block per kind of
# action): session, thinking, a tool call with its result, the answer, the result.
CLAUDE_COLOUR_EVENTS = [
    {"type": "system", "subtype": "init", "session_id": "s1", "cwd": "/repo",
     "tools": ["Read", "Bash"]},
    {"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
     "delta": {"type": "thinking_delta", "thinking": "planning"}}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "planning"},
        {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]},
     "session_id": "s1"},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "docs", "is_error": False}]}},
    {"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
     "delta": {"type": "text_delta", "text": "the answer"}}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": "the answer"}]}, "session_id": "s1"},
    {"type": "result", "subtype": "success", "is_error": False, "num_turns": 2,
     "session_id": "s1", "result": "the answer"},
]


def render_claude_view(mod, color: bool, thinking: bool = True) -> tuple[str, object]:
    """Run the runner's claude event mapping over CLAUDE_COLOUR_EVENTS and return
    (console text, view)."""
    import contextlib
    import io

    view = mod.LiveView(thinking=thinking, color=color)
    mapper = mod.ClaudeEventMapper(view, thinking=thinking)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for event in CLAUDE_COLOUR_EVENTS:
            mapper.feed(event)
    view._close()
    return buf.getvalue(), view


def scenario_26(h: Harness) -> None:
    """LiveView renders claude's events with the runner's colours and a plain
    transcript; thinking hides with stream_thinking off; an end-to-end --color
    always run paints the console while --no-color and the logs stay plain."""
    mod = load_runner(RUNNER, "claude_colour_runner")

    plain, _ = render_claude_view(mod, False)
    assert "\x1b[" not in plain, f"colours off must not emit escape codes: {plain!r}"

    painted, view = render_claude_view(mod, True)
    assert "\x1b[" in painted, f"colours on produced no escape codes: {painted!r}"
    expected = {
        "thinking": "[thinking] planning",
        "tool": "[tool Bash]",
        "tool_result": "    -> Bash ok: docs",
        "assistant": "[assistant] the answer",
    }
    for key, text in expected.items():
        assert mod.PALETTE[key] + text in painted, \
            f"{text!r} must be painted in the {key} colour: {painted!r}"
    assert mod.RESET in painted, "every coloured block must be closed again"
    assert all("\x1b" not in line for line in view.transcript), \
        f"the log transcript must stay plain text: {view.transcript}"
    assert view.assistant_text == ["the answer"], \
        f"the assistant text must feed the STATUS parsing: {view.assistant_text}"

    # Thinking is hidden when stream_thinking/--no-thinking is off.
    no_think, view_off = render_claude_view(mod, False, thinking=False)
    assert "[thinking]" not in no_think, f"thinking must be hidden:\n{no_think!r}"
    assert "[assistant] the answer" in no_think

    # End to end: --color always paints the console run, --no-color stays plain,
    # and the per-attempt log never contains escape codes.
    (h.tasks / "45-claudedocs.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "claudedocs"\n---\n\n## Task\n\n'
        "colour notes\n", encoding="utf-8")
    (h.tasks / "46-claudeplain.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "claudeplain"\n---\n\n## Task\n\n'
        "no colours\n", encoding="utf-8")
    painted_run = h.run("45-claudedocs", "--no-verify", "--no-require-tests",
                        "--color", "always")
    assert painted_run.returncode == 0, \
        f"exit {painted_run.returncode}\n{painted_run.stdout[-600:]}"
    for key in ("thinking", "tool", "tool_result", "assistant", "header"):
        assert mod.PALETTE[key] in painted_run.stdout, \
            f"--color always must paint {key}: {painted_run.stdout[-800:]}"
    assert mod.PALETTE["thinking"] + "[thinking] planning the change" in painted_run.stdout
    log = h.log("45-claudedocs-run1.log")
    assert "\x1b[" not in log, f"the per-attempt log must hold no escape codes: {log[:400]!r}"
    assert "[thinking] planning the change" in log, "the live view is still logged, just plain"
    assert "[tool Bash]" in log and "[assistant] STATUS: DONE" in log
    assert (h.archived / "45-claudedocs.md").exists()

    plain_run = h.run("46-claudeplain", "--no-verify", "--no-require-tests", "--no-color")
    assert plain_run.returncode == 0, f"exit {plain_run.returncode}\n{plain_run.stdout[-600:]}"
    assert "\x1b[" not in plain_run.stdout, \
        f"--no-color must emit no escape codes: {plain_run.stdout[-600:]}"
    assert "[tool Bash]" in plain_run.stdout, \
        "the live view itself still works without colours"


# --------------------------------------------------------------------------- copilot scenarios
#
# 31-35 exercise the GitHub Copilot CLI backend against the fake copilot launcher
# (FAKE_COPILOT_PY): the same offline pattern as the pi/claude scenarios, no network.


def _command_line(stdout: str, bin_path: str) -> str:
    """The dry run's printed agent command line (the line naming the agent bin)."""
    lines = [line for line in stdout.splitlines() if bin_path in line]
    assert lines, f"no command line naming {bin_path} in:\n{stdout[-800:]}"
    return lines[-1]


def _probe_task(mod, h: Harness, slug: str):
    return mod.Task(path=h.tasks / f"{slug}.md", slug=slug, title="t", status="todo",
                    attempts=0, depends_on=[], meta_lines=[], body="", pipeline=[],
                    delivery="", cloud_id="")


def _args_lines(h: Harness, slug: str, kind: str) -> list[str]:
    path = h.repo / "state" / f"{slug}.args"
    return [line for line in path.read_text(encoding="utf-8").splitlines()
            if line.startswith(kind)]


def _field(line: str, name: str) -> str:
    m = re.search(rf"(?:^| ){re.escape(name)}=(\S*)", line)
    assert m, f"no {name}= in {line}"
    return m.group(1)


def scenario_31(h: Harness) -> None:
    """Copilot agent selection: the copilot block, --agent copilot, an invalid value
    falls back to pi, unknown-key validation accepts the block, --copilot-bin and the
    other agents' bin flags, --model/--tools/--thinking routing (off -> none), the
    Pi-only notes, project_trust -> --trust-folder, flag probing, and context."""
    fake_pi = fake_pi_launcher(h.repo)
    fake_claude = fake_claude_launcher(h.repo)
    fake_copilot = fake_copilot_launcher(h.repo)
    alt_copilot = fake_copilot_launcher(h.repo, "fakecopilot-alt")
    (h.tasks / "60-cpick.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "cpick"\n---\n\n## Task\n\n'
        "INLINE-MARKER-60 pick the agent\n", encoding="utf-8")
    (h.tasks / "04-delta.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "delta"\n---\n\n## Task\n\npi fallback\n',
        encoding="utf-8")
    copilot_block = {"copilot_bin": fake_copilot, "model": "copilot-test-model"}
    base_config = {
        "pi_bin": fake_pi,
        "claude": {"claude_bin": fake_claude, "model": "claude-test-model"},
        "copilot": copilot_block,
        "timeout_seconds": 120,
        "verify_timeout_seconds": 60,
        "max_attempts": 2,
        "verify_commands": [f'"{sys.executable}" check.py'],
        "require_tests": True,
        "source_globs": ["src/main/*"],
        "test_globs": ["src/test/*"],
    }

    def write_config(**overrides) -> None:
        config = dict(base_config)
        config.update(overrides)
        (h.data / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")

    def dry(*extra: str) -> subprocess.CompletedProcess:
        proc = h.run("60-cpick", "--dry-run", "--no-verify", *extra)
        assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
        return proc

    # 1. agent: "copilot" in the config -> the copilot command from the copilot block:
    #    streaming JSONL, allow-all, no ask_user, escape-free, no auto-update, trust
    #    folder (project_trust approve), the block's model; task file and rules.md
    #    inlined into the stdin prompt, never a -p/multi-line argv, never a resume.
    write_config(agent="copilot")
    proc = dry()
    line = _command_line(proc.stdout, fake_copilot)
    for flag in ("--output-format json", "--allow-all", "--no-ask-user", "--no-color",
                 "--no-auto-update", "--trust-folder", "--model copilot-test-model"):
        assert flag in line, f"{flag} missing from the copilot command:\n{line}"
    for banned in (" -p ", "--resume", "--continue", "--session-id", "--connect",
                   "--agent", "--disable-builtin-mcps", "--no-custom-instructions",
                   "--autopilot", "--share", "--reasoning-effort"):
        assert banned not in line, f"{banned!r} must not be passed:\n{line}"
    assert "INLINE-MARKER-60" in proc.stdout, \
        f"the task file must be inlined into the stdin prompt:\n{proc.stdout[-800:]}"
    assert "fake rules used by the self-test" in proc.stdout, \
        f"rules.md must be inlined (copilot has no system-prompt flag):\n{proc.stdout[-800:]}"
    assert "===== BEGIN TASK FILE" in proc.stdout and "===== BEGIN RULES FILE" in proc.stdout
    assert f"@{h.data.as_posix()}/tasks/60-cpick.md" not in proc.stdout, \
        "copilot must not get the @path form (it does not expand @file)"

    # 2. --agent copilot with the agent key unset; the Pi and Claude bins stay unused.
    write_config()
    proc = dry("--agent", "copilot")
    line = _command_line(proc.stdout, fake_copilot)
    assert fake_pi not in line and fake_claude not in line, line

    # 3. --copilot-bin applies to agent=copilot; the other agents' bin flags are
    #    ignored with a note, and --copilot-bin is ignored for the other agents.
    proc = dry("--agent", "copilot", "--copilot-bin", alt_copilot,
               "--claude-bin", fake_claude, "--pi-bin", fake_pi)
    _command_line(proc.stdout, alt_copilot)
    assert "note: --claude-bin is a Claude-only setting; ignored for agent=copilot" \
        in proc.stderr, proc.stderr[-400:]
    assert "note: --pi-bin is a Pi-only setting; ignored for agent=copilot" \
        in proc.stderr, proc.stderr[-400:]
    proc = dry("--copilot-bin", alt_copilot)
    _command_line(proc.stdout, fake_pi)
    assert alt_copilot not in proc.stdout, "--copilot-bin must not reach a pi run"
    assert "note: --copilot-bin is a Copilot-only setting; ignored for agent=pi" \
        in proc.stderr, proc.stderr[-400:]
    proc = dry("--agent", "claude", "--copilot-bin", alt_copilot)
    assert "note: --copilot-bin is a Copilot-only setting; ignored for agent=claude" \
        in proc.stderr, proc.stderr[-400:]

    # 4. thinking -> --reasoning-effort (off -> none, others to themselves); the
    #    block's effort wins; an unmappable effort warns and falls back to ''.
    line = _command_line(dry("--agent", "copilot", "--thinking", "off").stdout, fake_copilot)
    assert "--reasoning-effort none" in line, line
    line = _command_line(dry("--agent", "copilot", "--thinking", "high").stdout, fake_copilot)
    assert "--reasoning-effort high" in line, line
    write_config(copilot=dict(copilot_block, effort="medium"))
    line = _command_line(dry("--agent", "copilot", "--thinking", "high").stdout, fake_copilot)
    assert "--reasoning-effort medium" in line, f"the block's effort must win:\n{line}"
    write_config(copilot=dict(copilot_block, effort="bogus"))
    proc = dry("--agent", "copilot")
    assert "warning: copilot effort must be one of" in proc.stderr, proc.stderr[-400:]
    assert "--reasoning-effort" not in _command_line(proc.stdout, fake_copilot)

    # 5. --model/--tools route to the copilot keys; the block's tools/excluded_tools
    #    use the single-argument --flag=a,b,c form.
    write_config(copilot=dict(copilot_block, excluded_tools="web_fetch,web_search"))
    line = _command_line(dry("--agent", "copilot", "--model", "cli-model",
                             "--tools", "view,bash").stdout, fake_copilot)
    assert "--model cli-model" in line and "copilot-test-model" not in line, line
    assert "--available-tools=view,bash" in line, line
    assert "--excluded-tools=web_fetch,web_search" in line, line

    # 6. Pi-only keys: provider/offline are ignored with one note each; project_trust
    #    keeps its copilot meaning (ignore -> no --trust-folder; --trust approve -> it).
    write_config(agent="copilot", provider="basalt", offline=True, project_trust="ignore")
    proc = dry()
    line = _command_line(proc.stdout, fake_copilot)
    assert proc.stderr.count("note: provider is a Pi-only setting; ignored for agent=copilot") == 1
    assert proc.stderr.count("note: offline is a Pi-only setting; ignored for agent=copilot") == 1
    assert "project_trust is a Pi-only setting" not in proc.stderr, proc.stderr[-400:]
    assert "--provider" not in line and "--offline" not in line, line
    assert "--trust-folder" not in line, f"project_trust ignore passes nothing:\n{line}"
    line = _command_line(dry("--trust", "approve").stdout, fake_copilot)
    assert "--trust-folder" in line, line

    # 7. An invalid agent value warns and falls back to pi (which runs the task).
    write_config(agent="bogus")
    proc = h.run("04-delta", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "warning: agent must be one of claude, copilot, pi" in proc.stderr, proc.stderr[-300:]
    assert h.read("04-delta.md")[:2] == ("done", 1)

    # 8. Unknown-key validation accepts the copilot block; a key outside the block
    #    still warns; an empty reviewer_tools / bin fall back to the defaults.
    write_config(agent="copilot",
                 copilot=dict(copilot_block, nonsense=True, reviewer_tools=""))
    proc = dry()
    unknown = [line for line in proc.stderr.splitlines() if "unknown key" in line]
    assert any("copilot block" in line and "nonsense" in line for line in unknown), \
        f"an unknown key inside the copilot block must warn:\n{proc.stderr[-400:]}"
    assert not any("config.json: copilot" in line for line in unknown), \
        f"the copilot block itself must not trigger an unknown-key warning:\n{unknown}"
    assert "warning: copilot reviewer_tools must not be empty" in proc.stderr

    # 9. Flag probing: a build without --allow-all / --no-auto-update gets the
    #    three-flag fallback and a skip note, matched as whole flag tokens.
    import contextlib
    import io
    mod = load_runner(h.harness / "runner.py", "copilot_probe_runner")
    cfg = dict(mod.DEFAULT_CONFIG)
    cfg.update({"agent": "copilot", "copilot_bin": "copilot",
                "copilot_help": "-p, --prompt -s, --silent --output-format "
                                "--allow-all-tools --allow-all-paths --allow-all-urls "
                                "--no-ask-user --no-color --trust-folder --model "
                                "--reasoning-effort --available-tools --excluded-tools"})
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        cmd = mod.build_copilot_command(_probe_task(mod, h, "60-cpick"), cfg, 1, "")
    assert "--allow-all" not in cmd, cmd
    assert all(f in cmd for f in ("--allow-all-tools", "--allow-all-paths",
                                  "--allow-all-urls")), cmd
    assert "--no-auto-update" not in cmd, cmd
    assert "does not support --no-auto-update, skipping it" in err.getvalue(), err.getvalue()
    assert mod.copilot_effort(dict(cfg, thinking="off")) == "none"
    assert mod.copilot_effort(dict(cfg, thinking="minimal")) == "minimal"

    # 10. context: the copilot block's `context` -> --context <tier>, --context overrides
    #     it, an invalid block value warns and is dropped, an invalid --context exits 2.
    write_config(agent="copilot", copilot=dict(copilot_block, context="long_context"))
    assert "--context long_context" in _command_line(dry().stdout, fake_copilot)
    assert "--context default" in _command_line(dry("--context", "default").stdout,
                                                 fake_copilot)
    write_config(agent="copilot", copilot=dict(copilot_block, context="huge"))
    proc = dry()
    assert "warning: copilot context must be one of" in proc.stderr, proc.stderr[-300:]
    assert "--context" not in _command_line(proc.stdout, fake_copilot)
    proc = h.run("60-cpick", "--dry-run", "--no-verify", "--context", "1m")
    assert proc.returncode == 2 and "--context for agent=copilot must be one of" in proc.stderr, \
        proc.stderr[-300:]


def scenario_32(h: Harness) -> None:
    """Copilot end to end: a red verify retries with the prior note and bounded
    attempts, the green attempt archives, STATUS is parsed from the last non-empty
    assistant.message, every session is fresh and allow-all, the task and rules are
    inlined on stdin, prompt_mode arg is a single-line -p plus --add-dir, and the
    logs stay plain text."""
    (h.tasks / "50-copilotred.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotred"\n---\n\n## Task\n\n'
        "CP-RETRY-MARKER implement with tests\n", encoding="utf-8")
    (h.tasks / "51-copilotfail.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotfail"\n---\n\n## Task\n\n'
        "stay red\n", encoding="utf-8")
    (h.tasks / "52-copilotstatus.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotstatus"\n---\n\n## Task\n\n'
        "last-message status\n", encoding="utf-8")
    (h.tasks / "53-copilotarg.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotarg"\n---\n\n## Task\n\n'
        "arg-mode prompt\n", encoding="utf-8")

    # 1. Permanently red tests: bounded retries, then failed, never archived (runs
    #    first, while the test command is still red).
    proc = h.run("51-copilotfail")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, body = h.read("51-copilotfail.md")
    assert (status, attempts) == ("failed", 2), (status, attempts)
    assert not (h.archived / "51-copilotfail.md").exists(), "a failed task stays in tasks/"
    assert (h.logs / "51-copilotfail-run1.log").exists()
    assert (h.logs / "51-copilotfail-run2.log").exists()
    assert "check: exited 1" in body, "the red test command is recorded"

    # 2. Red verify, retried with the failing output; the green attempt archives.
    proc = h.run("50-copilotred")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("50-copilotred.md")
    assert (status, attempts) == ("done", 2), (status, attempts)
    assert "status=todo" in body, "a rejected attempt goes back to todo"
    assert "no test file was added or updated" in body, "the missing test must be recorded"
    retry = h.log("50-copilotred-run2.log")
    assert "Previous attempt" in retry, "the retry session must be told it is a retry"
    assert "CP-RETRY-MARKER" in retry, \
        f"the task file contents must be inlined into the copilot prompt:\n{retry[-700:]}"
    assert (h.archived / "50-copilotred.md").exists()
    assert not (h.tasks / "50-copilotred.md").exists()

    impl = _args_lines(h, "50-copilotred", "IMPL")
    review = _args_lines(h, "50-copilotred", "REVIEW")
    assert len(impl) == 2, f"expected exactly two implement sessions: {impl}"
    assert "call=1 retry=no" in impl[0] and "call=2 retry=yes" in impl[1], impl
    assert len(review) == 1 and "stage=code" in review[0], review
    for line in impl:
        for want in ("allow_all=yes", "no_ask_user=yes", "resumed=no", "copilot_agent=no",
                     "output=json", "silent=no", "no_color=yes", "no_auto_update=yes",
                     "trust_folder=yes", "model=copilot-test-model", "task_inlined=yes",
                     "rules_inlined=yes", "prompt_flag=no", "multiline_argv=no",
                     "add_dirs=(none)", "available=(none)"):
            assert want in line.split(), f"{want} missing: {line}"

    # Fresh sessions: each attempt shows its own Copilot session id; nothing is
    # persisted in the data dir (Copilot keeps its own store).
    run1 = h.log("50-copilotred-run1.log")
    run2 = h.log("50-copilotred-run2.log")
    ids = [re.search(r"\[copilot\] session (\S+) \(model copilot-test-model", log) for log in (run1, run2)]
    assert all(ids), f"the session id note must be logged:\n{run1[:800]}"
    assert ids[0].group(1) != ids[1].group(1), "every attempt must be a new session"
    assert not (h.data / "sessions").exists(), "copilot must not create a sessions/ dir"
    assert "\x1b[" not in run1 and "\x1b[" not in run2, "the logs must hold no escape codes"
    assert "[thinking] planning the change" in run1
    assert "[tool bash]" in run1 and "-> bash ok: docs" in run1
    assert "[assistant] STATUS: DONE" in run1
    assert "result: exitCode 0" in run1
    assert "--- turn 1 ---" in run1 and "--- turn 2 ---" in run1

    # 3. STATUS from the last non-empty assistant.message (the result event has no
    #    text; an earlier draft message and a trailing empty one must not win).
    proc = h.run("52-copilotstatus", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("52-copilotstatus.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert "last-message wins" in body, f"the note must come from the last message:\n{body[-400:]}"
    assert "early draft" not in body, body[-400:]
    log = h.log("52-copilotstatus-run1.log")
    assert '"type": "result"' in pi_stdout_section(log), \
        f"the raw stdout section is the JSONL stream:\n{log[-400:]}"
    assert log.count("[assistant] STATUS: DONE last-message wins") == 1, \
        "a full message without deltas is rendered exactly once"

    # 3b. No assistant answer at all (the session dies before replying, exit 1): the
    #     echoed prompt in user.message holds the STATUS protocol text, which must not
    #     be parsed as the model's STATUS - the attempt fails instead of archiving.
    (h.tasks / "55-copilotnoanswer.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotnoanswer"\n---\n\n## Task\n\n'
        "no answer\n", encoding="utf-8")
    proc = h.run("55-copilotnoanswer", "--no-verify", "--no-require-tests")
    assert proc.returncode != 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("55-copilotnoanswer.md")
    assert status == "failed", (status, attempts, body[-500:])
    assert "no STATUS line in output" in body, body[-500:]
    assert not (h.archived / "55-copilotnoanswer.md").exists(), \
        "a session with no answer must never be archived as done"
    raw = pi_stdout_section(h.log("55-copilotnoanswer-run1.log"))
    assert '"type": "user.message"' in raw and "STATUS: DONE" in raw, \
        "the fake must echo the full prompt, protocol text included"

    # 4. prompt_mode arg: a single-line -p naming the absolute task and rules files,
    #    --add-dir for both directories, nothing multi-line in argv - for the
    #    implement and the (generic) review session alike.
    config = json.loads((h.data / "config.json").read_text(encoding="utf-8"))
    config["prompt_mode"] = "arg"
    (h.data / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    try:
        proc = h.run("53-copilotarg")
    finally:
        config.pop("prompt_mode")
        (h.data / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert h.read("53-copilotarg.md")[:2] == ("done", 1)
    impl = _args_lines(h, "53-copilotarg", "IMPL")
    review = _args_lines(h, "53-copilotarg", "REVIEW")
    assert len(impl) == 1 and len(review) == 1, (impl, review)
    for line in impl + review:
        assert "prompt_flag=yes" in line and "multiline_argv=no" in line, line
        dirs = _field(line, "add_dirs").split(",")
        assert h.tasks.resolve().as_posix() in [Path(d).as_posix() for d in dirs], line
        assert h.harness.resolve().as_posix() in [Path(d).as_posix() for d in dirs], line
    assert "task_inlined=no" in impl[0], "arg mode must not pipe the prompt"
    arg_log = h.log("53-copilotarg-run1.log")
    assert "Read the task file at" not in arg_log.split("--- live transcript ---")[0], \
        "arg mode pipes no stdin prompt"


def scenario_33(h: Harness) -> None:
    """Copilot review sessions: named stages see only the read-only
    --available-tools=view,grep,glob and never get --allow-all; the generic review
    adds the shell tool plus --allow-all and never create/edit; the review rules are
    inlined into the prompt."""
    (h.tasks / "55-copilotrev.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotrev"\n'
        "pipeline: implement,verify,review:security\n---\n\n## Task\n\n"
        "CX-REVIEW-MARKER review this\n", encoding="utf-8")
    proc = h.run("55-copilotrev")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert h.read("55-copilotrev.md")[:2] == ("done", 1)
    assert (h.archived / "55-copilotrev.md").exists()
    review = _args_lines(h, "55-copilotrev", "REVIEW")
    assert len(review) == 1, review
    line = review[0]
    for want in ("stage=security", "available=view,grep,glob", "allow_all=no",
                 "rules_title=Security", "resumed=no", "copilot_agent=no", "prompt_flag=no"):
        assert want in line.split(), f"{want} missing from the named review:\n{line}"
    rev_log = h.log("55-copilotrev-review-security-run1.log")
    assert "CX-REVIEW-MARKER" in rev_log, "the review prompt must inline the task file"
    assert "You are the review:security reviewer" in rev_log
    assert f"===== BEGIN RULES FILE {h.harness.as_posix()}/rules-review-security.md" \
        in rev_log, "the stage rules file must be inlined"
    assert "REVIEW: PASS" in pi_stdout_section(rev_log), rev_log[-700:]
    assert "\x1b[" not in rev_log, "the review log must hold no escape codes"

    # The generic `review` stage (default pipeline): the shell tool joins the
    # read-only allowlist, with --allow-all so it can execute; create/edit never.
    (h.tasks / "56-copilotgen.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotgen"\n---\n\n## Task\n\n'
        "CY-REVIEW-MARKER generic review\n", encoding="utf-8")
    proc = h.run("56-copilotgen")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert h.read("56-copilotgen.md")[:2] == ("done", 1)
    gen = _args_lines(h, "56-copilotgen", "REVIEW")
    assert len(gen) == 1, gen
    tools = _field(gen[0], "available").split(",")
    assert tools[:3] == ["view", "grep", "glob"] and "bash" in tools, gen[0]
    assert "create" not in tools and "edit" not in tools, gen[0]
    assert "allow_all=yes" in gen[0] and "rules_title=Code" in gen[0], gen[0]
    gen_log = h.log("56-copilotgen-review-run1.log")
    assert "You are the code reviewer for this task" in gen_log
    assert "REVIEW: PASS" in pi_stdout_section(gen_log)

    # Builder probes: an overridden named-stage allowlist still gets no allow-all;
    # the generic stage uses powershell on Windows; arg mode is a single-line -p
    # with --add-dir for the task and harness directories.
    mod = load_runner(h.harness / "runner.py", "copilot_review_runner")
    mod.ROOT = h.harness
    task = _probe_task(mod, h, "55-copilotrev")
    cfg = dict(mod.DEFAULT_CONFIG)
    cfg.update({"agent": "copilot", "copilot_help": "",
                "copilot_reviewer_tools": "view,grep,glob,edit"})
    cmd = mod.build_copilot_review_command(task, cfg, "review:security", 1, ["a.kt"])
    assert "--available-tools=view,grep,glob,edit" in cmd, cmd
    assert not any(part.startswith("--allow-all") for part in cmd), \
        f"a named review never gets allow-all, whatever its allowlist:\n{cmd}"
    cfg["copilot_reviewer_tools"] = mod.COPILOT_REVIEWER_TOOLS
    real_os = mod.os
    try:
        mod.os = type("FakeOs", (), {"name": "nt"})()
        cmd = mod.build_copilot_review_command(task, cfg, "review", 1, ["a.kt"])
    finally:
        mod.os = real_os
    assert "--available-tools=view,grep,glob,powershell" in cmd, cmd
    assert "--allow-all" in cmd, cmd
    cmd = mod.build_copilot_review_command(task, dict(cfg, prompt_mode="arg"),
                                           "review:security", 1, ["a.kt"])
    prompt = cmd[cmd.index("-p") + 1]
    assert "\n" not in prompt and "You are the review:security reviewer" in prompt, prompt
    assert "rules-review-security.md" in prompt, prompt
    dirs = [cmd[i + 1] for i, part in enumerate(cmd) if part == "--add-dir"]
    assert str(h.tasks.resolve()) in dirs and str(h.harness.resolve()) in dirs, cmd


def scenario_34(h: Harness) -> None:
    """max_turns is enforced runner-side for copilot (there is no CLI flag): the
    session is terminated at a safe boundary and the task fails like any other
    timeout."""
    (h.tasks / "54-copilotmax.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotmax"\n---\n\n## Task\n\n'
        "many turns\n", encoding="utf-8")
    proc = h.run("54-copilotmax", "--no-verify", "--no-require-tests", "--max-turns", "2")
    assert proc.returncode == 1, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, _, body = h.read("54-copilotmax.md")
    assert status == "failed", f"expected failed, got {status!r}"
    assert "max_turns (2) reached after 2 turn(s)" in body, body[-400:]
    assert not (h.archived / "54-copilotmax.md").exists(), "a failed task stays in tasks/"
    log = h.log("54-copilotmax-run1.log")
    assert "--- turn 2 ---" in log and "--- turn 3 ---" not in log, log[-800:]
    # Killed at the turn-2 tool boundary, after the tool finished.
    assert log.rstrip().count("-> bash ok: docs") == 2, log[-800:]

    # Subagent turns (an agent/parent-tool marker) do not count as main-agent turns.
    mod = load_runner(h.harness / "runner.py", "copilot_turns_runner")
    import contextlib
    import io
    view = mod.LiveView()
    mapper = mod.CopilotEventMapper(view)
    with contextlib.redirect_stdout(io.StringIO()):
        main_turn = mapper.feed({"type": "assistant.turn_start", "data": {"turnId": "0"}})
        sub_turn = mapper.feed({"type": "assistant.turn_start",
                                "data": {"turnId": "0", "parentToolCallId": "call-task"}})
    assert main_turn.get("turn") is True and not sub_turn.get("turn"), (main_turn, sub_turn)


def _ev(etype: str, data: dict | None = None, ephemeral: bool = False) -> dict:
    obj = {"type": etype, "id": f"e-{etype}", "timestamp": "2026-12-31T12:00:00Z",
           "parentId": None, "data": data or {}}
    if ephemeral:
        obj["ephemeral"] = True
    return obj


# Events the copilot colour tests feed through the live view: session start,
# housekeeping and an unknown type (both ignored), a warning, reasoning streamed AND
# repeated in full, a tool call with its result, a failed tool, the answer streamed
# AND repeated in full, the closing result event.
COPILOT_COLOUR_EVENTS = [
    _ev("session.start", {"sessionId": "cp-sess-1", "selectedModel": "gpt-test",
                          "copilotVersion": "1.0.129", "context": {"cwd": "/repo"}}),
    _ev("session.mcp_servers_loaded", {"servers": [{"name": "HOUSEKEEPING-MCP"}]}, True),
    _ev("session.skills_loaded", {"skills": ["HOUSEKEEPING-SKILL"]}, True),
    _ev("instruction.update", {"content": "HOUSEKEEPING-INSTR"}),
    _ev("some.future_event", {"x": "UNKNOWN-EVENT"}),
    _ev("session.warning", {"warningType": "skill_budget", "message": "skills trimmed"}, True),
    _ev("user.message", {"content": "USER-PROMPT-TEXT"}),
    _ev("assistant.turn_start", {"turnId": "0"}),
    _ev("model.call_start", {"model": "HOUSEKEEPING-MODEL"}, True),
    _ev("assistant.reasoning_delta", {"reasoningId": "r1", "deltaContent": "plan"}, True),
    _ev("assistant.reasoning_delta", {"reasoningId": "r1", "deltaContent": "ning"}, True),
    _ev("assistant.reasoning", {"reasoningId": "r1", "content": "planning"}),
    _ev("assistant.tool_call_delta", {"toolName": "bash", "inputDelta": "{\"co"}, True),
    _ev("assistant.message", {"messageId": "m1", "content": "", "turnId": "0",
                              "toolRequests": [{"name": "bash", "arguments": {"command": "ls"}}]}),
    _ev("tool.execution_start", {"toolCallId": "t1", "toolName": "bash",
                                 "toolTitle": "Running command", "arguments": {"command": "ls"}}),
    _ev("tool.execution_complete", {"toolCallId": "t1", "success": True,
                                    "result": {"content": "docs"}}),
    _ev("tool.execution_start", {"toolCallId": "t2", "toolName": "view",
                                 "arguments": {"path": "missing.md"}}),
    _ev("tool.execution_complete", {"toolCallId": "t2", "success": False,
                                    "result": {"content": "file not found"}}),
    _ev("assistant.turn_end", {"turnId": "0"}),
    _ev("assistant.turn_start", {"turnId": "1"}),
    _ev("assistant.message_start", {"messageId": "m2"}, True),
    _ev("assistant.message_delta", {"messageId": "m2", "deltaContent": "the "}, True),
    _ev("assistant.message_delta", {"messageId": "m2", "deltaContent": "answer"}, True),
    _ev("assistant.message", {"messageId": "m2", "content": "the answer", "toolRequests": [],
                              "turnId": "1"}),
    _ev("assistant.turn_end", {"turnId": "1"}),
    _ev("session.usage_checkpoint", {"totalPremiumRequests": 1}),
    _ev("assistant.idle", {}, True),
    {"type": "result", "sessionId": "cp-sess-1", "exitCode": 0,
     "usage": {"premiumRequests": 3}},
]

# Streaming off: only the full reasoning/message events, no deltas.
COPILOT_FULL_EVENTS = [
    _ev("assistant.turn_start", {"turnId": "0"}),
    _ev("assistant.reasoning", {"reasoningId": "r9", "content": "full thought"}),
    _ev("assistant.message", {"messageId": "m9", "content": "full answer", "toolRequests": []}),
    _ev("assistant.turn_end", {"turnId": "0"}),
]


def render_copilot_view(mod, color: bool, thinking: bool = True, raw: bool = False,
                        events: list | None = None) -> tuple[str, object, object]:
    """Run the runner's copilot event mapping over the events; returns
    (console text, view, mapper)."""
    import contextlib
    import io

    view = mod.LiveView(thinking=thinking, raw=raw, color=color, agent="copilot")
    mapper = mod.CopilotEventMapper(view, thinking=thinking)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        for event in (COPILOT_COLOUR_EVENTS if events is None else events):
            mapper.feed(event)
        view._close()
    return buf.getvalue(), view, mapper


def scenario_35(h: Harness) -> None:
    """LiveView renders copilot's events with the runner's colours and a plain
    transcript; text is never duplicated; full messages render when no deltas came;
    housekeeping/unknown events are ignored (shown only under --raw); thinking hides
    when off; the session-id note shows; an end-to-end run stays escape-free."""
    mod = load_runner(RUNNER, "copilot_colour_runner")

    plain, view, mapper = render_copilot_view(mod, False)
    assert "\x1b[" not in plain, f"colours off must not emit escape codes: {plain!r}"
    assert plain.count("the answer") == 1, f"the answer must show exactly once:\n{plain}"
    assert plain.count("planning") == 1, f"the reasoning must show exactly once:\n{plain}"
    for marker in ("HOUSEKEEPING", "UNKNOWN-EVENT", "USER-PROMPT-TEXT"):
        assert marker not in plain, f"{marker} must not be rendered:\n{plain}"
    for text in ("[copilot] session cp-sess-1 (model gpt-test, copilot 1.0.129, /repo)",
                 "[copilot] warning (skill_budget): skills trimmed",
                 "[copilot] --- turn 1 ---", "[copilot] --- turn 2 ---",
                 "[tool bash] {\"command\": \"ls\"}", "    -> bash ok: docs",
                 "    -> view error: file not found",
                 "[copilot] result: exitCode 0 (3 premium requests)"):
        assert text in plain, f"{text!r} missing from the live view:\n{plain}"
    assert mapper.final_text() == "the answer", mapper.final_text()
    assert view.transcript.count("[assistant] the answer") == 1, view.transcript
    assert all("\x1b" not in line for line in view.transcript), view.transcript

    painted, view, _ = render_copilot_view(mod, True)
    expected = {
        "thinking": "[thinking] planning",
        "tool": "[tool bash]",
        "tool_result": "    -> bash ok: docs",
        "error": "    -> view error: file not found",
        "assistant": "[assistant] the answer",
        "header": "[copilot] --- turn 1 ---",
        "pi": "[copilot] session cp-sess-1",
        "warning": "[copilot] warning",
        "ok": "[copilot] result: exitCode 0",
    }
    for key, text in expected.items():
        assert mod.PALETTE[key] + text in painted, \
            f"{text!r} must be painted in the {key} colour: {painted!r}"
    assert mod.RESET in painted, "every coloured block must be closed again"
    assert all("\x1b" not in line for line in view.transcript), \
        f"the log transcript must stay plain text: {view.transcript}"

    # Thinking hidden when stream_thinking/--no-thinking is off.
    no_think, _, _ = render_copilot_view(mod, False, thinking=False)
    assert "[thinking]" not in no_think and "planning" not in no_think, no_think
    assert "[assistant] the answer" in no_think

    # No deltas seen (streaming off): the full reasoning and message render once.
    full, _, full_mapper = render_copilot_view(mod, False, events=COPILOT_FULL_EVENTS)
    assert full.count("[thinking] full thought") == 1, full
    assert full.count("[assistant] full answer") == 1, full
    assert full_mapper.final_text() == "full answer"

    # --raw dumps every event, the housekeeping included.
    raw, _, _ = render_copilot_view(mod, False, raw=True)
    assert "HOUSEKEEPING-MCP" in raw and "UNKNOWN-EVENT" in raw, raw[-600:]

    # End to end: --color always paints the console, --no-color stays plain, and
    # the per-attempt log never contains escape codes.
    (h.tasks / "57-copilotdocs.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotdocs"\n---\n\n## Task\n\n'
        "colour notes\n", encoding="utf-8")
    (h.tasks / "58-copilotplain.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotplain"\n---\n\n## Task\n\n'
        "no colours\n", encoding="utf-8")
    painted_run = h.run("57-copilotdocs", "--no-verify", "--no-require-tests",
                        "--color", "always")
    assert painted_run.returncode == 0, \
        f"exit {painted_run.returncode}\n{painted_run.stdout[-600:]}"
    for key in ("thinking", "tool", "tool_result", "assistant", "header"):
        assert mod.PALETTE[key] in painted_run.stdout, \
            f"--color always must paint {key}: {painted_run.stdout[-800:]}"
    assert mod.PALETTE["thinking"] + "[thinking] planning the change" in painted_run.stdout
    log = h.log("57-copilotdocs-run1.log")
    assert "\x1b[" not in log, f"the per-attempt log must hold no escape codes: {log[:400]!r}"
    assert "[thinking] planning the change" in log and "[tool bash]" in log
    assert log.count("[assistant] STATUS: DONE changed docs/57-copilotdocs.md") == 1
    assert "[copilot] session fake-copilot-57-copilotdocs-1" in log, "the session id is logged"
    assert "[pi]" not in log and "[pi]" not in painted_run.stdout, \
        "a copilot run must tag the runner notes [copilot], never [pi]"
    assert "mcp_server" not in log.split("--- stdout (raw) ---")[0], \
        "housekeeping events stay out of the live transcript"
    assert (h.archived / "57-copilotdocs.md").exists()

    plain_run = h.run("58-copilotplain", "--no-verify", "--no-require-tests", "--no-color")
    assert plain_run.returncode == 0, f"exit {plain_run.returncode}\n{plain_run.stdout[-600:]}"
    assert "\x1b[" not in plain_run.stdout, \
        f"--no-color must emit no escape codes: {plain_run.stdout[-600:]}"
    assert "[tool bash]" in plain_run.stdout, "the live view itself still works without colours"

    # --no-stream: -s instead of --output-format json, the plain answer on stdout
    # still carries the STATUS line.
    (h.tasks / "59-copilotsilent.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "copilotsilent"\n---\n\n## Task\n\n'
        "silent\n", encoding="utf-8")
    proc = h.run("59-copilotsilent", "--no-verify", "--no-require-tests", "--no-stream")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert h.read("59-copilotsilent.md")[:2] == ("done", 1)
    impl = _args_lines(h, "59-copilotsilent", "IMPL")
    assert "silent=yes" in impl[0] and "output=(text)" in impl[0], impl


def assert_no_token_leak(h: Harness, texts: list[str]) -> None:
    """The fake token must never appear in anything the runner wrote or printed.

    Covers the console output the scenarios captured, every log file under the data
    dir, the config the scenario wrote, and the texts the caller passes in (task files).
    """
    for text in texts:
        assert PR_TOKEN not in text, "the token material leaked into runner output"
    for path in h.logs.glob("*.log"):
        assert PR_TOKEN not in path.read_text(encoding="utf-8"), \
            f"the token material leaked into {path.name}"
    config_text = (h.data / "config.json").read_text(encoding="utf-8")
    assert PR_TOKEN not in config_text, "the token material leaked into config.json"


def scenario_18(h: Harness) -> None:
    """pr mode happy path against the fake GitLab: harness branch + commit + push, exactly
    one MR creation with the right source/target branches, the MR url in the run log, the
    task archived, the on_done hook run with its tokens substituted, no token leaks; the
    token falls back to the registry's top-level gitlab_token when the env var is unset,
    and a gitlab_token left in config.json is ignored with a warning."""
    base = h.repo.parent
    slug = "24-prmr"
    # Plain concatenation, not an f-string: the {{...}} tokens must survive verbatim.
    on_done_cmd = '"' + sys.executable + '" hook.py '
    on_done_cmd += "{{slug}} {{branch}} {{mr_url}} {{status}} {{cloud_id}}"
    with GitLabStub() as stub:
        ph, default_branch = setup_pr_repo(
            base, "pr-repo-r",
            {"delivery": "pr", "gitlab_url": stub.url, "on_done": on_done_cmd},
        )
        (ph.tasks / f"{slug}.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "pr happy path"\ncloud_id: cloud-42\n'
            "---\n\n## Task\n\ndeliver this task as a merge request\n",
            encoding="utf-8",
        )
        default_head = git(ph.repo, "rev-parse", default_branch).stdout.strip()
        os.environ["SELFTEST_GITLAB_TOKEN"] = PR_TOKEN
        try:
            proc = ph.run(slug)
        finally:
            os.environ.pop("SELFTEST_GITLAB_TOKEN", None)
        assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-800:]}"

        branch = f"harness/{slug}"
        # The commit landed on the delivery branch; after the MR the repo is back on the
        # branch it was on before.
        head = git(ph.repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        assert head == default_branch, f"the original branch must be checked out, got {head!r}"
        assert f"switched back to {default_branch}" in proc.stdout, proc.stdout[-800:]
        assert branch in git(ph.repo, "branch", "--list", branch).stdout, \
            f"branch {branch} must exist"
        assert git(ph.repo, "rev-parse", default_branch).stdout.strip() == default_head, \
            "the default branch's HEAD must be unchanged"
        msg = git(ph.repo, "log", "--format=%B", "-1", branch).stdout
        assert "pr happy path" in msg and slug in msg, f"commit message: {msg!r}"

        # Exactly one MR creation, with the right source/target branches and token header.
        assert len(stub.requests) == 1, f"expected exactly one API request: {stub.requests}"
        req = stub.requests[0]
        assert req["path"] == "/api/v4/projects/group%2Fproject/merge_requests", req["path"]
        assert req["token"] == PR_TOKEN, "the runner must send the token as PRIVATE-TOKEN"
        assert req["payload"]["source_branch"] == branch, req["payload"]
        assert req["payload"]["target_branch"] == default_branch, req["payload"]
        assert req["payload"]["title"] == "pr happy path", req["payload"]
        assert slug in req["payload"]["description"], req["payload"]
        assert "created by harness-loop" in req["payload"]["description"], req["payload"]

        # The branch was pushed to origin.
        assert branch in git(ph.repo, "ls-remote", "--heads", "origin", branch).stdout, \
            "the branch must be pushed to origin"

        # The run log names the MR and the task is archived; write_task kept the
        # unknown frontmatter keys (cloud_id) untouched.
        status, attempts, body = ph.read(f"{slug}.md")
        assert (status, attempts) == ("done", 1), (status, attempts)
        assert f"mr={stub.web_url}" in body, f"the run log must carry the MR url:\n{body[-500:]}"
        assert (ph.archived / f"{slug}.md").exists(), "a delivered task is archived"
        assert not (ph.tasks / f"{slug}.md").exists()
        archived = (ph.archived / f"{slug}.md").read_text(encoding="utf-8")
        assert "cloud_id: cloud-42" in archived, \
            f"write_task must keep the cloud_id frontmatter:\n{archived[:300]}"

        # The on_done hook ran from the repo root with its tokens substituted.
        hook_file = ph.repo / "hook-args.txt"
        assert hook_file.exists(), "the on_done hook must run (cwd = repo root)"
        hook = hook_file.read_text(encoding="utf-8").strip()
        assert hook == f"{slug} {branch} {stub.web_url} done cloud-42", \
            f"the hook tokens were not substituted correctly: {hook!r}"

        # No token material in config, logs or console output.
        assert_no_token_leak(ph, [proc.stdout, proc.stderr, archived])

    # --- part 2: the registry's top-level gitlab_token is used when the env var is
    # unset, the env var wins when both are set, and a stale gitlab_token in config.json
    # is ignored with a warning; no token reaches the console, logs or task file ---
    reg_token = "glpat-selftest-registry-token-111"
    stale_token = "glpat-selftest-stale-config-token-222"
    for repo_name, env_token, expected in (("pr-repo-r2", None, reg_token),
                                           ("pr-repo-r3", PR_TOKEN, PR_TOKEN)):
        with GitLabStub() as stub:
            th, _ = setup_pr_repo(base, repo_name, {"delivery": "pr", "gitlab_url": stub.url,
                                                    "gitlab_token": stale_token})
            registry = base / f"{repo_name}-registry.json"
            registry.write_text(json.dumps({
                "gitlab_token": reg_token,
                "projects": {"pr": {"repo": th.repo.as_posix(), "data": th.data.as_posix()}},
            }, indent=2), encoding="utf-8")
            th.locate = ["--project", "pr", "--registry", str(registry)]
            tslug = "24-prmr"  # the fake Pi's pr-delivery slug (own repo + data dir here)
            (th.tasks / f"{tslug}.md").write_text(
                '---\nstatus: todo\nattempts: 0\ntitle: "pr config token"\n'
                "---\n\n## Task\n\ndeliver this task as a merge request\n",
                encoding="utf-8",
            )
            os.environ.pop("SELFTEST_GITLAB_TOKEN", None)
            if env_token:
                os.environ["SELFTEST_GITLAB_TOKEN"] = env_token
            try:
                proc = th.run(tslug)
            finally:
                os.environ.pop("SELFTEST_GITLAB_TOKEN", None)
            assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-800:]}"
            assert [r["token"] for r in stub.requests] == [expected], \
                f"{repo_name}: wrong PRIVATE-TOKEN source"
            assert "gitlab_token in config.json is ignored" in proc.stderr + proc.stdout, \
                f"{repo_name}: a config.json gitlab_token must warn"
            archived = (th.archived / f"{tslug}.md").read_text(encoding="utf-8")
            for text in [proc.stdout, proc.stderr, archived] + [
                    p.read_text(encoding="utf-8") for p in th.logs.glob("*.log")]:
                for token in (reg_token, stale_token, PR_TOKEN):
                    assert token not in text, \
                        f"{repo_name}: the token material leaked into runner output"


def scenario_19(h: Harness) -> None:
    """pr mode failure (the API answers 401): the task ends failed, never archived, the
    run log names the failure without token material, and the branch state is as the
    scenario arranged; direct + commit:true still behaves exactly like scenario 10."""
    base = h.repo.parent
    fail_slug = "25-prfail"
    direct_slug = "26-prdirect"

    # --- part 1: the API refuses the merge request with 401 ---
    with GitLabStub(status=401) as stub:
        ph, default_branch = setup_pr_repo(
            base, "pr-repo-s",
            {"delivery": "pr", "gitlab_url": stub.url},
        )
        (ph.tasks / f"{fail_slug}.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "pr delivery fails"\n'
            "---\n\n## Task\n\ndelivery must fail here\n",
            encoding="utf-8",
        )
        default_head = git(ph.repo, "rev-parse", default_branch).stdout.strip()
        os.environ["SELFTEST_GITLAB_TOKEN"] = PR_TOKEN
        try:
            proc = ph.run(fail_slug)
        finally:
            os.environ.pop("SELFTEST_GITLAB_TOKEN", None)
        assert proc.returncode == 1, f"exit {proc.returncode}\n{proc.stdout[-800:]}"

        status, attempts, body = ph.read(f"{fail_slug}.md")
        assert status == "failed", f"the task must end failed, got {status!r}"
        assert not (ph.archived / f"{fail_slug}.md").exists(), \
            "a failed delivery is never archived"
        assert (ph.tasks / f"{fail_slug}.md").exists(), "a failed task stays in tasks/"
        # The run log names exactly what happened: branch created, committed, pushed,
        # then the API refused - with the error text and no token material.
        assert "delivery failed" in body, \
            f"the run log must record the delivery failure:\n{body[-600:]}"
        assert "401" in body, f"the run log must name the API error:\n{body[-600:]}"
        assert "branch created" in body and "pushed" in body, \
            f"the run log must say how far the delivery got:\n{body[-600:]}"
        assert len(stub.requests) == 1, f"expected exactly one API attempt: {stub.requests}"
        assert stub.requests[0]["token"] == PR_TOKEN
        # Branch state as arranged: the harness branch exists, is checked out and holds
        # the commit; the default branch's HEAD is unchanged.
        branch = f"harness/{fail_slug}"
        assert branch in git(ph.repo, "branch", "--list", branch).stdout
        head = git(ph.repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        assert head == branch, f"the delivery branch must be checked out, got {head!r}"
        assert git(ph.repo, "rev-parse", default_branch).stdout.strip() == default_head, \
            "the default branch's HEAD must be unchanged"
        assert branch in git(ph.repo, "ls-remote", "--heads", "origin", branch).stdout, \
            "the branch must have been pushed before the API refused"
        assert_no_token_leak(ph, [proc.stdout, proc.stderr, body])

    # --- part 2: the config delivery direct + commit true regression, and the two
    # override routes into pr mode (task frontmatter `delivery:` and --delivery) ---
    with GitLabStub() as stub:
        dh, default_branch = setup_pr_repo(
            base, "pr-repo-s2",
            {"delivery": "direct", "commit": True, "gitlab_url": stub.url},
        )
        (dh.tasks / f"{direct_slug}.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "Add direct notes"\n'
            "---\n\n## Task\n\ndirect delivery regression\n",
            encoding="utf-8",
        )
        (dh.tasks / "27-prfm.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "pr frontmatter override"\n'
            "delivery: pr\ncloud_id: cloud-7\n"
            "---\n\n## Task\n\nfrontmatter delivery override\n",
            encoding="utf-8",
        )
        (dh.tasks / "28-prcli.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "pr cli override"\n'
            "---\n\n## Task\n\ncli delivery override\n",
            encoding="utf-8",
        )

        # Regression: delivery direct + commit true behaves exactly like scenario 10.
        before = git(dh.repo, "rev-parse", "HEAD").stdout.strip()
        proc = dh.run(direct_slug)
        assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
        after = git(dh.repo, "rev-parse", "HEAD").stdout.strip()
        assert after != before, "a new commit must be made after a verified DONE"
        log_msg = git(dh.repo, "log", "--format=%B", "-1").stdout
        assert "Add direct notes" in log_msg, f"commit must include task title: {log_msg!r}"
        assert direct_slug in log_msg, f"commit must include task slug: {log_msg!r}"
        head = git(dh.repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        assert not head.startswith("harness/"), \
            f"direct mode must not switch to a harness branch, got {head!r}"
        assert not stub.requests, "direct delivery must not call the GitLab API"

        # The task frontmatter `delivery: pr` overrides the config's "direct" ...
        os.environ["SELFTEST_GITLAB_TOKEN"] = PR_TOKEN
        try:
            proc = dh.run("27-prfm")
            assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
            # ... and so does --delivery pr for a task with no frontmatter key.
            proc = dh.run("28-prcli", "--delivery", "pr")
            assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
        finally:
            os.environ.pop("SELFTEST_GITLAB_TOKEN", None)

        # Only the two pr deliveries reached the API, each with the right branches.
        assert len(stub.requests) == 2, \
            f"only the two pr deliveries must reach the API: {stub.requests}"
        sources = [req["payload"]["source_branch"] for req in stub.requests]
        assert sources == ["harness/27-prfm", "harness/28-prcli"], sources
        for req in stub.requests:
            assert req["payload"]["target_branch"] == default_branch, req["payload"]
        status, attempts, body = dh.read("27-prfm.md")
        assert (status, attempts) == ("done", 1), (status, attempts)
        assert f"mr={stub.web_url}" in body, f"the run log must carry the MR url:\n{body[-400:]}"
        archived = (dh.archived / "27-prfm.md").read_text(encoding="utf-8")
        assert "delivery: pr" in archived, \
            f"write_task must keep the delivery frontmatter:\n{archived[:300]}"
        assert "cloud_id: cloud-7" in archived, \
            f"write_task must keep the cloud_id frontmatter:\n{archived[:300]}"
        status, attempts, _ = dh.read("28-prcli.md")
        assert (status, attempts) == ("done", 1), (status, attempts)
        assert (dh.archived / "28-prcli.md").exists(), "the --delivery pr run archives too"
        assert_no_token_leak(dh, [proc.stdout, proc.stderr])


# ---------------------------------------------------------------------- modulator roles
#
# 50: the modulator role passthrough. The implement session runs in modulator_role
# (default "build") and every review session in modulator_review_role (default
# "review"); Pi takes both as flags, Claude Code as MODULATOR_ROLE (its adapter
# knows chat|build only, so review sessions run dormant), and the Copilot CLI has
# no official adapter and ignores all three keys.


def scenario_50(h: Harness) -> None:
    """Modulator roles: the default-on build/review passthrough for pi, the
    MODULATOR_ROLE env role for claude (review sessions forced dormant), and the
    three keys ignored with a note for copilot (no official adapter)."""
    import contextlib
    import io

    (h.tasks / "50-mod.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "mod"\n---\n\n## Task\n\n'
        "modulator passthrough\n", encoding="utf-8")
    config_path = h.data / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))

    # 1. Pi implement session (dry run): the default roles travel as flags, the
    #    witness flag only when asked for, an empty role passes nothing.
    proc = h.run("50-mod", "--dry-run", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "--modulator-role build" in proc.stdout, \
        f"the implement session must carry --modulator-role build by default:\n{proc.stdout[-600:]}"
    assert "--modulator-witness" not in proc.stdout, \
        "the witness flag must stay off unless asked for"
    proc = h.run("50-mod", "--dry-run", "--no-verify", "--no-require-tests",
                 "--modulator-witness", "self")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "--modulator-witness self" in proc.stdout, proc.stdout[-600:]
    config["modulator_role"] = ""
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    proc = h.run("50-mod", "--dry-run", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "--modulator-role" not in proc.stdout, \
        f"modulator_role='' must leave the sessions unmodulated:\n{proc.stdout[-600:]}"
    config["modulator_role"] = "build"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")

    # 2. Review sessions (unit): the generic `review` stage and the named ones
    #    alike carry --modulator-role <review role>; an empty review role passes
    #    nothing.
    mod = load_runner(h.harness / "runner.py", "modulator_runner")
    task = mod.read_task(h.tasks / "50-mod.md")
    cfg = dict(mod.DEFAULT_CONFIG, pi_help="")   # "" -> every flag passes
    for stage in ("review", "review:security"):
        cmd = mod.build_review_command(task, cfg, stage, 1, None)
        assert "--modulator-role" in cmd and \
            cmd[cmd.index("--modulator-role") + 1] == "review", f"{stage}: {cmd}"
    cfg["modulator_review_role"] = ""
    cmd = mod.build_review_command(task, cfg, "review", 1, None)
    assert "--modulator-role" not in cmd, cmd

    # 3. Claude Code: the role travels as MODULATOR_ROLE in the session env. The
    #    adapter knows chat|build only: an implement session takes the configured
    #    role, a review session is forced dormant, and a role the adapter does
    #    not know is skipped with a note (never passed through).
    cfg = dict(mod.DEFAULT_CONFIG, agent="claude")
    assert mod.claude_modulator_role(cfg, review=False) == "build"
    assert mod.claude_modulator_role(cfg, review=True) == "chat", \
        "the review role is Pi-only; claude review sessions must run dormant"
    cfg["modulator_review_role"] = ""
    assert mod.claude_modulator_role(cfg, review=True) is None
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert mod.claude_modulator_role(dict(mod.DEFAULT_CONFIG, modulator_role="review"),
                                         review=False) is None, \
            "an implement role the adapter does not know must not be set"
    assert "chat|build" in err.getvalue(), err.getvalue()
    mod.LOGS_DIR = h.logs
    mod.WORKSPACE = h.repo
    probe = [sys.executable, "-c",
             "import os; print('MODROLE=' + os.environ.get('MODULATOR_ROLE', 'unset'))"]
    cfg = dict(mod.DEFAULT_CONFIG, agent="claude", stream_output=False, use_color=False)
    session = mod.run_agent_session(probe, "", h.logs / "mod-env.log", cfg, "claude",
                                    modulator_role="build")
    assert "MODROLE=build" in session.output, session.output
    session = mod.run_agent_session(probe, "", h.logs / "mod-env2.log", cfg, "claude")
    assert "MODROLE=unset" in session.output, session.output

    # 4. Copilot: no official adapter - the flags and the config keys are ignored
    #    with a note, and the session runs anyway.
    proc = h.run("50-mod", "--dry-run", "--agent", "copilot", "--no-verify",
                 "--no-require-tests", "--modulator-role", "build")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert "fakecopilot" in proc.stdout, proc.stdout[-600:]
    assert "--modulator-role is ignored for agent=copilot" in proc.stderr, proc.stderr[-400:]
    config.update(agent="copilot", modulator_role="build", modulator_review_role="review")
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
    proc = h.run("50-mod", "--dry-run", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert ("note: the GitHub Copilot CLI has no official modulator adapter; "
            "modulator_role, modulator_review_role ignored for agent=copilot") in proc.stderr, \
        proc.stderr[-400:]

    # 5. Validation: an invalid role warns and falls back to '', a witness without
    #    the build role warns, and the witness flag is Pi-only for claude.
    err = io.StringIO()
    cfg = dict(mod.DEFAULT_CONFIG, modulator_role="bogus")
    with contextlib.redirect_stderr(err):
        mod.validate_config(cfg)
    assert cfg["modulator_role"] == "", cfg["modulator_role"]
    assert "modulator_role must be one of" in err.getvalue(), err.getvalue()
    err = io.StringIO()
    cfg = dict(mod.DEFAULT_CONFIG, modulator_witness="self", modulator_role="chat")
    with contextlib.redirect_stderr(err):
        mod.validate_config(cfg)
    assert "modulator_witness only applies to build sessions" in err.getvalue(), err.getvalue()
    err = io.StringIO()
    cfg = dict(mod.DEFAULT_CONFIG, agent="claude", modulator_witness="self")
    with contextlib.redirect_stderr(err):
        mod.validate_config(cfg)
    assert "modulator_witness is a Pi-only flag" in err.getvalue(), err.getvalue()



# ----------------------------------------------------------------------- multi-repo (36+)


def _head(repo: Path, ref: str = "HEAD") -> str:
    return git(repo, "rev-parse", ref).stdout.strip()


def _branch(repo: Path) -> str:
    return git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def _remote_head(repo: Path, branch: str) -> str:
    out = git(repo, "ls-remote", "origin", f"refs/heads/{branch}").stdout.split()
    return out[0] if out else ""


def _porcelain(repo: Path) -> str:
    return git(repo, "status", "--porcelain", "-uall").stdout


def _run_with_token(h: Harness, slug: str, *extra: str) -> subprocess.CompletedProcess:
    os.environ["SELFTEST_GITLAB_TOKEN"] = PR_TOKEN
    try:
        return h.run(slug, *extra)
    finally:
        os.environ.pop("SELFTEST_GITLAB_TOKEN", None)


def scenario_36(base: Path) -> None:
    """Registry: `repos` + `workspace` resolve and the startup line lists every repo; the
    workspace defaults to the primary repo; the legacy `repo` form prints today's line;
    repo+repos, an empty/non-object `repos`, an invalid repo name, and a missing repo or
    workspace dir each exit 2 with a clear message."""
    lay = setup_multi(base, "m36")
    api, web, ws = lay.repos["api"], lay.repos["web"], lay.ws
    proc = lay.h.run("m-none", "--dry-run")
    assert proc.returncode == 0, f"exit {proc.returncode}: {proc.stderr[-400:]}"
    line = (f"[pi] project crm: repos=api:{api.as_posix()}, web:{web.as_posix()} "
            f"workspace={ws.as_posix()} data={lay.data.as_posix()}")
    assert line in proc.stdout, f"startup line missing:\n{proc.stdout[:600]}"

    registry = json.loads(lay.registry.read_text(encoding="utf-8"))
    registry["projects"]["nows"] = {"repos": {"api": api.as_posix(), "web": web.as_posix()},
                                    "data": lay.data.as_posix()}
    registry["projects"]["legacy"] = {"repo": api.as_posix(), "data": lay.data.as_posix()}
    lay.registry.write_text(json.dumps(registry), encoding="utf-8")
    proc = lay.h.run("m-none", "--dry-run",
                     locate=["--project", "nows", "--registry", str(lay.registry)])
    assert proc.returncode == 0, proc.stderr[-400:]
    assert f"workspace={api.as_posix()} " in proc.stdout, \
        f"the workspace must default to the primary repo:\n{proc.stdout[:600]}"
    proc = lay.h.run("m-none", "--dry-run",
                     locate=["--project", "legacy", "--registry", str(lay.registry)])
    assert proc.returncode == 0, proc.stderr[-400:]
    legacy_line = f"[pi] project legacy: repo={api.as_posix()} data={lay.data.as_posix()}"
    assert legacy_line in proc.stdout and "repos=" not in proc.stdout, \
        f"the legacy startup line must be unchanged:\n{proc.stdout[:600]}"

    bad_entries = {
        "both": ({"repo": api.as_posix(), "repos": {"api": api.as_posix()}},
                 "sets both 'repo' and 'repos'"),
        "empty": ({"repos": {}}, "'repos' must be a non-empty object"),
        "notobj": ({"repos": [api.as_posix()]}, "'repos' must be a non-empty object"),
        "badname": ({"repos": {"bad name": api.as_posix()}}, "invalid repo name 'bad name'"),
        "gone": ({"repos": {"api": api.as_posix(), "gone": (ws / "gone").as_posix()}},
                 "repo 'gone' does not exist"),
        "nows": ({"repos": {"api": api.as_posix()}, "workspace": (ws / "nope").as_posix()},
                 "workspace does not exist"),
    }
    for key, (entry, message) in bad_entries.items():
        entry = dict(entry, data=lay.data.as_posix())
        path = base / f"m36-bad-{key}.json"
        path.write_text(json.dumps({"projects": {key: entry}}), encoding="utf-8")
        proc = lay.h.run("m-none", "--dry-run", locate=["--project", key, "--registry", str(path)])
        assert proc.returncode == 2, f"{key}: expected exit 2, got {proc.returncode}"
        assert message in proc.stderr, f"{key}: message {message!r} missing: {proc.stderr[-400:]}"


def scenario_37(base: Path) -> None:
    """Per-repo config: the repo blocks apply, default_branch inherits the top-level value,
    verify_commands/verify_env_script/source_globs/test_globs/gitlab_project_id never
    inherit, top-level verify is workspace-level, unknown repos and project-level/unknown
    keys inside a repo block warn and are ignored, and a repos block in a single-repo
    project warns and is ignored."""
    import contextlib
    import io

    lay = setup_multi(
        base, "m37",
        config_extra={"source_globs": ["top/*"], "test_globs": ["toptest/*"],
                      "gitlab_project_id": "group/top", "default_branch": "trunk",
                      "verify_env_script": "wsenv"},
        repo_blocks={
            "api": {"default_branch": "develop", "verify_env_script": "env"},
            "web": {"source_globs": None, "test_globs": None, "gitlab_project_id": None,
                    "agent": "claude", "max_attempts": 9, "bogus_key": 1},
            "nope": {"verify_commands": ["true"]},
        })
    (lay.repos["api"] / "env.sh").write_text("export X=1\n", encoding="utf-8")
    (lay.ws / "wsenv.sh").write_text("export Y=1\n", encoding="utf-8")
    cwd = os.getcwd()
    try:
        mod = load_runner(lay.harness / "runner.py", "runner_multi_cfg")
        mod.resolve_paths(project="crm", registry=str(lay.registry))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            cfg = mod.load_config()
        warnings = err.getvalue()
        api, web = mod.REPOS["api"].settings, mod.REPOS["web"].settings
        assert api["default_branch"] == "develop", api
        assert web["default_branch"] == "trunk", f"default_branch must inherit: {web}"
        assert api["verify_env_script"] == "env.sh", api
        assert web["verify_env_script"] == "", f"verify_env_script must not inherit: {web}"
        assert cfg["verify_env_script"] == "wsenv.sh", cfg["verify_env_script"]
        assert api["gitlab_project_id"] == "group/crm-api", api
        assert web["gitlab_project_id"] == mod.DEFAULT_CONFIG["gitlab_project_id"], \
            f"gitlab_project_id must not inherit: {web}"
        assert web["source_globs"] == mod.DEFAULT_CONFIG["source_globs"] \
            and web["test_globs"] == mod.DEFAULT_CONFIG["test_globs"], \
            f"source_globs/test_globs must not inherit: {web}"
        assert api["source_globs"] == ["src/main/*"], api
        assert "mcheck.py\" web" in web["verify_commands"][0], web
        assert cfg["agent"] == "pi" and cfg["max_attempts"] == 2, \
            "project-level keys inside a repo block must not apply"
        for fragment in ("unknown repo 'nope'",
                         "agent is a project-level setting and cannot be set per repo",
                         "max_attempts is a project-level setting",
                         "unknown key in config.json repos.web: bogus_key"):
            assert fragment in warnings, f"missing warning {fragment!r}:\n{warnings}"
        groups = [(label, Path(cwd_).as_posix()) for label, _, _, cwd_ in mod.verify_groups(cfg)]
        assert groups == [("api", lay.repos["api"].as_posix()), ("web", lay.repos["web"].as_posix()),
                          ("workspace", lay.ws.as_posix())], groups

        # A repos block in a single-repo (--repo) project warns and is ignored.
        single = load_runner(lay.harness / "runner.py", "runner_single_cfg")
        single.resolve_paths(repo=str(lay.repos["api"]), data_dir=str(lay.data))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            scfg = single.load_config()
        assert "only applies to a multi-repo project" in err.getvalue(), err.getvalue()
        only = next(iter(single.REPOS.values())).settings
        assert only["source_globs"] == ["top/*"] and only["default_branch"] == "trunk", only
        assert only["verify_commands"] == scfg["verify_commands"], only
    finally:
        os.chdir(cwd)


def scenario_38(base: Path) -> None:
    """Verify covers all repos: a task scoped `repos: api` that changes only api still runs
    web's and the workspace's commands, each with its own cwd and in repo order; the red,
    untouched web fails the attempt; every failure note names its repo and reaches the
    next prompt, which (like every multi-repo prompt) carries the Repositories block."""
    lay = setup_multi(base, "m38", green=("api",))
    slug = "m-verify"
    lay.task(slug, "multi verify", "repos: api\n")
    proc = lay.h.run(slug)
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-800:]}"
    status, attempts, body = lay.h.read(f"{slug}.md")
    assert (status, attempts) == ("done", 2), (status, attempts, body[-800:])
    api, web, ws = (lay.repos["api"].as_posix(), lay.repos["web"].as_posix(), lay.ws.as_posix())
    expected = [f"api {api}", f"web {web}", f"workspace {ws}"]
    assert lay.verify_log() == expected * 2, f"verify order/cwd: {lay.verify_log()}"
    assert "web: exited 1" in body and "workspace: exited 1" in body, body[-1200:]
    assert "api: exited" not in body, "the green api repo must not be reported"
    impl = lay.prompts(slug)
    assert len(impl) == 2, f"expected two implement sessions, got {len(impl)}"
    for fragment in ("web: exited 1", "workspace: exited 1", "web: output tail:"):
        assert fragment in impl[1], f"the retry prompt misses {fragment!r}:\n{impl[1][-1500:]}"
    first = impl[0]
    for fragment in ("===== REPOSITORIES (multi-repo project) =====",
                     f"- api: {api}", f"AGENTS.md: {api}/AGENTS.md",
                     "Other repositories of this project", f"- web: {web}",
                     "Read each repository's AGENTS.md before changing that repository.",
                     "Edit only inside the repositories listed for this task",
                     f"- workspace (run in {ws}):", "mcheck.py workspace",
                     "===== END REPOSITORIES =====",
                     "Implement the task above in the repositories listed above."):
        assert fragment in first, f"the implement prompt misses {fragment!r}:\n{first[:2500]}"
    assert "Implement the task above in this repository." not in first
    review = lay.prompts(slug, "review")
    assert review and "===== REPOSITORIES (multi-repo project) =====" in review[-1], \
        "the review prompt must carry the Repositories block"
    assert "api/docs/verify.md" in review[-1], \
        f"review changed files must be <repo>/<path>:\n{review[-1][-1500:]}"


def scenario_39(base: Path) -> None:
    """Test presence per repo: api's source change comes with an api test, web's does not
    -> a problem naming web (not api); the retry that adds web's test is accepted."""
    lay = setup_multi(base, "m39")
    slug = "m-tests"
    lay.task(slug, "multi tests")
    lay.h.run(slug)
    status, attempts, body = lay.h.read(f"{slug}.md")
    assert (status, attempts) == ("done", 2), (status, attempts, body[-800:])
    assert "web: no test file was added or updated" in body, body[-1200:]
    assert "api: no test file" not in body, "api had its test"
    assert "web/src/main/W.kt" in body, f"changed source must be shown as web/<path>:\n{body[-1200:]}"


def scenario_40(base: Path) -> None:
    """Atomic gate, direct mode (commit+push): changes in both repos with web red -> no new
    commit and no push in EITHER repo, the green api included; once web turns green both
    repos get exactly one commit and are pushed."""
    lay = setup_multi(base, "m40", config_extra={"commit": True, "push": True, "max_attempts": 1},
                      green=("api", "workspace"))
    slug = "m-gate"
    lay.task(slug, "multi gate")
    lay.h.run(slug)
    status, _, body = lay.h.read(f"{slug}.md")
    assert status == "failed", (status, body[-800:])
    assert "web: exited 1" in body, body[-800:]
    for name, repo in lay.repos.items():
        assert _head(repo) == lay.seeds[name], f"{name}: a commit landed despite the red web"
        assert _remote_head(repo, lay.default_branch) == lay.seeds[name], f"{name}: pushed"
        assert f"docs/{slug}.md" in _porcelain(repo), f"{name}: the changes must stay"

    (lay.ws / "green-web.flag").write_text("ok", encoding="utf-8")
    proc = lay.h.run(slug, "--retry-failed")
    status, _, body = lay.h.read(f"{slug}.md")
    assert status == "done", (status, body[-800:], proc.stdout[-800:])
    for name, repo in lay.repos.items():
        count = git(repo, "rev-list", "--count", f"{lay.seeds[name]}..HEAD").stdout.strip()
        assert count == "1", f"{name}: expected exactly one commit, got {count}"
        msg = git(repo, "log", "-1", "--format=%B").stdout
        assert f"Task: {slug}" in msg and "multi gate" in msg, msg
        assert _remote_head(repo, lay.default_branch) == _head(repo), f"{name}: not pushed"
        assert _porcelain(repo) == "", f"{name}: left uncommitted changes: {_porcelain(repo)}"


def scenario_41(base: Path) -> None:
    """Atomic gate, pr mode: a red verify in web -> no branch, no push and no MR request in
    either repo."""
    with GitLabStub(per_project=True) as stub:
        lay = setup_multi(base, "m41", config_extra={"delivery": "pr", "gitlab_url": stub.url,
                                                     "max_attempts": 1},
                          green=("api", "workspace"))
        slug = "m-prgate"
        lay.task(slug, "multi pr gate")
        _run_with_token(lay.h, slug)
        status, _, body = lay.h.read(f"{slug}.md")
        assert status == "failed", (status, body[-800:])
        assert stub.requests == [], f"no API request may be made: {stub.requests}"
        for name, repo in lay.repos.items():
            assert git(repo, "branch", "--list", f"harness/{slug}").stdout.strip() == "", \
                f"{name}: a harness branch was created"
            assert _remote_head(repo, f"harness/{slug}") == "", f"{name}: a branch was pushed"
            assert _branch(repo) == lay.default_branch and _head(repo) == lay.seeds[name], name

        # Preflight: every repo green, but the token env var is missing -> the read-only
        # preflight fails before any git write, with each repo's result in the run log.
        (lay.ws / "green-web.flag").write_text("ok", encoding="utf-8")
        os.environ.pop("SELFTEST_GITLAB_TOKEN", None)
        lay.h.run(slug, "--retry-failed")
        status, _, body = lay.h.read(f"{slug}.md")
        assert status == "failed", (status, body[-800:])
        assert "preflight failed, no repository was written to" in body, body[-1200:]
        for name, repo in lay.repos.items():
            assert f"delivery[{name}]: preflight failed" in body, body[-1200:]
            assert git(repo, "branch", "--list", f"harness/{slug}").stdout.strip() == "", name
            assert _head(repo) == lay.seeds[name], f"{name}: a commit landed after preflight"
        assert stub.requests == [], f"no API request may be made: {stub.requests}"

    # Direct mode with push: a repo whose branch has no upstream fails the preflight
    # (a plain `git push` would fail only after every repo committed).
    lay = setup_multi(base, "m41b", config_extra={"commit": True, "push": True,
                                                  "max_attempts": 1})
    git(lay.repos["web"], "branch", "--unset-upstream")
    slug = "m-gate"
    lay.task(slug, "multi no upstream")
    lay.h.run(slug)
    status, _, body = lay.h.read(f"{slug}.md")
    assert status == "failed", (status, body[-800:])
    assert f"delivery[web]: preflight failed: no upstream for {lay.default_branch}" in body, \
        body[-1200:]
    assert "delivery[api]: preflight ok" in body, body[-1200:]
    for name, repo in lay.repos.items():
        assert _head(repo) == lay.seeds[name], f"{name}: a commit landed despite no upstream"
        assert f"docs/{slug}.md" in _porcelain(repo), f"{name}: the changes must stay"


def scenario_42(base: Path) -> None:
    """Local-phase rollback (pr mode): web's commit fails (a rejecting pre-commit hook) ->
    api's commit is soft-reset away, its changes stay, its original branch is checked out
    again, nothing is pushed, no MR is requested, and the task is failed with every
    repo's state in its run log."""
    with GitLabStub(per_project=True) as stub:
        lay = setup_multi(base, "m42", config_extra={"delivery": "pr", "gitlab_url": stub.url,
                                                     "max_attempts": 1})
        hook = lay.repos["web"] / ".git" / "hooks" / "pre-commit"
        hook.write_text("#!/bin/sh\necho 'rejected by the selftest hook'\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        slug = "m-rollback"
        lay.task(slug, "multi rollback")
        proc = _run_with_token(lay.h, slug)
        status, _, body = lay.h.read(f"{slug}.md")
        assert status == "failed", (status, body[-800:])
        assert "the local phase failed in web" in body, body[-1200:]
        assert "delivery[api]:" in body and "rolled back" in body, body[-1200:]
        assert stub.requests == [], f"no API request may be made: {stub.requests}"
        for name, repo in lay.repos.items():
            assert _head(repo) == lay.seeds[name], f"{name}: kept a new commit"
            assert _branch(repo) == lay.default_branch, \
                f"{name}: the original branch must be checked out, got {_branch(repo)}"
            assert f"docs/{slug}.md" in _porcelain(repo), f"{name}: the changes must stay"
            assert _remote_head(repo, f"harness/{slug}") == "", f"{name}: pushed"
        assert_no_token_leak(lay.h, [proc.stdout, proc.stderr])

        # The retry (hook gone) still sees the rolled-back work as the task's own - the
        # fake agent rewrites identical files, so nothing is new in this run - and
        # delivers both repos, reusing the empty harness branch left behind.
        hook.unlink()
        proc = _run_with_token(lay.h, slug, "--retry-failed")
        status, _, body = lay.h.read(f"{slug}.md")
        assert status == "done", (status, body[-1200:], proc.stdout[-800:])
        for name, repo in lay.repos.items():
            count = git(repo, "rev-list", "--count",
                        f"{lay.seeds[name]}..harness/{slug}").stdout.strip()
            assert count == "1", f"{name}: expected one commit on the retry, got {count}"
            assert _remote_head(repo, f"harness/{slug}") == _head(repo, f"harness/{slug}"), name
        assert len(stub.mrs) == 2, stub.mrs
        assert not (lay.data / "logs" / f"{slug}.delivery-baseline.json").exists(), \
            "the delivery baseline must be dropped once the task is done"


def scenario_43(base: Path) -> None:
    """pr delivery across repos: one harness/<slug> branch per changed repo, pushes only
    after every commit, one MR per repo with its project id and target branch, sibling
    URLs appended via PUT, mr[api]=... mr[web]=... in the run log, {{mr_urls}}
    substituted, no branch/MR for the unchanged repo, no token material anywhere."""
    slug = "m-pr"
    branch = f"harness/{slug}"
    on_done = '"' + sys.executable + '" hook.py {{slug}} {{branch}} {{mr_url}} {{mr_urls}}'
    with GitLabStub(per_project=True) as stub:
        lay = setup_multi(base, "m43", repo_names=("api", "web", "ops"),
                          config_extra={"delivery": "pr", "gitlab_url": stub.url,
                                        "on_done": on_done},
                          repo_blocks={"web": {"default_branch": "develop"}})
        api, web, ops = lay.repos["api"], lay.repos["web"], lay.repos["ops"]
        git(web, "branch", "develop")
        git(web, "push", "-q", "origin", "develop")
        # api pushes first: its pre-push hook records whether web was already committed.
        prepush = api / ".git" / "hooks" / "pre-push"
        prepush.write_text(
            "#!/bin/sh\nunset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE\n"
            f'git -C "{web.as_posix()}" rev-list --count "{lay.default_branch}..{branch}" '
            f'> "{(lay.ws / "prepush-api.txt").as_posix()}" 2>&1\nexit 0\n', encoding="utf-8")
        prepush.chmod(0o755)
        # ops is dirty before the task (and the task never touches it): not delivered.
        (ops / "local-notes.txt").write_text("unrelated local work\n", encoding="utf-8")
        lay.task(slug, "multi pr delivery")
        proc = _run_with_token(lay.h, slug)
        status, attempts, body = lay.h.read(f"{slug}.md")
        assert (status, attempts) == ("done", 1), (status, attempts, body[-1200:], proc.stdout[-800:])

        for name, repo in (("api", api), ("web", web)):
            # Back on the branch it was on before - not web's MR target (develop).
            assert _branch(repo) == lay.default_branch, \
                f"{name}: {lay.default_branch} must be checked out again, got {_branch(repo)}"
            count = git(repo, "rev-list", "--count", f"{lay.default_branch}..{branch}").stdout.strip()
            assert count == "1", f"{name}: expected one commit on {branch}, got {count}"
            assert _remote_head(repo, branch) == _head(repo, branch), f"{name}: not pushed"
        assert (lay.ws / "prepush-api.txt").read_text(encoding="utf-8").strip() == "1", \
            "api pushed before web's commit existed"
        assert git(ops, "branch", "--list", branch).stdout.strip() == "", "ops got a branch"
        assert _head(ops) == lay.seeds["ops"] and _remote_head(ops, branch) == ""
        assert _porcelain(ops) == "?? local-notes.txt\n", \
            f"ops' unrelated work must stay uncommitted: {_porcelain(ops)!r}"

        methods = [req["method"] for req in stub.requests]
        assert methods == ["POST", "POST", "PUT", "PUT"], f"request order: {methods}"
        posts = [req for req in stub.requests if req["method"] == "POST"]
        assert posts[0]["path"] == "/api/v4/projects/group%2Fcrm-api/merge_requests", posts[0]
        assert posts[1]["path"] == "/api/v4/projects/group%2Fcrm-web/merge_requests", posts[1]
        assert posts[0]["payload"]["target_branch"] == lay.default_branch, posts[0]["payload"]
        assert posts[1]["payload"]["target_branch"] == "develop", posts[1]["payload"]
        for req in posts:
            assert req["payload"]["source_branch"] == branch, req["payload"]
            desc = req["payload"]["description"]
            assert slug in desc and branch in desc and "Sibling repositories:" in desc, desc
        assert all(req["token"] == PR_TOKEN for req in stub.requests)
        api_url = "https://gitlab.example/group/crm-api/-/merge_requests/1"
        web_url = "https://gitlab.example/group/crm-web/-/merge_requests/1"
        puts = [req for req in stub.requests if req["method"] == "PUT"]
        assert puts[0]["path"] == "/api/v4/projects/group%2Fcrm-api/merge_requests/1", puts[0]
        assert web_url in puts[0]["payload"]["description"], puts[0]["payload"]
        assert api_url in puts[1]["payload"]["description"], puts[1]["payload"]

        assert f"mr[api]={api_url} mr[web]={web_url}" in body, body[-1200:]
        assert "mr[ops]" not in body
        hook = (lay.ws / "hook-args.txt").read_text(encoding="utf-8").strip()
        assert hook == f"{slug} {branch} {api_url} {api_url} {web_url}", hook
        archived = (lay.h.archived / f"{slug}.md").read_text(encoding="utf-8")
        assert_no_token_leak(lay.h, [proc.stdout, proc.stderr, archived])


def scenario_44(base: Path) -> None:
    """Idempotent retry: web's MR creation fails on the first run (both repos already
    pushed - the residual case) -> failed with every repo's state in the run log; the
    retry completes it without a duplicate commit, and api's 409 resolves to its existing
    MR's URL."""
    slug = "m-retry"
    branch = f"harness/{slug}"
    with GitLabStub(per_project=True, fail_first_post=("group%2Fcrm-web",)) as stub:
        lay = setup_multi(base, "m44", config_extra={"delivery": "pr", "gitlab_url": stub.url})
        lay.task(slug, "multi retry")
        proc1 = _run_with_token(lay.h, slug)
        status, _, body = lay.h.read(f"{slug}.md")
        api_url = "https://gitlab.example/group/crm-api/-/merge_requests/1"
        web_url = "https://gitlab.example/group/crm-web/-/merge_requests/1"
        assert status == "failed", (status, body[-1200:])
        assert "merge request creation failed" in body, body[-1200:]
        assert f"delivery[api]:" in body and f"mr={api_url}" in body, body[-1200:]
        assert "delivery[web]:" in body and "merge request failed" in body, body[-1200:]
        for name, repo in lay.repos.items():
            assert _remote_head(repo, branch) == _head(repo, branch), f"{name}: not pushed"
            assert _branch(repo) == branch, f"{name}: a failed delivery keeps {branch} out"

        proc2 = _run_with_token(lay.h, slug, "--retry-failed")
        status, _, body = lay.h.read(f"{slug}.md")
        assert status == "done", (status, body[-1200:], proc2.stdout[-800:])
        for name, repo in lay.repos.items():
            # The retry started on the harness branch: it returns to the MR target.
            assert _branch(repo) == lay.default_branch, f"{name}: {_branch(repo)}"
            count = git(repo, "rev-list", "--count", f"{lay.default_branch}..{branch}").stdout.strip()
            assert count == "1", f"{name}: duplicate commit on retry ({count})"
            assert _remote_head(repo, branch) == _head(repo, branch), f"{name}: not pushed"
        assert len(stub.mrs) == 2, f"exactly one MR per repo: {stub.mrs}"
        api_posts = [r for r in stub.requests if r["method"] == "POST" and "crm-api" in r["path"]]
        api_gets = [r for r in stub.requests if r["method"] == "GET" and "crm-api" in r["path"]]
        assert len(api_posts) == 2 and len(api_gets) == 1, stub.requests
        assert "source_branch=harness%2Fm-retry" in api_gets[0]["path"] \
            and "state=opened" in api_gets[0]["path"], api_gets[0]["path"]
        assert f"mr[api]={api_url} mr[web]={web_url}" in body, body[-1200:]
        assert_no_token_leak(lay.h, [proc1.stdout, proc1.stderr, proc2.stdout, proc2.stderr])


def scenario_45(base: Path) -> None:
    """Scope: a change in a repo outside the task's `repos:` scope is a retried check
    problem; a `repos:` value naming no project repo fails without starting the agent."""
    lay = setup_multi(base, "m45")
    slug = "m-scope"
    lay.task(slug, "multi scope", "repos: api\n")
    lay.h.run(slug)
    status, attempts, body = lay.h.read(f"{slug}.md")
    assert (status, attempts) == ("done", 2), (status, attempts, body[-800:])
    problem = "changed repo outside the task scope: web: docs/stray.md"
    assert problem in body, body[-1200:]
    impl = lay.prompts(slug)
    assert len(impl) == 2 and problem in impl[1], "the scope problem must reach the retry"

    slug = "m-unknown"
    lay.task(slug, "multi unknown scope", "repos: nope, zzz\n")
    proc = lay.h.run(slug)
    status, _, body = lay.h.read(f"{slug}.md")
    assert status == "failed", (status, body[-800:])
    assert "names no repo of this project" in body and "the agent was not started" in body, body
    assert "unknown repo 'nope'" in proc.stderr and "unknown repo 'zzz'" in proc.stderr, proc.stderr
    assert not (lay.ws / "state" / f"{slug}.count").exists(), "the agent must not be started"


def scenario_46(base: Path) -> None:
    """Generic review: a reviewer-caused change in the SECOND repo (web) is the automatic
    FAIL with a web/<path> finding; the next attempt's clean review archives the task."""
    lay = setup_multi(base, "m46")
    slug = "m-revedit"
    lay.task(slug, "multi review edit")
    proc = lay.h.run(slug)
    status, attempts, body = lay.h.read(f"{slug}.md")
    assert (status, attempts) == ("done", 2), (status, attempts, body[-800:])
    finding = ("a reviewer must not modify the working tree (gitignored build artifacts "
               "do not count): web/docs/reviewer-artifact.txt")
    assert "review auto-FAIL" in proc.stdout and finding in proc.stdout, proc.stdout[-1500:]
    impl = lay.prompts(slug)
    assert len(impl) == 2 and finding in impl[1], \
        "the reviewer-change finding must reach the retry"


def scenario_47(base: Path) -> None:
    """Prompts and commands: Claude/Copilot implement and review commands carry --add-dir
    for in-scope repos outside the workspace (none when every repo is inside it, none for
    an out-of-scope repo), the review prompts carry the Repositories block, and a
    single-repo project's prompts and commands carry neither."""
    lay = setup_multi(base, "m47")
    api, web = lay.repos["api"], lay.repos["web"]
    registry = json.loads(lay.registry.read_text(encoding="utf-8"))
    registry["projects"]["nows"] = {"repos": {"api": api.as_posix(), "web": web.as_posix()},
                                    "data": lay.data.as_posix()}
    lay.registry.write_text(json.dumps(registry), encoding="utf-8")
    lay.task("m-cmd", "multi commands")
    lay.task("m-cmd-api", "multi commands api", "repos: api\n")
    claude_help = ("--add-dir --tools --permission-mode --no-session-persistence "
                   "--output-format --verbose --include-partial-messages "
                   "--append-system-prompt --model --effort")
    copilot_help = ("--add-dir --allow-all --available-tools --excluded-tools --no-ask-user "
                    "--output-format --reasoning-effort --model -p --prompt --trust-folder")

    def add_dirs(cmd: list) -> list:
        return [cmd[i + 1] for i, part in enumerate(cmd[:-1]) if part == "--add-dir"]

    cwd = os.getcwd()
    try:
        mod = load_runner(lay.harness / "runner.py", "runner_multi_cmd")

        def load(project: str) -> dict:
            mod.resolve_paths(project=project, registry=str(lay.registry))
            cfg = mod.load_config()
            cfg["claude_help"], cfg["copilot_help"] = claude_help, copilot_help
            return cfg

        cfg = load("crm")  # workspace = the parent dir: every repo is inside it
        task = mod.read_task(lay.h.tasks / "m-cmd.md")
        assert add_dirs(mod.build_claude_command(task, cfg, 1)) == [], "no --add-dir expected"

        cfg = load("nows")  # workspace = api: web lies outside it
        task = mod.read_task(lay.h.tasks / "m-cmd.md")
        scoped = mod.read_task(lay.h.tasks / "m-cmd-api.md")
        commands = {
            "claude implement": mod.build_claude_command(task, cfg, 1),
            "claude review": mod.build_claude_review_command(task, cfg, "review", 1, []),
            "copilot implement": mod.build_copilot_command(task, cfg, 1),
            "copilot review": mod.build_copilot_review_command(task, cfg, "review", 1, []),
            "copilot named review": mod.build_copilot_review_command(
                task, cfg, "review:security", 1, []),
        }
        for kind, cmd in commands.items():
            dirs = add_dirs(cmd)
            assert str(web) in dirs and str(api) not in dirs, f"{kind}: --add-dir {dirs}"
        assert str(web) not in add_dirs(mod.build_claude_command(scoped, cfg, 1)), \
            "an out-of-scope repo gets no --add-dir"
        assert str(web) not in add_dirs(mod.build_copilot_command(scoped, cfg, 1))
        review = mod.build_review_stdin(task, cfg, "review", ["api/x.kt"])
        assert "===== REPOSITORIES (multi-repo project) =====" in review \
            and f"- web: {web.as_posix()}" in review \
            and "as the reviewer you edit nothing yourself" in review, review[:2000]

        # Single-repo (--repo): neither the block nor --add-dir appears.
        single = load_runner(lay.harness / "runner.py", "runner_single_cmd")
        single.resolve_paths(repo=str(api), data_dir=str(lay.data))
        scfg = single.load_config()
        scfg["claude_help"], scfg["copilot_help"] = claude_help, copilot_help
        stask = single.read_task(lay.h.tasks / "m-cmd.md")
        stdin = single.build_stdin(stask, scfg)
        assert "Implement the task above in this repository." in stdin, stdin[-1500:]
        assert "REPOSITORIES" not in stdin and "Repositories of this task" not in stdin
        assert add_dirs(single.build_claude_command(stask, scfg, 1)) == []
        assert add_dirs(single.build_claude_review_command(stask, scfg, "review", 1, [])) == []
        assert add_dirs(single.build_copilot_command(stask, scfg, 1)) == []
        assert "REPOSITORIES" not in single.build_review_stdin(stask, scfg, "review", [])
    finally:
        os.chdir(cwd)


def scenario_48(base: Path) -> None:
    """Single-repo pr retry is idempotent: the first run's MR request creates the MR but
    the answer is lost (500 after the push) -> failed; the retry makes no second commit,
    resolves the 409 with one GET lookup and logs mr=<existing url>."""
    slug = "48-prretry"
    branch = f"harness/{slug}"
    with GitLabStub(create_then_fail=("group%2Fproject",)) as stub:
        ph, default_branch = setup_pr_repo(base, "pr-retry", {"delivery": "pr",
                                                              "gitlab_url": stub.url})
        (ph.tasks / f"{slug}.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "pr retry"\n'
            "---\n\n## Task\n\nidempotent single-repo pr retry\n", encoding="utf-8")
        proc1 = _run_with_token(ph, slug)
        status, _, body = ph.read(f"{slug}.md")
        assert status == "failed", (status, body[-800:], proc1.stdout[-800:])
        assert "pushed; merge request creation failed" in body, body[-800:]
        assert _remote_head(ph.repo, branch) == _head(ph.repo, branch), "not pushed"
        assert _branch(ph.repo) == branch, "a failed delivery keeps the harness branch out"

        proc2 = _run_with_token(ph, slug, "--retry-failed")
        status, _, body = ph.read(f"{slug}.md")
        assert status == "done", (status, body[-800:], proc2.stdout[-800:])
        assert _branch(ph.repo) == default_branch, \
            f"the retry started on {branch}: it must return to the MR target, got {_branch(ph.repo)}"
        count = git(ph.repo, "rev-list", "--count", f"{default_branch}..{branch}").stdout.strip()
        assert count == "1", f"the retry must not add a second commit ({count})"
        assert _remote_head(ph.repo, branch) == _head(ph.repo, branch), "not pushed"
        methods = [req["method"] for req in stub.requests]
        assert methods == ["POST", "POST", "GET"], f"requests: {methods}"
        assert "source_branch=harness%2F48-prretry" in stub.requests[2]["path"] \
            and "state=opened" in stub.requests[2]["path"], stub.requests[2]["path"]
        assert len(stub.mrs) == 1, stub.mrs
        assert f"mr={stub.web_url}" in body and "mr[" not in body, body[-800:]
        archived = (ph.archived / f"{slug}.md").read_text(encoding="utf-8")
        assert_no_token_leak(ph, [proc1.stdout, proc1.stderr, proc2.stdout, proc2.stderr,
                                  archived])


def scenario_49(base: Path) -> None:
    """gitlab_client glab: the API calls go through `glab api --include --hostname <host>`
    (fake glab -> the stub), the token reaches glab as GITLAB_TOKEN only, the HTTP status
    is parsed (500 fails the delivery, the retry's 409 resolves through the GET lookup);
    without a token glab's own login is checked first (not logged in -> failed, no API
    call; logged in -> delivered); a missing glab binary is named."""
    slug = "48-prretry"  # the fake Pi's single-repo pr slug
    branch = f"harness/{slug}"
    bindir = base / "glab-bin"
    bindir.mkdir(exist_ok=True)
    glab = fake_glab_launcher(bindir)
    glab_log = bindir / "glab-calls.jsonl"

    def calls() -> list[dict]:
        if not glab_log.exists():
            return []
        return [json.loads(line) for line in glab_log.read_text(encoding="utf-8").splitlines()]

    def run(h: Harness, stub: GitLabStub, *extra: str, token: bool = True,
            logged_in: bool = False) -> subprocess.CompletedProcess:
        os.environ.update({"SELFTEST_GLAB_STUB_URL": stub.url, "SELFTEST_GLAB_LOG": str(glab_log),
                           "SELFTEST_GLAB_LOGGED_IN": "1" if logged_in else "0"})
        if token:
            os.environ["SELFTEST_GITLAB_TOKEN"] = PR_TOKEN
        try:
            return h.run(slug, *extra)
        finally:
            for var in ("SELFTEST_GLAB_STUB_URL", "SELFTEST_GLAB_LOG", "SELFTEST_GLAB_LOGGED_IN",
                        "SELFTEST_GITLAB_TOKEN"):
                os.environ.pop(var, None)

    def task(h: Harness) -> None:
        (h.tasks / f"{slug}.md").write_text(
            '---\nstatus: todo\nattempts: 0\ntitle: "pr via glab"\n'
            "---\n\n## Task\n\ndeliver through glab\n", encoding="utf-8")

    # --- part 1: token configured; a lost MR answer, then the 409 retry, all via glab ---
    with GitLabStub(create_then_fail=("group%2Fproject",)) as stub:
        ph, _ = setup_pr_repo(base, "glab-a", {"delivery": "pr", "gitlab_url": stub.url,
                                               "gitlab_client": "glab", "glab_bin": glab})
        task(ph)
        proc1 = run(ph, stub)
        status, _, body = ph.read(f"{slug}.md")
        assert status == "failed", (status, body[-800:], proc1.stdout[-800:])
        assert "merge request creation failed" in body and "HTTP 500" in body, body[-800:]
        proc2 = run(ph, stub, "--retry-failed")
        status, _, body = ph.read(f"{slug}.md")
        assert status == "done", (status, body[-800:], proc2.stdout[-800:])
        assert [r["method"] for r in stub.requests] == ["POST", "POST", "GET"], stub.requests
        assert all(r["token"] == PR_TOKEN for r in stub.requests), "glab must get the token"
        assert f"mr={stub.web_url}" in body, body[-800:]
        api_calls = [c for c in calls() if c["argv"][:1] == ["api"]]
        assert len(api_calls) == 3 and not any(c["argv"][:1] == ["auth"] for c in calls()), \
            f"a configured token needs no `glab auth status`: {calls()}"
        host = stub.url.split("://", 1)[1]
        for call in api_calls:
            argv = call["argv"]
            assert "--include" in argv and argv[argv.index("--hostname") + 1] == host, argv
            assert call["has_token"] and call["no_prompt"] == "1", call
            assert PR_TOKEN not in " ".join(argv), "the token must never be a glab argument"
        assert api_calls[0]["argv"][-3:] == ["projects/group%2Fproject/merge_requests",
                                             "--input", "-"], api_calls[0]["argv"]
        archived = (ph.archived / f"{slug}.md").read_text(encoding="utf-8")
        assert_no_token_leak(ph, [proc1.stdout, proc1.stderr, proc2.stdout, proc2.stderr,
                                  archived])

    # --- part 2: no token: glab's own login decides, checked before any API call ---
    glab_log.unlink()
    with GitLabStub() as stub:
        ph, _ = setup_pr_repo(base, "glab-b", {"delivery": "pr", "gitlab_url": stub.url,
                                               "gitlab_client": "glab", "glab_bin": glab})
        task(ph)
        proc = run(ph, stub, token=False)
        status, _, body = ph.read(f"{slug}.md")
        assert status == "failed", (status, body[-800:], proc.stdout[-800:])
        assert "glab auth login" in body, body[-800:]
        assert stub.requests == [], f"no API call without a login: {stub.requests}"
        proc = run(ph, stub, "--retry-failed", token=False, logged_in=True)
        status, _, body = ph.read(f"{slug}.md")
        assert status == "done", (status, body[-800:], proc.stdout[-800:])
        assert [r["token"] for r in stub.requests] == ["glab-stored-login"], stub.requests
        assert not any(c["has_token"] for c in calls()), calls()

    # --- part 3: a missing glab binary is named, with the way out ---
    mod = load_runner(RUNNER, "runner_s49")
    cfg = dict(mod.DEFAULT_CONFIG, glab_bin=str(bindir / "no-such-glab"))
    problem = mod._gitlab_auth_problem(cfg)
    assert "not installed" in problem and 'gitlab_client to "api"' in problem, problem
    assert mod._gitlab_api(cfg, "GET", "/version")[0] == 0


if __name__ == "__main__":
    sys.exit(main())
