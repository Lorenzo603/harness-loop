#!/usr/bin/env python3
"""Backlog runner for Pi (https://pi.dev), Claude Code and GitHub Copilot CLI.

Every task file in tasks/ is executed as one independent agent run:

    pi --print "@<task file>  Implement this task ..."
    claude -p --output-format stream-json ...   # task file inlined on stdin
    copilot --output-format json --allow-all ...  # task file + rules inlined on stdin

Print mode makes the agent run once, print its final answer, and exit, so each
loop iteration gets its own process, its own context window, and its own fresh
session. The agent backend is chosen per project (config key `agent`) or per
run (`--agent pi|claude|copilot`); Pi is the default, so existing projects keep working
untouched. The outer loop lives here, in plain Python, because the agents
deliberately ship without plan mode or task queues.

Usage (from the global harness checkout; every run targets a repository and keeps all
mutable state in that project's external data dir):

    python runner.py --project KEY --list                    # KEY from the projects.json registry
    python runner.py --project KEY --dry-run
    python runner.py --project KEY
    python runner.py --project KEY --only tech-logos --model sonnet:high
    python runner.py --project KEY --only tech-logos --no-color   # plain live output

    python runner.py --project KEY --model claude-haiku-4.5 --thinking high   # hosted model
    python runner.py --project KEY --provider basalt                          # pick the provider
    python runner.py --project KEY --model unsloth/Qwen3.5-35B-A3B-UD-Q4_K_L  # local llama.cpp
    python runner.py --project KEY --model basalt/Qwen4-35B-A3B-NVFP4  # local basalt

An unregistered repository: name it directly and point at its data dir. --project/--repo
are mutually exclusive and one of them is required; --repo also requires --data-dir:

    python runner.py --repo PATH --data-dir PATH --dry-run

"""

from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent          # harness install (the global checkout)
REPO = ROOT.parent                              # repo root; resolve_paths() re-points it (--project/--repo required)
DATA = ROOT                                     # mutable-state root; resolve_paths() re-points it (the data dir)
TASKS_DIR = ROOT / "tasks"
ARCHIVED_DIR = ROOT / "archived-tasks"
RULES_FILE = ROOT / "rules.md"                   # harness-owned: stays with the install, never DATA
CONFIG_FILE = ROOT / "config.json"
SESSIONS_DIR = ROOT / "sessions"
LOGS_DIR = ROOT / "logs"
# Resolved --project registry entry ({"repo": Path, "repos": {name: Path}, "workspace":
# Path|None, "multi": bool, "data": Path, "policy": str}) or None; nanobot consumes
# `policy` later.
PROJECT_ENTRY = None
# The GitLab personal access token from the registry's top-level `gitlab_token` (shared by
# every project; only read in --project mode). resolve_paths() fills it; "" when unset.
# Never printed or logged.
REGISTRY_GITLAB_TOKEN = ""
# Every repository of the project, in canonical order (verify and delivery order; the
# first is the primary repo, which REPO aliases). A legacy single-repo project has one
# entry named after the project key. resolve_paths() fills it.
REPOS: dict = {}
# The directory agent sessions, the on_done hook and workspace-level verify commands run
# in: the registry entry's `workspace`, defaulting to the primary repo.
WORKSPACE = REPO
# True when the registry entry uses the `repos` form: per-repo config blocks, the
# Repositories prompt block, workspace-level verify and the atomic multi-repo delivery.
MULTI_REPO = False

TODO = "todo"
DONE = "done"
BLOCKED = "blocked"
FAILED = "failed"

STATUS_RE = re.compile(r"STATUS:\s*(DONE|BLOCKED|FAILED)\s*(.*)", re.IGNORECASE)
# Reviewer verdict protocol, separate from the STATUS protocol: the review session's
# reply carries a line that is exactly `REVIEW: PASS` or `REVIEW: FAIL` (findings may
# sit before or after it). A missing or unparseable verdict counts as FAIL.
REVIEW_RE = re.compile(r"^REVIEW:\s*(PASS|FAIL)\s*$", re.IGNORECASE)
FRONT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")
# How many lines the task file's ## Run log section keeps.
RUN_LOG_ENTRIES = 30

VALID_THINKING = {"off", "minimal", "low", "medium", "high", "xhigh", "max"}
# Print mode cannot show Pi's interactive project-trust prompt, so the runner decides explicitly.
VALID_TRUST = {"approve", "ignore", "ask"}
# "stdin" pipes the prompt (Pi prepends it to the first prompt); "arg" sends a one-line argument.
VALID_PROMPT_MODES = {"stdin", "arg"}
# The stage pipeline: "implement" runs the implement session, "verify" the harness checks,
# "review" the generic code-review session, "review:<name>" a fresh read-only review session
# (after verify passed, in listed order, before delivery). Review stages name their rules
# file: rules-review-<name>.md at the harness install root, appended to the review session
# exactly like rules.md is appended to implement sessions; the bare "review" stage maps to
# rules-review-code.md.
VALID_STAGES = {"implement", "verify", "review", "review:security", "review:performance"}
REVIEW_STAGE_PREFIX = "review:"
# The bare `review` stage: the generic code review, part of the default pipeline after
# verify. Its rules file is rules-review-code.md, its session/log id carries no stage
# segment (<slug>-review-run<N>), and unlike the named review stages it may execute
# commands (bash/Bash) so it can launch and interact with the app for UI testing; the
# runner enforces its read-only access to the repo with a working-tree snapshot around
# the session (tree_snapshot), and its rejections ride the human-intervention guard
# below instead of the attempts accounting.
GENERIC_REVIEW_STAGE = "review"
GENERIC_REVIEW_RULES_NAME = "code"
# Human-intervention guard for the generic review: it may reject at most this many times
# per task run (local to run_task, like `rounds`; a --retry-failed restart starts fresh).
# On the Nth rejection the task goes BLOCKED - never auto-retried - and waits for a human.
# The counter is independent of max_attempts: review rejections are not implement
# attempts, and the guard is not bounded by how many attempts remain. Whichever limit
# trips first wins; when both trip at the same time, BLOCKED wins over FAILED.
REVIEW_REJECTION_LIMIT = 3
# Delivery modes (see the delivery section below): "direct" keeps the commit/push
# behaviour, "pr" puts the work on a harness/<slug> branch and opens a GitLab MR.
VALID_DELIVERY = {"direct", "pr"}
VALID_GITLAB_CLIENTS = {"glab", "api"}
# Coding-agent backends: "pi" (default), "claude" (Claude Code) or "copilot"
# (GitHub Copilot CLI). An unknown value warns and falls back to "pi"
# (config-validation style).
VALID_AGENTS = {"pi", "claude", "copilot"}
# Modulator (https://github.com/PathGuided/modulator) session roles. Pi knows every
# one of them (--modulator-role chat|build|review|ambient|off); the Claude Code
# adapter knows chat and build only - the review role is a Pi workflow, so Claude
# review sessions run dormant instead.
VALID_MODULATOR_ROLES = {"chat", "build", "review", "ambient", "off"}
CLAUDE_MODULATOR_ROLES = {"chat", "build"}
# The modulator keys the GitHub Copilot CLI ignores: it has no official Modulator
# adapter, so the settings are skipped with a note (same _config_keys gating as the
# Pi-only notes in validate_config).
MODULATOR_KEYS = ("modulator_role", "modulator_witness", "modulator_review_role")
# Claude Code effort levels (--effort). There is no counterpart for Pi's
# "off"/"minimal" thinking levels; those are skipped with a note for claude.
VALID_CLAUDE_EFFORT = {"low", "medium", "high", "xhigh", "max"}
# Claude read-only reviewer allowlist: the built-in analogue of Pi's default
# reviewer_tools (read,grep,find,ls) - no Edit/Write/NotebookEdit/Bash or any
# other mutating or code-executing tool.
CLAUDE_REVIEWER_TOOLS = "Read,Grep,Glob,LS"
# Claude Code context window (the claude block's `context`). Claude Code has no context
# flag: "1m" appends the [1m] suffix to the model (the 1M variant; a no-op for models
# whose 1M window is native) and clears CLAUDE_CODE_DISABLE_1M_CONTEXT, "200k" sets
# that env var, which caps every model at a 200K window. Verified on Claude Code 2.1.358.
VALID_CLAUDE_CONTEXT = {"1m", "200k"}
CLAUDE_DISABLE_1M_ENV = "CLAUDE_CODE_DISABLE_1M_CONTEXT"
# GitHub Copilot CLI reasoning levels (--reasoning-effort). Pi's "off" maps to "none";
# every other Pi thinking level has a same-named counterpart.
VALID_COPILOT_EFFORT = {"none", "minimal", "low", "medium", "high", "xhigh", "max"}
# Copilot read-only reviewer allowlist (--available-tools=): view/grep/glob only - no
# create/edit, no bash/powershell, no web or task tools. Verified on Copilot CLI
# 1.0.129 to leave the model unable to create or edit files or run commands.
COPILOT_REVIEWER_TOOLS = "view,grep,glob"
# GitHub Copilot CLI context window tiers (--context; models without tiered context
# windows ignore it).
VALID_COPILOT_CONTEXT = {"default", "long_context"}
# Per-agent config blocks in config.json: block key -> the flat cfg key it sets.
# The "pi" block keeps the legacy flat Pi keys (pi_bin, model, ...); the "claude"
# block carries the Claude knobs. Shared keys stay top-level and agent-agnostic.
PI_BLOCK_KEYS = {
    "pi_bin": "pi_bin",
    "model": "model",
    "provider": "provider",
    "thinking": "thinking",
    "tools": "tools",
    "reviewer_tools": "reviewer_tools",
    "offline": "offline",
    "project_trust": "project_trust",
}
CLAUDE_BLOCK_KEYS = {
    "claude_bin": "claude_bin",
    "model": "claude_model",
    "effort": "claude_effort",
    "context": "claude_context",
    "tools": "claude_tools",
    "disallowed_tools": "claude_disallowed_tools",
    "reviewer_tools": "claude_reviewer_tools",
}
COPILOT_BLOCK_KEYS = {
    "copilot_bin": "copilot_bin",
    "model": "copilot_model",
    "effort": "copilot_effort",
    "context": "copilot_context",
    "tools": "copilot_tools",
    "excluded_tools": "copilot_excluded_tools",
    "reviewer_tools": "copilot_reviewer_tools",
}
AGENT_BLOCKS = (("pi", PI_BLOCK_KEYS), ("claude", CLAUDE_BLOCK_KEYS),
                ("copilot", COPILOT_BLOCK_KEYS))
# Pi-only settings: ignored (with a note) when the active agent is claude.
PI_ONLY_KEYS = ("provider", "offline", "project_trust")
# The Pi-only settings each non-Pi agent ignores (with one startup note each).
# project_trust has a Copilot meaning (approve -> --trust-folder), so copilot keeps it.
PI_ONLY_KEYS_BY_AGENT = {"claude": PI_ONLY_KEYS, "copilot": ("provider", "offline")}
# Per agent: the cfg key holding its executable, and its name in runner messages.
AGENT_BIN_KEYS = {"pi": "pi_bin", "claude": "claude_bin", "copilot": "copilot_bin"}
AGENT_LABELS = {"pi": "Pi", "claude": "Claude", "copilot": "Copilot"}

# fnmatch is used for the test-presence globs, where `*` also crosses `/`, so
# "src/test/*" matches every file below src/test/. Set these globs per repo in config.json.

# Live console rendering limits (what the model is thinking/doing/printing).
TOOL_ARG_CHARS = 400
TOOL_RESULT_CHARS = 1500

# --------------------------------------------------------------------------- terminal colours
#
# Colour is produced here, in the runner, and it is not a shell feature the harness has to
# rely on: Pi runs as a child process in `--mode json` (its stdout is JSON, never coloured
# text), and the runner renders that stream itself. What the runner writes are plain ANSI
# escape codes on its own stdout; they are interpreted by whatever terminal the runner is
# started from (Git Bash/MSYS2, macOS Terminal/iTerm2, Windows Terminal / conhost), not by
# bash, zsh or cmd.exe. So the only shell/OS dependency is that the terminal understands
# ANSI and the stream is an interactive terminal - which is detected, never assumed:
#   * colours are off unless the output is a TTY (piping or `logs/` redirection stays plain),
#   * `NO_COLOR` (https://no-color.org) always wins, `FORCE_COLOR` forces them on,
#   * `TERM=dumb` disables them,
#   * on Windows VT processing is enabled on the console handle first (ctypes,
#     ENABLE_VIRTUAL_TERMINAL_PROCESSING); if that call fails (old conhost, redirected
#     handle) the runner falls back to plain text instead of printing raw escape codes.
# Because the codes come from the runner, the harness stays repository agnostic and no
# terminal-emulator-specific setting is needed in bash, zsh or Git Bash.

RESET = "\x1b[0m"
ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
VALID_COLOR = {"auto", "always", "never"}

# One colour per kind of action, so the live view is scannable at a glance.
PALETTE = {
    "thinking": "\x1b[90m",    # dim grey: the model's reasoning
    "assistant": "\x1b[32m",   # green: the model's answer
    "tool": "\x1b[36m",        # cyan: a tool call and its arguments
    "tool_result": "\x1b[34m",  # blue: what the tool returned
    "pi": "\x1b[35m",          # magenta: runner notes (turns, retries, agent start/end)
    "prompt": "\x1b[33m",      # yellow: what the runner hands the model (prompt, retry note)
    "warning": "\x1b[93m",     # bright yellow: Pi stderr, notes that are not failures
    "header": "\x1b[1m",       # bold: attempt and verification headers
    "ok": "\x1b[32m",          # green: a check that passed
    "error": "\x1b[31m",       # red: a failure, an error result, a rejected attempt
}

# Decided once in validate_config() (see color_requested); drives the runner's own prints.
USE_COLORS = False


def set_colors(enabled: bool) -> None:
    global USE_COLORS
    USE_COLORS = bool(enabled)


def paint(text: str, key: str = "") -> str:
    """Wrap text in the colour of its action kind; untouched when colours are off."""
    code = PALETTE.get(key, "") if USE_COLORS else ""
    return f"{code}{text}{RESET}" if code else text


# The active agent backend, set once in main(); names the runner's note prefix
# ([pi], [claude] or [copilot]) so the logs say which agent ran.
AGENT_TAG = "pi"


def set_agent_tag(agent: str) -> None:
    global AGENT_TAG
    AGENT_TAG = agent or "pi"


def tag() -> str:
    """The prefix of the runner's own notes, e.g. `[copilot]`."""
    return f"[{AGENT_TAG}]"


def say(text: str, key: str = "", stream=None) -> None:
    """A runner message printed in its kind's colour (plain when colours are off)."""
    print(paint(text, key), file=stream if stream is not None else sys.stdout, flush=True)


def _windows_vt_ready() -> bool:
    """Turn on ANSI processing on the Windows console handles (no-op on macOS/Linux).

    Returns False when the handles are not consoles or the mode cannot be set, in which
    case the runner keeps its output plain instead of printing escape codes verbatim.
    """
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
    except (ImportError, OSError, AttributeError):
        return False
    ready = False
    try:
        for std_handle in (-11, -12):  # STD_OUTPUT_HANDLE, STD_ERROR_HANDLE
            handle = kernel32.GetStdHandle(std_handle)
            if not handle or handle == -1:
                continue
            mode = ctypes.c_uint32()
            # GetConsoleMode fails when the handle is a pipe or a redirected file.
            if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
                continue
            if kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING):
                ready = True
    except (OSError, AttributeError):
        return False
    return ready


def color_requested(mode: str) -> bool:
    """Should the console output be coloured? `auto` only says yes for a real terminal."""
    mode = (mode or "auto").strip().lower()
    if mode not in VALID_COLOR:
        print(
            f"warning: color must be one of {', '.join(sorted(VALID_COLOR))}, using "
            f"{DEFAULT_CONFIG['color']!r}",
            file=sys.stderr,
        )
        mode = DEFAULT_CONFIG["color"]
    if os.environ.get("NO_COLOR"):
        return False  # https://no-color.org: any value disables colour
    if mode == "never":
        return False
    if mode == "always":
        if (os.name == "nt" and hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
                and not _windows_vt_ready()):
            # Asked for colours, but this console would only print the escape codes verbatim.
            print("warning: this Windows console cannot enable ANSI colours, printing plain text",
                  file=sys.stderr)
            return False
        return True
    if os.environ.get("FORCE_COLOR"):
        return True
    if os.environ.get("TERM", "").strip().lower() in ("dumb", "unknown"):
        return False
    if not (hasattr(sys.stdout, "isatty") and sys.stdout.isatty()):
        return False  # piped or redirected: keep the pipe/log byte-clean
    return _windows_vt_ready()

DEFAULT_CONFIG = {
    "agent": "pi",        # "pi" | "claude" | "copilot": the coding-agent backend for every session
    "pi_bin": "pi",
    "model": "",          # empty -> whatever Pi has configured
    "provider": "",       # empty -> whatever Pi has configured
    "thinking": "",       # empty -> model default
    "tools": "",          # empty -> Pi default (read, bash, edit, write)
    # Modulator (optional coding-agent extension): event-driven runtime rules,
    # completion gates and isolated review. The implement session runs in
    # modulator_role (default "build": finish gates, stack checks, self-review),
    # every review session in modulator_review_role (default "review"). Pi takes
    # the role as --modulator-role (the flag is skipped with a note when the
    # extension is not installed); Claude Code takes it as MODULATOR_ROLE (its
    # adapter knows chat|build only - review sessions are forced dormant); the
    # Copilot CLI has no official adapter and ignores all three keys. "" leaves
    # the sessions without Modulator.
    "modulator_role": "build",
    "modulator_witness": "",  # 1-2 witness models (provider/model[:thinking] or self);
                              # a Pi-only flag, only meaningful with modulator_role=build
    "modulator_review_role": "review",
    # Claude Code block (defaults; the "claude" config block and --model/--tools
    # override these for agent=claude; the legacy flat Pi keys above never leak
    # into a claude session except thinking, which maps onto --effort).
    "claude_bin": "claude",
    "claude_model": "",          # empty -> whatever Claude Code has configured
    "claude_effort": "",         # empty -> model default (low|medium|high|xhigh|max)
    "claude_context": "",        # empty -> Claude Code default (1m|200k)
    "claude_tools": "",          # empty -> Claude default tool set
    "claude_disallowed_tools": "",
    "claude_reviewer_tools": CLAUDE_REVIEWER_TOOLS,
    # GitHub Copilot CLI block (defaults; the "copilot" config block and --model/--tools
    # override these for agent=copilot; thinking maps onto --reasoning-effort).
    "copilot_bin": "copilot",
    "copilot_model": "",          # empty -> whatever Copilot CLI has configured
    "copilot_effort": "",         # empty -> model default (none|minimal|low|medium|high|xhigh|max)
    "copilot_context": "",        # empty -> Copilot CLI setting (default|long_context)
    "copilot_tools": "",          # --available-tools=; empty -> Copilot default tool set
    "copilot_excluded_tools": "",  # --excluded-tools=
    "copilot_reviewer_tools": COPILOT_REVIEWER_TOOLS,
    "timeout_seconds": 1500,
    "timeout_grace_seconds": 300,  # extra seconds to let an in-progress tool finish after the soft deadline
    "max_turns": 0,                # max Pi turns per session (0 = unlimited); enforced at turn boundaries
    "ephemeral_sessions": False,
    "log_tail_lines": 40,
    "offline": False,     # true -> pass --offline (never reach Pi's model catalog)
    "project_trust": "approve",  # approve -> --approve, ignore -> --no-approve, ask -> leave it to Pi
    "prompt_mode": "stdin",  # stdin -> pipe the prompt (safe on Windows), arg -> one-line argument
    "stream_output": True,   # live-print what Pi is thinking/doing/printing while it runs
    "stream_thinking": True,  # include thinking blocks in the live view
    "stream_raw": False,     # also dump Pi's raw JSONL records to the console
    "color": "auto",         # auto (only on a terminal) | always | never: per-action colours
    "use_color": False,      # derived at runtime from `color` by validate_config(); not set by hand
    # Verification: the harness re-runs these test commands after every attempt that claims
    # DONE. A failure sends the same task back to a fresh Pi session (see max_attempts).
    "verify_commands": [],          # shell commands, run from the repo root
    "verify_timeout_seconds": 900,  # per-command timeout
    "verify_env_script": "",        # optional repo env-setup script, no extension -> .ps1/.sh (falls back to .sample)
    "max_attempts": 3,              # Pi sessions allowed per task before it is marked failed
    # Require the agent to touch a test file whenever it changed production code.
    "require_tests": False,
    "source_globs": ["src/main/*"],   # production paths that trigger the test requirement (per repo in config.json)
    "test_globs": ["src/test/*"],  # paths that count as tests (per repo in config.json)
    # Git: after every verified DONE, stage all changes and commit (and optionally push).
    # The harness — not the model — owns this; models are told never to commit themselves.
    "commit": False,  # stage and commit after each verified DONE
    "push": False,    # push to origin after committing (only effective when commit is true)
    # Delivery: what the harness does with a verified DONE. "direct" keeps the commit/push
    # behaviour above; "pr" implies branch + commit + push on harness/<task-slug> and opens
    # a GitLab merge request (commit/push are then ignored). Git hosting is GitLab; the
    # personal access token comes from the env var gitlab_token_env names or, when that
    # is unset, from the top-level gitlab_token in the projects.json registry (shared by
    # every project). It is never printed or logged.
    "delivery": "direct",
    # How the GitLab API is reached: "glab" runs `glab api` (the OS trust store, so a
    # TLS-inspecting proxy's CA works, and glab's own login when no token is set);
    # "api" calls the REST API directly through Python's urllib (token required).
    "gitlab_client": "glab",
    "glab_bin": "glab",                  # the glab executable (gitlab_client "glab")
    "gitlab_url": "https://gitlab.com",  # the GitLab instance the merge request goes to
    "gitlab_project_id": "",             # numeric project id or URL-encoded group/project
    "gitlab_token_env": "GITLAB_TOKEN",  # env var NAME holding the personal access token
    "default_branch": "main",            # the merge request target branch
    "on_done": "",  # optional shell command run after a successful delivery (both modes)
    # Stage pipeline: which stages a task goes through, in order. The implement session
    # always runs (it is the task); "verify" gates the harness checks; the generic
    # "review" stage and each "review:<name>" stage run a fresh review session after
    # verify passed, in listed order. A task frontmatter `pipeline:` key overrides this
    # list for that one task (it can exclude the generic review).
    "pipeline": ["implement", "verify", "review"],
    # Pi tool allowlist for review sessions: a read-only subset by default, so reviewers
    # literally cannot edit; an explicit override is the escape hatch.
    "reviewer_tools": "read,grep,find,ls",
}


@dataclass
class Task:
    path: Path
    slug: str
    title: str
    status: str
    attempts: int
    depends_on: list[str]
    meta_lines: list[str] = field(default_factory=list)
    body: str = ""
    # Optional frontmatter `pipeline:` override (comma-separated stage names); empty
    # means "no override, use the config". write_task() leaves it untouched.
    pipeline: list[str] = field(default_factory=list)
    # Optional frontmatter `delivery:` override ("direct"|"pr"); empty means "no
    # override, use the config". write_task() leaves it untouched like the rest.
    delivery: str = ""
    # Optional mirror back-reference in the user's private cloud app, passed through to
    # the on_done hook's {{cloud_id}} token; the runner never interprets it.
    cloud_id: str = ""
    # Optional frontmatter `repos:` (comma-separated repo names): the task's edit and
    # delivery scope in a multi-repo project; empty means every project repo.
    # write_task() leaves it untouched.
    repos: list[str] = field(default_factory=list)


# Repo names in the registry's `repos` object (and in config.json / task `repos:`).
REPO_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
# Per-repo config keys (config.json `repos.<name>` blocks). All but default_branch are
# repo-relative or repo-specific and never inherit the top-level value.
NON_INHERITING_REPO_KEYS = ("verify_commands", "verify_env_script", "source_globs",
                            "test_globs", "gitlab_project_id")
PER_REPO_KEYS = NON_INHERITING_REPO_KEYS + ("default_branch",)


@dataclass
class Repo:
    """One repository of the project: its name, resolved path and merged settings
    (the PER_REPO_KEYS; apply_repo_settings() fills them once the config is final)."""
    name: str
    path: Path
    settings: dict = field(default_factory=dict)

# --------------------------------------------------------------------------- task files


def split_deps(raw: str) -> list[str]:
    raw = (raw or "").strip().strip("[]")
    parts = [part.strip().strip("'\"") for part in raw.split(",")]
    # A task may say `depends_on: nothing`; that is not a prerequisite to wait for.
    empty = {"none", "nothing", "no", "no deps", "n/a", "na", "-", ""}
    return [part for part in parts if part and part.lower() not in empty]


def split_stages(raw: str) -> list[str]:
    """Comma-separated stage names (frontmatter `pipeline:` / --pipeline), order kept."""
    return [part.strip().strip("'\"") for part in (raw or "").split(",") if part.strip()]


def known_stages(stages: list[str]) -> list[str]:
    """Keep recognised stages in order; warn about and drop unknown ones.

    Matches the config-validation style: a bad stage never aborts a run, it is ignored
    with a warning naming what the pipeline does accept.
    """
    kept: list[str] = []
    for stage in stages:
        if stage in VALID_STAGES:
            kept.append(stage)
        else:
            print(
                f"warning: unknown pipeline stage {stage!r} "
                f"(use one of {', '.join(sorted(VALID_STAGES))})",
                file=sys.stderr,
            )
    return kept


def review_rules_file(stage: str) -> Path:
    """The rules file of a review stage: <harness root>/rules-review-<name>.md.

    The bare `review` stage (the generic code review) maps to rules-review-code.md;
    `review:<name>` stages derive the name from the stage. Harness-owned like rules.md:
    it stays with the install and never moves to DATA.
    """
    name = (GENERIC_REVIEW_RULES_NAME if stage == GENERIC_REVIEW_STAGE
            else stage.split(":", 1)[-1])
    return ROOT / f"rules-review-{name}.md"


def frontmatter_end(lines: list[str]) -> int | None:
    if not lines or lines[0].strip() != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return i
    return None


def repair_frontmatter(lines: list[str]) -> list[str]:
    """Close a frontmatter block whose closing `---` an older runner dropped.

    Without the terminator the block is invisible: every later read fell back to
    status=todo/attempts=0, so a retried task reused its own attempt number.
    """
    if not lines or lines[0].strip() != "---" or frontmatter_end(lines) is not None:
        return lines
    i = 1
    while i < len(lines) and FRONT_RE.match(lines[i]):
        i += 1
    return lines[:i] + ["---"] + lines[i:] if i > 1 else lines


def read_text(path: Path) -> str:
    # utf-8-sig: tolerate a Windows/Notepad BOM, which would otherwise hide the frontmatter
    return path.read_text(encoding="utf-8-sig")


def read_task(path: Path) -> Task:
    text = read_text(path)
    lines = repair_frontmatter(text.splitlines())
    meta: dict[str, str] = {}
    meta_lines: list[str] = []
    body = text.strip()

    end = frontmatter_end(lines)
    if end is not None:
        meta_lines = lines[1:end]
        for line in meta_lines:
            m = FRONT_RE.match(line)
            if m:
                meta[m.group(1)] = m.group(2).strip()
        body = "\n".join(lines[end + 1:]).strip()

    title = meta.get("title", "").strip("'\"") or path.stem
    try:
        attempts = int(meta.get("attempts", "0"))
    except ValueError:
        attempts = 0

    return Task(
        path=path,
        slug=path.stem,
        title=title,
        status=(meta.get("status") or TODO).lower(),
        attempts=attempts,
        depends_on=split_deps(meta.get("depends_on", "")),
        meta_lines=meta_lines,
        body=body,
        # Optional per-task pipeline override; unknown stages are filtered when the
        # pipeline is used (known_stages), not here, so the raw value stays readable.
        pipeline=split_stages(meta.get("pipeline", "")),
        # Optional per-task delivery override; empty/missing means "use the config"
        # (validated in task_delivery, not here, so the raw value stays readable).
        delivery=(meta.get("delivery", "") or "").strip().strip("'\"").lower(),
        # Pass-through mirror back-reference for the on_done hook's {{cloud_id}} token.
        cloud_id=(meta.get("cloud_id", "") or "").strip().strip("'\""),
        # Optional multi-repo scope; unknown names are dropped (with a warning) by
        # task_scope(), not here, so the raw value stays readable.
        repos=split_stages(meta.get("repos", "")),
    )


ATTEMPT_SUMMARY_RE = re.compile(r"^-\s+\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} attempt \d+:")


def write_task(task: Task, status: str, log_lines: list[str]) -> None:
    """Rewrite status/attempts in the frontmatter and rebuild the capped ## Run log section.

    Earlier attempts keep only their one-line summary (the verbose tail lives in logs/), so a
    task that was retried still shows its whole history in the task file.
    """
    text = read_text(task.path).replace("\r\n", "\n")
    lines = repair_frontmatter(text.splitlines())
    end = frontmatter_end(lines)
    history: list[str] = []

    if end is not None:
        meta = lines[1:end]
        status_i = next(
            (i for i, line in enumerate(meta) if line.strip().startswith("status:")), None
        )
        if status_i is None:
            meta.append(f"status: {status}")
        else:
            meta[status_i] = f"status: {status}"

        attempts_i = next(
            (i for i, line in enumerate(meta) if line.strip().startswith("attempts:")), None
        )
        if attempts_i is None:
            meta.append(f"attempts: {task.attempts + 1}")
        else:
            meta[attempts_i] = f"attempts: {task.attempts + 1}"

        body_lines = lines[end + 1:]
        # Cut the previous run log, keeping its per-attempt summary lines.
        for i, line in enumerate(body_lines):
            if line.strip() == "## Run log":
                history = [
                    l.strip()[1:].strip()
                    for l in body_lines[i + 1:]
                    if ATTEMPT_SUMMARY_RE.match(l.strip())
                ]
                body_lines = body_lines[:i]
                break
        # Keep the closing delimiter: without it the frontmatter dissolved and every later
        # read fell back to attempts=0, so a retried task reused its own attempt number.
        new_text = "\n".join([lines[0], *meta, "---", *body_lines])
    else:
        new_text = "\n".join(
            ["---", f"status: {status}", f"attempts: {task.attempts + 1}", "---", "", text.strip()]
        )

    entries = (history + log_lines)[-RUN_LOG_ENTRIES:]
    new_text = new_text.rstrip() + "\n\n## Run log\n\n"
    new_text += "\n".join(f"- {line}" for line in entries) + "\n"
    task.path.write_text(new_text, encoding="utf-8", newline="\n")


def archive_task(task: Task) -> Path:
    """Move a completed task file from tasks/ to archived-tasks/ (the runner does this,
    never the model). Returns the destination path."""
    ARCHIVED_DIR.mkdir(parents=True, exist_ok=True)
    dest = ARCHIVED_DIR / task.path.name
    if dest.exists():
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        dest = ARCHIVED_DIR / f"{task.path.stem}-{stamp}{task.path.suffix}"
    shutil.move(str(task.path), str(dest))
    return dest


# --------------------------------------------------------------------------- repo and data dir
#
# The harness runs from its global checkout against any repo: --project/--repo name the repo
# root and all mutable state lives in the project's external data dir (DATA) - tasks/,
# archived-tasks/, backlog/, task-assets/, sessions/, logs/ and the project's config.json -
# while rules.md stays with the harness install (harness-owned, not project-owned).
# resolve_paths() re-points the module globals at startup; the names stay importable so
# selftest.py keeps working.


class RegistryError(Exception):
    """The project registry is missing, unreadable, malformed, or wants an unknown key."""


def default_registry_path() -> Path:
    """The sibling harness-data folder next to the global harness checkout.

    Harness at C:\\p\\harness-loop -> registry at C:\\p\\harness-data\\projects.json.
    """
    return ROOT.parent / "harness-data" / "projects.json"


def registry_path(flag: str = "") -> Path:
    """Registry location: --registry flag > HARNESS_REGISTRY env > the sibling default."""
    raw = (flag or "").strip() or os.environ.get("HARNESS_REGISTRY", "").strip()
    return Path(raw) if raw else default_registry_path()


def load_registry(path: Path | str) -> dict:
    """Parse a projects.json registry into {key: {"repo": Path, "repos": {name: Path},
    "workspace": Path|None, "multi": bool, "data": Path, "policy": str,
    "gitlab_token": str}}.

    Shape: {"gitlab_token": "<token, optional>", "projects": {"<key>": {"repo": "<abs
    path>", "data": "<abs path, optional>", "policy": "personal|work, optional"}}}. The
    top-level gitlab_token is shared by every project (each entry carries it). `data`
    defaults to <registry-dir>/<key>; the
    policy value is passed through untouched (nanobot consumes it later). Windows paths may
    use `/` or `\\`; pathlib normalizes them. Raises RegistryError when the file is missing,
    unreadable, or malformed.

    A multi-repo entry uses `repos` ({"<name>": "<abs path>", ...}, insertion order is
    the canonical repo order, the first repo is the primary one) instead of `repo`, plus
    an optional `workspace` dir (default: the primary repo). The legacy `repo` form is a
    single repo named after the project key, with the workspace set to that repo.
    """
    path = Path(path).resolve()
    try:
        raw = json.loads(read_text(path))
    except FileNotFoundError:
        raise RegistryError(f"registry not found: {path}") from None
    except OSError as exc:
        raise RegistryError(f"cannot read registry {path}: {exc}") from None
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RegistryError(f"registry {path} is not valid JSON: {exc}") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("projects"), dict):
        raise RegistryError(f"registry {path} must contain a 'projects' object")
    gitlab_token = raw.get("gitlab_token", "")
    if gitlab_token is None:
        gitlab_token = ""
    if not isinstance(gitlab_token, str):
        raise RegistryError(f"registry {path}: 'gitlab_token' must be a string")
    gitlab_token = gitlab_token.strip()
    projects: dict = {}
    for key, entry in raw["projects"].items():
        if isinstance(entry, dict) and "repos" in entry:
            if "repo" in entry:
                raise RegistryError(
                    f"registry entry {key!r} in {path} sets both 'repo' and 'repos'; "
                    "use 'repo' for one repository or 'repos' for several")
            repos_raw = entry["repos"]
            if not isinstance(repos_raw, dict) or not repos_raw:
                raise RegistryError(
                    f"registry entry {key!r} in {path}: 'repos' must be a non-empty object "
                    "mapping repo names to absolute paths")
            repos: dict = {}
            for name, repo_raw in repos_raw.items():
                if not REPO_NAME_RE.match(str(name)):
                    raise RegistryError(
                        f"registry entry {key!r} in {path}: invalid repo name {name!r} "
                        "(use letters, digits, '.', '_' and '-' only)")
                if not isinstance(repo_raw, str) or not repo_raw.strip():
                    raise RegistryError(
                        f"registry entry {key!r} in {path}: repo {name!r} needs a path")
                repos[str(name)] = Path(repo_raw.strip())
            workspace_raw = str(entry.get("workspace", "") or "").strip()
            workspace = Path(workspace_raw) if workspace_raw else None
            multi = True
        else:
            if not isinstance(entry, dict) or not str(entry.get("repo", "")).strip():
                raise RegistryError(f"registry entry {key!r} in {path} needs a 'repo' path")
            repos = {str(key): Path(str(entry["repo"]).strip())}
            workspace = None
            multi = False
        data_raw = str(entry.get("data", "") or "").strip()
        data = Path(data_raw) if data_raw else path.parent / str(key)
        projects[key] = {
            "repo": next(iter(repos.values())),
            "repos": repos,
            "workspace": workspace,
            "multi": multi,
            "data": data,
            "policy": str(entry.get("policy", "") or "").strip(),
            "gitlab_token": gitlab_token,
        }
    return projects


def resolve_project(projects: dict, key: str) -> dict:
    """One registry entry; names the known keys when the key is missing."""
    entry = projects.get(key)
    if entry is None:
        known = ", ".join(sorted(projects)) or "(none)"
        raise RegistryError(f"unknown project {key!r}; known projects: {known}")
    return entry


def display_path(path: Path) -> str:
    """POSIX-style path for prompts, logs and @references.

    Inside the workspace (the repo root of a single-repo project, e.g. the harness repo
    run against itself): workspace-relative. Outside it - the standard case, a global
    harness install and an external data dir: absolute (C:/...), because Pi resolves
    @file and the rules file from its cwd - the workspace - and a relative path cannot
    leave it. plain relative_to(WORKSPACE) would raise ValueError there.
    """
    try:
        return path.relative_to(WORKSPACE).as_posix()
    except ValueError:
        return path.as_posix()


def resolve_paths(project: str = "", repo: str = "", data_dir: str = "",
                  registry: str = "") -> dict | None:
    """Point REPOS/REPO/WORKSPACE and the DATA-derived module globals at this run's
    repositories, workspace and data dir.

    Repo root: --project (registry entry) / --repo - one of them is required; the harness
    always runs against a repository. Data dir: --data-dir > registry entry `data` - also
    required with --repo, so every piece of mutable state lives in the project's external
    data dir, never in the repo or the harness install. The runner chdirs to the workspace
    (the repo root of a single-repo project) and the project config.json lives under DATA.
    backlog/ and task-assets/ conventionally live under DATA too, but the runner never
    touches them. Returns the resolved registry entry (None in --repo mode).
    """
    global REPO, DATA, TASKS_DIR, ARCHIVED_DIR, CONFIG_FILE, SESSIONS_DIR, LOGS_DIR, PROJECT_ENTRY
    global REPOS, WORKSPACE, MULTI_REPO, REGISTRY_GITLAB_TOKEN

    entry = None
    if project:
        entry = resolve_project(load_registry(registry_path(registry)), project)
        repo_paths = entry["repos"]
        workspace = entry["workspace"]
        multi = entry["multi"]
    elif repo:
        repo_root = Path(repo)
        repo_paths = {repo_root.resolve().name or "repo": repo_root}
        workspace = None
        multi = False
    else:
        raise RegistryError(
            "no target repo: pass --project KEY (registry) or --repo PATH - every run "
            "targets a repository and keeps its state in the project's data dir"
        )
    REPOS = {name: Repo(name, Path(p).resolve()) for name, p in repo_paths.items()}
    MULTI_REPO = bool(multi)
    REPO = next(iter(REPOS.values())).path
    PROJECT_ENTRY = entry
    REGISTRY_GITLAB_TOKEN = entry["gitlab_token"] if entry is not None else ""
    for item in REPOS.values():
        if not item.path.is_dir():
            if MULTI_REPO:
                raise RegistryError(f"repo {item.name!r} does not exist: {item.path}")
            raise RegistryError(f"repo root does not exist: {REPO}")
    WORKSPACE = Path(workspace).resolve() if workspace is not None else REPO
    if not WORKSPACE.is_dir():
        raise RegistryError(f"workspace does not exist: {WORKSPACE}")

    if data_dir:
        data_root = Path(data_dir)
    elif entry is not None:
        data_root = entry["data"]
    else:
        raise RegistryError(
            f"--repo needs --data-dir PATH (the external data dir for {REPO}); "
            "or register the project and use --project KEY instead"
        )
    DATA = data_root.resolve()

    TASKS_DIR = DATA / "tasks"
    ARCHIVED_DIR = DATA / "archived-tasks"
    SESSIONS_DIR = DATA / "sessions"
    LOGS_DIR = DATA / "logs"
    CONFIG_FILE = DATA / "config.json"

    # Subprocesses are pinned to their cwd anyway; this makes the runner's own cwd match.
    try:
        os.chdir(WORKSPACE)
    except OSError as exc:
        if MULTI_REPO:
            raise RegistryError(f"cannot enter the workspace {WORKSPACE}: {exc}") from exc
        raise RegistryError(f"cannot enter the repo root {REPO}: {exc}") from exc
    return entry


def repo_label(name: str, path: str) -> str:
    """A repo-relative path as shown in prompts, findings and messages: `<repo>/<path>`
    when the project has several repos, the bare path for a single repo."""
    return f"{name}/{path}" if len(REPOS) > 1 else path


def task_scope(task: Task, warn: bool = True) -> list[str]:
    """The repos the task may change and deliver, in canonical order.

    Frontmatter `repos:` narrows it; empty/missing means every project repo. An unknown
    name warns and is dropped; the result is empty when no known name is left.
    """
    if not task.repos:
        return list(REPOS)
    wanted = set()
    for name in task.repos:
        if name in REPOS:
            wanted.add(name)
        elif warn:
            print(f"warning: task {task.slug} repos: unknown repo {name!r} (the project's "
                  f"repos: {', '.join(REPOS) or '(none)'}); ignoring it", file=sys.stderr)
    return [name for name in REPOS if name in wanted]


def extra_repo_dirs(task: Task) -> list[Path]:
    """In-scope repo dirs outside the workspace: Claude/Copilot get --add-dir for each."""
    if not MULTI_REPO:
        return []
    dirs = []
    for name in task_scope(task, warn=False):
        path = REPOS[name].path
        if path == WORKSPACE or WORKSPACE in path.parents:
            continue
        dirs.append(path)
    return dirs


# --------------------------------------------------------------------------- prompt and command


def task_reference(task: Task) -> str:
    """The @path Pi expands into the task file contents (resolved from the repo root)."""
    return f"@{display_path(task.path)}"


def inline_task_text(task: Task) -> str:
    """The task file contents, for agents that do not expand @path references.

    Claude Code and GitHub Copilot CLI have no @file expansion, so for those agents
    the task file is inlined into the stdin prompt: it is the session's only context
    about the task.
    """
    try:
        return read_text(task.path).strip()
    except OSError:
        return f"(the task file {display_path(task.path)} could not be read)"


# The Claude prompts' original name for the shared helper.
claude_task_text = inline_task_text


def inline_rules_text(path: Path) -> str:
    """A rules file's text for agents without a system-prompt-append flag (copilot)."""
    try:
        return read_text(path).strip()
    except OSError:
        return f"(the rules file {display_path(path)} could not be read; follow AGENTS.md)"


def _copilot_inlined_header(task: Task, rules_path: Path, rules_label: str) -> list[str]:
    """The task file and the rules file, clearly delimited, for a Copilot stdin prompt.

    Copilot CLI has neither an --append-system-prompt flag nor @path expansion, so both
    files travel inside the prompt itself; their paths are named so the "do not edit
    the frontmatter" instruction and the rules references keep a concrete referent.
    """
    task_ref = display_path(task.path)
    rules_ref = display_path(rules_path)
    return [
        f"Task file: {task_ref}",
        "The task file is inlined below (Copilot does not expand @path references):",
        "",
        f"===== BEGIN TASK FILE {task_ref} =====",
        inline_task_text(task),
        f"===== END TASK FILE {task_ref} =====",
        "",
        f"{rules_label} (inlined below; Copilot has no system-prompt flag): {rules_ref}",
        "",
        f"===== BEGIN RULES FILE {rules_ref} =====",
        inline_rules_text(rules_path),
        f"===== END RULES FILE {rules_ref} =====",
        "",
    ]


def repositories_block(task: Task, cfg: dict, review: bool = False) -> list[str]:
    """The clearly delimited "Repositories" block of a multi-repo prompt ([] otherwise).

    Names every in-scope repo with its absolute path and its AGENTS.md (when present),
    tells the session to read each AGENTS.md before changing that repo and to edit
    only inside the listed repos, and lists the verify commands per repo, then the
    workspace-level ones (the runner runs all of them, whatever the task's scope).
    """
    if not MULTI_REPO:
        return []
    scope = task_scope(task, warn=False)
    parts = [
        "===== REPOSITORIES (multi-repo project) =====",
        f"This project spans several git repositories; the session runs in the workspace "
        f"{WORKSPACE.as_posix()}.",
        "Repositories of this task (edit only inside these):",
    ]
    for name in scope:
        repo = REPOS[name]
        parts.append(f"- {name}: {repo.path.as_posix()}")
        agents = repo.path / "AGENTS.md"
        if agents.is_file():
            parts.append(f"  AGENTS.md: {agents.as_posix()}")
        else:
            parts.append("  AGENTS.md: (none)")
    others = [name for name in REPOS if name not in scope]
    if others:
        parts.append("Other repositories of this project (outside this task's scope - do not "
                     "edit them; the harness still verifies them):")
        parts += [f"- {name}: {REPOS[name].path.as_posix()}" for name in others]
    parts.append("Read each repository's AGENTS.md before changing that repository.")
    if review:
        parts.append("This task's changes may only live inside the repositories listed for "
                     "this task; as the reviewer you edit nothing yourself.")
    else:
        parts.append("Edit only inside the repositories listed for this task; do not create "
                     "files outside them.")
    parts.append("Harness verification commands (the runner runs every one of them on every "
                 "attempt, for every repository of the project):")
    for name, repo in REPOS.items():
        commands = repo.settings.get("verify_commands", [])
        parts.append(f"- {name} (run in {repo.path.as_posix()}):")
        parts += [f"    {cmd}" for cmd in commands] or ["    (none)"]
    parts.append(f"- workspace (run in {WORKSPACE.as_posix()}):")
    parts += [f"    {cmd}" for cmd in cfg["verify_commands"]] or ["    (none)"]
    parts += ["===== END REPOSITORIES =====", ""]
    return parts


def compact_repos_hint(task: Task, review: bool = False) -> str:
    """The single-line counterpart of the Repositories block ("" for a single repo)."""
    if not MULTI_REPO:
        return ""
    listed = ", ".join(f"{name}={REPOS[name].path.as_posix()}"
                       for name in task_scope(task, warn=False))
    if review:
        return (f" Repositories of this task: {listed}; read each repository's AGENTS.md; "
                "the task's changes may only live inside these repositories.")
    return (f" Repositories of this task: {listed}; read each repository's AGENTS.md before "
            "changing it and edit only inside these repositories.")


def _implement_instructions_tail(cfg: dict, prior_note: str = "",
                                 task: Task | None = None) -> list[str]:
    """The rules/verification/STATUS block both agents' implement prompts share.

    Pi prepends piped stdin to the first prompt, and `claude -p` reads its whole
    stdin as the prompt, so the block travels on stdin for both - never as a
    command-line argument (a Windows .cmd shim truncates an argument at its first
    newline). The agent-specific header in front of it differs: Pi gets the @path
    reference, Claude gets the inlined task file contents. A multi-repo project adds
    the Repositories block in front of it.
    """
    rules = display_path(RULES_FILE)
    multi = MULTI_REPO and task is not None
    parts = repositories_block(task, cfg) if multi else []
    parts += [
        ("Implement the task above in the repositories listed above." if multi
         else "Implement the task above in this repository."),
        "Rules:",
        "- Work only on this task; keep the diff scoped to it.",
        (f"- Follow the shared rules in {rules} and each repository's AGENTS.md." if multi
         else f"- Follow the shared rules in {rules} and the repository instructions in AGENTS.md."),
        "- Tests are part of the work: any behaviour change you make must come with an added",
        "  or updated automated test that covers it. A change without tests is not DONE.",
        "- Run the project's test commands yourself, and only report STATUS: DONE once they",
        "  pass. The harness re-runs them after your session and, on failure, hands the same",
        "  task back to a fresh session, so a green test run is what ends the loop.",
        "- Never run git commit, git push, or any destructive git command.",
        "- You cannot ask questions in this mode: if the task is ambiguous, state the",
        "  assumption you made instead of waiting for an answer.",
    ]
    if multi:
        parts.append("- Harness verification commands: see the Repositories block above "
                     "(the runner enforces all of them).")
    elif cfg["verify_commands"]:
        commands = "\n".join(f"    {cmd}" for cmd in cfg["verify_commands"])
        parts.append("- Harness verification commands (the runner enforces these):")
        parts.append(commands)
    else:
        parts.append("- Verify with the commands listed in the project instructions.")
    parts += [
        "End your reply with exactly one line (the runner reads it and updates the task file",
        "automatically; do not edit the task file's frontmatter yourself):",
        "STATUS: DONE <what you changed>",
        "STATUS: BLOCKED <what you need from a human>",
        "STATUS: FAILED <what broke>",
    ]
    if prior_note:
        parts += ["", "Previous attempt of this same task did not pass:", prior_note]
    return parts


def prompt_instructions(task: Task, cfg: dict, prior_note: str = "") -> str:
    """Instruction block. Pi prepends piped stdin to the first prompt, so this travels on stdin.

    Pi on Windows is normally a .cmd shim (npm), and cmd.exe truncates an argument at its
    first newline, so multi-line prompts must never be passed as command-line arguments.
    """
    rules = display_path(RULES_FILE)
    parts = [
        f"Task file: {task_reference(task)}",
        f"Project rules file (already loaded by Pi): {rules}",
        "",
    ]
    parts += _implement_instructions_tail(cfg, prior_note, task)
    return "\n".join(parts)


def claude_prompt_instructions(task: Task, cfg: dict, prior_note: str = "") -> str:
    """Implement prompt for agent=claude, travelling on stdin like Pi's.

    Claude Code does not expand @path references, so the task file contents are
    inlined above the shared rules block (the task file is the session's only
    context); the path itself is named so the "do not edit the frontmatter"
    instruction has a concrete referent.
    """
    rules = display_path(RULES_FILE)
    parts = [
        f"Task file: {display_path(task.path)}",
        "The task file is inlined below (Claude does not expand @path references):",
        "",
        claude_task_text(task),
        "",
        "---",
        "",
        f"Project rules file (already loaded by Claude): {rules}",
        "",
    ]
    parts += _implement_instructions_tail(cfg, prior_note, task)
    return "\n".join(parts)


def copilot_prompt_instructions(task: Task, cfg: dict, prior_note: str = "") -> str:
    """Implement prompt for agent=copilot, piped on stdin (no -p).

    Copilot has no @path expansion and no system-prompt-append flag, so the task file
    AND rules.md are inlined, clearly delimited, above the shared rules block.
    """
    parts = _copilot_inlined_header(task, RULES_FILE, "Project rules file")
    parts += _implement_instructions_tail(cfg, prior_note, task)
    return "\n".join(parts)


def compact_prompt(task: Task, cfg: dict, prior_note: str = "") -> str:
    """Single-line prompt for prompt_mode='arg' (never multi-line, see prompt_instructions)."""
    rules = display_path(RULES_FILE)
    text = (
        f"{task_reference(task)} Implement only this task, follow {rules}, add or update tests "
        "for what you change, run the project test commands until they pass, and end your reply "
        "with one STATUS line: DONE, BLOCKED or FAILED."
    )
    text += compact_repos_hint(task)
    if prior_note:
        text += " Previous attempt failed: " + " ".join(prior_note.split())
    return text


def claude_compact_prompt(task: Task, cfg: dict, prior_note: str = "") -> str:
    """Single-line implement prompt for prompt_mode='arg' with agent=claude.

    Claude cannot expand @path, and a multi-line prompt must never ride in argv
    (Windows .cmd shims truncate it), so the one-liner names the task file and
    tells the session to read it first.
    """
    rules = display_path(RULES_FILE)
    text = (
        f"Read the task file at {display_path(task.path)} and implement only that task, "
        f"follow {rules}, add or update tests for what you change, run the project test "
        "commands until they pass, and end your reply with one STATUS line: DONE, "
        "BLOCKED or FAILED."
    )
    text += compact_repos_hint(task)
    if prior_note:
        text += " Previous attempt failed: " + " ".join(prior_note.split())
    return text


def copilot_compact_prompt(task: Task, cfg: dict, prior_note: str = "") -> str:
    """Single-line implement prompt for prompt_mode='arg' with agent=copilot (-p).

    Never multi-line (Windows .cmd shims truncate argv at the first newline): it
    names the absolute task file and rules file and tells the session to read them
    first; build_copilot_command adds --add-dir for both directories.
    """
    text = (
        f"Read the task file at {task.path.resolve().as_posix()} and the rules file at "
        f"{RULES_FILE.resolve().as_posix()} first, then implement only that task, follow "
        "those rules and AGENTS.md, add or update tests for what you change, run the "
        "project test commands until they pass, never run git commit or git push, and "
        "end your reply with one STATUS line: DONE, BLOCKED or FAILED."
    )
    text += compact_repos_hint(task)
    if prior_note:
        text += " Previous attempt failed: " + " ".join(prior_note.split())
    return text


def build_command(task: Task, cfg: dict, attempt: int, prior_note: str = "") -> list[str]:
    """One implement session command for the active agent (default: Pi)."""
    if cfg["agent"] == "claude":
        return build_claude_command(task, cfg, attempt, prior_note)
    if cfg["agent"] == "copilot":
        return build_copilot_command(task, cfg, attempt, prior_note)
    return build_pi_command(task, cfg, attempt, prior_note)


def build_pi_command(task: Task, cfg: dict, attempt: int, prior_note: str = "") -> list[str]:
    cmd = [cfg["pi_bin"], "--print"]
    supported, use = _pi_flag_helpers(cfg, cmd)

    if cfg["ephemeral_sessions"]:
        use("--no-session")
    else:
        # A new ID per attempt keeps every loop iteration in a fresh session.
        use("--session-id", f"{task.slug}-run{attempt}")
        use("--session-dir", str(SESSIONS_DIR))

    if RULES_FILE.exists():
        use("--append-system-prompt", display_path(RULES_FILE))
    if cfg["model"]:
        use("--model", cfg["model"])
    if cfg["provider"]:
        use("--provider", cfg["provider"])
    if cfg["thinking"]:
        use("--thinking", cfg["thinking"])
    if cfg["tools"]:
        use("--tools", cfg["tools"])
    # Modulator: the implement session's role (default "build") plus the optional
    # witness models. Both go through the --help probe: without the extension
    # installed, every one is skipped with a note and the session runs unmodulated.
    if cfg["modulator_role"]:
        use("--modulator-role", cfg["modulator_role"])
    if cfg["modulator_witness"]:
        use("--modulator-witness", cfg["modulator_witness"])
    if cfg["offline"]:
        use("--offline")
    if cfg["project_trust"] == "approve":
        use("--approve")
    elif cfg["project_trust"] == "ignore":
        use("--no-approve")
    if cfg["stream_output"]:
        # JSON mode gives per-token deltas and tool events instead of a single final answer.
        use("--mode", "json")

    cmd.append(
        task_reference(task) if cfg["prompt_mode"] == "stdin" else compact_prompt(task, cfg, prior_note)
    )
    return cmd


def _pi_flag_helpers(cfg: dict, cmd: list[str]):
    """(supported, use) pair for one command list: skip flags this Pi build does not know."""

    def supported(*flags: str) -> bool:
        known = cfg["pi_help"]
        return not known or all(f in known for f in flags)

    def use(flag: str, *args: str) -> None:
        if supported(flag):
            cmd.extend([flag, *args])
        else:
            print(f"note: this Pi build does not support {flag}, skipping it", file=sys.stderr)

    return supported, use


def _claude_flag_helpers(cfg: dict, cmd: list[str]):
    """(supported, use) pair for one Claude command list: skip flags this build does not know.

    Mirrors _pi_flag_helpers: `claude --help` (probed once in main) names the flags
    the installed Claude Code build understands; an unknown flag is skipped with a
    note instead of breaking the run.
    """

    def supported(*flags: str) -> bool:
        known = cfg["claude_help"]
        return not known or all(f in known for f in flags)

    def use(flag: str, *args: str) -> None:
        if supported(flag):
            cmd.extend([flag, *args])
        else:
            print(f"note: this Claude Code build does not support {flag}, skipping it",
                  file=sys.stderr)

    return supported, use


def claude_effort(cfg: dict) -> str:
    """The effective --effort level for agent=claude ("" when there is none).

    The claude block's `effort` wins; otherwise the Pi-style `thinking` level is
    mapped onto it where a counterpart exists (low/medium/high/xhigh/max - Pi's
    off/minimal have none and are skipped with a note by the caller).
    """
    effort = str(cfg.get("claude_effort", "") or "").strip()
    if effort:
        return effort
    thinking = str(cfg.get("thinking", "") or "").strip()
    if thinking in VALID_CLAUDE_EFFORT:
        return thinking
    return ""


def claude_model(cfg: dict) -> str:
    """The --model value for agent=claude ("" when none is configured): with context
    "1m" the model gets the [1m] suffix (once). Without a model the account default
    runs; the 1M window then depends on that model (native on current models)."""
    model = str(cfg.get("claude_model", "") or "").strip()
    if model and cfg.get("claude_context") == "1m" and not model.lower().endswith("[1m]"):
        model += "[1m]"
    return model


def claude_modulator_role(cfg: dict, review: bool) -> str | None:
    """The MODULATOR_ROLE for one Claude Code session (None: set nothing).

    The Claude Code adapter knows only the chat and build roles - the modulator
    `review` role is a Pi workflow. An implement session therefore takes the
    configured modulator_role when the adapter knows it; a review session takes
    `chat`, explicitly dormant, so a modulator user config that would put every
    session in `build` cannot turn a read-only reviewer into a builder.
    """
    key = "modulator_review_role" if review else "modulator_role"
    role = str(cfg.get(key, "") or "").strip()
    if not role:
        return None
    if role in CLAUDE_MODULATOR_ROLES:
        return role
    if review:
        print(f"note: the modulator {role!r} role is Pi-only; the Claude Code review"
              " session runs dormant (MODULATOR_ROLE=chat)", file=sys.stderr)
        return "chat"
    print(f"note: the Claude Code modulator adapter knows chat|build only; role"
          f" {role!r} is not set (MODULATOR_ROLE falls back to the modulator user config)",
          file=sys.stderr)
    return None


def agent_env(cfg: dict, agent: str, modulator_role: str | None = None) -> dict | None:
    """The environment for an agent session (None: inherit the runner's unchanged).

    Only Claude Code needs one: the context window ("200k" sets
    CLAUDE_CODE_DISABLE_1M_CONTEXT=1, "1m" removes an inherited one so the 1M
    window is not capped) and Modulator - MODULATOR_ROLE picks the session's
    role, because the Claude Code adapter has no modulator flag. Pi takes the
    same role as a --modulator-role command flag instead.
    """
    if agent != "claude":
        return None
    context = cfg.get("claude_context")
    if context not in VALID_CLAUDE_CONTEXT and not modulator_role:
        return None
    env = dict(os.environ)
    if context == "200k":
        env[CLAUDE_DISABLE_1M_ENV] = "1"
    elif context == "1m":
        env.pop(CLAUDE_DISABLE_1M_ENV, None)
    if modulator_role:
        env["MODULATOR_ROLE"] = modulator_role
    return env


def _claude_stream_flags(use, cfg: dict) -> None:
    """Headless streaming flags, mirroring Pi's conditional --mode json.

    --output-format stream-json requires --verbose (the build refuses the run
    without it), and --include-partial-messages adds the token-level deltas the
    live view streams. With stream_output off, Claude prints its plain final
    answer instead, exactly like Pi without --mode json.
    """
    if cfg["stream_output"]:
        use("--verbose")
        use("--output-format", "stream-json")
        use("--include-partial-messages")


def _claude_append_rules(use, cfg: dict, rules_path: Path, missing_note: str) -> None:
    """Travel rules.md / rules-review-<name>.md via --append-system-prompt.

    The file variant is used when this build has one; otherwise the file is read
    and its text passed as the argument. Never --bare, --safe-mode or
    --strict-mcp-config: the session must keep the user's default settings so
    OAuth sign-in and MCP connectors (Atlassian, Teams, ...) load.
    """
    if not rules_path.exists():
        print(f"note: {missing_note} {display_path(rules_path)} not found; running the"
              " session without it", file=sys.stderr)
        return
    if "--append-system-prompt-file" in (cfg.get("claude_help") or ""):
        use("--append-system-prompt-file", display_path(rules_path))
    else:
        use("--append-system-prompt", read_text(rules_path))


def _add_repo_dirs(use, task: Task) -> None:
    """--add-dir for every in-scope repo outside the workspace (multi-repo projects only;
    Claude and Copilot, implement and review sessions). The probed `use` skips the flag
    with a note on a build that does not know it. Claude's --add-dir is variadic, so the
    callers place it before other flags, never right before a positional prompt."""
    for directory in extra_repo_dirs(task):
        use("--add-dir", str(directory))


def build_claude_command(task: Task, cfg: dict, attempt: int, prior_note: str = "") -> list[str]:
    """One Claude Code implement session: headless, streaming, fresh, bypassing.

    Every attempt is a fresh session that is never resumed (--no-session-persistence;
    Claude's --session-id would also require a UUID, which a task slug is not).
    Implement sessions run with --permission-mode bypassPermissions for parity with
    Pi's free tool execution - the prompt still forbids git commit/push. Verified
    against Claude Code 2.1.358 that bypassPermissions needs no companion flag;
    when the build knows --allow-dangerously-skip-permissions it is passed as well,
    so builds that gate bypassing still run (harmless where it is not needed).
    """
    cmd = [cfg["claude_bin"], "--print"]
    _, use = _claude_flag_helpers(cfg, cmd)

    _claude_stream_flags(use, cfg)
    _add_repo_dirs(use, task)
    use("--no-session-persistence")
    use("--permission-mode", "bypassPermissions")
    if "--allow-dangerously-skip-permissions" in (cfg.get("claude_help") or ""):
        use("--allow-dangerously-skip-permissions")
    _claude_append_rules(use, cfg, RULES_FILE, "rules file")
    if claude_model(cfg):
        use("--model", claude_model(cfg))
    effort = claude_effort(cfg)
    if effort:
        use("--effort", effort)
    elif str(cfg.get("thinking", "") or "").strip():
        print(f"note: thinking level {cfg['thinking']!r} has no Claude --effort"
              " equivalent; skipping it", file=sys.stderr)
    if cfg["claude_tools"]:
        use("--tools", cfg["claude_tools"])
    if cfg["claude_disallowed_tools"]:
        use("--disallowedTools", cfg["claude_disallowed_tools"])

    if cfg["prompt_mode"] == "arg":
        cmd.append(claude_compact_prompt(task, cfg, prior_note))
    # stdin mode: `claude -p` reads its whole stdin as the prompt, so nothing is
    # appended - the inlined task file and the rules block travel on stdin.
    return cmd


def _copilot_flag_helpers(cfg: dict, cmd: list[str]):
    """(supported, use, use_eq) for one Copilot command list: skip unknown flags.

    Mirrors _claude_flag_helpers: `copilot --help` (probed once in main) names the
    flags the installed build understands, and an unknown flag is skipped with a note.
    Flags are matched as whole tokens, so `--allow-all` is not mistaken for
    `--allow-all-tools`. use_eq() emits the single-argument `--flag=a,b,c` form the
    variadic tool flags need (they could otherwise swallow the next argument).
    """

    def supported(*flags: str) -> bool:
        known = cfg.get("copilot_help") or ""
        return not known or all(
            re.search(re.escape(f) + r"(?![\w-])", known) is not None for f in flags)

    def _skip(flag: str) -> None:
        print(f"note: this Copilot CLI build does not support {flag}, skipping it",
              file=sys.stderr)

    def use(flag: str, *args: str) -> None:
        if supported(flag):
            cmd.extend([flag, *args])
        else:
            _skip(flag)

    def use_eq(flag: str, value: str) -> None:
        if supported(flag):
            cmd.append(f"{flag}={value}")
        else:
            _skip(flag)

    return supported, use, use_eq


def copilot_effort(cfg: dict) -> str:
    """The effective --reasoning-effort level for agent=copilot ("" when there is none).

    The copilot block's `effort` wins; otherwise the Pi-style `thinking` level maps
    onto it: `off` -> `none`, every other level to itself.
    """
    effort = str(cfg.get("copilot_effort", "") or "").strip()
    if effort:
        return effort
    thinking = str(cfg.get("thinking", "") or "").strip()
    if thinking == "off":
        return "none"
    if thinking in VALID_COPILOT_EFFORT:
        return thinking
    return ""


def copilot_shell_tool() -> str:
    """Copilot's built-in shell tool name: powershell on Windows, bash elsewhere."""
    return "powershell" if os.name == "nt" else "bash"


def _copilot_stream_flags(supported, use, cfg: dict) -> None:
    """--output-format json (JSONL events) when streaming; -s/--silent otherwise, so
    stdout carries only the final answer, exactly like Pi without --mode json."""
    if cfg["stream_output"]:
        use("--output-format", "json")
    elif supported("--silent"):
        use("-s")
    else:
        print("note: this Copilot CLI build does not support --silent, skipping it",
              file=sys.stderr)


def _copilot_allow_all(supported, use) -> None:
    """--allow-all (Claude's bypassPermissions equivalent), or the three flags it
    stands for when this build has no --allow-all."""
    if supported("--allow-all"):
        use("--allow-all")
    else:
        for flag in ("--allow-all-tools", "--allow-all-paths", "--allow-all-urls"):
            use(flag)


def _copilot_common_flags(supported, use, cfg: dict) -> None:
    """Flags every Copilot session gets: escape-free stderr, a binary that does not
    update itself mid-loop, the project trust decision, the model, the effort and the
    context window tier.

    Never --disable-builtin-mcps, --no-custom-instructions, --disable-mcp-server,
    --fleet, --autopilot, --share/--share-gist or Copilot's own --agent: the session
    keeps the user's default settings, login, MCP servers and AGENTS.md.
    """
    use("--no-color")
    use("--no-auto-update")
    # project_trust: approve -> --trust-folder (this one prompt-mode session only),
    # ignore/ask -> nothing (parity with Pi's --approve/--no-approve).
    if cfg["project_trust"] == "approve":
        use("--trust-folder")
    if cfg["copilot_model"]:
        use("--model", cfg["copilot_model"])
    effort = copilot_effort(cfg)
    if effort:
        use("--reasoning-effort", effort)
    if cfg["copilot_context"]:
        use("--context", cfg["copilot_context"])


def _copilot_prompt_arg(cmd: list[str], use, task: Task, rules_path: Path, prompt: str) -> None:
    """prompt_mode arg: --add-dir for the task file's and the harness's directories
    (read-only reviewers could not read them otherwise), then a single-line -p."""
    dirs = []
    for directory in (task.path.parent.resolve(), rules_path.parent.resolve()):
        if directory not in dirs:
            dirs.append(directory)
    for directory in dirs:
        use("--add-dir", str(directory))
    cmd.extend(["-p", prompt])


def build_copilot_command(task: Task, cfg: dict, attempt: int, prior_note: str = "") -> list[str]:
    """One GitHub Copilot CLI implement session: non-interactive, streaming, fresh.

    Every attempt is a new Copilot session: --resume, --continue, --connect and a
    reused --session-id are never passed (Copilot keeps the session in its own store,
    ~/.copilot/session-state/<id>/; the runner shows the id and never deletes it).
    Implement sessions run with --allow-all (Claude's bypassPermissions equivalent)
    and --no-ask-user - the prompt still forbids git commit/push. In stdin mode the
    prompt is piped without -p, which Copilot runs non-interactively and exits.
    """
    cmd = [cfg["copilot_bin"]]
    supported, use, use_eq = _copilot_flag_helpers(cfg, cmd)

    _copilot_stream_flags(supported, use, cfg)
    _copilot_allow_all(supported, use)
    use("--no-ask-user")
    _copilot_common_flags(supported, use, cfg)
    if cfg["copilot_tools"]:
        use_eq("--available-tools", cfg["copilot_tools"])
    if cfg["copilot_excluded_tools"]:
        use_eq("--excluded-tools", cfg["copilot_excluded_tools"])
    _add_repo_dirs(use, task)

    if cfg["prompt_mode"] == "arg":
        _copilot_prompt_arg(cmd, use, task, RULES_FILE,
                            copilot_compact_prompt(task, cfg, prior_note))
    # stdin mode: the inlined task file, rules.md and the rules block travel on stdin.
    return cmd


def build_stdin(task: Task, cfg: dict, prior_note: str = "") -> str | None:
    """Text piped to the agent's stdin (Pi prepends it to the first prompt;
    `claude -p` and a piped `copilot` read it as the whole prompt)."""
    if cfg["prompt_mode"] != "stdin":
        return None
    if cfg["agent"] == "claude":
        return claude_prompt_instructions(task, cfg, prior_note)
    if cfg["agent"] == "copilot":
        return copilot_prompt_instructions(task, cfg, prior_note)
    return prompt_instructions(task, cfg, prior_note)


def review_stage_name(stage: str) -> str:
    """"review:security" -> "security": the part that names the rules file and session."""
    return stage.split(":", 1)[-1]


def review_label(stage: str) -> str:
    """How a review stage is called in prompts and runner messages.

    Named stages keep their `review:<name>` label; the bare `review` stage is the code
    reviewer (its rules file is rules-review-code.md).
    """
    return GENERIC_REVIEW_RULES_NAME if stage == GENERIC_REVIEW_STAGE else stage


def review_log_segment(stage: str) -> str:
    """The session/log-name segment of a review stage: "<name>-" for named stages,
    "" for the bare `review` stage, whose id and log are <slug>-review-run<N> -
    collision-free against the implement and named-review rounds.

    The stage's colon is spelled out as "-" for named stages so the id stays a valid
    session/file name on every platform ("review-security", not "review:security").
    """
    return "" if stage == GENERIC_REVIEW_STAGE else f"{review_stage_name(stage)}-"


def changed_since(baseline: dict | None) -> list[str] | None:
    """Files changed since the task-start baseline (the test-presence check's machinery),
    across every project repo, shown as `<repo>/<path>` when the project has several.

    None when git is unavailable or no baseline was captured: the review prompt then
    says the changed-files list is unknown instead of pretending it is empty.
    """
    if baseline is None:
        return None
    changed: list[str] = []
    known = False
    for name in REPOS:
        paths = repo_changed_since(name, baseline)
        if paths is None:
            continue
        known = True
        changed += [repo_label(name, path) for path in paths]
    return changed if known else None


def build_review_prompt(task: Task, cfg: dict, stage: str, changed: list[str] | None) -> str:
    """Instruction block for one review session; travels on stdin like the implement prompt."""
    rules = display_path(review_rules_file(stage))
    parts = [
        f"Task file: {task_reference(task)}",
        f"Review rules file (already loaded by Pi): {rules}",
        "",
    ]
    parts += _review_instructions_tail(stage, changed, rules, task, cfg)
    return "\n".join(parts)


def claude_review_prompt(task: Task, cfg: dict, stage: str, changed: list[str] | None) -> str:
    """Review prompt for agent=claude: the task file inlined (no @path expansion),
    the stage's rules file named, the same changed-files list and verdict protocol."""
    rules = display_path(review_rules_file(stage))
    parts = [
        f"Task file: {display_path(task.path)}",
        "The task file is inlined below (Claude does not expand @path references):",
        "",
        claude_task_text(task),
        "",
        "---",
        "",
        f"Review rules file (already loaded by Claude): {rules}",
        "",
    ]
    parts += _review_instructions_tail(stage, changed, rules, task, cfg)
    return "\n".join(parts)


def _review_instructions_tail(stage: str, changed: list[str] | None, rules: str,
                             task: Task | None = None, cfg: dict | None = None) -> list[str]:
    """The reviewer-instructions block both agents' review prompts share (a multi-repo
    project adds the Repositories block in front of it)."""
    parts = (repositories_block(task, cfg, review=True)
             if MULTI_REPO and task is not None and cfg is not None else [])
    parts += [
        f"You are the {review_label(stage)} reviewer for this task. Review ONLY this task's",
        "diff - the changed-files list below - not the rest of the repository, and not the",
        "implementer's process. The implement session's rules are its own contract; yours",
        f"are in {rules}.",
        "",
        "Changed files (working tree vs the task-start baseline):",
    ]
    if changed is None:
        parts.append("- (unknown: git is unavailable, so the changed-files list could not be"
                     " computed; review the task and the working tree as best you can)")
    elif not changed:
        parts.append("- (none recorded)")
    else:
        parts.extend(f"- {path}" for path in changed)
    parts += [
        "",
        "End your reply with a verdict line that is exactly one of:",
        "REVIEW: PASS",
        "REVIEW: FAIL",
        "On FAIL, list the findings as bullets, each with file:line and a concrete",
        "suggestion: - file:line - severity (high/med/low) - issue - concrete fix",
        "A missing or unparseable verdict counts as FAIL.",
    ]
    return parts


def compact_review_prompt(task: Task, cfg: dict, stage: str, changed: list[str] | None) -> str:
    """Single-line review prompt for prompt_mode='arg' (never multi-line)."""
    rules = display_path(review_rules_file(stage))
    files = "none recorded" if not changed else ", ".join(changed[:12])
    text = (
        f"{task_reference(task)} You are the {review_label(stage)} reviewer: review only this"
        f" task's diff ({files}), follow {rules}, and end your reply with a verdict line exactly"
        " REVIEW: PASS or REVIEW: FAIL (on FAIL, list findings as - file:line bullets with"
        " a concrete fix)."
    )
    text += compact_repos_hint(task, review=True)
    return text


def claude_compact_review_prompt(task: Task, cfg: dict, stage: str,
                                 changed: list[str] | None) -> str:
    """Single-line review prompt for prompt_mode='arg' with agent=claude (never multi-line)."""
    rules = display_path(review_rules_file(stage))
    files = "none recorded" if not changed else ", ".join(changed[:12])
    text = (
        f"Read the task file at {display_path(task.path)}. You are the {review_label(stage)}"
        f" reviewer: review only this task's diff ({files}), follow {rules}, and end your reply"
        " with a verdict line exactly REVIEW: PASS or REVIEW: FAIL (on FAIL, list findings"
        " as - file:line bullets with a concrete fix)."
    )
    text += compact_repos_hint(task, review=True)
    return text


def copilot_review_prompt(task: Task, cfg: dict, stage: str, changed: list[str] | None) -> str:
    """Review prompt for agent=copilot: the task file and the stage's rules file
    inlined (no @path expansion, no system-prompt flag), the same changed-files list
    and verdict protocol."""
    rules_path = review_rules_file(stage)
    parts = _copilot_inlined_header(task, rules_path, "Review rules file")
    parts += _review_instructions_tail(stage, changed, display_path(rules_path), task, cfg)
    return "\n".join(parts)


def copilot_compact_review_prompt(task: Task, cfg: dict, stage: str,
                                  changed: list[str] | None) -> str:
    """Single-line review prompt for prompt_mode='arg' with agent=copilot (never multi-line)."""
    files = "none recorded" if not changed else ", ".join(changed[:12])
    text = (
        f"Read the task file at {task.path.resolve().as_posix()} and the review rules file "
        f"at {review_rules_file(stage).resolve().as_posix()} first. You are the "
        f"{review_label(stage)} reviewer: review only this task's diff ({files}), follow "
        "those rules, and end your reply with a verdict line exactly REVIEW: PASS or "
        "REVIEW: FAIL (on FAIL, list findings as - file:line bullets with a concrete fix)."
    )
    text += compact_repos_hint(task, review=True)
    return text


def build_review_command(task: Task, cfg: dict, stage: str, attempt: int,
                         changed: list[str] | None) -> list[str]:
    """One review session command for the active agent (default: Pi)."""
    if cfg["agent"] == "claude":
        return build_claude_review_command(task, cfg, stage, attempt, changed)
    if cfg["agent"] == "copilot":
        return build_copilot_review_command(task, cfg, stage, attempt, changed)
    return build_pi_review_command(task, cfg, stage, attempt, changed)


def build_pi_review_command(task: Task, cfg: dict, stage: str, attempt: int,
                            changed: list[str] | None) -> list[str]:
    """One review session: fresh session ID, the stage's rules file, reviewer tools.

    Named stages keep the strict read-only allowlist. The bare `review` stage also gets
    bash appended (reviewer_tools + bash), so it can launch and interact with the app for
    UI testing; edit/write never join a reviewer allowlist, and the runner enforces the
    generic stage's read-only repo access with the working-tree snapshot in run_review().
    """
    cmd = [cfg["pi_bin"], "--print"]
    _, use = _pi_flag_helpers(cfg, cmd)

    if cfg["ephemeral_sessions"]:
        use("--no-session")
    else:
        # A new ID per review round; the stage's colon is spelled out as "-" so the ID
        # stays a valid session/file name on every platform ("review-security", not
        # "review:security"). The bare `review` stage has no stage segment at all
        # ("<slug>-review-run<N>"), distinct from the named reviews' ids.
        use("--session-id", f"{task.slug}-review-{review_log_segment(stage)}run{attempt}")
        use("--session-dir", str(SESSIONS_DIR))

    rules = review_rules_file(stage)
    if rules.exists():
        # Exactly how rules.md travels: --append-system-prompt with a display path
        # (absolute in the standard layout - the harness install lives outside the repo).
        use("--append-system-prompt", display_path(rules))
    else:
        print(f"note: review rules file {display_path(rules)} not found; running the review"
              " without it", file=sys.stderr)
    if cfg["model"]:
        use("--model", cfg["model"])
    if cfg["provider"]:
        use("--provider", cfg["provider"])
    if cfg["thinking"]:
        use("--thinking", cfg["thinking"])
    # Reviewers never get the implementer's tools: the allowlist is reviewer_tools
    # (read-only by default), whatever `tools` is set to for implement sessions. The
    # generic `review` stage additionally gets bash so it can run the app for UI
    # testing; edit/write stay off every reviewer allowlist.
    if stage == GENERIC_REVIEW_STAGE:
        use("--tools", _with_extra_tool(cfg["reviewer_tools"], "bash"))
    else:
        use("--tools", cfg["reviewer_tools"])
    # The modulator review role (default "review": changed-file brief, review
    # completion tools) - for every review stage, the generic one and the named
    # ones alike. Skipped with a note like every Pi flag when the extension is
    # not installed.
    if cfg["modulator_review_role"]:
        use("--modulator-role", cfg["modulator_review_role"])
    if cfg["offline"]:
        use("--offline")
    if cfg["project_trust"] == "approve":
        use("--approve")
    elif cfg["project_trust"] == "ignore":
        use("--no-approve")
    if cfg["stream_output"]:
        use("--mode", "json")

    cmd.append(
        task_reference(task) if cfg["prompt_mode"] == "stdin"
        else compact_review_prompt(task, cfg, stage, changed)
    )
    return cmd


def build_claude_review_command(task: Task, cfg: dict, stage: str, attempt: int,
                                changed: list[str] | None) -> list[str]:
    """One Claude Code review session: fresh (never persisted), reviewer tools.

    Named stages keep the strict read-only allowlist and no bypass: reviewers never get
    the implementer's tools - the --tools allowlist is claude_reviewer_tools (read-only
    by default - Read, Grep, Glob, LS), whatever `claude_tools` is set to for implement
    sessions, so Edit, Write, NotebookEdit, Bash and every other mutating or
    code-executing tool is withheld. There is no --permission-mode bypassPermissions
    there either: in headless mode anything that would prompt is denied, so even an
    overridden allowlist cannot write or execute code.

    The bare `review` stage (generic code review) is different: it may execute, so it
    can launch and interact with the app for UI testing. Bash joins the read-only
    allowlist (Edit/Write/NotebookEdit stay off it), and the headless permission
    handling that lets execution proceed is the implement session's: bypassPermissions
    needs no companion flag on the verified build (Claude Code 2.1.358), and
    --allow-dangerously-skip-permissions is passed as well when the build knows it, so
    builds that gate bypassing still run. Any repo-file change such a session causes is
    caught runner-side by the working-tree snapshot in run_review().
    """
    cmd = [cfg["claude_bin"], "--print"]
    _, use = _claude_flag_helpers(cfg, cmd)

    _claude_stream_flags(use, cfg)
    _add_repo_dirs(use, task)
    use("--no-session-persistence")
    if stage == GENERIC_REVIEW_STAGE:
        use("--tools", _with_extra_tool(cfg["claude_reviewer_tools"], "Bash"))
        use("--permission-mode", "bypassPermissions")
        if "--allow-dangerously-skip-permissions" in (cfg.get("claude_help") or ""):
            use("--allow-dangerously-skip-permissions")
    else:
        use("--tools", cfg["claude_reviewer_tools"])
    _claude_append_rules(use, cfg, review_rules_file(stage), "review rules file")
    if claude_model(cfg):
        use("--model", claude_model(cfg))
    effort = claude_effort(cfg)
    if effort:
        use("--effort", effort)
    elif str(cfg.get("thinking", "") or "").strip():
        print(f"note: thinking level {cfg['thinking']!r} has no Claude --effort"
              " equivalent; skipping it", file=sys.stderr)

    if cfg["prompt_mode"] == "arg":
        cmd.append(claude_compact_review_prompt(task, cfg, stage, changed))
    # stdin mode: `claude -p` reads its whole stdin as the prompt (the inlined
    # task file, the changed-files list and the verdict protocol), so nothing is
    # appended - the review prompt is never passed as argv.
    return cmd


def build_copilot_review_command(task: Task, cfg: dict, stage: str, attempt: int,
                                 changed: list[str] | None) -> list[str]:
    """One GitHub Copilot CLI review session: a new session, reviewer tools.

    Named review:<name> stages see only --available-tools=<copilot_reviewer_tools>
    (view,grep,glob by default) and get NO --allow-all: in non-interactive mode every
    tool request that would prompt is denied, so even an overridden allowlist cannot
    write or execute.

    The bare `review` stage (generic code review) may execute, so it can launch and
    interact with the app for UI testing: the shell tool (bash, powershell on Windows)
    joins the read-only allowlist - create/edit stay off it - and it runs with the
    implement session's --allow-all, mirroring Claude's generic-review bypass. Any
    repo-file change it causes is caught by the working-tree snapshot in run_review().
    """
    cmd = [cfg["copilot_bin"]]
    supported, use, use_eq = _copilot_flag_helpers(cfg, cmd)

    _copilot_stream_flags(supported, use, cfg)
    if stage == GENERIC_REVIEW_STAGE:
        use_eq("--available-tools",
               _with_extra_tool(cfg["copilot_reviewer_tools"], copilot_shell_tool()))
        _copilot_allow_all(supported, use)
    else:
        use_eq("--available-tools", cfg["copilot_reviewer_tools"])
    use("--no-ask-user")
    _copilot_common_flags(supported, use, cfg)
    _add_repo_dirs(use, task)

    if cfg["prompt_mode"] == "arg":
        _copilot_prompt_arg(cmd, use, task, review_rules_file(stage),
                            copilot_compact_review_prompt(task, cfg, stage, changed))
    # stdin mode: the inlined task file, review rules, changed-files list and the
    # verdict protocol travel on stdin - the review prompt is never passed as argv.
    return cmd


def build_review_stdin(task: Task, cfg: dict, stage: str, changed: list[str] | None) -> str | None:
    """Review instructions piped to the review session (None in prompt_mode='arg')."""
    if cfg["prompt_mode"] != "stdin":
        return None
    if cfg["agent"] == "claude":
        return claude_review_prompt(task, cfg, stage, changed)
    if cfg["agent"] == "copilot":
        return copilot_review_prompt(task, cfg, stage, changed)
    return build_review_prompt(task, cfg, stage, changed)


# --------------------------------------------------------------------------- live output


def _one_line(value, limit: int) -> str:
    """Render a tool argument/result as a short, single-line string."""
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            text = str(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + " ..."


def _content_text(content) -> str:
    """Extract plain text from a Pi message/tool result content value."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return _content_text(content.get("content", ""))
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "\n".join(parts)
    return ""


class LiveView:
    """Render Pi's session-event stream as human-readable console output.

    Deltas are written as they arrive, so the run is followable live: thinking text,
    answer text, every tool call with its arguments, and every tool result.

    Each kind of action gets its own colour (PALETTE) on the console, while the transcript
    kept for logs/ stays free of escape codes so a log is still plain text.
    """

    def __init__(self, thinking: bool = True, raw: bool = False, color: bool = False,
                 agent: str = "") -> None:
        self.tag = f"[{agent}]" if agent else tag()
        self.thinking = thinking
        self.raw = raw
        self.color = color
        self.open_prefix: str | None = None  # a block currently written inline
        self.open_key = ""  # which colour the open block was started with
        self.assistant_text: list[str] = []  # authoritative text, for the STATUS line
        self.transcript: list[str] = []  # same view as text, for the per-attempt log
        self.segment = ""
        self.turn = 0

    def colored(self, text: str, key: str) -> str:
        """Wrap text in its action colour; the console only, never in the transcript."""
        code = PALETTE.get(key, "") if self.color else ""
        return f"{code}{text}{RESET}" if code else text

    def _close(self) -> None:
        if self.open_prefix is not None:
            # End the colour before the newline so it cannot bleed into the next block.
            sys.stdout.write((RESET if self.color and PALETTE.get(self.open_key) else "") + "\n")
            sys.stdout.flush()
            if self.segment:
                self.transcript.append(f"{self.open_prefix}{self.segment}")
            self.open_prefix = None
            self.open_key = ""
            self.segment = ""

    def line(self, text: str, key: str = "pi") -> None:
        self._close()
        sys.stdout.write(self.colored(f"{self.tag} {text}", key) + "\n")
        sys.stdout.flush()
        self.transcript.append(f"{self.tag} {text}")

    def start(self, prefix: str, key: str = "") -> None:
        self._close()
        # The colour is switched on here and switched off in _close(), so everything the
        # model streams into this block (thinking text, answer text) keeps the block colour.
        code = PALETTE.get(key, "") if self.color else ""
        sys.stdout.write(code + prefix)
        sys.stdout.flush()
        self.open_prefix = prefix
        self.open_key = key
        self.segment = ""

    def ensure(self, prefix: str, key: str = "") -> None:
        """Open the block prefix only when there is actually content to show."""
        if self.open_prefix == prefix:
            return
        self.start(prefix, key)

    def write(self, text: str) -> None:
        if text:
            sys.stdout.write(text)
            sys.stdout.flush()
            self.segment += text

    def plain(self, text: str, key: str = "tool_result") -> None:
        """Standalone (non-streamed) output line, e.g. a finished tool result."""
        if not text:
            return
        self._close()
        body = text[:-1] if text.endswith("\n") else text
        sys.stdout.write(self.colored(body, key) + "\n")
        sys.stdout.flush()
        self.transcript.append(body)

    def echo(self, text: str, key: str = "assistant") -> None:
        """A raw (non-JSONL) stdout line from an older Pi: colour it, leave the transcript
        alone because the raw stdout is written to the log separately."""
        self._close()
        sys.stdout.write(self.colored(text, key) + "\n")
        sys.stdout.flush()

    def event(self, obj: dict) -> None:
        kind = obj.get("type")
        if self.raw:
            self.line(json.dumps(obj, ensure_ascii=False), "pi")
        elif kind == "session":
            self.line(f"session {obj.get('id', '?')} ({obj.get('cwd', '?')})", "pi")

        if kind == "agent_start":
            self.line("agent start", "pi")
        elif kind == "agent_end":
            # Safety net: if no message_end carried the text, recover it from the run.
            for message in obj.get("messages") or []:
                if isinstance(message, dict) and message.get("role") == "assistant":
                    text = _content_text(message.get("content"))
                    if text:
                        self.assistant_text.append(text)
                if isinstance(message, dict) and message.get("errorMessage"):
                    self.line(f"assistant error: {message['errorMessage']}", "error")
            self.line(f"agent end (will_retry={bool(obj.get('willRetry'))})", "pi")
        elif kind == "agent_settled":
            self.line("agent settled" if not obj.get("aborted") else "agent aborted", "pi")
        elif kind == "turn_start":
            self.turn += 1
            self.line(f"--- turn {self.turn} ---", "header")
        elif kind == "turn_end":
            self._close()
        elif kind == "tool_execution_start":
            self.plain(
                f"[tool {obj.get('toolName', '?')}] {_one_line(obj.get('args'), TOOL_ARG_CHARS)}",
                "tool",
            )
        elif kind == "tool_execution_update":
            self.plain(f"    {_one_line(obj.get('partialResult'), 400)}", "tool_result")
        elif kind == "tool_execution_end":
            flag = "error" if obj.get("isError") else "ok"
            ms = obj.get("durationMs")
            timing = f" {ms}ms" if isinstance(ms, (int, float)) else ""
            self.plain(
                f"    -> {obj.get('toolName', '?')} {flag}{timing}: "
                f"{_one_line(_content_text(obj.get('result')), TOOL_RESULT_CHARS)}",
                "error" if obj.get("isError") else "tool_result",
            )
        elif kind == "message_start":
            message = obj.get("message") or {}
            if message.get("role") == "assistant":
                # No prefix yet: it is printed with the first thinking/text delta, so a
                # tool-only message does not produce a bare label line.
                pass
        elif kind == "message_end":
            message = obj.get("message") or {}
            if message.get("role") == "assistant":
                text = _content_text(message.get("content"))
                if text:
                    self.assistant_text.append(text)
                self._close()
            self._close()
        elif kind == "message_update":
            self._assistant_event(obj.get("assistantMessageEvent") or {})
        elif kind == "compaction_start":
            self.line(f"compaction start ({obj.get('reason', '?')})", "pi")
        elif kind == "compaction_end":
            self.line(f"compaction end ({obj.get('reason', '?')})", "pi")
        elif kind == "auto_retry_start":
            self.line(
                f"retry {obj.get('attempt', '?')}/{obj.get('maxAttempts', '?')} in "
                f"{obj.get('delayMs', '?')}ms: {obj.get('errorMessage', '')}",
                "error",
            )
        elif kind == "auto_retry_end":
            self.line(f"retry {'ok' if obj.get('success') else 'failed'}",
                      "ok" if obj.get("success") else "error")
        elif kind == "thinking_level_changed":
            self.line(f"thinking level -> {obj.get('level', '?')}", "pi")
        elif kind == "session_info_changed":
            self.line(f"session name: {obj.get('name') or '(cleared)'}", "pi")

    def _assistant_event(self, ev: dict) -> None:
        """Stream one assistant content block (thinking, text) token by token."""
        kind = ev.get("type")
        if kind == "thinking_delta" and self.thinking:
            self.ensure("[thinking] ", "thinking")
            self.write(ev.get("delta", ""))
            return
        if kind == "text_delta":
            self.ensure("[assistant] ", "assistant")
            self.write(ev.get("delta", ""))
            return
        if kind in ("thinking_end", "text_end"):
            if kind == "thinking_end" and not self.thinking:
                return
            # Authoritative content; only re-print when nothing was streamed live.
            content = ev.get("content", "")
            if self.open_prefix is None and content:
                self.ensure(
                    "[thinking] " if kind == "thinking_end" else "[assistant] ",
                    "thinking" if kind == "thinking_end" else "assistant",
                )
                self.write(content)
            self._close()
            return
        if kind == "toolcall_start":
            self.line(f"tool call: {ev.get('toolName', '?')}", "tool")
        elif kind == "error":
            self.line(f"stream error ({ev.get('reason', '?')}): {ev.get('error', '')}", "error")


class ClaudeEventMapper:
    """Maps Claude Code's stream-json events onto the LiveView.

    Claude's headless stream is plain JSONL without colours (colour exists only in
    the interactive TUI), so every console colour keeps coming from the runner's
    palette: the mapper renders Claude's events into the same segments the Pi
    events produce - thinking, assistant text, tool calls with their arguments,
    tool results, runner notes - reusing LiveView's primitives, so the transcript,
    the logs/ files and the STATUS/REVIEW parsing behave exactly as with Pi.

    It also reports the boundary state the shared timeout/max_turns loop needs:
    one Claude turn is one assistant message, and a tool call is open from its
    tool_use block until its tool_result arrives.
    """

    def __init__(self, view: "LiveView", thinking: bool = True) -> None:
        self.view = view
        self.thinking = thinking
        self.tool_names: dict[str, str] = {}  # tool_use id -> tool name
        self.open_tools: set[str] = set()     # ids still awaiting their tool_result
        self.streamed_text = False            # text/thinking deltas seen for this message
        self.streamed_thinking = False

    def feed(self, obj: dict) -> dict:
        """Render one stream event; returns the run loop's boundary signals.

        {"turn": counts as a turn, "in_tool": the new tool-open state or None to
        keep the current one, "boundary": check the timeout/max_turns boundary now}.
        """
        view = self.view
        if view.raw:
            view.line(json.dumps(obj, ensure_ascii=False), "pi")
        kind = obj.get("type")
        if kind == "system":
            if obj.get("subtype") == "init":
                view.line(f"session {obj.get('session_id', '?')} ({obj.get('cwd', '?')})", "pi")
            # "status" and friends are noise for the live view; skip them.
        elif kind == "stream_event":
            self._stream_event(obj.get("event") or {})
        elif kind == "assistant":
            return self._assistant(obj)
        elif kind == "user":
            return self._user(obj)
        elif kind == "result":
            self._result(obj)
        # rate_limit_event and unknown types carry nothing the view needs.
        return {}

    def _stream_event(self, ev: dict) -> None:
        """Raw API deltas (--include-partial-messages): token-level streaming."""
        if ev.get("type") != "content_block_delta":
            return
        delta = ev.get("delta") or {}
        kind = delta.get("type")
        if kind == "text_delta":
            self.view.ensure("[assistant] ", "assistant")
            self.view.write(delta.get("text", ""))
            self.streamed_text = True
        elif kind == "thinking_delta":
            # Hidden when stream_thinking/--no-thinking is off, exactly like Pi's.
            if self.thinking:
                self.view.ensure("[thinking] ", "thinking")
                self.view.write(delta.get("thinking", ""))
            self.streamed_thinking = True
        # input_json_delta streams tool arguments token by token; the complete
        # call is printed from the assistant message, like Pi's tool_execution_start.

    def _assistant(self, obj: dict) -> dict:
        """One complete assistant message: its text/thinking/tool_use blocks.

        The deltas have usually already streamed this message's text live; the
        authoritative blocks are only re-printed when nothing was streamed (no
        partial messages), like Pi's text_end/thinking_end fallback. The message's
        text is appended to assistant_text for the STATUS/REVIEW parsing, like
        Pi's message_end, and one assistant message counts as one turn.
        """
        view = self.view
        blocks = (obj.get("message") or {}).get("content")
        if not isinstance(blocks, list):
            blocks = []
        texts: list[str] = []
        for block in blocks:
            if not isinstance(block, dict):
                continue
            kind = block.get("type")
            if kind == "text":
                text = block.get("text", "")
                texts.append(text)
                if text and not self.streamed_text:
                    view.ensure("[assistant] ", "assistant")
                    view.write(text)
                self.streamed_text = True
            elif kind == "thinking":
                if self.thinking and not self.streamed_thinking:
                    view.ensure("[thinking] ", "thinking")
                    view.write(block.get("thinking", ""))
                self.streamed_thinking = True
            elif kind == "tool_use":
                name = str(block.get("name") or "?")
                tool_id = str(block.get("id") or "")
                if tool_id:
                    self.tool_names[tool_id] = name
                    self.open_tools.add(tool_id)
                # plain() closes any streamed block first, like Pi's tool line.
                view.plain(f"[tool {name}] {_one_line(block.get('input'), TOOL_ARG_CHARS)}",
                           "tool")
        view._close()
        joined = "\n".join(text for text in texts if text)
        if joined:
            view.assistant_text.append(joined)
        self.streamed_text = False
        self.streamed_thinking = False
        return {"turn": True, "in_tool": bool(self.open_tools), "boundary": True}

    def _user(self, obj: dict) -> dict:
        """Tool results: close the matching tool calls, print like Pi's tool_execution_end."""
        view = self.view
        blocks = (obj.get("message") or {}).get("content")
        if not isinstance(blocks, list):
            return {"in_tool": bool(self.open_tools), "boundary": True}
        for block in blocks:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            tool_id = str(block.get("tool_use_id") or "")
            name = self.tool_names.get(tool_id, "?")
            self.open_tools.discard(tool_id)
            is_error = bool(block.get("is_error"))
            text = _content_text(block.get("content"))
            view.plain(
                f"    -> {name} {'error' if is_error else 'ok'}:"
                f" {_one_line(text, TOOL_RESULT_CHARS)}",
                "error" if is_error else "tool_result",
            )
        return {"in_tool": bool(self.open_tools), "boundary": True}

    def _result(self, obj: dict) -> None:
        """The final result event: capture its text for the STATUS/REVIEW parsing
        (the assistant messages usually already carry it) and note the outcome."""
        view = self.view
        text = str(obj.get("result") or "")
        if text and (not view.assistant_text
                     or view.assistant_text[-1].strip() != text.strip()):
            view.assistant_text.append(text)
        subtype = str(obj.get("subtype") or "")
        turns = obj.get("num_turns")
        note = f"result: {subtype}" if subtype else "result"
        if isinstance(turns, int):
            note += f" ({turns} turns)"
        view.line(note, "error" if obj.get("is_error") else "ok")


class CopilotEventMapper:
    """Maps GitHub Copilot CLI's `--output-format json` events onto the LiveView.

    Copilot's JSONL stream carries no colour, so every console colour keeps coming
    from the runner's palette: the mapper renders the events into the same segments
    the Pi and Claude events produce - thinking, assistant text, tool calls with their
    arguments, tool results, turn boundaries and runner notes - reusing LiveView's
    primitives, so the transcript, the logs/ files and the STATUS/REVIEW parsing
    behave exactly as for the other agents.

    Every event is {type, id, timestamp, parentId, data, [ephemeral]}. The deltas
    (assistant.message_delta, assistant.reasoning_delta) are ephemeral on the verified
    build (1.0.129) and are rendered; every other ephemeral or housekeeping event
    (session.mcp_*, session.skills_loaded, session.tools_updated, model.call_*,
    instruction.update, session.usage_checkpoint, assistant.idle, ...) and every
    unknown type is ignored - except under --raw, which dumps every event.

    A full assistant.message / assistant.reasoning is only rendered when no deltas
    were seen for its messageId / reasoningId (streaming off), so text never shows
    twice. The final answer for STATUS/REVIEW parsing is the content of the last
    assistant.message with non-empty content (the closing `result` event carries no
    text), falling back to the last streamed message's accumulated deltas.

    It also reports the boundary state the shared timeout/max_turns loop needs: one
    top-level assistant.turn_start is one turn, a tool is open from
    tool.execution_start until its tool.execution_complete, and both
    tool.execution_complete and assistant.turn_end are safe kill boundaries.
    """

    def __init__(self, view: "LiveView", thinking: bool = True) -> None:
        self.view = view
        self.thinking = thinking
        self.tool_names: dict[str, str] = {}   # toolCallId -> tool name
        self.open_tools: set[str] = set()      # ids still awaiting tool.execution_complete
        self.delta_messages: set[str] = set()  # messageIds that streamed deltas
        self.delta_reasoning: set[str] = set()  # reasoningIds that streamed deltas
        self.delta_text: dict[str, list[str]] = {}  # messageId -> its streamed deltas
        self.last_delta_id: str | None = None
        self.last_message = ""                 # last non-empty assistant.message content

    def final_text(self) -> str:
        """The session's final answer, for the STATUS/REVIEW parsers."""
        if self.last_message.strip():
            return self.last_message
        if self.last_delta_id is not None:
            return "".join(self.delta_text.get(self.last_delta_id, []))
        return ""

    @staticmethod
    def _subagent(obj: dict, data: dict) -> bool:
        """Does this event belong to a subagent (the `task` tool) rather than the main
        agent? Defensive: the verified build's main-agent turn_start carries only
        turnId/interactionId/agentMode; an agent/parent-tool marker means a subagent."""
        for source in (data, obj):
            for key in ("parentToolCallId", "agentId", "agentName"):
                if source.get(key):
                    return True
        return False

    def feed(self, obj: dict) -> dict:
        """Render one event; returns the run loop's boundary signals (see
        ClaudeEventMapper.feed): {"turn", "in_tool", "boundary"}."""
        view = self.view
        if view.raw:
            view.line(json.dumps(obj, ensure_ascii=False), "pi")
        kind = obj.get("type")
        data = obj.get("data")
        if not isinstance(data, dict):
            data = {}
        if kind == "session.start":
            context = data.get("context") if isinstance(data.get("context"), dict) else {}
            view.line(f"session {data.get('sessionId', '?')} (model "
                      f"{data.get('selectedModel') or 'default'}, copilot "
                      f"{data.get('copilotVersion', '?')}, {context.get('cwd', '?')})", "pi")
        elif kind == "session.warning":
            view.line(f"warning ({data.get('warningType', '?')}): "
                      f"{data.get('message', '')}", "warning")
        elif kind == "assistant.turn_start":
            if self._subagent(obj, data):
                return {}
            view.turn += 1
            view.line(f"--- turn {view.turn} ---", "header")
            return {"turn": True}
        elif kind == "assistant.turn_end":
            view._close()
            return {"in_tool": bool(self.open_tools), "boundary": True}
        elif kind == "assistant.reasoning_delta":
            self.delta_reasoning.add(str(data.get("reasoningId", "")))
            # Hidden when stream_thinking/--no-thinking is off, exactly like Pi's.
            if self.thinking:
                view.ensure("[thinking] ", "thinking")
                view.write(str(data.get("deltaContent", "") or ""))
        elif kind == "assistant.reasoning":
            content = str(data.get("content", "") or "")
            if (self.thinking and content
                    and str(data.get("reasoningId", "")) not in self.delta_reasoning):
                view.ensure("[thinking] ", "thinking")
                view.write(content)
            if view.open_prefix == "[thinking] ":
                view._close()
        elif kind == "assistant.message_delta":
            message_id = str(data.get("messageId", ""))
            delta = str(data.get("deltaContent", "") or "")
            self.delta_messages.add(message_id)
            self.delta_text.setdefault(message_id, []).append(delta)
            self.last_delta_id = message_id
            view.ensure("[assistant] ", "assistant")
            view.write(delta)
        elif kind == "assistant.message":
            content = str(data.get("content", "") or "")
            if content and str(data.get("messageId", "")) not in self.delta_messages:
                view.ensure("[assistant] ", "assistant")
                view.write(content)
            if view.open_prefix == "[assistant] ":
                view._close()
            if content.strip():
                self.last_message = content
            # toolRequests are rendered from tool.execution_start (with the arguments
            # the tool actually ran with), like Pi's tool_execution_start.
        elif kind == "tool.execution_start":
            tool_id = str(data.get("toolCallId", ""))
            name = str(data.get("toolName") or "?")
            if tool_id:
                self.tool_names[tool_id] = name
                self.open_tools.add(tool_id)
            view.plain(f"[tool {name}] {_one_line(data.get('arguments'), TOOL_ARG_CHARS)}",
                       "tool")
            return {"in_tool": bool(self.open_tools)}
        elif kind == "tool.execution_complete":
            tool_id = str(data.get("toolCallId", ""))
            name = self.tool_names.get(tool_id) or str(data.get("toolName") or "?")
            self.open_tools.discard(tool_id)
            failed = data.get("success") is False
            text = _content_text(data.get("result"))
            if failed and not text:
                error = data.get("error")
                text = (str(error.get("message", "")) if isinstance(error, dict)
                        else str(error or ""))
            view.plain(
                f"    -> {name} {'error' if failed else 'ok'}:"
                f" {_one_line(text, TOOL_RESULT_CHARS)}",
                "error" if failed else "tool_result",
            )
            return {"in_tool": bool(self.open_tools), "boundary": True}
        elif kind == "result":
            # Diagnostic only: the process exit code stays authoritative.
            code = obj.get("exitCode")
            usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
            note = f"result: exitCode {code if code is not None else '?'}"
            premium = usage.get("premiumRequests")
            if isinstance(premium, (int, float)):
                note += f" ({premium} premium requests)"
            view.line(note, "ok" if code == 0 else "error")
        # Housekeeping, the other ephemeral events and unknown types: nothing to show.
        return {}


def _terminate(proc: subprocess.Popen) -> None:
    """Kill the run and, on Windows, the whole pi.cmd -> node child tree."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=30,
            )
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def _pump(pipe, sink: queue.Queue, name: str) -> None:
    """Reader thread: push every line (as bytes) so stdout is never left unconsumed."""
    try:
        for chunk in iter(pipe.readline, b""):
            sink.put((name, chunk))
    except (OSError, ValueError):
        pass
    finally:
        sink.put((name, None))
        try:
            pipe.close()
        except OSError:
            pass


def stream_agent_process(proc: subprocess.Popen, cfg: dict,
                         agent: str = "pi") -> tuple[str, str, str, str, bool, bool, int]:
    """Drain the agent while it runs, live-printing the model's work.

    Shared by every backend: Pi's --mode json events go straight to LiveView,
    Claude's stream-json events go through ClaudeEventMapper and Copilot's
    --output-format json events through CopilotEventMapper, which render them into
    the same segments. The timeout is tool-boundary-aware in JSON/streaming
    mode: when the wall-clock deadline fires while a tool call is in progress, the
    process is only killed once that tool finishes (or after timeout_grace_seconds,
    whichever comes first). max_turns is enforced the same way for all: Pi counts
    its turn_start events, Claude one assistant message per turn, Copilot its
    top-level assistant.turn_start events, and all kill at a safe tool/turn boundary. stdout is read continuously on purpose: a stalled
    reader can block the agent.

    Returns (raw stdout text, raw stderr text, assistant text, transcript, timed_out,
    json_mode, turn_count).
    """
    view = LiveView(
        thinking=cfg["stream_thinking"],
        raw=cfg["stream_raw"],
        color=cfg["use_color"],
        agent=agent,
    )
    if agent == "claude":
        mapper = ClaudeEventMapper(view, thinking=cfg["stream_thinking"])
    elif agent == "copilot":
        mapper = CopilotEventMapper(view, thinking=cfg["stream_thinking"])
    else:
        mapper = None
    json_mode = False
    sink: queue.Queue = queue.Queue()
    threads = [
        threading.Thread(target=_pump, args=(proc.stdout, sink, "out"), daemon=True),
        threading.Thread(target=_pump, args=(proc.stderr, sink, "err"), daemon=True),
    ]
    for t in threads:
        t.start()

    out_lines: list[str] = []
    err_lines: list[str] = []
    timed_out = False
    in_tool = False           # True while a tool_execution_start/end pair is open
    turn_count = 0            # number of turn_start events seen
    soft_timed_out = False    # deadline passed; waiting for the in-progress tool to finish
    max_turns = cfg.get("max_turns", 0)
    deadline = time.monotonic() + cfg["timeout_seconds"]
    grace = cfg.get("timeout_grace_seconds", 120)
    hard_deadline = deadline + grace
    closed = 0

    def _at_boundary() -> None:
        """Kill the process when we are at a safe tool boundary (not mid-tool-call)."""
        nonlocal timed_out
        if in_tool:
            return
        if soft_timed_out or (max_turns and turn_count >= max_turns):
            timed_out = True
            _terminate(proc)

    while closed < 2:
        try:
            name, chunk = sink.get(timeout=1.0)
        except queue.Empty:
            now = time.monotonic()
            if not soft_timed_out and now > deadline:
                soft_timed_out = True
                if cfg["stream_output"] and in_tool:
                    view.line(
                        f"soft timeout: {cfg['timeout_seconds']}s deadline passed while a tool "
                        f"is running; waiting up to {grace}s for it to finish",
                        "warning",
                    )
                _at_boundary()
            elif soft_timed_out and now > hard_deadline:
                timed_out = True
                _terminate(proc)
            continue
        if chunk is None:
            closed += 1
            continue
        text = chunk.decode("utf-8", "replace").rstrip("\r\n")
        if name == "err":
            err_lines.append(text)
            if cfg["stream_output"] and text.strip():
                view.line(f"stderr: {text}", "warning")
            continue

        out_lines.append(text)
        if not cfg["stream_output"]:
            continue
        if not text.strip():
            continue
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            # Not JSONL (older Pi, or a plain-text run): echo it as it comes.
            view.echo(text, "assistant")
            continue
        if isinstance(obj, dict):
            json_mode = True
            if mapper is not None:
                signals = mapper.feed(obj)
                if signals.get("turn"):
                    turn_count += 1
                if signals.get("in_tool") is not None:
                    in_tool = signals["in_tool"]
                if signals.get("boundary"):
                    _at_boundary()
            else:
                kind = obj.get("type")
                if kind == "tool_execution_start":
                    in_tool = True
                elif kind == "tool_execution_end":
                    in_tool = False
                elif kind == "turn_start":
                    turn_count += 1
                view.event(obj)
                if kind in ("tool_execution_end", "turn_end"):
                    _at_boundary()
        else:
            view.echo(text, "assistant")

    view._close()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        _terminate(proc)

    # Copilot's final answer is the last non-empty assistant.message (its result
    # event carries no text); the other agents keep their accumulated assistant text.
    assistant = (mapper.final_text() if isinstance(mapper, CopilotEventMapper)
                 else "\n\n".join(view.assistant_text))
    return (
        "\n".join(out_lines),
        "\n".join(err_lines),
        assistant,
        "\n".join(view.transcript),
        timed_out,
        json_mode,
        turn_count,
    )


# --------------------------------------------------------------------------- harness verification


def matches_any(path: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def git_lines(repo: Path, *args: str) -> list[str] | None:
    """Output lines of a git command run in `repo`, or None when git cannot be used."""
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (FileNotFoundError, PermissionError, OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]


def changed_files(repo: Path) -> set[str] | None:
    """Working-tree changes vs HEAD plus untracked files in `repo` (POSIX-style paths).

    None when git is unavailable, which disables the mechanical test-presence check.
    """
    tracked = git_lines(repo, "diff", "--name-only", "HEAD")
    untracked = git_lines(repo, "ls-files", "--others", "--exclude-standard")
    if tracked is None and untracked is None:
        return None
    return set(tracked or []) | set(untracked or [])


def project_baseline() -> dict:
    """changed_files() of every project repo: {repo name: paths or None}."""
    return {name: changed_files(repo.path) for name, repo in REPOS.items()}


def repo_changed_since(name: str, baseline: dict | None) -> list[str] | None:
    """One repo's files changed since its task-start baseline (None when unknown)."""
    if baseline is None or baseline.get(name) is None:
        return None
    now = changed_files(REPOS[name].path)
    if now is None:
        return None
    return sorted(now - baseline[name])


def tree_snapshot(repo: Path) -> tuple[set[str] | None, dict[str, str]]:
    """One repo's working tree as (changed paths, per-path content fingerprints).

    changed_files() defines which files get fingerprinted - gitignored build artifacts
    never enter the snapshot - and the fingerprints make a change to a file that was
    already dirty detectable, not just new paths appearing. The paths are None when git
    is unavailable: the generic review's tree-change enforcement then cannot run and is
    skipped, like the test-presence check.
    """
    paths = changed_files(repo)
    if paths is None:
        return None, {}
    fingerprints: dict[str, str] = {}
    for rel in paths:
        try:
            fingerprints[rel] = hashlib.sha256((repo / rel).read_bytes()).hexdigest()
        except OSError:
            fingerprints[rel] = "unreadable"
    return paths, fingerprints


def project_snapshot() -> dict:
    """tree_snapshot() of every project repo: {repo name: snapshot}."""
    return {name: tree_snapshot(repo.path) for name, repo in REPOS.items()}


def tree_changed(before, after) -> list[str]:
    """Paths whose fingerprint differs between two tree_snapshot() results.

    Empty when git is unavailable on either side (the enforcement cannot judge).
    """
    if before[0] is None or after[0] is None:
        return []
    return sorted(
        path for path in set(before[1]) | set(after[1])
        if before[1].get(path) != after[1].get(path)
    )


def project_tree_changed(before: dict, after: dict) -> list[str]:
    """tree_changed() across every project repo, as `<repo>/<path>` (bare for one repo)."""
    touched: list[str] = []
    for name in REPOS:
        if name in before and name in after:
            touched += [repo_label(name, path) for path in tree_changed(before[name], after[name])]
    return touched


def _with_extra_tool(tools: str, tool: str) -> str:
    """`tools` plus `tool`, without duplicates (the comma-separated allowlist shape)."""
    parts = [part.strip() for part in str(tools or "").split(",") if part.strip()]
    if tool not in parts:
        parts.append(tool)
    return ",".join(parts)


def _commit_message(task: Task, note: str) -> str:
    """The task-scoped commit message, shared by both delivery modes."""
    body = f"Task: {task.slug}"
    if note:
        body += f"\n{note}"
    return f"{task.title}\n\n{body}"


def _commit_task(task: Task, note: str, cfg: dict) -> None:
    """Stage all working-tree changes and commit with a task-scoped message.

    Called by the harness only after verification passes, so git never sees
    unverified work. Push is controlled by cfg['push']. This is the direct
    delivery mode; "pr" delivery (deliver_merge_request) reuses the same
    message but lands the commit on a harness/<slug> branch.
    """
    msg = _commit_message(task, note)
    steps: list[tuple[list[str], str]] = [
        (["git", "add", "-A"], "git add"),
        (["git", "commit", "-m", msg], "git commit"),
    ]
    if cfg["push"]:
        steps.append((["git", "push"], "git push"))
    for cmd, label in steps:
        proc = subprocess.run(
            cmd, cwd=REPO, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        if proc.returncode != 0:
            output = (proc.stderr or proc.stdout or "").strip()
            say(f"{tag()} {label} failed (exit {proc.returncode}): {output[:300]}", "warning")
            return
    action = "committed and pushed" if cfg["push"] else "committed"
    say(f"{task.slug}: {action}", "ok")


def normalize_command(cmd: str) -> str:
    """Make a POSIX-style command runnable in this shell (cmd.exe rejects a leading './')."""
    cmd = (cmd or "").strip()
    if os.name == "nt" and cmd.startswith("./"):
        cmd = ".\\" + cmd[2:]
    return cmd


def resolve_env_script(name: str, base: Path | None = None) -> str:
    """Resolve the env-setup script to a path relative to `base` ('' when there is none).

    `base` is the directory the verify commands run in: the repo root of a single-repo
    project, a repo of a multi-repo project, or its workspace. The real script is
    gitignored in this repo, so the committed .sample is the fallback.
    """
    if not name:
        return ""
    base = WORKSPACE if base is None else base
    suffix = ".ps1" if os.name == "nt" else ".sh"
    stem = name[:-3] if name.lower().endswith(".sample") else name
    if stem.lower().endswith(suffix):
        stem = stem[: -len(suffix)]
    for candidate in (f"{stem}{suffix}", f"{stem}.sample", stem):
        if (base / candidate).is_file():
            return candidate
    print(f"note: verify_env_script {name!r} not found; running checks without it", file=sys.stderr)
    return ""


def verification_command(cmd: str, script: str) -> str:
    """Wrap a verify command so it runs with the env script's variables set (`script`
    is relative to the command's cwd, as resolve_env_script() returns it)."""
    cmd = normalize_command(cmd)
    if not script:
        return cmd
    if os.name == "nt":
        return f'powershell -NoProfile -ExecutionPolicy Bypass -Command ". .\\{script}; {cmd}"'
    return f'. "./{script}"; {cmd}'


def check_output_color(line: str) -> str:
    """Colour a line of a verification command's output by what it says (generic keywords)."""
    text = line.lower()
    if any(word in text for word in ("failed", "failure", "error", "timed out")):
        return "error"
    if any(word in text for word in ("passed", "success")):
        return "ok"
    return ""


def verify_groups(cfg: dict) -> list[tuple[str, list[str], str, Path]]:
    """Every verify command group as (label, commands, env script, cwd), in run order.

    A single-repo project has one unlabelled group: the top-level verify_commands in
    the repo root, exactly as before. A multi-repo project runs every repo's commands
    (cwd = that repo, its own verify_env_script) in repo order, then the workspace-level
    top-level commands (cwd = the workspace) - always all of them, whatever the task's
    `repos:` scope and whichever repos changed: a change in one repo can break another.
    """
    if not MULTI_REPO:
        return [("", cfg["verify_commands"], cfg["verify_env_script"], WORKSPACE)]
    groups = [(name, repo.settings.get("verify_commands", []),
               repo.settings.get("verify_env_script", ""), repo.path)
              for name, repo in REPOS.items()]
    groups.append(("workspace", cfg["verify_commands"], cfg["verify_env_script"], WORKSPACE))
    return groups


def has_verify_commands(cfg: dict) -> bool:
    """Whether any verify command is configured (any repo or the workspace)."""
    return any(commands for _, commands, _, _ in verify_groups(cfg))


def run_verification(task: Task, cfg: dict) -> list[str]:
    """Run the harness test commands after an attempt. Returns failure notes ([] when green).

    The runner, not the model, decides whether the tests passed: a DONE claim on failing
    tests is turned back into an open attempt on the same task. Every command runs, even
    after an earlier one failed; in a multi-repo project each failure note names its
    repo (or `workspace`), so every failure reaches the next attempt.
    """
    notes: list[str] = []
    if not has_verify_commands(cfg):
        print("note: no verify_commands configured; the runner cannot verify tests itself",
              file=sys.stderr)
        return notes

    for label, commands, script, cwd in verify_groups(cfg):
        prefix = f"{label}: " if label else ""
        where = f", {label}" if label else ""
        for raw in commands:
            cmd = verification_command(raw, script)
            if not cmd:
                continue
            say(f"\n--- verification ({task.slug}{where}): {cmd} ---", "header")
            try:
                proc = subprocess.run(
                    cmd,
                    shell=True,
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=cfg["verify_timeout_seconds"],
                )
                code = proc.returncode
                output = (proc.stdout or "") + "\n" + (proc.stderr or "")
                timed_out = False
            except subprocess.TimeoutExpired:
                code, output, timed_out = -1, "", True
            tail = [line.strip() for line in output.splitlines() if line.strip()]
            tail = tail[-cfg["log_tail_lines"]:]
            for line in tail:
                say(f"    {line}", check_output_color(line))
            if timed_out:
                note = f"{prefix}timed out after {cfg['verify_timeout_seconds']}s: {cmd}"
            elif code != 0:
                note = f"{prefix}exited {code}: {cmd}"
            else:
                note = ""
            if note:
                say(f"{tag()} verification FAILED: {note}", "error")
                notes.append(note)
                if tail:
                    excerpt = " | ".join(tail[-12:])
                    notes.append(f"{prefix}output tail: {excerpt[:1200]}")
            else:
                say(f"{tag()} verification passed: {prefix}{cmd}", "ok")
    return notes


def test_coverage_notes(task: Task, cfg: dict, baseline: dict | None) -> list[str]:
    """Require a test file in the diff when the attempt changed production code.

    Runs per repo with that repo's source_globs/test_globs (a single-repo project: the
    top-level ones); a repo whose production code changed without a matching test
    change is a problem naming the repo.
    """
    if not cfg["require_tests"]:
        return []
    problems: list[str] = []
    for name, repo in REPOS.items():
        changed = repo_changed_since(name, baseline)
        if changed is None:
            print("note: git is unavailable; skipping the test-presence check"
                  + (f" in {name}" if MULTI_REPO else ""), file=sys.stderr)
            continue
        settings = repo.settings or {key: cfg[key] for key in PER_REPO_KEYS}
        source = [p for p in changed if matches_any(p, settings["source_globs"])]
        if not source:
            continue  # harness/docs-only change: nothing here that needs a test
        if any(matches_any(p, settings["test_globs"]) for p in changed):
            continue
        shown_paths = [repo_label(name, p) for p in source]
        shown = ", ".join(shown_paths[:8]) + (" ..." if len(shown_paths) > 8 else "")
        say(f"{tag()} no test file changed for: {shown}", "error")
        where = f"{name}: " if MULTI_REPO else ""
        problems.append(
            f"{where}no test file was added or updated although production code changed "
            f"(tests must match {', '.join(settings['test_globs'])}); changed source: {shown}"
        )
    return problems


def scope_problems(task: Task, scope: list[str], baseline: dict | None) -> list[str]:
    """A change in a project repo outside the task's `repos:` scope is a check problem."""
    problems: list[str] = []
    for name in REPOS:
        if name in scope:
            continue
        changed = repo_changed_since(name, baseline)
        if changed:
            shown = ", ".join(changed[:8]) + (" ..." if len(changed) > 8 else "")
            say(f"{tag()} changed repo outside the task scope: {name}: {shown}", "error")
            problems.append(f"changed repo outside the task scope: {name}: {shown}")
    return problems


# --------------------------------------------------------------------------- delivery
#
# After a task passes verification the harness delivers it. "direct" keeps the historic
# commit/push behaviour (_commit_task); "pr" puts the work on a harness/<task-slug>
# branch, pushes it and opens a GitLab merge request through the REST v4 API - via
# `glab api` by default (gitlab_client "glab": the OS trust store and glab's own login),
# or stdlib urllib (gitlab_client "api"). Git hosting is GitLab and the personal access
# token comes from the environment - gitlab_token_env names the variable - or, as a
# fallback, from the top-level gitlab_token in the projects.json registry (glab gets it
# as GITLAB_TOKEN). It never
# reaches the logs or the console, and no error text ever carries it. The pr stage
# never force-pushes, never deletes branches and never commits on the default branch.

HARNESS_BRANCH_PREFIX = "harness/"


def _git(repo: Path, *args: str, timeout: int = 60) -> tuple[int, str]:
    """Run one git command in `repo`; returns (returncode, stripped combined output)."""
    try:
        proc = subprocess.run(
            ["git", *args], cwd=repo, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
    except (FileNotFoundError, PermissionError, OSError, subprocess.TimeoutExpired) as exc:
        return 127, f"git {args[0] if args else ''} could not be run: {exc}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def harness_branch(task: Task) -> str:
    """The mandatory delivery branch for a task: harness/<task-slug> (work policy)."""
    return HARNESS_BRANCH_PREFIX + task.slug


def task_delivery(task: Task, cfg: dict) -> str:
    """Effective delivery mode: the task's `delivery:` frontmatter overrides the config.

    An unknown value warns (config-validation style) and falls back to the config.
    """
    raw = (task.delivery or "").strip().lower()
    if not raw:
        return str(cfg["delivery"]).strip().lower()
    if raw not in VALID_DELIVERY:
        print(f"warning: task {task.slug} delivery {raw!r} is not one of "
              f"{', '.join(sorted(VALID_DELIVERY))}; using the config value "
              f"{cfg['delivery']!r}", file=sys.stderr)
        return str(cfg["delivery"]).strip().lower()
    return raw


def _gitlab_project_segment(project_id) -> str:
    """URL path segment for the project: a numeric id as-is, a group/project path encoded.

    A value that already carries %2F is taken as the user wrote it, so an explicitly
    URL-encoded path is never double-encoded.
    """
    project = str(project_id).strip()
    if "/" in project and "%2F" not in project.upper():
        project = urllib.parse.quote(project, safe="")
    return project


def _gitlab_token(cfg: dict) -> str:
    """The GitLab token: the env var gitlab_token_env names, else the registry's
    top-level gitlab_token ("" when neither is set). Never printed, logged or put into
    any error text."""
    token = os.environ.get(str(cfg["gitlab_token_env"]).strip(), "").strip()
    return token or REGISTRY_GITLAB_TOKEN


def _gitlab_token_missing(cfg: dict) -> str:
    """The error text for a missing token (names where to set it, never a value)."""
    return (f"no GitLab token: the env var {str(cfg['gitlab_token_env']).strip()!r} is not "
            "set (or empty) and the projects.json registry has no top-level gitlab_token")


def _gitlab_host(cfg: dict) -> str:
    """The host[:port] of gitlab_url, as `glab --hostname` expects it."""
    url = str(cfg["gitlab_url"]).strip()
    return urllib.parse.urlsplit(url if "://" in url else f"https://{url}").netloc or url


def _glab_path(cfg: dict) -> str:
    """The resolved glab executable ("" when it cannot be found)."""
    return shutil.which(str(cfg["glab_bin"]).strip()) or ""


def _glab_not_found(cfg: dict) -> str:
    return (f"glab ({str(cfg['glab_bin']).strip()!r}) is not installed or not on PATH; install "
            "it (https://gitlab.com/gitlab-org/cli), set glab_bin, or set gitlab_client to "
            "\"api\"")


def _glab_env(cfg: dict) -> dict:
    """glab's environment: never interactive, never dumping HTTP traffic (which would
    carry the token) and the configured token as GITLAB_TOKEN when there is one
    (otherwise glab uses its own login)."""
    env = dict(os.environ)
    for var in ("GLAB_DEBUG_HTTP", "GITLAB_HOST", "GITLAB_URI", "GITLAB_URL", "NO_PROMPT"):
        env.pop(var, None)
    env["GLAB_NO_PROMPT"] = "1"
    token = _gitlab_token(cfg)
    if token:
        env["GITLAB_TOKEN"] = token
    return env


# glab auth status results per host, so a multi-repo preflight checks the login once.
_GLAB_AUTH_OK: dict[str, bool] = {}


def _gitlab_auth_problem(cfg: dict) -> str:
    """Why the GitLab API cannot be authenticated against ("" when it can).

    gitlab_client "api" needs the token; "glab" needs the glab binary plus either the
    token (handed to glab as GITLAB_TOKEN) or glab's own login for the host.
    """
    if cfg["gitlab_client"] != "glab":
        return _gitlab_token_missing(cfg) if not _gitlab_token(cfg) else ""
    glab = _glab_path(cfg)
    if not glab:
        return _glab_not_found(cfg)
    if _gitlab_token(cfg):
        return ""
    host = _gitlab_host(cfg)
    if host not in _GLAB_AUTH_OK:
        try:
            proc = subprocess.run([glab, "auth", "status", "--hostname", host],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=60, env=_glab_env(cfg))
            _GLAB_AUTH_OK[host] = proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _GLAB_AUTH_OK[host] = False
    if _GLAB_AUTH_OK[host]:
        return ""
    return (f"glab is not logged in to {host} and no GitLab token is configured: run "
            f"`glab auth login --hostname {host}`, or set the env var "
            f"{str(cfg['gitlab_token_env']).strip()!r} or the top-level gitlab_token in the "
            "projects.json registry")


def _glab_api(cfg: dict, method: str, path: str, payload: dict | None = None):
    """One GitLab REST v4 call through `glab api --include`; same contract as _gitlab_api.

    The JSON payload goes in on stdin (--input -); the status comes from the HTTP status
    line --include prints ahead of the headers and the body. Nothing glab prints is
    trusted to be token-free: the token is masked out of every detail.
    """
    glab = _glab_path(cfg)
    if not glab:
        return 0, None, _glab_not_found(cfg)
    host = _gitlab_host(cfg)
    cmd = [glab, "api", "--include", "--hostname", host, "--method", method, path.lstrip("/")]
    if payload is not None:
        cmd += ["--input", "-"]
    try:
        proc = subprocess.run(
            cmd, input=json.dumps(payload) if payload is not None else None,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, env=_glab_env(cfg),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 0, None, f"glab api could not be run: {exc}"
    token = _gitlab_token(cfg)

    def masked(text: str) -> str:
        text = " ".join(text.split())
        return text.replace(token, "***") if token else text

    out = proc.stdout or ""
    status_line = re.match(r"\s*HTTP/\S+\s+(\d{3})", out)
    if not status_line:
        error = masked((proc.stderr or out or "no output").strip())
        return 0, None, (f"glab could not reach the GitLab API at {host} "
                         f"(exit {proc.returncode}): {error[:300]}")
    status = int(status_line.group(1))
    parts = re.split(r"\r?\n\r?\n", out, maxsplit=1)
    text = parts[1].strip() if len(parts) > 1 else ""
    if 200 <= status < 300:
        try:
            return status, json.loads(text or "{}"), ""
        except json.JSONDecodeError as exc:
            return 0, None, f"glab api answered HTTP {status} with an unreadable body: {exc}"
    detail = text or (proc.stderr or "").strip() or f"HTTP {status}"
    return status, None, masked(detail)[:300]


def _gitlab_api(cfg: dict, method: str, path: str, payload: dict | None = None):
    """One GitLab REST v4 call. Returns (http status, parsed JSON body, error detail).

    gitlab_client "glab" goes through `glab api` (_glab_api), "api" through urllib.
    The status is 0 when the API could not be reached. The detail carries the API's
    own response body (which never echoes the token), never the token itself.
    """
    if cfg["gitlab_client"] == "glab":
        return _glab_api(cfg, method, path, payload)
    url = f"{str(cfg['gitlab_url']).rstrip('/')}/api/v4{path}"
    headers = {"PRIVATE-TOKEN": _gitlab_token(cfg)}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            text = response.read().decode("utf-8", errors="replace").strip()
            return response.status, json.loads(text or "{}"), ""
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace").strip()
        except OSError:
            pass
        return exc.code, None, (detail or str(exc.reason))[:300]
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
        hint = ""
        if "CERTIFICATE_VERIFY_FAILED" in str(exc):
            hint = (" - Python does not trust this certificate chain; set gitlab_client to "
                    "\"glab\" (uses the OS trust store) or point SSL_CERT_FILE at the CA bundle")
        return 0, None, f"cannot reach the GitLab API at {url}: {exc}{hint}"


def _gitlab_open_mr(cfg: dict, project: str, branch: str) -> dict | None:
    """The open merge request of `branch` (GET .../merge_requests?source_branch=&state=opened),
    or None. Resolves a 409 on a retried delivery to the MR that already exists."""
    query = urllib.parse.urlencode({"source_branch": branch, "state": "opened"})
    status, body, _ = _gitlab_api(cfg, "GET", f"/projects/{project}/merge_requests?{query}")
    if status == 200 and isinstance(body, list):
        for item in body:
            if isinstance(item, dict) and str(item.get("web_url", "") or "").strip():
                return item
    return None


def _gitlab_create_mr(cfg: dict, task: Task, branch: str, attempt: int,
                      project_id: str | None = None, target_branch: str | None = None,
                      description: str | None = None) -> tuple[bool, str, str, str]:
    """Create the merge request through the GitLab REST v4 API (via glab or urllib,
    see gitlab_client). Returns (ok, web_url, detail, iid).

    project_id/target_branch default to the top-level config (single-repo projects);
    a multi-repo delivery passes each repo's own. The token is read from the
    environment variable named by gitlab_token_env (falling back to the top-level
    gitlab_token in the projects.json registry; with gitlab_client "glab" and neither
    set, glab's own login is used)
    and is never printed, logged or
    included in the error text; the detail carries the HTTP status and the API's own
    response body (which never echoes the token) instead. A 409 (an open merge request
    for the branch already exists - a retried delivery) is resolved through a lookup
    and the existing merge request's web_url is used.
    """
    problem = _gitlab_auth_problem(cfg)
    if problem:
        if cfg["gitlab_client"] != "glab":
            problem += ("; set either to a GitLab personal access token so the merge "
                        "request can be created")
        return False, "", problem, ""
    project = _gitlab_project_segment(
        cfg["gitlab_project_id"] if project_id is None else project_id)
    if not project:
        return False, "", (
            "gitlab_project_id is not configured; set it to the numeric project id or "
            "the URL-encoded group/project path"
        ), ""
    payload = {
        "source_branch": branch,
        "target_branch": str(cfg["default_branch"] if target_branch is None else target_branch),
        "title": task.title,
        "description": (description if description is not None
                        else f"Task: {task.slug}\nAttempt: {attempt}\n\ncreated by harness-loop"),
    }
    status, body, detail = _gitlab_api(cfg, "POST", f"/projects/{project}/merge_requests",
                                       payload)
    if status == 409:
        existing = _gitlab_open_mr(cfg, project, branch)
        if existing is not None:
            say(f"{task.slug}: an open merge request for {branch} already exists; using it",
                "pi")
            return (True, str(existing["web_url"]).strip(), "",
                    str(existing.get("iid", "") or ""))
    if status == 0:
        return False, "", detail, ""
    if body is None:
        return False, "", f"the GitLab API refused the merge request (HTTP {status}): {detail}", ""
    web_url = str((body or {}).get("web_url", "") or "").strip() if isinstance(body, dict) else ""
    if not web_url:
        return False, "", (
            "the GitLab API answered without a web_url; the merge request may exist - "
            "check the project's merge requests"
        ), ""
    return True, web_url, "", str(body.get("iid", "") or "")


def _nothing_staged(repo: Path) -> bool:
    """True when `git add -A` staged nothing (a retried delivery): the commit is skipped."""
    code, _ = _git(repo, "diff", "--cached", "--quiet")
    return code == 0


def _switch_back(repo: Path, orig_branch: str, orig_head: str, branch: str,
                 default_branch: str) -> tuple[bool, str]:
    """After a successful pr delivery, check out again what the repo was on before.

    A retried delivery starts on the harness branch itself (the failed run left it
    checked out), so it returns to the merge request's target branch instead; a
    detached HEAD is restored detached. Returns (ok, step text); a failure is only a
    warning - the merge request exists either way.
    """
    if orig_branch and orig_branch != branch:
        target, args = orig_branch, ("switch", orig_branch)
    elif orig_branch == branch and default_branch:
        target, args = default_branch, ("switch", default_branch)
    elif not orig_branch and orig_head:
        target, args = f"the detached HEAD {orig_head[:7]}", ("switch", "--detach", orig_head)
    else:
        return True, ""
    code, out = _git(repo, *args)
    if code == 0:
        return True, f"switched back to {target}"
    return False, f"switch back to {target} failed (warning): {(out or 'unknown git error')[:200]}"


def deliver_merge_request(task: Task, cfg: dict, note: str, attempt: int) -> tuple[bool, str, str]:
    """Deliver a verified single-repo task as a GitLab merge request.
    Returns (ok, web_url, detail).

    Steps: harness/<task-slug> from the current HEAD (created, or checked out when it
    already exists so a retry can continue), the same task-scoped commit message as the
    direct mode (skipped when nothing is staged - a retry), `git push -u origin
    <branch>` (an up-to-date branch is fine), then the merge request through the API (a
    409 for an already open one resolves to its URL), then the branch the repo was on
    before is checked out again (_switch_back). On any failure the detail says
    exactly how far the delivery got - branch created? pushed? API error text without
    token material - so a human can fix the token or open the merge request by hand
    from the pushed branch, which stays checked out.
    """
    branch = harness_branch(task)
    orig_branch = _git(REPO, "symbolic-ref", "--quiet", "--short", "HEAD")
    orig_branch = orig_branch[1].strip() if orig_branch[0] == 0 else ""
    orig_head = _git(REPO, "rev-parse", "--verify", "--quiet", "HEAD")
    orig_head = orig_head[1].strip() if orig_head[0] == 0 else ""
    code, output = _git(REPO, "switch", "-c", branch)
    if code == 0:
        progress = "branch created; "
    else:
        # The branch may already exist (a retried delivery): check it out and continue.
        code, output = _git(REPO, "switch", branch)
        if code != 0:
            return False, "", (
                f"cannot create or check out the delivery branch {branch}: "
                f"{(output or 'unknown git error')[:300]}"
            )
        progress = "branch already existed; "
    code, output = _git(REPO, "add", "-A")
    if code != 0:
        return False, "", f"{progress}git add failed: {output[:300]}"
    if _nothing_staged(REPO):
        progress += "nothing new to commit; "
    else:
        code, output = _git(REPO, "commit", "-m", _commit_message(task, note))
        if code != 0:
            return False, "", f"{progress}git commit failed: {output[:300]}"
        progress += "committed; "
    code, output = _git(REPO, "push", "-u", "origin", branch, timeout=300)
    if code != 0:
        return False, "", (
            f"{progress}git push failed: {output[:300]} - the branch exists locally; "
            "fix the remote and push it by hand, then open the merge request"
        )
    progress += "pushed; "
    ok, web_url, detail, _ = _gitlab_create_mr(cfg, task, branch, attempt)
    if not ok:
        return False, "", f"{progress}merge request creation failed: {detail}"
    switched, step = _switch_back(REPO, orig_branch, orig_head, branch,
                                  str(cfg["default_branch"]))
    if step:
        say(f"{task.slug}: {step}", "pi" if switched else "warning")
    return True, web_url, ""


# ----------------------------------------------------------------- multi-repo delivery
#
# A multi-repo task is delivered all-or-nothing: run_task() calls deliver() only when
# every check, verify and review passed in every repo, and deliver() orders the git
# writes so a failure leaves no repo half-delivered wherever git allows it: a read-only
# preflight of every repo, then the local phase (branch + commit; a failure soft-resets
# the repos already handled), then the pushes, then the merge requests. Never a hard
# reset, a branch deletion or a force-push; a push/MR failure after another repo pushed
# is the one residual case - the task fails with each repo's state in its run log, and
# the retry is idempotent (existing branch, no empty commit, up-to-date push, 409 ->
# the existing MR).


def _ref_exists(repo: Path, ref: str) -> bool:
    return _git(repo, "rev-parse", "--verify", "--quiet", ref)[0] == 0


def _pending_delivery(task: Task, cfg: dict, mode: str, repo: Repo) -> bool:
    """Whether a failed earlier delivery left committed-but-undelivered work in `repo`:
    pr mode - harness/<slug> exists with commits the target branch lacks; direct mode
    with push - the task's commit sits on HEAD ahead of its upstream."""
    if mode == "pr":
        branch = harness_branch(task)
        if not _ref_exists(repo.path, f"refs/heads/{branch}"):
            return False
        target = str(repo.settings.get("default_branch") or cfg["default_branch"])
        for ref in (f"refs/remotes/origin/{target}", f"refs/heads/{target}"):
            if _ref_exists(repo.path, ref):
                code, out = _git(repo.path, "rev-list", "--count", f"{ref}..refs/heads/{branch}")
                return code == 0 and out.strip().isdigit() and int(out.strip()) > 0
        return True
    if not cfg["push"]:
        return False
    code, out = _git(repo.path, "rev-list", "--count", "@{u}..HEAD")
    if code != 0 or not out.strip().isdigit() or int(out.strip()) == 0:
        return False
    code, message = _git(repo.path, "log", "-1", "--format=%B")
    return code == 0 and f"Task: {task.slug}" in message


def _delivery_baseline_path(task: Task) -> Path:
    return LOGS_DIR / f"{task.slug}.delivery-baseline.json"


def delivery_baseline(task: Task, persist: bool) -> dict:
    """The project_snapshot() taken when the task first ran (multi-repo delivery scope).

    It is kept in the data dir's logs/ while the task is not done, so a later run of the
    same task (a --retry-failed restart after a red verify, a rolled-back delivery, ...)
    still compares against the tree from before the task touched anything: its own
    earlier work counts as changed, while files that were already dirty before the task
    (and that it never touched) do not. A task that has not run yet (attempts 0) always
    starts from a fresh snapshot. persist=False (a --dry-run) never writes the file.
    """
    path = _delivery_baseline_path(task)
    stored: dict = {}
    if task.attempts > 0 and path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            for name, snap in (raw.items() if isinstance(raw, dict) else []):
                if name in REPOS and isinstance(snap, dict):
                    paths = snap.get("paths")
                    stored[name] = (None if paths is None else set(paths),
                                    dict(snap.get("fingerprints") or {}))
        except (OSError, ValueError, TypeError, AttributeError):
            stored = {}
    snapshot = {name: stored.get(name) or tree_snapshot(repo.path)
                for name, repo in REPOS.items()}
    if persist:
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({
                name: {"paths": None if paths is None else sorted(paths),
                       "fingerprints": fingerprints}
                for name, (paths, fingerprints) in snapshot.items()
            }, indent=2), encoding="utf-8")
        except OSError as exc:
            say(f"{tag()} could not record the delivery baseline: {exc}", "warning")
    return snapshot


def drop_delivery_baseline(task: Task) -> None:
    try:
        _delivery_baseline_path(task).unlink()
    except OSError:
        pass


def repos_to_deliver(task: Task, cfg: dict, mode: str, scope: list[str],
                     baseline: dict) -> list[str]:
    """The in-scope repos with changes since their task-start baseline (the
    delivery_baseline() snapshot - the task's changes, including what an earlier run or
    a rolled-back delivery left uncommitted) plus those a failed earlier delivery left
    committed but not yet pushed/merge-requested. Repos without changes - including one
    that was already dirty before the task and that the task never touched - get
    nothing."""
    names = []
    for name in scope:
        repo = REPOS[name]
        before = baseline.get(name)
        if before is None or before[0] is None:
            changed = bool(changed_files(repo.path))
        else:
            changed = bool(tree_changed(before, tree_snapshot(repo.path)))
        if changed or _pending_delivery(task, cfg, mode, repo):
            names.append(name)
    return names


def delivery_state(results: dict) -> list[str]:
    """One run-log line per repo with its exact delivery state (never token material)."""
    return [f"delivery[{name}]: " + ("; ".join(r["steps"]) or "not started")
            for name, r in results.items()]


def _mr_description(task: Task, attempt: int, branch: str, name: str, names: list[str]) -> str:
    siblings = [n for n in names if n != name]
    return (f"Task: {task.slug}\nAttempt: {attempt}\nBranch: {branch}\n"
            f"Repository: {name}\n"
            f"Sibling repositories: {', '.join(siblings) if siblings else '(none)'}\n\n"
            "created by harness-loop")


def deliver(task: Task, cfg: dict, repos_to_deliver: list[str], note: str, attempt: int,
            mode: str) -> tuple[bool, dict, str]:
    """All-or-nothing delivery of a multi-repo task, for both modes.

    Returns (ok, per_repo_results, detail); per_repo_results maps each repo to
    {"steps": [...], "mr_url": ...}. mode "pr": harness/<slug> + commit + push -u + one
    merge request per repo (its gitlab_project_id and default_branch), then the sibling
    MR URLs appended to every description (a failed update is only a warning), then
    every repo back on the branch it was on before (_switch_back). mode
    "direct": commit, plus push when cfg["push"].
    """
    branch = harness_branch(task)
    msg = _commit_message(task, note)
    results = {name: {"steps": [], "mr_url": "", "mr_iid": "", "orig_branch": "",
                      "orig_head": "", "pre_commit_head": "", "committed": False,
                      "switched": False} for name in repos_to_deliver}

    # 1. Preflight: read-only, every repo, before any write.
    failures = []
    for name in repos_to_deliver:
        repo, r = REPOS[name], results[name]
        problems = []
        code, out = _git(repo.path, "rev-parse", "--is-inside-work-tree")
        if code != 0:
            problems.append(f"git does not work here: {(out or 'unknown git error')[:200]}")
        else:
            code, out = _git(repo.path, "symbolic-ref", "--quiet", "--short", "HEAD")
            if code != 0:
                problems.append("HEAD is detached; check out a branch")
            else:
                r["orig_branch"] = out.strip()
            code, out = _git(repo.path, "rev-parse", "--verify", "--quiet", "HEAD")
            if code != 0:
                problems.append("the repository has no commit yet")
            else:
                r["orig_head"] = out.strip()
            if (mode == "pr" or cfg["push"]) and \
                    _git(repo.path, "remote", "get-url", "origin")[0] != 0:
                problems.append("no 'origin' remote")
            elif mode != "pr" and cfg["push"] and r["orig_branch"] and _git(
                    repo.path, "rev-parse", "--abbrev-ref", "--symbolic-full-name",
                    "@{u}")[0] != 0:
                # A plain `git push` needs an upstream; without one every repo would
                # commit and then fail to push.
                problems.append(f"no upstream for {r['orig_branch']}")
        if mode == "pr":
            if not str(repo.settings.get("gitlab_project_id", "") or "").strip():
                problems.append("gitlab_project_id is not configured for this repo")
            auth_problem = _gitlab_auth_problem(cfg)
            if auth_problem:
                problems.append(auth_problem)
        if problems:
            r["steps"].append("preflight failed: " + ", ".join(problems))
            failures.append(f"{name}: {', '.join(problems)}")
        else:
            r["steps"].append("preflight ok")
    if failures:
        return False, results, ("preflight failed, no repository was written to: "
                                + "; ".join(failures))

    # 2. Local phase: branch (pr) + add + commit; a failure rolls back the repos handled.
    handled: list[str] = []
    for name in repos_to_deliver:
        repo, r = REPOS[name], results[name]
        handled.append(name)
        error = ""
        if mode == "pr":
            code, out = _git(repo.path, "switch", "-c", branch)
            if code == 0:
                r["switched"] = True
                r["steps"].append("branch created")
            else:
                code, out = _git(repo.path, "switch", branch)
                if code != 0:
                    error = f"cannot create or check out {branch}: {(out or 'unknown git error')[:300]}"
                else:
                    r["switched"] = r["orig_branch"] != branch
                    r["steps"].append("branch already existed")
        if not error:
            code, out = _git(repo.path, "add", "-A")
            if code != 0:
                error = f"git add failed: {out[:300]}"
        if not error:
            r["pre_commit_head"] = _git(repo.path, "rev-parse", "HEAD")[1].strip()
            if _nothing_staged(repo.path):
                r["steps"].append("nothing new to commit")
            else:
                code, out = _git(repo.path, "commit", "-m", msg)
                if code != 0:
                    error = f"git commit failed: {out[:300]}"
                else:
                    r["committed"] = True
                    sha = _git(repo.path, "rev-parse", "--short", "HEAD")[1].strip()
                    r["steps"].append(f"committed {sha}")
        if error:
            r["steps"].append(f"failed: {error}")
            for done_name in reversed(handled):
                _rollback_local(REPOS[done_name], results[done_name], mode, branch)
            return False, results, (f"the local phase failed in {name} ({error}); every "
                                    "repository was rolled back, nothing was pushed")

    # 3. Remote phase: pushes only after every local commit succeeded, in repo order.
    if mode == "pr" or cfg["push"]:
        for name in repos_to_deliver:
            repo, r = REPOS[name], results[name]
            args = ("push", "-u", "origin", branch) if mode == "pr" else ("push",)
            code, out = _git(repo.path, *args, timeout=300)
            if code != 0:
                r["steps"].append(f"push failed: {out[:300]}")
                return False, results, (f"git push failed in {name}: {out[:300]} - the "
                                        "commits stay local; fix the remote and retry the task")
            r["steps"].append("pushed")
    if mode != "pr":
        return True, results, ""

    # 4. MR phase: one merge request per repo, only after every push succeeded.
    failed = []
    for name in repos_to_deliver:
        repo, r = REPOS[name], results[name]
        ok, url, detail, iid = _gitlab_create_mr(
            cfg, task, branch, attempt,
            project_id=str(repo.settings.get("gitlab_project_id", "")),
            target_branch=str(repo.settings.get("default_branch") or cfg["default_branch"]),
            description=_mr_description(task, attempt, branch, name, repos_to_deliver),
        )
        if ok:
            r["mr_url"], r["mr_iid"] = url, iid
            r["steps"].append(f"mr={url}")
        else:
            r["steps"].append(f"merge request failed: {detail}")
            failed.append(f"{name}: {detail}")
    if failed:
        return False, results, "merge request creation failed: " + "; ".join(failed)

    # 5. Cross-link the siblings: append their MR URLs to every description.
    if len(repos_to_deliver) > 1:
        for name in repos_to_deliver:
            repo, r = REPOS[name], results[name]
            links = "\n".join(f"- {other}: {results[other]['mr_url']}"
                              for other in repos_to_deliver if other != name)
            description = (_mr_description(task, attempt, branch, name, repos_to_deliver)
                           + "\n\nSibling merge requests:\n" + links)
            project = _gitlab_project_segment(repo.settings.get("gitlab_project_id", ""))
            status, _, detail = (0, None, "the merge request iid is unknown") if not r["mr_iid"] \
                else _gitlab_api(cfg, "PUT", f"/projects/{project}/merge_requests/{r['mr_iid']}",
                                 {"description": description})
            if 200 <= status < 300:
                r["steps"].append("sibling links added")
            else:
                say(f"{tag()} could not add the sibling merge request links to {name}'s merge "
                    f"request (HTTP {status}): {detail[:200]}", "warning")
                r["steps"].append("sibling links not added (warning)")

    # 6. Every merge request exists: each repo checks its original branch out again.
    for name in repos_to_deliver:
        repo, r = REPOS[name], results[name]
        switched, step = _switch_back(
            repo.path, r["orig_branch"], r["orig_head"], branch,
            str(repo.settings.get("default_branch") or cfg["default_branch"]))
        if step:
            r["steps"].append(step)
            if not switched:
                say(f"{tag()} {name}: {step}", "warning")
    return True, results, ""


def _rollback_local(repo: Repo, r: dict, mode: str, branch: str) -> None:
    """Undo one repo's local phase: `git reset --soft` to the recorded pre-commit HEAD
    (the changes stay in the index and working tree) and, in pr mode, switch back to
    the original branch. Never a hard reset, never a branch deletion."""
    if r["committed"] and r["pre_commit_head"]:
        code, out = _git(repo.path, "reset", "--soft", r["pre_commit_head"])
        r["steps"].append(f"rolled back (soft reset to {r['pre_commit_head'][:7]})" if code == 0
                          else f"rollback failed: {out[:200]}")
        if code == 0:
            r["committed"] = False
    if mode == "pr" and r["switched"] and r["orig_branch"] and r["orig_branch"] != branch:
        code, out = _git(repo.path, "switch", r["orig_branch"])
        r["steps"].append(f"switched back to {r['orig_branch']}" if code == 0
                          else f"switch back to {r['orig_branch']} failed: {out[:200]}")


def run_on_done_hook(task: Task, cfg: dict, branch: str, mr_url: str,
                     mr_urls: str | None = None) -> None:
    """Run the optional `on_done` command after a successful delivery (both modes).

    The template's {{slug}}, {{branch}} (empty in direct mode), {{mr_url}} (empty when
    none; the primary-most delivered repo's in a multi-repo project), {{mr_urls}} (every
    MR URL, space-separated in repo order; equals {{mr_url}} for a single repo),
    {{status}} and {{cloud_id}} tokens are substituted literally - the double braces
    leave any shell $/{ } syntax in the command untouched - and it runs once as a shell
    command with cwd = the workspace (the repo root of a single-repo project), so the
    outcome can be written back to an external system (e.g. a curl to its REST API)
    without the harness knowing anything about it. A hook failure is a warning, never
    a task failure.
    """
    template = str(cfg["on_done"]).strip()
    if not template:
        return
    command = (
        template
        .replace("{{slug}}", task.slug)
        .replace("{{branch}}", branch)
        .replace("{{mr_urls}}", mr_url if mr_urls is None else mr_urls)
        .replace("{{mr_url}}", mr_url)
        .replace("{{status}}", DONE)
        .replace("{{cloud_id}}", task.cloud_id)
    )
    say(f"{task.slug}: running the on_done hook", "pi")
    try:
        proc = subprocess.run(
            command, shell=True, cwd=WORKSPACE, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=300,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        say(f"{tag()} the on_done hook could not be run: {exc}", "warning")
        return
    if proc.returncode != 0:
        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        say(f"{tag()} the on_done hook exited {proc.returncode}: {output[:300]}", "warning")
    else:
        say(f"{task.slug}: the on_done hook completed", "ok")


# --------------------------------------------------------------------------- selection and run loop


def _apply_config_key(cfg: dict, key: str, value) -> None:
    """One config key: type-check it warn-and-fall-back style, then store it.

    Shared by the flat top-level keys (the legacy shape) and the per-agent block
    keys, which target the flat key they map onto.
    """
    if key == "gitlab_token":
        print(f"warning: gitlab_token in {CONFIG_FILE.name} is ignored; set it once at the "
              "top level of the projects.json registry instead", file=sys.stderr)
        return
    if key not in DEFAULT_CONFIG:
        print(f"warning: unknown key in {CONFIG_FILE.name}: {key}", file=sys.stderr)
        return
    expected = DEFAULT_CONFIG[key]
    if isinstance(expected, bool) and not isinstance(value, bool):
        print(f"warning: {key} must be true or false", file=sys.stderr)
        return
    if isinstance(expected, int) and not isinstance(value, int):
        print(f"warning: {key} must be a number of seconds", file=sys.stderr)
        return
    if isinstance(expected, list):
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            print(f"warning: {key} must be a list of strings", file=sys.stderr)
            return
        cfg[key] = [item.strip() for item in value if item.strip()]
        return
    if isinstance(expected, str) and value and not isinstance(value, str):
        print(f"warning: {key} must be a string", file=sys.stderr)
        return
    cfg[key] = value


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg["_config_keys"] = set()  # which top-level keys the file actually carried
    # Filled in by main() after probing the active agent's `--help`; initialised
    # here so every return path (including an unreadable config file) carries them.
    cfg["pi_help"] = ""
    cfg["claude_help"] = ""
    cfg["copilot_help"] = ""
    if CONFIG_FILE.exists():
        try:
            raw = json.loads(read_text(CONFIG_FILE))
        except json.JSONDecodeError as exc:
            print(f"warning: ignoring invalid {CONFIG_FILE.name}: {exc}", file=sys.stderr)
            return cfg
        if not isinstance(raw, dict):
            print(f"warning: {CONFIG_FILE.name} must contain a JSON object", file=sys.stderr)
            return cfg
        cfg["_config_keys"] = {str(key) for key in raw}
        # Pass 1: the flat top-level keys (the legacy shape; the Pi-specific ones
        # are treated as the pi block). Pass 2: the per-agent blocks, which
        # override whatever the flat keys set.
        for key, value in raw.items():
            if key in ("pi", "claude", "copilot", "repos"):
                continue
            _apply_config_key(cfg, key, value)
        for block_name, block_keys in AGENT_BLOCKS:
            if block_name not in raw:
                continue
            block = raw[block_name]
            if not isinstance(block, dict):
                print(f"warning: {block_name} in {CONFIG_FILE.name} must be a JSON object",
                      file=sys.stderr)
                continue
            for key, value in block.items():
                if key not in block_keys:
                    print(f"warning: unknown key in {CONFIG_FILE.name} {block_name} block:"
                          f" {key}", file=sys.stderr)
                    continue
                _apply_config_key(cfg, block_keys[key], value)

        if "repos" in raw:
            cfg["_repo_overrides"] = _load_repo_blocks(raw["repos"])

    # Resolve once, so a missing script is reported at startup instead of per command.
    # Relative to the workspace: the repo root of a single-repo project, the
    # workspace-level commands' cwd in a multi-repo project.
    cfg["verify_env_script"] = resolve_env_script(cfg["verify_env_script"])
    validate_config(cfg)
    apply_repo_settings(cfg)
    return cfg


def _load_repo_blocks(raw) -> dict:
    """Parse config.json's `repos` object into {repo name: {per-repo key: value}}.

    Warn-and-ignore validation: the block only applies to a multi-repo project, an
    unknown repo name is ignored, and inside a repo block only the PER_REPO_KEYS are
    allowed - a project-level key (agent, timeouts, delivery, ...) or an unknown key is
    ignored with a warning. Each repo's verify_env_script resolves inside that repo.
    """
    name = CONFIG_FILE.name
    if not MULTI_REPO:
        print(f"warning: repos in {name} only applies to a multi-repo project (a registry "
              "entry with 'repos'); ignoring it", file=sys.stderr)
        return {}
    if not isinstance(raw, dict):
        print(f"warning: repos in {name} must be a JSON object; ignoring it", file=sys.stderr)
        return {}
    overrides: dict = {}
    for repo_name, block in raw.items():
        if repo_name not in REPOS:
            print(f"warning: unknown repo {repo_name!r} in {name} repos (the project's repos: "
                  f"{', '.join(REPOS)}); ignoring it", file=sys.stderr)
            continue
        if not isinstance(block, dict):
            print(f"warning: repos.{repo_name} in {name} must be a JSON object; ignoring it",
                  file=sys.stderr)
            continue
        merged: dict = {}
        for key, value in block.items():
            if key not in PER_REPO_KEYS:
                if key in DEFAULT_CONFIG or key in ("pi", "claude", "copilot"):
                    print(f"warning: {key} is a project-level setting and cannot be set per "
                          f"repo ({name} repos.{repo_name}); ignoring it", file=sys.stderr)
                else:
                    print(f"warning: unknown key in {name} repos.{repo_name}: {key}",
                          file=sys.stderr)
                continue
            _apply_config_key(merged, key, value)
        if "verify_env_script" in merged:
            merged["verify_env_script"] = resolve_env_script(
                str(merged["verify_env_script"] or ""), REPOS[repo_name].path)
        if "default_branch" in merged and not str(merged["default_branch"] or "").strip():
            del merged["default_branch"]
        overrides[repo_name] = merged
    return overrides


def apply_repo_settings(cfg: dict) -> None:
    """Fill every Repo.settings from the final config (call again after CLI overrides).

    A single-repo project takes the top-level keys, exactly as before. A multi-repo
    project takes each repo's config.json `repos.<name>` block: verify_commands,
    verify_env_script, source_globs, test_globs and gitlab_project_id never inherit the
    top-level value (they fall back to the defaults), default_branch does.
    """
    for name, repo in REPOS.items():
        if not MULTI_REPO:
            repo.settings = {key: cfg[key] for key in PER_REPO_KEYS}
            continue
        settings = {key: (list(DEFAULT_CONFIG[key]) if isinstance(DEFAULT_CONFIG[key], list)
                          else DEFAULT_CONFIG[key]) for key in NON_INHERITING_REPO_KEYS}
        settings["default_branch"] = cfg["default_branch"]
        settings.update(cfg.get("_repo_overrides", {}).get(name, {}))
        if cfg.get("_no_verify"):
            settings["verify_commands"] = []
        repo.settings = settings


def validate_config(cfg: dict) -> None:
    """Warn and fall back on bad values. Run once, after config and CLI overrides are merged."""
    if cfg["agent"] not in VALID_AGENTS:
        print(
            f"warning: agent must be one of {', '.join(sorted(VALID_AGENTS))}, "
            f"using {DEFAULT_CONFIG['agent']!r}",
            file=sys.stderr,
        )
        cfg["agent"] = DEFAULT_CONFIG["agent"]
    if cfg["thinking"] and cfg["thinking"] not in VALID_THINKING:
        print(
            f"warning: unsupported thinking level {cfg['thinking']!r} "
            f"(use one of {', '.join(sorted(VALID_THINKING))})",
            file=sys.stderr,
        )
        cfg["thinking"] = ""
    if cfg["project_trust"] not in VALID_TRUST:
        print(
            f"warning: project_trust must be one of {', '.join(sorted(VALID_TRUST))}, "
            f"using {DEFAULT_CONFIG['project_trust']!r}",
            file=sys.stderr,
        )
        cfg["project_trust"] = DEFAULT_CONFIG["project_trust"]
    if cfg["prompt_mode"] not in VALID_PROMPT_MODES:
        print(
            f"warning: prompt_mode must be one of {', '.join(sorted(VALID_PROMPT_MODES))}, "
            f"using {DEFAULT_CONFIG['prompt_mode']!r}",
            file=sys.stderr,
        )
        cfg["prompt_mode"] = DEFAULT_CONFIG["prompt_mode"]
    if not cfg["pi_bin"]:
        cfg["pi_bin"] = DEFAULT_CONFIG["pi_bin"]
    if cfg["timeout_seconds"] < 10:
        print("warning: timeout_seconds is too small, using 10", file=sys.stderr)
        cfg["timeout_seconds"] = 10
    if cfg["timeout_grace_seconds"] < 0:
        print("warning: timeout_grace_seconds must be >= 0, using 0", file=sys.stderr)
        cfg["timeout_grace_seconds"] = 0
    if cfg["max_turns"] < 0:
        print("warning: max_turns must be >= 0, using 0", file=sys.stderr)
        cfg["max_turns"] = 0
    if cfg["log_tail_lines"] < 1:
        cfg["log_tail_lines"] = DEFAULT_CONFIG["log_tail_lines"]
    if cfg["max_attempts"] < 1:
        print("warning: max_attempts must be at least 1, using 1", file=sys.stderr)
        cfg["max_attempts"] = 1
    if cfg["verify_timeout_seconds"] < 10:
        print("warning: verify_timeout_seconds is too small, using 10", file=sys.stderr)
        cfg["verify_timeout_seconds"] = 10
    # Pipeline: keep recognised stages in order, warn about and drop the rest.
    if not isinstance(cfg["pipeline"], list) or not all(
        isinstance(item, str) for item in cfg["pipeline"]
    ):
        print("warning: pipeline must be a list of stages, using the default",
              file=sys.stderr)
        cfg["pipeline"] = list(DEFAULT_CONFIG["pipeline"])
    cfg["pipeline"] = known_stages(cfg["pipeline"])
    # Reviewers are read-only by default; an empty override would silently hand them
    # Pi's full toolset, so it falls back to the read-only subset instead.
    if not str(cfg["reviewer_tools"]).strip():
        print("warning: reviewer_tools must not be empty; using the read-only default",
              file=sys.stderr)
        cfg["reviewer_tools"] = DEFAULT_CONFIG["reviewer_tools"]
    # The Claude block mirrors the same guards: an unmappable effort level, an empty
    # reviewer allowlist or a missing bin all fall back warn-and-note style.
    if cfg["claude_effort"] and cfg["claude_effort"] not in VALID_CLAUDE_EFFORT:
        print(f"warning: claude effort must be one of "
              f"{', '.join(sorted(VALID_CLAUDE_EFFORT))}, using ''",
              file=sys.stderr)
        cfg["claude_effort"] = ""
    cfg["claude_context"] = str(cfg["claude_context"] or "").strip().lower()
    if cfg["claude_context"] and cfg["claude_context"] not in VALID_CLAUDE_CONTEXT:
        print(f"warning: claude context must be one of "
              f"{', '.join(sorted(VALID_CLAUDE_CONTEXT))}, using ''", file=sys.stderr)
        cfg["claude_context"] = ""
    if not str(cfg["claude_reviewer_tools"]).strip():
        print("warning: claude reviewer_tools must not be empty; using the read-only"
              " default", file=sys.stderr)
        cfg["claude_reviewer_tools"] = DEFAULT_CONFIG["claude_reviewer_tools"]
    if not cfg["claude_bin"]:
        cfg["claude_bin"] = DEFAULT_CONFIG["claude_bin"]
    # The Copilot block: the same guards as the claude block.
    if cfg["copilot_effort"] and cfg["copilot_effort"] not in VALID_COPILOT_EFFORT:
        print(f"warning: copilot effort must be one of "
              f"{', '.join(sorted(VALID_COPILOT_EFFORT))}, using ''",
              file=sys.stderr)
        cfg["copilot_effort"] = ""
    cfg["copilot_context"] = str(cfg["copilot_context"] or "").strip().lower()
    if cfg["copilot_context"] and cfg["copilot_context"] not in VALID_COPILOT_CONTEXT:
        print(f"warning: copilot context must be one of "
              f"{', '.join(sorted(VALID_COPILOT_CONTEXT))}, using ''", file=sys.stderr)
        cfg["copilot_context"] = ""
    if not str(cfg["copilot_reviewer_tools"]).strip():
        print("warning: copilot reviewer_tools must not be empty; using the read-only"
              " default", file=sys.stderr)
        cfg["copilot_reviewer_tools"] = DEFAULT_CONFIG["copilot_reviewer_tools"]
    if not cfg["copilot_bin"]:
        cfg["copilot_bin"] = DEFAULT_CONFIG["copilot_bin"]
    # Pi-only settings are ignored for agent=claude/copilot - say so once, at startup,
    # for every one the project's config.json actually carries (copilot keeps
    # project_trust: approve maps onto --trust-folder).
    # validate_config() runs twice (load_config, then after the CLI overrides), so the
    # notes already printed are remembered.
    noted = cfg.setdefault("_pi_only_noted", set())
    for key in PI_ONLY_KEYS_BY_AGENT.get(cfg["agent"], ()):
        note = f"note: {key} is a Pi-only setting; ignored for agent={cfg['agent']}"
        if key in cfg.get("_config_keys", ()) and note not in noted:
            noted.add(note)
            print(note, file=sys.stderr)
    # Modulator: normalise the three keys, validate the role values, and say once
    # what the active agent cannot reach. validate_config() runs twice (load_config,
    # then after the CLI overrides), so the notes dedupe through their own remembered
    # set, like the Pi-only ones above.
    noted_mod = cfg.setdefault("_modulator_noted", set())

    def mod_note(text: str) -> None:
        if text not in noted_mod:
            noted_mod.add(text)
            print(text, file=sys.stderr)

    for key in ("modulator_role", "modulator_review_role"):
        cfg[key] = str(cfg.get(key, "") or "").strip()
        if cfg[key] and cfg[key] not in VALID_MODULATOR_ROLES:
            mod_note(f"warning: {key} must be one of "
                     f"{', '.join(sorted(VALID_MODULATOR_ROLES))} (or '' to leave the"
                     f" sessions without Modulator), using ''")
            cfg[key] = ""
    cfg["modulator_witness"] = str(cfg.get("modulator_witness", "") or "").strip()
    if cfg["modulator_witness"] and cfg["modulator_role"] != "build":
        mod_note("note: modulator_witness only applies to build sessions; set"
                 " modulator_role to 'build' (or pass --modulator-role build) or the"
                 " witness will not run")
    if cfg["modulator_witness"] and cfg["agent"] == "claude":
        mod_note("note: modulator_witness is a Pi-only flag; Claude Code reads its"
                 " witness models from the modulator user config (modulator config"
                 " set witness_models ...), not per session")
    if cfg["agent"] == "copilot":
        carried = [key for key in MODULATOR_KEYS if key in cfg.get("_config_keys", ())]
        if carried:
            mod_note("note: the GitHub Copilot CLI has no official modulator adapter;"
                     f" {', '.join(carried)} ignored for agent=copilot")
    # Delivery: direct keeps the commit/push behaviour, pr opens a GitLab merge request.
    if cfg["delivery"] not in VALID_DELIVERY:
        print(f"warning: delivery must be one of {', '.join(sorted(VALID_DELIVERY))}, "
              f"using {DEFAULT_CONFIG['delivery']!r}", file=sys.stderr)
        cfg["delivery"] = DEFAULT_CONFIG["delivery"]
    # The GitLab settings fall back to their safe defaults when left empty; an empty
    # gitlab_project_id has no default and is reported at delivery time instead.
    if not str(cfg["gitlab_url"]).strip():
        cfg["gitlab_url"] = DEFAULT_CONFIG["gitlab_url"]
    if not str(cfg["gitlab_token_env"]).strip():
        cfg["gitlab_token_env"] = DEFAULT_CONFIG["gitlab_token_env"]
    cfg["gitlab_client"] = str(cfg["gitlab_client"] or "").strip().lower()
    if cfg["gitlab_client"] not in VALID_GITLAB_CLIENTS:
        print(f"warning: gitlab_client must be one of "
              f"{', '.join(sorted(VALID_GITLAB_CLIENTS))}, using "
              f"{DEFAULT_CONFIG['gitlab_client']!r}", file=sys.stderr)
        cfg["gitlab_client"] = DEFAULT_CONFIG["gitlab_client"]
    if not str(cfg["glab_bin"]).strip():
        cfg["glab_bin"] = DEFAULT_CONFIG["glab_bin"]
    if not str(cfg["default_branch"]).strip():
        cfg["default_branch"] = DEFAULT_CONFIG["default_branch"]
    # Colour decision, once per run: `color` is auto/always/never (see color_requested) and
    # cfg["use_color"] is the boolean every renderer below then uses.
    if cfg["push"] and not cfg["commit"]:
        print("note: push=true implies commit=true", file=sys.stderr)
        cfg["commit"] = True
    cfg["use_color"] = color_requested(cfg["color"])
    set_colors(cfg["use_color"])


def get_agent_help(bin_path: str) -> str:
    """Output of `<agent> --help` (pi, claude or copilot), used to skip options this build does not know."""

    try:
        proc = subprocess.run(
            [bin_path, "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (FileNotFoundError, PermissionError, subprocess.TimeoutExpired, OSError):
        return ""
    return proc.stdout + proc.stderr


def select_tasks(args: argparse.Namespace) -> list[Task]:
    tasks = [read_task(p) for p in sorted(TASKS_DIR.glob("*.md"))]
    # Completed tasks are moved to archived-tasks/, so dependency checks must also
    # look there or a done prerequisite would suddenly count as "waiting on".
    archived = [read_task(p) for p in sorted(ARCHIVED_DIR.glob("*.md"))] if ARCHIVED_DIR.is_dir() else []
    by_slug = {t.slug: t for t in archived + tasks}

    accepted = {TODO}
    if args.retry_failed:
        accepted.update({FAILED, BLOCKED})

    wanted = set(args.only or [])
    candidates = [
        task for task in tasks
        if (not wanted or any(w == task.slug or task.slug.endswith("-" + w) for w in wanted))
        and task.status in accepted
    ]

    # A task is queued behind the tasks it depends on, not skipped: as long as a
    # prerequisite gets its turn earlier in this run, it will be done before the
    # dependent starts. Only a precondition this run can never satisfy — unknown,
    # or left blocked/failed/filtered out — still drops the task (transitively, so
    # anything waiting on it drops too).
    runnable = {task.slug for task in candidates}
    waiting: dict[str, list[str]] = {}
    changed = True
    while changed:
        changed = False
        for task in candidates:
            if task.slug not in runnable or task.slug in waiting:
                continue
            unmet = [
                dep for dep in task.depends_on
                if by_slug.get(dep) is None
                or (by_slug[dep].status != DONE and dep not in runnable)
            ]
            if unmet:
                waiting[task.slug] = unmet
                runnable.discard(task.slug)
                changed = True
    for task in candidates:
        if task.slug in waiting:
            say(f"skip  {task.slug}: waiting on {', '.join(waiting[task.slug])}", "warning")

    # Kahn's algorithm over the remaining tasks, stable in filename order: each
    # round takes every task whose in-run prerequisites are already placed.
    ordered: list[Task] = []
    placed: set[str] = set()
    pending = [task for task in candidates if task.slug in runnable]
    while pending:
        ready = [
            task for task in pending
            if all(dep in placed for dep in task.depends_on if dep in runnable)
        ]
        if not ready:
            # A dependency cycle cannot be satisfied in any order: say so, then
            # queue what is left in filename order rather than dropping it.
            say("warning: dependency cycle among "
                f"{', '.join(task.slug for task in pending)}; running them in filename order",
                "warning")
            ordered.extend(pending)
            break
        ordered.extend(ready)
        placed.update(task.slug for task in ready)
        pending = [task for task in pending if task.slug not in placed]

    return ordered[: args.limit] if args.limit else ordered


@dataclass
class Attempt:
    """What a single agent session claimed, before the harness checks it."""

    status: str
    note: str
    tail: list[str]
    log_name: str
    exit_code: int


@dataclass
class SessionRun:
    """Everything one completed agent session produced, for the log and the verdict parsers."""

    output: str
    errput: str
    assistant: str
    transcript: str
    timed_out: bool
    json_mode: bool
    turn_count: int
    exit_code: int


class AgentSpawnError(Exception):
    """The agent executable could not be started for a session; the message is what the log records."""


# Backwards-compatible alias: the exception used to be Pi-only.
PiSpawnError = AgentSpawnError


def run_agent_session(cmd: list[str], stdin_text: str, log_path: Path, cfg: dict,
                      agent: str = "pi", modulator_role: str | None = None) -> SessionRun:
    """Run one agent session to completion and write its log.

    Shared by implement attempts and review sessions, for every backend: the long
    instruction block is piped in (`claude -p` and a piped `copilot` read their whole
    stdin as the prompt, Pi prepends it to the first prompt), so the command line stays short (see the
    README note about Windows .cmd shims), and the prompt is recorded too - every
    session stays reviewable after the fact. Raises AgentSpawnError when the agent
    cannot be started; the caller decides what a missing session means for the task.
    """
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    bin_name = cfg[AGENT_BIN_KEYS.get(agent, "pi_bin")]
    label = AGENT_LABELS.get(agent, "Pi")
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=WORKSPACE,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=agent_env(cfg, agent, modulator_role),
        )
    except FileNotFoundError:
        raise AgentSpawnError(f"{label} executable {bin_name!r} was not found") from None
    except OSError as exc:
        raise AgentSpawnError(f"cannot run {bin_name!r}: {exc}") from None

    try:
        proc.stdin.write(stdin_text.encode("utf-8"))
        proc.stdin.close()
    except OSError:
        pass

    output, errput, assistant, transcript, timed_out, json_mode, turn_count = \
        stream_agent_process(proc, cfg, agent)
    log_path.write_text(
        f"exit: {proc.returncode}\n\n--- prompt (stdin) ---\n{stdin_text}\n"
        f"\n--- live transcript ---\n{transcript}\n"
        f"\n--- stdout (raw) ---\n{output}\n\n--- stderr ---\n{errput}\n",
        encoding="utf-8",
    )
    return SessionRun(output, errput, assistant, transcript, timed_out, json_mode,
                      turn_count, proc.returncode)


def run_attempt(
    task: Task, cfg: dict, args: argparse.Namespace, attempt: int, prior_note: str = ""
) -> Attempt:
    """One agent session on this task. Returns the model's claim; run_task decides if it holds."""
    cmd = build_command(task, cfg, attempt, prior_note)
    stdin_text = build_stdin(task, cfg, prior_note) or ""
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def show(cmd_line: str) -> None:
        say(cmd_line, "prompt")
        if stdin_text:
            say(f"--- stdin ---\n{stdin_text}\n--- end of stdin ---", "prompt")

    say(f"\n=== {task.slug} (attempt {attempt}) ===", "header")
    if cfg["stream_output"]:
        say("live output: [thinking] model reasoning, [assistant] its reply, "
            "[tool] every command/edit it runs and its result "
            "(each in its own colour" + (", colours off" if not cfg["use_color"] else "") + ")")
    if prior_note:
        say(f"{tag()} handed to the model:\n{prior_note}", "prompt")
    if args.dry_run:
        show(" ".join(f'"{part}"' if " " in part else part for part in cmd))
        return Attempt(TODO, "dry run", [], "", 0)

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOGS_DIR / f"{task.slug}-run{attempt}.log"

    mod_role = claude_modulator_role(cfg, review=False) if cfg["agent"] == "claude" else None
    try:
        session = run_agent_session(cmd, stdin_text, log_path, cfg, cfg["agent"],
                                    modulator_role=mod_role)
    except AgentSpawnError as exc:
        print(f"error: {exc}", file=sys.stderr)
        write_task(task, FAILED, [f"{stamp} attempt {attempt}: {exc}"])
        sys.exit(2)

    if session.timed_out:
        max_t = cfg.get("max_turns", 0)
        if max_t and session.turn_count >= max_t:
            detail = f"max_turns ({max_t}) reached after {session.turn_count} turn(s)"
        else:
            detail = f"timed out after {cfg['timeout_seconds']}s"
        say(f"{task.slug}: {detail}", "error")
        return Attempt(FAILED, detail, [], log_path.name, session.exit_code)

    # Prefer the authoritative assistant text for the STATUS line. In JSON mode the raw
    # stream contains the same text as escaped JSON, so it is only a last resort.
    matches = STATUS_RE.findall(session.assistant or ("" if session.json_mode else session.output))
    # Copilot echoes the whole prompt (with the STATUS protocol text) back as a
    # user.message event, so its raw JSONL must never be searched: a session with no
    # assistant answer falls through to the exit-code fallback instead.
    if (not matches and session.json_mode and session.assistant == ""
            and cfg.get("agent") != "copilot"):
        matches = STATUS_RE.findall(session.output)
    if matches:
        status = matches[-1][0].lower()
        note = matches[-1][1].strip()
    else:
        status = DONE if session.exit_code == 0 else FAILED
        note = "no STATUS line in output"

    tail = [line.strip() for line in (session.assistant or session.output).strip().splitlines() if line.strip()]
    tail = tail[-cfg["log_tail_lines"]:]
    report_key = {DONE: "ok", BLOCKED: "warning", FAILED: "error"}.get(status, "pi")
    say(f"{task.slug}: model reported {status} (exit {session.exit_code}, log: "
        f"{display_path(log_path)})", report_key)
    return Attempt(status, note, tail, log_path.name, session.exit_code)


def parse_review_verdict(text: str) -> tuple[str, list[str]]:
    """Parse a reviewer's verdict and findings. Returns ("PASS"|"FAIL", findings).

    The verdict is a line that is exactly `REVIEW: PASS` or `REVIEW: FAIL` (the last
    one wins, like the STATUS protocol). Findings are the lines around it: everything
    after the verdict when the protocol puts them there, the bullet lines before it
    otherwise. A missing or unparseable verdict counts as FAIL with "no verdict" as
    the finding.
    """
    lines = [line.strip() for line in (text or "").splitlines()]
    verdict_i = -1
    verdict = ""
    for i, line in enumerate(lines):
        m = REVIEW_RE.match(line)
        if m:
            verdict_i = i
            verdict = m.group(1).upper()
    if verdict_i < 0:
        return "FAIL", ["no verdict line (REVIEW: PASS or REVIEW: FAIL) in the review output"]
    after = [line for line in lines[verdict_i + 1:] if line]
    before = [line for line in lines[:verdict_i] if line.startswith(("-", "*"))]
    findings = after if after else before
    return verdict, findings[:20]


def run_review(task: Task, cfg: dict, stage: str, attempt: int,
               baseline: dict | None) -> tuple[str, list[str]]:
    """One review session for a task. Returns (verdict, findings); FAIL on any doubt.

    The review runs as a separate fresh session with its own rules, so no context
    bleeds from the implement session. Named review:<name> stages are strictly
    read-only (reviewer_tools). The bare `review` stage (generic code review) also
    gets execution ability (bash/Bash on the allowlist) so it can launch and interact
    with the app for UI testing, and the runner enforces its read-only access to the
    repo itself: the working tree of every project repo is snapshotted immediately
    before and after the session, and any repo-file change the review caused (in any
    repo; `<repo>/<path>` in a multi-repo project) is an automatic FAIL with an
    explicit finding (gitignored build artifacts never enter the snapshots and do not
    count). Review sessions never touch the task's attempts counter: they are quality
    gates like verify, not implement sessions.
    """
    generic = stage == GENERIC_REVIEW_STAGE
    changed = changed_since(baseline)
    cmd = build_review_command(task, cfg, stage, attempt, changed)
    stdin_text = build_review_stdin(task, cfg, stage, changed) or ""
    # The generic stage's id has no stage segment: <slug>-review-run<N>, distinct
    # from the named reviews' <slug>-review-<name>-run<N>.
    log_path = LOGS_DIR / f"{task.slug}-review-{review_log_segment(stage)}run{attempt}.log"

    say(f"\n=== {task.slug} ({review_label(stage)} review, attempt {attempt}) ===", "header")
    say(" ".join(f'"{part}"' if " " in part else part for part in cmd), "prompt")
    if stdin_text:
        say(f"--- stdin ---\n{stdin_text}\n--- end of stdin ---", "prompt")

    before = project_snapshot() if generic else None
    mod_role = claude_modulator_role(cfg, review=True) if cfg["agent"] == "claude" else None
    try:
        session = run_agent_session(cmd, stdin_text, log_path, cfg, cfg["agent"],
                                    modulator_role=mod_role)
    except AgentSpawnError as exc:
        # A review that cannot even start is a failed gate: the task goes back through
        # the normal retry path, bounded by max_attempts like any other failure.
        say(f"{task.slug}: {review_label(stage)} review could not start: {exc}", "error")
        return "FAIL", [str(exc)]

    after = project_snapshot() if generic else None

    if session.timed_out:
        max_t = cfg.get("max_turns", 0)
        detail = (f"max_turns ({max_t}) reached after {session.turn_count} turn(s)"
                  if max_t and session.turn_count >= max_t
                  else f"timed out after {cfg['timeout_seconds']}s")
        say(f"{task.slug}: {review_label(stage)} review {detail}", "error")
        return "FAIL", [f"the review session {detail}"]

    # Prefer the authoritative assistant text for the verdict, like the STATUS line.
    text = session.assistant or ("" if session.json_mode else session.output)
    verdict, findings = parse_review_verdict(text)

    # Harness-level enforcement for the generic stage (not just prompt rules): a
    # repo-file change the review session caused is an automatic FAIL, whatever
    # verdict it printed. Gitignored build artifacts never enter the snapshots.
    if generic and before is not None and after is not None:
        touched = project_tree_changed(before, after)
        if touched:
            shown = ", ".join(touched[:8]) + (" ..." if len(touched) > 8 else "")
            finding = (
                "the review session changed repository files - a reviewer must not "
                "modify the working tree (gitignored build artifacts do not count): "
                + shown
            )
            say(f"{task.slug}: {review_label(stage)} review auto-FAIL - {finding}", "error")
            verdict = "FAIL"
            findings = [finding] + findings

    say(f"{task.slug}: {review_label(stage)} review {verdict} (exit {session.exit_code}, log: "
        f"{display_path(log_path)})", "ok" if verdict == "PASS" else "error")
    if verdict == "FAIL":
        for finding in findings:
            say(f"{tag()} finding: {finding}", "error")
    return verdict, findings


def run_task(task: Task, cfg: dict, args: argparse.Namespace) -> str:
    """Run one task, looping on that same task until the harness checks pass.

    A session that claims DONE is not enough: the runner re-runs verify_commands itself
    (and, with require_tests, checks that production changes came with test changes). If a
    check fails, the task stays open and a fresh Pi session gets it back together with the
    failing output, until max_attempts is used up.

    On top of that, the task's stage pipeline (frontmatter `pipeline:` overrides the config)
    can add review stages: after implement+verify passed, each configured review runs as a
    separate fresh review session in listed order. A review that reports REVIEW: FAIL hands
    its findings back through the same retry mechanism (prior_note), so review-driven retries
    stay bounded by max_attempts on implement sessions exactly like a red verify; review
    sessions themselves never increment the attempts counter.

    The generic `review` stage carries one extra bound of its own: the human-intervention
    guard. Its rejections are counted in a dedicated counter (review_rejections, local to
    this run - a --retry-failed restart starts fresh) instead of the attempts accounting,
    and after REVIEW_REJECTION_LIMIT of them the task is marked BLOCKED - never auto-retried,
    waiting for a human - even when attempts remain. Whichever limit trips first wins; when
    both trip at the same time, BLOCKED wins over FAILED.
    """
    # The task's repo scope (frontmatter `repos:`): a scope that names no project repo
    # fails the attempt before any agent is started.
    scope = task_scope(task)
    if task.repos and not scope:
        problem = (f"the task's repos: scope ({', '.join(task.repos)}) names no repo of this "
                   f"project (known: {', '.join(REPOS)}); the agent was not started")
        say(f"{task.slug}: {problem}", "error")
        if args.dry_run:
            return TODO
        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        write_task(task, FAILED, [f"{stamp} attempt {task.attempts + 1}: status=failed "
                                  f"{problem}", f"  check: {problem}"])
        return FAILED
    baseline = project_baseline()
    # Multi-repo delivery picks the repos changed since the task first ran (kept
    # across runs of the same task); single-repo delivery is unchanged.
    delivery_base = (delivery_baseline(task, persist=not args.dry_run)
                     if MULTI_REPO else {})
    max_attempts = max(1, cfg["max_attempts"])
    prior_note = ""
    rounds = 0
    review_rejections = 0  # generic-review rejections this run; the BLOCKED guard counts these

    while True:
        rounds += 1
        current = read_task(task.path)
        attempt = current.attempts + 1
        if rounds > max_attempts:
            # Cannot happen while write_task increments attempts; it keeps this loop bounded
            # even if a task file was edited by hand mid-run.
            print(f"{current.slug}: stopped after {rounds - 1} attempt(s)", file=sys.stderr)
            return FAILED
        result = run_attempt(current, cfg, args, attempt, prior_note)
        if args.dry_run:
            return TODO

        stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if result.status == BLOCKED:
            entries = [f"{stamp} attempt {attempt}: status=blocked exit={result.exit_code} "
                       f"log={result.log_name} {result.note}".strip()]
            entries += [f"  {line}" for line in result.tail]
            write_task(current, BLOCKED, entries)
            return BLOCKED

        # The effective pipeline: the task's frontmatter `pipeline:` overrides the config
        # for this task; unknown stages are warned about and dropped here either way.
        pipeline = known_stages(current.pipeline or cfg["pipeline"])

        problems: list[str] = []
        if result.status == DONE:
            # A change in a project repo outside the task's `repos:` scope rides the
            # normal retry path, like a red verify.
            problems += scope_problems(current, scope, baseline)
            if "verify" in pipeline:
                problems += test_coverage_notes(current, cfg, baseline)
                problems += run_verification(current, cfg)
            # Review stages: quality gates after implement+verify passed, in the listed
            # order - the generic `review` stage sits among the named review:* stages
            # exactly where the pipeline lists it (the default places it directly after
            # verify). Each implement attempt gets at most one round per stage; the first
            # FAIL stops the pipeline and its findings become the retry context
            # (prior_note below). Generic-review rejections are counted separately for
            # the human-intervention guard below; they never ride the attempts
            # accounting.
            if not problems:
                for stage in pipeline:
                    if stage != GENERIC_REVIEW_STAGE \
                            and not stage.startswith(REVIEW_STAGE_PREFIX):
                        continue
                    verdict, findings = run_review(current, cfg, stage, attempt, baseline)
                    if verdict != "PASS":
                        if stage == GENERIC_REVIEW_STAGE:
                            review_rejections += 1
                        problems.append(
                            f"the {review_label(stage)} review rejected this attempt; "
                            "fix the findings:\n" + "\n".join(findings)
                        )
                        break
        else:
            problems.append(f"the model reported {result.status.upper()}: {result.note or 'no detail'}")

        if not problems:
            # Delivery: "pr" replaces the direct-commit step with branch + push + GitLab
            # merge request; opening the MR is part of DONE, so a delivery failure marks
            # the task failed (never archived) with the exact state in its run log.
            delivery = task_delivery(current, cfg)
            branch = ""
            mr_url = ""
            mr_urls = None
            mr_part = ""
            if MULTI_REPO:
                # All-or-nothing across the repos: every check passed in every repo
                # (problems is empty), and deliver() orders the git writes.
                results: dict = {}
                if delivery == "pr" or cfg["commit"]:
                    targets = repos_to_deliver(current, cfg, delivery, scope,
                                               delivery_base)
                    if targets:
                        ok, results, detail = deliver(current, cfg, targets, result.note,
                                                      attempt, delivery)
                        for line in delivery_state(results):
                            say(f"{current.slug}: {line}", "pi" if ok else "error")
                        if not ok:
                            entries = [f"{stamp} attempt {attempt}: status=failed (model=done) "
                                       f"exit={result.exit_code} log={result.log_name} "
                                       f"delivery failed: {detail}".strip()]
                            entries += [f"  {line}" for line in delivery_state(results)]
                            entries += [f"  {line}" for line in result.tail]
                            write_task(current, FAILED, entries)
                            say(f"{current.slug}: delivery failed - {detail[:300]}", "error")
                            return FAILED
                    else:
                        say(f"{current.slug}: nothing to deliver (no repository changed)", "pi")
                if delivery == "pr":
                    branch = harness_branch(current) if results else ""
                    urls = [(name, r["mr_url"]) for name, r in results.items() if r["mr_url"]]
                    mr_url = urls[0][1] if urls else ""
                    mr_urls = " ".join(url for _, url in urls)
                    mr_part = "".join(f" mr[{name}]={url}" for name, url in urls)
            elif delivery == "pr":
                ok, mr_url, detail = deliver_merge_request(current, cfg, result.note, attempt)
                if not ok:
                    entries = [f"{stamp} attempt {attempt}: status=failed (model=done) "
                               f"exit={result.exit_code} log={result.log_name} "
                               f"delivery failed: {detail}".strip()]
                    entries += [f"  {line}" for line in result.tail]
                    write_task(current, FAILED, entries)
                    say(f"{current.slug}: delivery failed - {detail[:300]}", "error")
                    return FAILED
                branch = harness_branch(current)
                mr_part = f" mr={mr_url}" if mr_url else ""
            entries = [f"{stamp} attempt {attempt}: status=done exit={result.exit_code} "
                       f"log={result.log_name}{mr_part} {result.note}".strip()]
            entries += [f"  {line}" for line in result.tail]
            write_task(current, DONE, entries)
            if MULTI_REPO:
                drop_delivery_baseline(current)
            if delivery == "pr" and MULTI_REPO:
                if mr_urls:
                    say(f"{current.slug}: merge requests opened:{mr_part}", "ok")
                else:
                    say(f"{current.slug}: done (nothing to deliver)", "ok")
            elif delivery == "pr":
                say(f"{current.slug}: merge request opened: {mr_url}", "ok")
            elif has_verify_commands(cfg) or cfg["require_tests"]:
                say(f"{current.slug}: done (attempt {attempt} passed the harness checks)", "ok")
            else:
                say(f"{current.slug}: done (attempt {attempt}; no harness checks configured)", "ok")
            dest = archive_task(current)
            say(f"{current.slug}: archived to {display_path(dest)}", "ok")
            if delivery == "direct" and cfg["commit"] and not MULTI_REPO:
                _commit_task(current, result.note, cfg)
            run_on_done_hook(current, cfg, branch, mr_url, mr_urls)
            return DONE

        # Human-intervention guard for the generic review: at most
        # REVIEW_REJECTION_LIMIT rejections per task run. This check runs BEFORE the
        # max_attempts exhaustion branch: review rejections are not counted toward
        # max_attempts and the guard is not bounded by how many attempts remain, so
        # when both limits trip at the same time BLOCKED wins over FAILED.
        if review_rejections >= REVIEW_REJECTION_LIMIT:
            entries = [f"{stamp} attempt {attempt}: status=blocked (model={result.status}) "
                       f"exit={result.exit_code} log={result.log_name} "
                       f"{REVIEW_REJECTION_LIMIT} review rejections exhausted - human "
                       "intervention required; the task is not retried automatically"]
            entries += [f"  check: {problem}" for problem in problems]
            entries += [f"  {line}" for line in result.tail]
            write_task(current, BLOCKED, entries)
            say(f"{current.slug}: {REVIEW_REJECTION_LIMIT} code-review rejections - stopping; "
                "human intervention required", "error")
            return BLOCKED

        exhausted = rounds >= max_attempts
        next_status = FAILED if exhausted else TODO
        # The run log keeps a one-line summary per attempt; the full problem text
        # (review findings included) goes into the check entries and the retry note.
        summary = "; ".join(p.splitlines()[0] if p.splitlines() else p for p in problems)
        entries = [f"{stamp} attempt {attempt}: status={next_status} "
                   f"(model={result.status}) exit={result.exit_code} log={result.log_name} {summary}".strip()]
        entries += [f"  check: {problem}" for problem in problems]
        entries += [f"  {line}" for line in result.tail]
        write_task(current, next_status, entries)

        if exhausted:
            say(f"{current.slug}: failed after {attempt} attempt(s) - {summary[:300]}", "error")
            return FAILED

        say(f"{current.slug}: checks failed on attempt {attempt}; re-running the same task "
            f"({max_attempts - rounds} session(s) left for this task)", "error")
        # A multi-repo project may fail in every repo at once; its cap grows with the
        # repo count so every repo's failure reaches the next attempt.
        note_cap = 2000 * (len(REPOS) + 1) if MULTI_REPO else 2000
        prior_note = (
            f"Attempt {attempt} of this task did not pass the harness checks:\n"
            + "\n".join(f"- {problem}" for problem in problems)[:note_cap]
            + "\nFix the code and/or the tests, re-run the verification commands yourself, "
            "and only report STATUS: DONE once they are green."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Sequential task runner for Pi.")
    parser.add_argument(
        "--project",
        metavar="KEY",
        help="resolve the repo root and data dir through the project registry "
             "(mutually exclusive with --repo; one of --project/--repo is required)",
    )
    parser.add_argument(
        "--repo",
        metavar="PATH",
        help="use PATH as the repo root directly (requires --data-dir; mutually "
             "exclusive with --project)",
    )
    parser.add_argument(
        "--registry",
        metavar="PATH",
        help="projects.json registry location (default: $HARNESS_REGISTRY, else "
             "<harness-parent>/harness-data/projects.json)",
    )
    parser.add_argument(
        "--data-dir",
        metavar="PATH",
        help="the project's data dir: tasks/, archived-tasks/, sessions/, logs/ and "
             "config.json are read from and written to it (required with --repo; with "
             "--project the registry entry's data dir is the default)",
    )
    parser.add_argument("--limit", type=int, default=0, help="maximum number of tasks in this run")
    parser.add_argument("--only", nargs="+", metavar="SLUG", help="run only these task slugs")
    parser.add_argument("--retry-failed", action="store_true", help="also pick up failed/blocked tasks")
    parser.add_argument("--keep-going-blocked", action="store_true", help="do not stop when a task reports BLOCKED")
    parser.add_argument("--model", help="Pi model, e.g. sonnet:high")
    parser.add_argument("--provider", help="Pi provider, e.g. basalt")
    parser.add_argument("--thinking", help="off|minimal|low|medium|high|xhigh|max")
    parser.add_argument("--tools", help="Pi tool allowlist, e.g. read,grep,find,ls,edit,write")
    parser.add_argument(
        "--modulator-role",
        help="Modulator role for the implement sessions (chat|build|review|ambient|off;"
             " default build; overrides modulator_role in config; Pi takes it as"
             " --modulator-role, Claude Code as MODULATOR_ROLE, the Copilot CLI has no"
             " official adapter and ignores it)",
    )
    parser.add_argument(
        "--modulator-witness",
        help="one or two comma-separated witness models for pi's --modulator-witness"
             " (provider/model[:thinking] or self); only meaningful with role build,"
             " a Pi-only flag (overrides modulator_witness in config)",
    )
    parser.add_argument(
        "--modulator-review-role",
        help="Modulator role for every review session (default review; the Claude Code"
             " adapter knows no review role and runs review sessions dormant; overrides"
             " modulator_review_role in config)",
    )
    parser.add_argument(
        "--context",
        help="context window for the active agent: claude 1m|200k, copilot "
             "default|long_context (overrides the agent block's `context`; not for pi)",
    )
    parser.add_argument(
        "--pipeline",
        metavar="STAGES",
        help="comma-separated stage pipeline for this one-off run, e.g. "
             "implement,verify,review,review:security,review:performance (overrides the "
             "config pipeline; a task frontmatter `pipeline:` still wins for that task)",
    )
    parser.add_argument("--timeout", type=int, help="seconds allowed per Pi session")
    parser.add_argument(
        "--grace",
        type=int,
        help="seconds after the timeout deadline to wait for an in-progress tool to finish "
             "(overrides timeout_grace_seconds in config)",
    )
    parser.add_argument(
        "--max-turns",
        type=int,
        help="max Pi turns per task session, enforced at turn boundaries; 0 = unlimited "
             "(overrides max_turns in config)",
    )
    parser.add_argument(
        "--max-attempts",
        type=int,
        help="how many Pi sessions one task may use before it is marked failed (default 3)",
    )
    parser.add_argument(
        "--verify",
        nargs="+",
        metavar="CMD",
        help="test commands the runner re-runs after every attempt; overrides verify_commands",
    )
    parser.add_argument(
        "--no-verify",
        action="store_true",
        help="skip the runner-side test commands (the model is then trusted on its own STATUS)",
    )
    parser.add_argument(
        "--require-tests",
        action="store_true",
        help="fail an attempt that changed production code without touching a test file",
    )
    parser.add_argument(
        "--no-require-tests",
        action="store_true",
        help="allow production changes with no test changes",
    )
    parser.add_argument("--ephemeral", action="store_true", help="use --no-session (session is not persisted)")
    parser.add_argument("--offline", action="store_true", help="pass --offline to Pi (no model catalog refresh)")
    parser.add_argument(
        "--trust",
        choices=sorted(VALID_TRUST),
        help="project trust for each Pi run: approve (--approve), ignore (--no-approve), ask (Pi default)",
    )
    parser.add_argument(
        "--agent",
        metavar="pi|claude|copilot",
        help="coding-agent backend for every session: pi (default), claude "
             "(Claude Code) or copilot (GitHub Copilot CLI); overrides the config agent "
             "key, an unknown value warns and falls back to pi",
    )
    parser.add_argument("--pi-bin", help="path to the pi executable (pi agent only)")
    parser.add_argument("--claude-bin", help="path to the claude executable (claude agent only)")
    parser.add_argument("--copilot-bin",
                        help="path to the copilot executable (copilot agent only)")
    parser.add_argument("--dry-run", action="store_true", help="show the command instead of running it")
    parser.add_argument("--list", action="store_true", help="list tasks and their status")
    parser.add_argument(
        "--no-stream",
        action="store_true",
        help="do not print what Pi is thinking/doing live (output still lands in logs/)",
    )
    parser.add_argument(
        "--stream",
        action="store_true",
        help="force live output even when config disables it",
    )
    parser.add_argument(
        "--no-thinking",
        action="store_true",
        help="live-print tools and replies, but not thinking blocks",
    )
    parser.add_argument(
        "--color",
        choices=sorted(VALID_COLOR),
        help="colour the live output per action kind: auto (only on a terminal), always, never",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="same as --color never (also honoured: the NO_COLOR environment variable)",
    )
    parser.add_argument(
        "--raw",
        action="store_true",
        help="also print the agent's raw JSONL events (full raw stream is always kept in logs/)",
    )
    parser.add_argument(
        "--delivery",
        choices=sorted(VALID_DELIVERY),
        help="delivery mode for a verified DONE: direct = commit/push as today, "
             "pr = harness/<slug> branch + push + GitLab merge request (overrides the "
             "config delivery; in pr mode --commit/--no-commit/--push are ignored - "
             "the branch, commit and push are implied)",
    )
    parser.add_argument(
        "--commit",
        action="store_true",
        help="stage and commit after every verified DONE (overrides config commit=false; "
             "only affects delivery: direct, ignored in pr mode)",
    )
    parser.add_argument(
        "--no-commit",
        action="store_true",
        help="skip the commit step even when config has commit=true (only affects "
             "delivery: direct, ignored in pr mode)",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="push to origin after each commit (implies --commit; only affects "
             "delivery: direct, ignored in pr mode)",
    )
    args = parser.parse_args()

    if args.project and args.repo:
        print("error: --project and --repo are mutually exclusive; use one of them",
              file=sys.stderr)
        return 2

    # REPO and every DATA-derived path must be resolved before anything reads tasks,
    # config, sessions or logs (see resolve_paths).
    try:
        entry = resolve_paths(
            project=args.project or "",
            repo=args.repo or "",
            data_dir=args.data_dir or "",
            registry=args.registry or "",
        )
    except RegistryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    cfg = load_config()
    if args.agent:
        cfg["agent"] = args.agent
    # The effective agent for this run: an invalid value (from config or CLI) is
    # treated as "pi" here; validate_config() below warns and resets it.
    agent = cfg["agent"] if cfg["agent"] in VALID_AGENTS else "pi"
    set_agent_tag(agent)
    if args.project or args.repo:
        label = f"project {args.project}" if args.project else "repo"
        if MULTI_REPO:
            listed = ", ".join(f"{repo.name}:{repo.path.as_posix()}" for repo in REPOS.values())
            say(f"{tag()} {label}: repos={listed} workspace={WORKSPACE.as_posix()} "
                f"data={DATA.as_posix()}", "pi")
        else:
            say(f"{tag()} {label}: repo={REPO.as_posix()} data={DATA.as_posix()}", "pi")
    pi_mode = agent == "pi"
    # Agent-specific overrides apply to the active agent: --model/--tools land in
    # the active agent's keys, --thinking in the shared key (it maps onto --effort
    # for claude and --reasoning-effort for copilot), --context in the active agent's
    # context key (claude/copilot only), and the Pi-only flags are
    # ignored for the other agents with a note.
    if args.model:
        cfg[{"claude": "claude_model", "copilot": "copilot_model"}.get(agent, "model")] = \
            args.model
    if args.tools:
        cfg[{"claude": "claude_tools", "copilot": "copilot_tools"}.get(agent, "tools")] = \
            args.tools
    for modulator_flag in ("--modulator-role", "--modulator-witness",
                           "--modulator-review-role"):
        value = getattr(args, modulator_flag.lstrip("-").replace("-", "_"))
        if not value:
            continue
        if agent == "copilot":
            print(f"note: the GitHub Copilot CLI has no official modulator adapter;"
                  f" {modulator_flag} is ignored for agent=copilot", file=sys.stderr)
        else:
            cfg[modulator_flag.lstrip("-").replace("-", "_")] = value
    if args.thinking:
        cfg["thinking"] = args.thinking
    if args.context:
        context = args.context.strip().lower()
        valid_context = {"claude": VALID_CLAUDE_CONTEXT,
                         "copilot": VALID_COPILOT_CONTEXT}.get(agent)
        if valid_context is None:
            print(f"note: --context has no Pi equivalent; ignored for agent={agent}",
                  file=sys.stderr)
        elif context not in valid_context:
            print(f"error: --context for agent={agent} must be one of "
                  f"{', '.join(sorted(valid_context))}", file=sys.stderr)
            return 2
        else:
            cfg[f"{agent}_context"] = context
    if args.provider:
        if not pi_mode:
            print(f"note: --provider is a Pi-only setting; ignored for agent={agent}",
                  file=sys.stderr)
        else:
            cfg["provider"] = args.provider
    if args.pi_bin:
        if not pi_mode:
            print(f"note: --pi-bin is a Pi-only setting; ignored for agent={agent}",
                  file=sys.stderr)
        else:
            cfg["pi_bin"] = args.pi_bin
    if args.claude_bin:
        if agent == "claude":
            cfg["claude_bin"] = args.claude_bin
        else:
            print(f"note: --claude-bin is a Claude-only setting; ignored for agent={agent}",
                  file=sys.stderr)
    if args.copilot_bin:
        if agent == "copilot":
            cfg["copilot_bin"] = args.copilot_bin
        else:
            print(f"note: --copilot-bin is a Copilot-only setting; ignored for agent={agent}",
                  file=sys.stderr)
    if args.timeout:
        cfg["timeout_seconds"] = args.timeout
    if args.grace is not None:
        cfg["timeout_grace_seconds"] = args.grace
    if args.max_turns is not None:
        cfg["max_turns"] = args.max_turns
    if args.max_attempts:
        cfg["max_attempts"] = args.max_attempts
    if args.verify:
        cfg["verify_commands"] = [cmd for cmd in args.verify if cmd.strip()]
    if args.no_verify:
        cfg["verify_commands"] = []
        cfg["_no_verify"] = True  # clears every repo's verify_commands too
    if args.pipeline:
        cfg["pipeline"] = split_stages(args.pipeline)
    if args.require_tests:
        cfg["require_tests"] = True
    if args.no_require_tests:
        cfg["require_tests"] = False
    if args.ephemeral:
        cfg["ephemeral_sessions"] = True
    if args.offline:
        if not pi_mode:
            print(f"note: --offline is a Pi-only setting; ignored for agent={agent}",
                  file=sys.stderr)
        else:
            cfg["offline"] = True
    if args.trust:
        if agent == "claude":
            print("note: --trust is a Pi-only setting; ignored for agent=claude",
                  file=sys.stderr)
        else:
            # copilot: approve -> --trust-folder, ignore/ask -> nothing.
            cfg["project_trust"] = args.trust
    if args.no_stream:
        cfg["stream_output"] = False
    if args.stream:
        cfg["stream_output"] = True
    if args.no_thinking:
        cfg["stream_thinking"] = False
    if args.color:
        cfg["color"] = args.color
    if args.no_color:
        cfg["color"] = "never"
    if args.raw:
        cfg["stream_raw"] = True
    if args.delivery:
        cfg["delivery"] = args.delivery
    if args.commit:
        cfg["commit"] = True
    if args.no_commit:
        cfg["commit"] = False
        cfg["push"] = False
    if args.push:
        cfg["commit"] = True
        cfg["push"] = True
    if args.thinking and args.thinking not in VALID_THINKING:
        print(f"error: --thinking must be one of {', '.join(sorted(VALID_THINKING))}", file=sys.stderr)
        return 2
    validate_config(cfg)
    apply_repo_settings(cfg)

    if not TASKS_DIR.is_dir():
        print(f"error: {TASKS_DIR} does not exist", file=sys.stderr)
        return 2

    tasks = [read_task(p) for p in sorted(TASKS_DIR.glob("*.md"))]

    if args.list:
        colour = {TODO: "prompt", DONE: "ok", BLOCKED: "warning", FAILED: "error"}
        for task in tasks:
            deps = f" (depends on {', '.join(task.depends_on)})" if task.depends_on else ""
            attempts = f" attempts={task.attempts}" if task.attempts else ""
            say(f"{task.status:<8} {task.slug}{attempts}{deps}", colour.get(task.status, "pi"))
        return 0

    selected = select_tasks(args)
    if not selected:
        print("no tasks to run (every task is done, blocked, or filtered out)")
        return 0

    # Resolve the active agent's executable the same way for every backend, and
    # probe its --help once so unsupported flags are skipped with a note.
    bin_key = AGENT_BIN_KEYS[agent]
    bin_name = cfg[bin_key]
    agent_bin = shutil.which(bin_name)
    if not agent_bin and Path(bin_name).is_file():
        agent_bin = str(Path(bin_name).resolve())
    if not agent_bin:
        if not args.dry_run:
            if agent == "claude":
                print(
                    f"error: '{bin_name}' not found. Install Claude Code:\n"
                    "  npm install -g @anthropic-ai/claude-code\n"
                    "then sign in once with `claude` (OAuth) so your MCP connectors"
                    " load; or set claude_bin in the project's config.json (its data dir).",
                    file=sys.stderr,
                )
            elif agent == "copilot":
                print(
                    f"error: '{bin_name}' not found. Install GitHub Copilot CLI:\n"
                    "  npm install -g @github/copilot\n"
                    "  (or: brew install copilot-cli)\n"
                    "then authenticate once with `copilot login` (or export GH_TOKEN /"
                    " GITHUB_TOKEN with a token that has Copilot access); or set"
                    " copilot_bin in the project's config.json (its data dir).",
                    file=sys.stderr,
                )
            else:
                print(
                    f"error: '{bin_name}' not found. Install Pi (needs Node.js 22.19+):\n"
                    '  powershell -c "irm https://pi.dev/install.ps1 | iex"\n'
                    "or set pi_bin in the project's config.json (its data dir).",
                    file=sys.stderr,
                )
            return 2
        print(f"note: '{bin_name}' is not installed; the dry run below is unverified",
              file=sys.stderr)
    else:
        cfg[bin_key] = agent_bin
        if agent == "claude":
            cfg["claude_help"] = get_agent_help(agent_bin)
        elif agent == "copilot":
            cfg["copilot_help"] = get_agent_help(agent_bin)
        else:
            cfg["pi_help"] = get_agent_help(agent_bin)

    # Claude attempts never persist sessions (--no-session-persistence) and Copilot
    # keeps its sessions in its own store (~/.copilot/session-state/), so there is
    # no sessions/ dir to create for either.
    if not args.dry_run and agent == "pi" and not cfg["ephemeral_sessions"]:
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)

    say(f"{len(selected)} task(s) queued: {', '.join(t.slug for t in selected)}", "header")
    results: dict[str, str] = {}
    for task in selected:
        current = read_task(task.path)
        status = run_task(current, cfg, args)
        results[current.slug] = status
        if status == BLOCKED and not args.keep_going_blocked:
            say("stopping: a task needs human input", "warning")
            break

    not_done = [slug for slug, status in results.items() if status not in (DONE, TODO)]
    done = [slug for slug, status in results.items() if status == DONE]
    summary = f"run summary: {len(done)} done"
    if not_done:
        summary += f", {len(not_done)} not done: {', '.join(not_done)}"
    say(f"\n{summary}", "ok" if not not_done else "error")
    return 0 if not not_done else 1


if __name__ == "__main__":
    sys.exit(main())
