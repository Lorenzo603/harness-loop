#!/usr/bin/env python3
"""Self-test for the task runner: does it demand tests and loop on a task whose tests fail?

It builds a throwaway repo (own git repo, a fake `pi`, a fake test command), runs the real
runner.py against it, and asserts what the runner recorded. Nothing in the real repo, its
tasks, sessions or logs is touched.

Run from the repo root:

    python .harness-loop/selftest.py

Scenarios:
  A  claims DONE with no test while the test command is red -> the SAME task is retried, the
     next session is handed the failing output, and only the green attempt archives it
  B  claims DONE while the test command stays red -> retried up to max_attempts, then
     status failed, never archived
  C  docs-only change -> exempt from the test requirement, archived in one attempt
  D  source change backed by a test -> archived in one attempt
  E  --no-verify --no-require-tests -> the STATUS line alone decides (escape hatch)
  F  STATUS: BLOCKED -> no retry, the task waits for a human
  G  frontmatter whose closing `---` an older runner dropped, and `depends_on: nothing`
  N  depends_on queues a task after its prerequisite in the same run instead of skipping it
  H  live-view colours: one colour per action kind, transcript/log text stays free of them
  I  end to end: --color always paints the console run, --no-color and a piped run stay plain,
     and the per-attempt log file never contains escape codes
  J  commit=true: the harness stages and commits after a verified DONE
  K  --no-commit: HEAD stays unchanged after DONE
  L  commit=true on a failing task: HEAD does not advance
  M  max_turns: the session ends at a turn boundary and the task fails like any failure
  O  external data dir (--repo/--data-dir): tasks, sessions, logs and the archive all land
     outside the repo; the repo root gains no .harness-loop/ and no state dirs
  P  registry resolution (--project KEY): repo+data resolved through the sibling-default
     registry and through an explicit --registry; unknown key and --project+--repo exit 2
  Q  absolute task reference: @<data>/tasks/<slug>.md is absolute when the task file lives
     outside the repo; the legacy layout keeps the repo-relative .harness-loop/tasks/ form
  T  review stage FAIL: the findings go back to the implement session verbatim, the task
     returns to todo, a later REVIEW: PASS archives it, and review sessions never add
     attempts
  U  review gating + tools: the review invocation carries the read-only --tools allowlist
     and the stage rules file, a default pipeline spawns no review sessions, and a review
     PASS never skips verify
  R  delivery pr happy path (fake GitLab, no network): harness/<slug> branch + commit +
     push, exactly one MR creation with the right source/target branches, the run log
     carries the MR web URL, the task archives, the on_done hook runs with its tokens
     substituted, and no token material leaks into config, logs or console output
  S  delivery pr failure: a 401 from the API fails the task (never archived) with the
     failure named in the run log and no token material; delivery direct + commit still
     behaves exactly like scenario J (regression)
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
          "--tools LIST --offline --approve --no-approve --mode json")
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


# Review session (session id "<slug>-review-<stage>-run<N>"): record the invocation the
# scenario asserts on, then answer with the REVIEW verdict protocol. Driven by the slug
# like every other branch: 19-revfail fails its first review round, everything else
# passes.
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
elif slug in ("20-revgate", "22-revnone", "21-revgate", "23-revcli"):
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("gate notes", encoding="utf-8")
    print("STATUS: DONE added docs/" + slug + ".md")
elif slug in ("24-prmr", "25-prfail", "26-prdirect", "27-prfm", "28-prcli"):
    # Delivery scenarios (R/S): a docs change keeps the test requirement exempt, and the
    # scenarios pre-create green.flag so the verify command is green before delivery runs.
    docs = ROOT / "docs"
    docs.mkdir(parents=True, exist_ok=True)
    (docs / (slug + ".md")).write_text("delivery notes", encoding="utf-8")
    print("STATUS: DONE added docs/" + slug + ".md")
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

TASKS_MD = {
    "01-alpha.md": "add a feature (the first pass forgets the test)",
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


def selftest_config(repo: Path) -> dict:
    """The config both layouts share: fake pi, a red-until-green test command, 2 attempts."""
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
    for name in ("rules-review-security.md", "rules-review-performance.md"):
        shutil.copy(str(HERE / name), str(harness / name))


# The delivery scenarios (R/S) set this fake personal access token in the environment and
# then grep everything the runner produced for it: it must never appear in config files,
# logs or console output (the stub's own request record is the one place it is expected).
PR_TOKEN = "glpat-selftest-fake-token-000"
PR_MR_URL = "https://gitlab.example/group/project/-/merge_requests/1"


class GitLabStub:
    """stdlib http.server stand-in for the GitLab REST v4 API - no network involved.

    Records every POST (request path, PRIVATE-TOKEN header, JSON payload) so the scenarios
    can assert what the runner sent, and answers with a fake web_url (status 201) or a
    configured error status. Listens on an ephemeral localhost port for the scenario's
    lifetime (context manager).
    """

    def __init__(self, status: int = 201, web_url: str = PR_MR_URL):
        self.status = status
        self.web_url = web_url
        self.requests: list[dict] = []
        self._server = None
        self._thread = None

    def __enter__(self) -> "GitLabStub":
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length)
                try:
                    payload = json.loads(raw.decode("utf-8") or "{}")
                except json.JSONDecodeError:
                    payload = {"_raw": raw.decode("utf-8", errors="replace")}
                stub.requests.append({
                    "path": self.path,
                    "token": self.headers.get("PRIVATE-TOKEN", ""),
                    "payload": payload,
                })
                if stub.status == 201:
                    body = json.dumps({"iid": len(stub.requests),
                                       "web_url": stub.web_url}).encode("utf-8")
                else:
                    body = json.dumps({"message": f"{stub.status} stub error"}).encode("utf-8")
                self.send_response(stub.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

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


def setup_pr_repo(base: Path, name: str, config_extra: dict | None = None) -> tuple:
    """Throwaway repo + legacy harness + local bare `origin`, for the pr-mode scenarios.

    The repo is seeded like setup()'s, its default branch is pushed to the bare origin,
    green.flag is pre-created so the fake test command is green (delivery runs after a
    verified DONE), and hook.py records the on_done hook's arguments. Returns
    (Harness, default_branch_name); the config carries the shared delivery keys, the
    caller fills in gitlab_url/delivery via config_extra.
    """
    repo = base / name
    harness = repo / ".harness-loop"
    (harness / "tasks").mkdir(parents=True)
    shutil.copy(str(RUNNER), str(harness / "runner.py"))
    (harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(harness)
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
        # The MR target is this repo's actual default branch (master or main, depending
        # on the machine's git config); config_extra may still override it.
        "default_branch": default_branch,
    })
    if config_extra:
        config.update(config_extra)
    (harness / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    return Harness(repo=repo, harness=harness), default_branch


def setup(repo: Path) -> dict:
    harness = repo / ".harness-loop"
    (harness / "tasks").mkdir(parents=True, exist_ok=True)
    shutil.copy(str(RUNNER), str(harness / "runner.py"))
    (harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(harness)
    config = selftest_config(repo)
    (harness / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    write_task_fixtures(harness / "tasks")
    (repo / "check.py").write_text(CHECK_PY, encoding="utf-8")
    (repo / "fakepi.py").write_text(FAKE_PI_PY, encoding="utf-8")
    seed_git(repo)
    return config


def setup_global(base: Path) -> dict:
    """The v2 global-install layout under one temp base, for scenarios O, P and Q.

    harness/                          the "global install": runner.py + rules.md
    repo/                             a throwaway git repo, seeded like setup()'s
    data/                             the external data dir: config.json + tasks/ fixtures
    data2/                            a second data dir, so the explicit --registry run
                                      cannot pass by silently using the default one
    harness-data/projects.json        the registry at the sibling-default convention
                                      (ROOT.parent of the copied harness), so scenario P
                                      exercises default resolution, not just --registry
    registry-alt.json                 an alternate registry sending `demo` to data2/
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

    seed_git(repo)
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
    """One throwaway repo plus the runner that drives it.

    Legacy layout (A-N): the harness lives in <repo>/.harness-loop and the state dirs
    sit next to it. Global-install layout (O, P, Q): harness= points at the copied
    global install and data= at the external data dir, so tasks/, archived-tasks/
    and logs/ are read from there instead of from the repo.
    """

    def __init__(self, repo: Path, harness: Path | None = None, data: Path | None = None):
        self.repo = repo
        self.harness = harness if harness is not None else repo / ".harness-loop"
        self.data = data if data is not None else self.harness
        self.tasks = self.data / "tasks"
        self.archived = self.data / "archived-tasks"
        self.logs = self.data / "logs"

    def run(self, slug: str, *extra: str) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            [sys.executable, str(self.harness / "runner.py"), "--only", slug, *extra],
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


# The harness's own state dirs: in external mode every one of them must live under
# DATA, never inside the repo or the harness install. The fake pi's own writes
# (src/, state/, green.flag) are the task's work product, not harness state.
_STATE_DIRS = ("tasks", "archived-tasks", "sessions", "logs")


def assert_clean_states(h: Harness) -> None:
    """Regression guard: external mode left no harness state inside the repo or the install.

    Asserts the absence of state dirs where a regressed runner would have written them,
    not just the presence under DATA.
    """
    assert not (h.repo / ".harness-loop").exists(), \
        "external mode must not create .harness-loop/ inside the repo"
    for name in _STATE_DIRS:
        assert not (h.repo / name).exists(), \
            f"external mode must not create {name}/ inside the repo"
        assert not (h.harness / name).exists(), \
            f"the global harness install must not gain {name}/"


def main() -> int:
    if not RUNNER.is_file():
        print(f"error: {RUNNER} not found", file=sys.stderr)
        return 2

    base = Path(tempfile.mkdtemp(prefix="harness-selftest-"))
    repo = base / "repo"
    print(f"throwaway repo: {repo}")
    # Scenario P resolves the registry through the sibling-default convention; a
    # HARNESS_REGISTRY in the environment would shadow it.
    saved_registry = os.environ.pop("HARNESS_REGISTRY", None)
    failures: list[str] = []
    try:
        setup(repo)
        h = Harness(repo)
        git_available = (repo / ".git").is_dir()

        # B first: it needs the test command to still be red (scenario A makes it green).
        check("B red tests forever: max_attempts then failed, never archived", scenario_b, h, failures)
        check("A red tests: retried on the same task, archived when green", scenario_a, h, failures)
        check("C docs only: exempt from the test requirement", scenario_c, h, failures)
        check("D source change with a test: accepted at once", scenario_d, h, failures)
        check("E escape hatch: --no-verify --no-require-tests", scenario_e, h, failures)
        check("F blocked: no retry, waits for a human", scenario_f, h, failures)
        if git_available:
            check("G broken frontmatter and 'depends_on: nothing'", scenario_g, h, failures)
        check("N depends_on: tasks queued in dependency order, not skipped", scenario_n, h, failures)
        check("H live view colours: one per action kind, logs stay plain", scenario_h, h, failures)
        check("M max_turns: session ends at a turn boundary", scenario_m, h, failures)
        check("I colour run end to end: --color always, --no-color, piped default", scenario_i, h, failures)
        if git_available:
            check("J commit=true: git commit made after verified DONE", scenario_j, h, failures)
            check("K --no-commit: HEAD unchanged after DONE", scenario_k, h, failures)
            check("L commit=true on failing task: HEAD unchanged", scenario_l, h, failures)

        # O, P and Q need the v2 global-install layout: the harness copied to its own
        # folder, a separate throwaway repo, an external data dir and a registry. They
        # are git-free (the data-dir mechanics and --dry-run need no git), so they run
        # even when git_available is False.
        gbase = base / "global"
        setup_global(gbase)
        gh = Harness(repo=gbase / "repo", harness=gbase / "harness", data=gbase / "data")
        check("O external data dir: --repo/--data-dir keep all state outside the repo",
              scenario_o, gh, failures)
        check("P registry: --project resolves repo+data; unknown key and --repo clash exit 2",
              scenario_p, gh, failures)
        check("Q task reference: absolute outside the repo, repo-relative in legacy mode",
              scenario_q, gh, failures)

        # T and U: the review-stage pipeline. They run on the legacy harness and rely on
        # the green flag scenario A left behind (verify must pass for the reviews to run).
        check("T review FAIL: findings retried verbatim, PASS archives, no attempt inflation",
              scenario_t, h, failures)
        check("U review gating + tools: read-only invocation, default pipeline, verify kept",
              scenario_u, h, failures)
        # R and S: the pr delivery mode against a fake GitLab (stdlib http.server). They
        # need git (branch, commit, push) and their own throwaway repos with a bare origin,
        # so they stay behind the git_available guard like J/K/L.
        if git_available:
            check("R pr delivery happy path: harness branch, fake GitLab MR, on_done hook",
                  scenario_r, h, failures)
            check("S pr delivery failure: 401 fails the task; direct+commit regression",
                  scenario_s, h, failures)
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


def scenario_a(h: Harness) -> None:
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


def scenario_b(h: Harness) -> None:
    proc = h.run("02-beta")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, body = h.read("02-beta.md")
    assert (status, attempts) == ("failed", 2), (status, attempts)
    assert not (h.archived / "02-beta.md").exists(), "a failed task stays in tasks/"
    assert (h.logs / "02-beta-run1.log").exists() and (h.logs / "02-beta-run2.log").exists()
    assert "check: exited 1" in body, "the red test command is recorded"


def scenario_c(h: Harness) -> None:
    proc = h.run("03-gamma")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("03-gamma.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "03-gamma.md").exists()


def scenario_d(h: Harness) -> None:
    proc = h.run("04-delta")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("04-delta.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert (h.archived / "04-delta.md").exists()


def scenario_e(h: Harness) -> None:
    (h.tasks / "05-eps.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "eps"\n---\n\n## Task\n\nunverifiable\n',
        encoding="utf-8",
    )
    proc = h.run("05-eps", "--no-verify", "--no-require-tests")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}{proc.stderr[-300:]}"
    status, attempts, _ = h.read("05-eps.md")
    assert (status, attempts) == ("done", 1), (status, attempts)


def scenario_f(h: Harness) -> None:
    proc = h.run("07-theta")
    assert proc.returncode == 1, f"exit {proc.returncode}"
    status, attempts, _ = h.read("07-theta.md")
    assert (status, attempts) == ("blocked", 1), (status, attempts)
    assert not (h.logs / "07-theta-run2.log").exists(), "a blocked task must not be re-run"
    assert not (h.archived / "07-theta.md").exists()


def scenario_g(h: Harness) -> None:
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


def scenario_n(h: Harness) -> None:
    def task(name: str, deps: str) -> None:
        (h.tasks / f"{name}.md").write_text(
            f'---\nstatus: todo\nattempts: 0\ntitle: "{name}"\ndepends_on: {deps}\n---\n\n## Task\n\n{name}\n',
            encoding="utf-8",
        )

    task("15-dep", "[]")
    task("16-top", "[15-dep]")       # later filename, but it depends on the earlier one
    task("17-orphan", "[99-missing]")  # prerequisite this run can never satisfy

    proc = subprocess.run(
        [sys.executable, str(h.harness / "runner.py"), "--dry-run", "--no-verify", "--no-require-tests"],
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


def scenario_h(h: Harness) -> None:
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


def scenario_i(h: Harness) -> None:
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


def scenario_j(h: Harness) -> None:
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


def scenario_k(h: Harness) -> None:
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


def scenario_l(h: Harness) -> None:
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


def scenario_m(h: Harness) -> None:
    """max_turns: the runner terminates the session at a turn boundary and marks it failed."""
    proc = h.run("14-maxturn", "--no-verify", "--no-require-tests", "--max-turns", "1")
    assert proc.returncode == 1, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, body = h.read("14-maxturn.md")
    assert (status, attempts) == ("failed", 2), (status, attempts)
    assert "max_turns" in body, "the max-turns reason must be recorded in the task file"
    assert not (h.archived / "14-maxturn.md").exists(), "a failed task stays in tasks/"


def scenario_o(h: Harness) -> None:
    """External data dir via --repo/--data-dir: every piece of mutable state stays out of the repo."""
    slug = "01-alpha"
    assert (h.tasks / f"{slug}.md").exists(), "the task fixture must live in the data dir"
    proc = h.run(slug, "--repo", str(h.repo), "--data-dir", str(h.data))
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


def scenario_p(h: Harness) -> None:
    """Registry resolution: --project KEY finds repo+data; wrong usage exits 2."""
    default_registry = h.harness.parent / "harness-data" / "projects.json"  # the sibling default
    assert default_registry.is_file(), "the registry must sit at the sibling-default convention"

    # --project together with --repo is rejected before anything else runs.
    proc = h.run("03-gamma", "--project", "demo", "--repo", str(h.repo))
    assert proc.returncode == 2, f"exit {proc.returncode}"
    assert "mutually exclusive" in proc.stderr, proc.stderr[-300:]

    # An unknown key exits 2 and names the keys the registry does know.
    proc = h.run("03-gamma", "--project", "nosuchkey")
    assert proc.returncode == 2, f"exit {proc.returncode}"
    assert "nosuchkey" in proc.stderr and "demo" in proc.stderr, proc.stderr[-300:]

    # Resolution 1: through the sibling-default registry (no --registry flag).
    # --no-verify keeps the run independent of whatever earlier scenarios left in the repo.
    proc = h.run("03-gamma", "--project", "demo", "--no-verify")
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
                 "--registry", str(h.harness.parent / "registry-alt.json"), "--no-verify")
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


def scenario_q(h: Harness) -> None:
    """The @task reference: absolute when the task file lives outside the repo,
    repo-relative in the legacy in-repo layout."""
    slug = "18-qref"
    fixture = (f'---\nstatus: todo\nattempts: 0\ntitle: "qref"\n---\n\n## Task\n\n'
               f"dry-run reference form for {slug}\n")
    (h.tasks / f"{slug}.md").write_text(fixture, encoding="utf-8")
    try:
        proc = h.run(slug, "--repo", str(h.repo), "--data-dir", str(h.data), "--dry-run")
        assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
        ref = f"@{h.data.as_posix()}/tasks/{slug}.md"
        assert ref in proc.stdout, (
            f"the dry run must reference the task file absolutely: {ref}\n{proc.stdout[-600:]}"
        )
        assert f"@tasks/{slug}.md" not in proc.stdout, "the reference must not be repo-relative"
        assert f".harness-loop/tasks/{slug}.md" not in proc.stdout
    finally:
        (h.tasks / f"{slug}.md").unlink()

    # Legacy layout: <repo>/.harness-loop, so the reference stays repo-relative.
    # A pi that cannot exist: the dry run only has to show the command line.
    legacy_repo = h.repo.parent / "legacy-ref"
    legacy_harness = legacy_repo / ".harness-loop"
    (legacy_harness / "tasks").mkdir(parents=True)
    shutil.copy(str(RUNNER), str(legacy_harness / "runner.py"))
    (legacy_harness / "tasks" / f"{slug}.md").write_text(fixture, encoding="utf-8")
    lh = Harness(repo=legacy_repo)
    proc = lh.run(slug, "--dry-run", "--pi-bin", "selftest-no-such-pi")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    assert f"@.harness-loop/tasks/{slug}.md" in proc.stdout, (
        f"the legacy reference must stay repo-relative\n{proc.stdout[-600:]}"
    )


# The finding the fake pi reports for 19-revfail's first review round; scenario T checks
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


def scenario_t(h: Harness) -> None:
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


def scenario_u(h: Harness) -> None:
    """Review gating + tools: the recorded review invocation is read-only and carries the
    stage rules file, the default pipeline spawns no review sessions, and a review PASS
    never skips verify (verify still gates delivery)."""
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
    assert "rules=.harness-loop/rules-review-security.md" in rev, \
        f"the review must carry the stage rules file:\n{rev[-700:]}"
    assert "session=20-revgate-review-security-run1" in rev, \
        f"the review needs its own session id:\n{rev[-700:]}"
    assert "REVIEW: PASS" in pi_stdout_section(rev), \
        f"the review must record its PASS verdict:\n{rev[-700:]}"
    # A review PASS never skips verify: the harness checks ran for this very task.
    assert "verification passed" in proc.stdout, \
        f"a review PASS must not skip verify:\n{proc.stdout[-700:]}"

    # 2. The default pipeline (no review stages) spawns no extra sessions.
    (h.tasks / "22-revnone.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revnone"\n---\n\n## Task\n\nno reviews\n',
        encoding="utf-8",
    )
    proc = h.run("22-revnone")
    assert proc.returncode == 0, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, attempts, _ = h.read("22-revnone.md")
    assert (status, attempts) == ("done", 1), (status, attempts)
    assert not list(h.logs.glob("22-revnone-review-*")), \
        "the default pipeline must not spawn review sessions"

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
    iso_harness = iso / ".harness-loop"
    (iso_harness / "tasks").mkdir(parents=True)
    shutil.copy(str(RUNNER), str(iso_harness / "runner.py"))
    (iso_harness / "rules.md").write_text("fake rules used by the self-test\n", encoding="utf-8")
    write_review_rules(iso_harness)
    (iso / "check.py").write_text(CHECK_PY, encoding="utf-8")
    (iso / "fakepi.py").write_text(FAKE_PI_PY, encoding="utf-8")
    (iso_harness / "config.json").write_text(
        json.dumps(selftest_config(iso), indent=2), encoding="utf-8")
    (iso_harness / "tasks" / "21-revgate.md").write_text(
        '---\nstatus: todo\nattempts: 0\ntitle: "revgate-iso"\n'
        "pipeline: implement,verify,review:security\n---\n\n## Task\n\nred verify\n",
        encoding="utf-8",
    )
    # No git init and no green.flag: the test command stays red for every attempt.
    ih = Harness(repo=iso)
    proc = ih.run("21-revgate")
    assert proc.returncode == 1, f"exit {proc.returncode}\n{proc.stdout[-600:]}"
    status, _, body = ih.read("21-revgate.md")
    assert status == "failed", f"a red verify must fail the task, got {status!r}"
    assert not (ih.archived / "21-revgate.md").exists(), "a red verify is never delivered"
    assert not list(ih.logs.glob("21-revgate-review-*")), \
        "the review stage must not run while verify is red"
    assert "exited 1" in body, "the red verify command is recorded"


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
    config_text = (h.harness / "config.json").read_text(encoding="utf-8")
    assert PR_TOKEN not in config_text, "the token material leaked into config.json"


def scenario_r(h: Harness) -> None:
    """pr mode happy path against the fake GitLab: harness branch + commit + push, exactly
    one MR creation with the right source/target branches, the MR url in the run log, the
    task archived, the on_done hook run with its tokens substituted, no token leaks."""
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
        # The delivery branch exists and is checked out; the commit landed on it.
        head = git(ph.repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        assert head == branch, f"the harness branch must be checked out, got {head!r}"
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


def scenario_s(h: Harness) -> None:
    """pr mode failure (the API answers 401): the task ends failed, never archived, the
    run log names the failure without token material, and the branch state is as the
    scenario arranged; direct + commit:true still behaves exactly like scenario J."""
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

        # Regression: delivery direct + commit true behaves exactly like scenario J.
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


if __name__ == "__main__":
    sys.exit(main())
