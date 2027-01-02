# Task backlog harness (Pi, Claude Code, GitHub Copilot CLI + Python)

Point an LLM coding agent at a folder of Markdown task files. A Python runner picks the
next ready task, gives it to a **fresh agent session** (Pi by default, Claude Code or
GitHub Copilot CLI on request - see [Choosing the agent](#choosing-the-agent-pi-claude-code-or-copilot)), records the
outcome in the task file, and moves on to the next task.

This repository is the **project-agnostic harness**. It is checked out **once, globally**
(e.g. `C:\p\harness-loop`) and run against any repository: every piece of mutable project
state - tasks, logs, sessions and the project's `config.json` - lives in that project's
**data dir** (e.g. `C:\p\harness-data\<key>`), not in the target repo and not in the
harness install. See [Run against any repo](#run-against-any-repo).

```
harness-loop/              # the harness install: one global checkout
├── runner.py              # the loop (stdlib only, Python 3.9+)
├── selftest.py            # tests for the loop itself (fake pi/claude/copilot, throwaway repo)
├── config.example.json    # template for a project's config.json (in its data dir)
├── rules.md               # appended to every implement session as system prompt (generic)
├── rules-review-code.md       # appended to generic code-review sessions (default `review` stage)
├── rules-review-security.md   # appended to security-review sessions (stage pipeline)
└── rules-review-performance.md # appended to performance-review sessions

<data dir>                 # all mutable project state (e.g. C:\p\harness-data\<key>)
├── config.json            # the project's settings (created from config.example.json)
├── tasks/                 # one .md file per task, frontmatter = state
├── archived-tasks/        # completed tasks, moved here automatically by the runner
├── backlog/               # parking lot for future task files (sample-task.md included)
├── task-assets/           # external assets for the tasks (images, files)
├── sessions/              # Pi session files (pi agent only; created per run, gitignored)
└── logs/                  # full agent stdout per attempt (created per run, gitignored)
```

The rules files (`rules.md`, `rules-review-*.md`) are harness-owned and stay with the
harness install; everything that changes while working belongs to the project and lives
in its data dir. A sibling `harness-data/projects.json` registry maps project keys to
repos and data dirs - see [Run against any repo](#run-against-any-repo).

Each loop is one agent process (`pi --print`, `claude -p` or a piped `copilot`) with its own fresh session,
so no conversation context is carried between tasks — only what is written in the task
file and in the rules files (`rules.md` for the implement session, `rules-review-*.md`
for the review sessions; see [Pipeline and review stages](#pipeline-and-review-stages)).
The runner streams that process live, so you watch the model think, answer and run tools
while it works (see [Watch the model work](#watch-the-model-work)).

## Install Pi

Pi is a Node CLI (Node 22.19+), installed separately from this Python runner:

```powershell
powershell -c "irm https://pi.dev/install.ps1 | iex"
pi --version
npm install -g @mariozechner/pi-coding-agent   # if you need it from npm
```

Auth: `export ANTHROPIC_API_KEY=...` (or `pi` with no flag to pick up cached OAuth).

## Install Claude Code

Claude Code is also a Node CLI, installed separately from this Python runner:

```powershell
npm install -g @anthropic-ai/claude-code
claude --version
```

Auth: sign in once with `claude` (OAuth). Sessions the runner starts keep your default
settings, so your OAuth sign-in and MCP connectors (Atlassian, Teams, ...) load exactly
as they do in your interactive sessions — the runner never passes `--bare`, `--safe-mode`
or `--strict-mcp-config`.

## Install GitHub Copilot CLI

GitHub Copilot CLI (`copilot`) is installed separately from this Python runner too:

```powershell
npm install -g @github/copilot      # or, on macOS/Linux: brew install copilot-cli
copilot --version
```

Auth: run `copilot login` once (device flow), or export `GH_TOKEN` / `GITHUB_TOKEN` with
a token that has Copilot access. Sessions the runner starts keep your default settings:
your login, your MCP servers (`~/.copilot/mcp-config.json` and the built-in GitHub MCP
server), your skills and the repo's `AGENTS.md` (Copilot loads it as custom
instructions) all load exactly as in an interactive session — the runner never passes
`--disable-builtin-mcps`, `--no-custom-instructions`, `--disable-mcp-server`, `--fleet`,
`--autopilot`, `--share`/`--share-gist` or Copilot's own `--agent` (a Copilot custom
agent, unrelated to the runner's `--agent`). If the binary is missing, the runner says
how to install and authenticate it, or set `copilot_bin` in the project's `config.json`.

## Choosing the agent: Pi, Claude Code or Copilot

Every session runs through one of three coding-agent backends. The project's `config.json`
picks it with the top-level `agent` key (`"pi"` — the default —, `"claude"` or
`"copilot"`), and any single run overrides it with `--agent pi|claude|copilot`. An unknown value warns and falls back
to `"pi"`, the usual config-validation style. Pi stays the default, so every existing
project keeps working untouched.

Agent-specific knobs live in per-agent blocks; shared keys (`timeout_seconds`,
`verify_commands`, `require_tests`/globs, delivery/GitLab, `pipeline`, `stream_*`,
`color`, commit/push, `on_done`, `prompt_mode`, `modulator_*`, ...) stay top-level and agent-agnostic:

```json
{
  "agent": "claude",
  "pi": {
    "pi_bin": "pi",
    "model": "",
    "provider": "",
    "thinking": "medium",
    "tools": "",
    "reviewer_tools": "read,grep,find,ls",
    "offline": false,
    "project_trust": "approve"
  },
  "claude": {
    "claude_bin": "claude",
    "model": "",
    "effort": "",
    "context": "",
    "tools": "",
    "disallowed_tools": "",
    "reviewer_tools": "Read,Grep,Glob,LS"
  },
  "copilot": {
    "copilot_bin": "copilot",
    "model": "",
    "effort": "",
    "context": "",
    "tools": "",
    "excluded_tools": "",
    "reviewer_tools": "view,grep,glob"
  }
}
```

- The `pi` block keeps the legacy flat Pi keys (`pi_bin`, `model`, `provider`,
  `thinking`, `tools`, `reviewer_tools`, `offline`, `project_trust`). Legacy flat keys
  in an existing `config.json` keep working untouched and are treated as the `pi`
  block; a block value overrides the flat key of the same name.
- The `claude` block carries the Claude knobs: `model` maps to `--model`, `effort` to
  `--effort` (low|medium|high|xhigh|max), `tools`/`disallowed_tools` to the tool
  allow/deny lists, and `reviewer_tools` to the read-only review allowlist (default
  `Read,Grep,Glob,LS` — the built-in analogue of Pi's `read,grep,find,ls`).
- The claude block's `context` sets the context window (empty = Claude Code's
  default). Claude Code has no context flag, so: `"1m"` appends the `[1m]` suffix to
  `model` (the 1M variant; needed for Opus/Sonnet 4.6, a no-op for models whose 1M
  window is native - Fable, Opus 4.7+, Sonnet 5+, Haiku 5.5) and clears an inherited
  `CLAUDE_CODE_DISABLE_1M_CONTEXT`; `"200k"` runs the session with
  `CLAUDE_CODE_DISABLE_1M_CONTEXT=1`, which caps every model at a 200K window. With
  `"1m"` and an empty `model` no suffix can be added - the account default model's
  own window applies. Any other value warns and falls back to empty.
- The Pi-style `thinking` level maps onto Claude's `--effort` where a counterpart
  exists (low/medium/high/xhigh/max); Pi's `off`/`minimal` have none and are skipped
  with a note. Pi-only keys (`provider`, `offline`, `project_trust`) are ignored for
  `agent: "claude"` with a note.
- The `copilot` block carries the GitHub Copilot CLI knobs: `model` maps to `--model`
  (empty = Copilot's configured default), `effort` to `--reasoning-effort`
  (none|minimal|low|medium|high|xhigh|max; an unknown value warns and falls back to
  the model default), `tools` to `--available-tools=` (empty = Copilot's default tool
  set), `excluded_tools` to `--excluded-tools=`, and `reviewer_tools` to the read-only
  review allowlist (default `view,grep,glob`; an empty value warns and falls back to
  it). The tool lists always use the single-argument `--flag=a,b,c` form, so the
  variadic flags can never swallow a following argument. `context` maps to
  `--context` (`default`|`long_context`; empty = Copilot's `contextTier` setting;
  models without tiered context windows ignore it; any other value warns and falls
  back to empty).
- For copilot the block's `effort` wins; otherwise the Pi-style `thinking` level maps
  onto `--reasoning-effort` (`off` → `none`, every other level to itself).
  `provider` and `offline` are ignored for `agent: "copilot"` with one startup note
  each; `project_trust` keeps a Copilot meaning: `approve` (the default) passes
  `--trust-folder` (trusts the repo's configuration for that one session), `ignore`
  and `ask` pass nothing.
- CLI overrides apply to the active agent: `--model`/`--tools` land in the active
  agent's keys and `--thinking` in the shared key (it maps onto `--effort` for
  claude and `--reasoning-effort` for copilot); `--context` sets the active agent's
  `context` (claude `1m`|`200k`, copilot `default`|`long_context`; another value exits
  2, and pi ignores it with a note); `--provider`/`--pi-bin`/`--offline`
  are Pi-only, `--trust` applies to pi and copilot, and each `--*-bin` flag
  (`--pi-bin`, `--claude-bin`, `--copilot-bin`) only applies to its own agent - for
  any other agent it is ignored with a note.
- Every flag is checked against the installed build's `--help` (probed once per run);
  a flag the build does not list is skipped with a note instead of breaking the run.

What stays the same for every agent: a fresh session per attempt, the live console
trace (thinking, tool calls + arguments, tool results, assistant text), the STATUS and
REVIEW protocols, the verify/retry/delivery/review orchestration, and the `logs/`
layout. What differs for Claude Code: implement sessions run headless with
`--permission-mode bypassPermissions` (parity with Pi's free tool execution; the prompt
still forbids git commit/push), named review sessions stay read-only (a `--tools`
allowlist, no bypass - the generic `review` stage is the exception: Bash joins its
allowlist and the same permission handling lets the execution proceed headlessly, so
it can launch and interact with the app for UI testing), every attempt is
`--no-session-persistence` (fresh, never resumed), the
task file is inlined into the stdin prompt (Claude does not expand `@path`), and
`max_turns` is enforced runner-side (Claude has no `--max-turns` flag). Claude's
headless stream is colourless JSONL, so all console colour keeps coming from the
runner's palette (see [Watch the model work](#watch-the-model-work)).

What differs for GitHub Copilot CLI:

- **Permissions.** Implement sessions run non-interactively with `--allow-all` (the
  bypassPermissions equivalent; on a build without it, `--allow-all-tools
  --allow-all-paths --allow-all-urls`) and `--no-ask-user`; the prompt still forbids
  git commit/push.
- **Reviews.** Named review sessions see only `--available-tools=<reviewer_tools>`
  and never get `--allow-all`. In non-interactive mode Copilot denies every tool
  request that would prompt, so even an overridden allowlist cannot write or execute.
  The generic `review` stage adds the shell tool (`bash`, `powershell` on Windows)
  plus `--allow-all`.
- **Sessions.** Every attempt is a new Copilot session: `--resume`, `--continue`,
  `--connect` and `--session-id` are never passed. Copilot keeps its sessions in its
  own store (`~/.copilot/session-state/<id>/`) and has no no-persistence flag. The
  runner never deletes them and creates no `sessions/` dir. Each session's id is shown
  as a runner note in the live view and the log, so you can inspect it later.
- **Prompt.** Copilot has neither `@path` expansion nor a system-prompt flag. In
  `prompt_mode: stdin` the prompt is piped on stdin without `-p`, which is also a
  non-interactive run. It carries the task file, `rules.md` (or the review rules
  file) and the shared instructions, each clearly delimited. In `prompt_mode: arg` a
  single-line `-p` names the absolute task and rules files, with `--add-dir` for both
  directories so read-only reviewers can read them.
- **Output and limits.** `--output-format json` streams JSONL when streaming is on,
  and `-s` prints only the final answer when it is off. `--no-color` and
  `--no-auto-update` are always passed. `max_turns` is enforced runner-side by
  counting top-level `assistant.turn_start` events, because there is no CLI flag.
  STATUS/REVIEW are parsed from the last non-empty `assistant.message`, because the
  closing `result` event carries no text.

## Modulator roles

The [modulator](https://github.com/PathGuided/modulator) is an optional extension that adds
event-driven runtime rules, completion gates and isolated review to a coding-agent session. The
harness passes its roles straight through: the **implement session** runs in `modulator_role`
(default `"build"`: completion gates, stack checks, self-review) and **every review session** runs
in `modulator_review_role` (default `"review"`), the generic `review` stage and named ones like
`review:security` alike. An empty string leaves the sessions without the modulator.
`modulator_witness` adds up to two witness models to the implement session (opt-in, build role only).

Each agent gets the role the way its adapter supports it:

- **Pi** - `--modulator-role` / `--modulator-witness` flags. A pi build without the extension
  simply skips the unknown flags with a note, like every other agent flag.
- **Claude Code** - no flag exists; the role travels as the `MODULATOR_ROLE` environment variable.
  The Claude Code adapter knows only `chat` and `build`, so a review session is forced dormant
  (`MODULATOR_ROLE=chat`) instead of receiving the (Pi-only) `review` role, and
  `modulator_witness` stays Pi-only: Claude reads witness models from the modulator user config,
  not per session.
- **GitHub Copilot CLI** - there is no official modulator adapter, so all three keys are ignored
  with a startup note for `agent: "copilot"`.

```json
{
  "modulator_role": "build",
  "modulator_witness": "",
  ******
}
```

The same three override the config per run: `--modulator-role`, `--modulator-witness`,
`--modulator-review-role`.

## Run against any repo

The harness stays in **one global checkout** (this repo, e.g. `C:\p\harness-loop`) and
moves **all mutable state** for a project into its own **data dir** (e.g.
`C:\p\harness-data\<key>`). Nothing is copied into the target repository: no tasks, no
logs, no sessions inside it - the repo stays pristine and the harness is updated in one
place for every project.

`runner.py --project <key>` and `--repo <path>` decouple the two: the **repo root**
(where Pi sessions, git commands and verify commands run) and the **data dir** (where
the runner reads and writes state) are resolved independently of where the harness
lives. The runner enters the repo root itself, so you can start it from anywhere.

```powershell
# the task board and a dry run for a registered project, from any cwd
python C:\p\harness-loop\runner.py --project my-app --list
python C:\p\harness-loop\runner.py --project my-app --dry-run
python C:\p\harness-loop\runner.py --project my-app

# or name an unregistered repo directly, with its data dir
python C:\p\harness-loop\runner.py --repo D:\repos\work-api --data-dir C:\p\harness-data\work-api
```

- `--project KEY` and `--repo PATH` are mutually exclusive, and one of them is required;
  `--repo` additionally needs `--data-dir` (bad usage exits 2).
- Under the data dir live `tasks/`, `archived-tasks/`, `backlog/`, `task-assets/`,
  `sessions/`, `logs/` and the project's `config.json` (created from
  `config.example.json`). `rules.md` and the review rules files stay with the harness
  install - they are harness-owned, not project-owned.
- Add work by copying `backlog/sample-task.md` to `tasks/NN-slug.md` and filling it in;
  ideas that are not ready yet stay in `backlog/`.
- Task assets (reference images, mockups, other files) go in `task-assets/` and are
  referenced by absolute path (`@C:/p/harness-data/<key>/task-assets/<file>`); their
  contents are local-only scratch material, never shareable via git.
- A task file outside the repo is referenced by absolute path
  (`@C:/p/harness-data/<key>/tasks/NN-slug.md`), because Pi resolves `@file`
  references from its cwd - the repo root - and a relative path cannot leave the repo.
- An unknown project key, a missing repo dir or a broken registry all exit 2 with a
  clear message. The registry is only read in `--project` mode.

### The project registry (`harness-data/projects.json`)

`--project` resolves keys through a small JSON registry. By convention it lives in a
**sibling `harness-data/` folder** next to the global harness checkout: harness at
`C:\p\harness-loop` → registry at `C:\p\harness-data\projects.json`. Override the
location with `--registry PATH` or the `HARNESS_REGISTRY` environment variable
(flag > env > default). Windows paths in the registry may use `/` or `\`.

```json
{
  "gitlab_token": "glpat-...",
  "projects": {
    "my-app": {
      "repo": "C:/p/my-app",
      "data": "C:/p/harness-data/my-app",
      "policy": "personal"
    },
    "work-api": {
      "repo": "D:/repos/work-api"
    }
  }
}
```

- `repo` (required unless `repos` is used): the absolute repo root the runner works
  against.
- `repos` + `workspace` (optional, instead of `repo`): a project that spans several
  repositories - see [Multi-repo projects](#multi-repo-projects).
- `data` (optional): the data dir; defaults to `<registry-dir>/<key>`.
- `policy` (optional): a pass-through label (e.g. `personal`/`work`) for external
  tooling; the runner never interprets it.
- `gitlab_token` (optional, top level - a sibling of `projects`): the GitLab personal
  access token shared by every project, used for `pr` delivery when the env var
  `gitlab_token_env` names is unset or empty (see [Delivery](#delivery)). Never printed
  or logged, but it sits in plain text in `projects.json` - keep that file private and
  never commit it. Only read in `--project` mode; with `--repo` use the env var.

### Multi-repo projects

Some projects span several repositories that change together (a backend API and its
web client, say). A registry entry can name them with `repos` instead of `repo`, and one
task then changes, verifies and delivers all of them in one agent session:

```json
"crm": {
  "repos": {
    "api": "/abs/path/crm-api",
    "web": "/abs/path/crm-web"
  },
  "workspace": "/abs/path",
  "data": "/abs/optional/data-dir",
  "policy": "work"
}
```

- `repos` maps a repo name (`^[A-Za-z0-9._-]+$`) to its absolute path. The insertion
  order is the canonical repo order (verify and delivery order); the first repo is the
  **primary** one.
- `workspace` (optional) is the directory the agent sessions run in (and the runner's
  cwd, the `on_done` hook's cwd and the workspace-level verify cwd). It defaults to the
  primary repo.
- The legacy `"repo": "<path>"` form is unchanged: one repo named after the project key,
  with the workspace set to that repo. `--repo PATH --data-dir PATH` stays single-repo.
- `repo` together with `repos`, an empty or non-object `repos`, an invalid repo name and
  a missing repo or workspace dir exit 2 with a clear message.
- The startup line lists every repo:
  `[pi] project crm: repos=api:/…, web:/… workspace=/… data=/…`.

A project registered with `repos` is a multi-repo project (even with a single entry);
changed files are shown as `<repo>/<path>` when it has more than one repo.

**Per-repo config.** `config.json` takes an optional top-level `repos` object keyed by
the registry's repo names:

```json
"repos": {
  "api": {
    "verify_commands": ["./mvnw -q test"],
    "verify_env_script": "",
    "source_globs": ["src/main/*"],
    "test_globs": ["src/test/*"],
    "gitlab_project_id": "group/crm-api",
    "default_branch": "develop"
  }
}
```

- `verify_commands`, `verify_env_script` (resolved inside that repo), `source_globs`,
  `test_globs` and `gitlab_project_id` are repo-specific and **never inherit** the
  top-level value; unset, they fall back to the built-in defaults.
- `default_branch` inherits the top-level value when a repo does not set it.
- Every other key (agent, timeouts, `max_attempts`, `require_tests`, `commit`, `push`,
  `delivery`, `gitlab_url`, `gitlab_token_env`, `on_done`, `pipeline`, …) is
  project-level only.
- In a multi-repo project the top-level `verify_commands` / `verify_env_script` are
  **workspace-level**: they run with cwd = the workspace, for checks that span repos
  (e2e, contract tests). In a single-repo project they keep their usual meaning.
- Warn-and-ignore validation: an unknown repo name, a project-level or unknown key
  inside a repo block, and a `repos` block in a single-repo project each warn and are
  ignored.

**Task scope.** The task frontmatter `repos: api,web` sets the task's edit and delivery
scope; empty or missing means every project repo. An unknown name warns and is dropped;
when no known name is left the attempt fails with a clear check message and the agent
is never started. A change in a repo **outside** the scope is a check problem
(`changed repo outside the task scope: <name>: <files>`) that rides the normal retry
path, like a red verify.

**Agent sessions.** Agents run with cwd = the workspace. Claude and Copilot get
`--add-dir <path>` for every in-scope repo that is not inside the workspace (implement
and every review session; probed and skipped with a note like the other flags); Pi gets
the absolute repo paths through the prompt. The implement and review prompts gain a
delimited `===== REPOSITORIES (multi-repo project) =====` block: each in-scope repo's
name, absolute path and `AGENTS.md` (when present), the instruction to read each
repo's `AGENTS.md` before changing it and to edit only inside the listed repos, and the
verify commands per repo, then the workspace-level ones. Single-repo prompts are
unchanged.

**Change tracking.** The task-start baseline, the change detection and the generic
review's working-tree snapshots cover **every** project repo (not just the in-scope
ones). `require_tests` runs per repo with that repo's globs - a repo whose source
changed without a matching test change is a problem naming the repo - and a
reviewer-caused change in any repo is the generic review's automatic FAIL with
`<repo>/<path>` findings.

**Verify: all repos, always.** The `verify` stage runs every project repo's
`verify_commands` (cwd = that repo, its own `verify_env_script`) in repo order, then the
workspace-level commands - whatever the task's `repos:` scope and whichever repos
changed, because a change in one repo can break another. Every command runs even after
an earlier one failed; each failure note names its repo (`api: exited 1: ./mvnw -q
test`) and every one of them reaches the next attempt. There is deliberately no option
to narrow this.

**All-or-nothing delivery.** No commit, branch, push or merge request happens in **any**
repo unless the whole task is clean in **every** repo: test presence, every repo's and
the workspace's verify commands, every review stage, and no out-of-scope change. A
problem in one repo means no git write anywhere, the green repos included. The
delivery itself (both modes; `direct` only with `commit`/`push` on) then runs in phases:

1. **Repos to deliver:** the in-scope repos with changes since their baseline (plus, on
   a retry, repos a failed earlier delivery left committed but not yet pushed /
   merge-requested). The baseline is a snapshot of every repo's working tree taken when
   the task first ran; it is kept as `logs/<slug>.delivery-baseline.json` in the data
   dir until the task is done, so a later run of the same task (after a red verify or
   a rolled-back delivery) still counts the task's own earlier work as changed. A repo
   that was already dirty before the task and that the task never touched is not
   delivered. Repos without changes get no commit, branch, push or MR; when none
   changed, delivery is a no-op.
2. **Preflight** (read-only, every repo, before any write): git works, HEAD is not
   detached, `origin` exists when pushing, `direct` mode with `push` needs an upstream
   for the current branch, and in `pr` mode the repo's `gitlab_project_id` is set and
   the GitLab API can be authenticated against (a token in the env var or the
   registry's `gitlab_token`; with `gitlab_client: "glab"` alternatively glab's own login, checked
   with `glab auth status`). A failure marks the task `failed`
   with each repo's preflight result in the run log; nothing was written.
3. **Local phase:** `pr` mode creates or checks out `harness/<slug>`; both modes run
   `git add -A` and commit with the shared task-scoped message (a no-op when nothing is
   staged). If any repo fails here, the repos already handled are rolled back with
   `git reset --soft <recorded HEAD>` (the changes stay in the index and working tree)
   and, in `pr` mode, switched back to their original branch; the task is `failed` and
   no repo keeps a new commit. Never a hard reset, a branch deletion or a force-push -
   an empty `harness/<slug>` branch left behind is reused by the retry.
4. **Remote phase:** pushes start only after every local commit succeeded (`git push`,
   or `git push -u origin harness/<slug>`), in repo order.
5. **MR phase:** merge requests are created only after every push succeeded, one per
   repo with that repo's `gitlab_project_id` and `default_branch`. Each description
   names the task slug, the shared branch and the sibling repos; once all exist, the
   sibling MR URLs are appended through `PUT /projects/:id/merge_requests/:iid` (a
   failed update is a warning, never a task failure).
6. **Switch-back:** once every MR exists, each delivered repo checks out the branch it
   was on before the delivery again (`default_branch` when that was the harness branch
   itself, i.e. a retry). A failed switch-back is a warning only. A failed delivery
   leaves the repos on `harness/<slug>` for manual recovery.

A push or MR failure after another repo already pushed cannot be undone without a
force-push or a branch deletion; that is the one accepted residual case. The task is
marked `failed` and its run log records each repo's exact state (`delivery[<repo>]:
preflight ok; branch created; committed <sha>; pushed; mr=<url>` or the error - never
token material). The retry (`--retry-failed`) is idempotent and completes the remaining
repos: an existing branch is checked out, nothing to commit means no commit, pushing an
up-to-date branch is fine, and a GitLab `409` for an already open MR is resolved through
`GET /projects/:id/merge_requests?source_branch=<branch>&state=opened` to the existing
MR's `web_url`.

The done entry of the run log records `mr[<repo>]=<url>` per repo (a single-repo
project keeps `mr=<url>`). The `on_done` hook runs once, with cwd = the workspace;
`{{mr_url}}` is the primary-most delivered repo's MR URL, `{{branch}}` the shared branch
and `{{mr_urls}}` every MR URL, space-separated in repo order.

## Run

The examples below run from the harness checkout against a registered project (see
[Run against any repo](#run-against-any-repo) for full-path invocation, or `--repo` for
an unregistered repo).

```powershell
python runner.py --project my-app --dry-run   # show planned pi calls, change nothing
python runner.py --project my-app --list      # task board
python runner.py --project my-app             # loop until the backlog is empty or blocked
python runner.py --project my-app --limit 3
python runner.py --project my-app --only 02-copy-to-clipboard-button-for-ids --thinking low
python runner.py --project my-app --retry-failed --model claude-sonnet-4.5 --thinking high
python runner.py --project my-app --only 03-add-unit-and-integration-tests --max-attempts 5
python runner.py --project my-app --verify "<this repo's test command>"   # override verify_commands
python runner.py --project my-app --no-verify        # trust the model's own STATUS line
```

Flags:

| Flag | Effect |
| --- | --- |
| `--project KEY` | resolve the repo root and data dir through the project registry (mutually exclusive with `--repo`; one of the two is required) |
| `--repo PATH` | use PATH as the repo root directly (requires `--data-dir`; mutually exclusive with `--project`) |
| `--registry PATH` | the `projects.json` registry location (default: `$HARNESS_REGISTRY`, else `<harness-parent>/harness-data/projects.json`) |
| `--data-dir PATH` | the project's data dir: `tasks/`, `archived-tasks/`, `sessions/`, `logs/` and `config.json` are read from and written to it (required with `--repo`; with `--project` the registry entry's `data` is the default) |
| `--limit N` | stop after N attempts |
| `--only SLUG` | restrict to task slug(s) or bare suffix (`03`) |
| `--retry-failed` | treat `failed` tasks as workable |
| `--keep-going-blocked` | do not stop when a task reports `BLOCKED` |
| `--context` | the active agent's context window, overriding its block's `context`: claude `1m`\|`200k`, copilot `default`\|`long_context` (pi: ignored with a note) |
| `--model`, `--thinking`, `--tools` | passed to the active agent (`pi` flags, `--model`/`--effort`/`--tools` for claude, or `--model`/`--reasoning-effort`/`--available-tools=` for copilot; `--thinking` maps onto `--effort` where a level exists, and onto `--reasoning-effort` with `off` → `none`) |
| `--modulator-role`, `--modulator-witness`, `--modulator-review-role` | Modulator session roles for the implement/review sessions (default: implement `build`, review `review`, witness off; see [Modulator roles](#modulator-roles)) |
| `--agent pi\|claude\|copilot` | coding-agent backend for every session: `pi` (default), `claude` (Claude Code) or `copilot` (GitHub Copilot CLI) - overrides the config `agent`; an unknown value warns and falls back to `pi` |
| `--pipeline STAGES` | comma-separated stage pipeline for this one-off run, e.g. `implement,verify,review,review:security` (overrides the config `pipeline`; a task's `pipeline:` frontmatter still wins) |
| `--timeout N` | kill a Pi session after N seconds (default 1500) |
| `--max-attempts N` | how many Pi sessions one task may use before it is marked `failed` (default 3) |
| `--verify CMD ...` | test commands the runner re-runs after every attempt; overrides `verify_commands` |
| `--no-verify` | skip the runner-side test commands |
| `--require-tests` / `--no-require-tests` | force / relax "production change ⇒ test change" |
| `--ephemeral` | `pi --no-session`: nothing written to `sessions/` |
| `--no-stream` | do not print the model's thinking/tools/replies live |
| `--stream` | force live printing even if config disables it |
| `--no-thinking` | live-print tools and replies, but hide thinking blocks |
| `--color auto|always|never` | colour the live output per action kind (`auto` = only on a terminal) |
| `--no-color` | same as `--color never` (the `NO_COLOR` variable does the same) |
| `--raw` | also dump Pi's raw JSONL events to the console |
| `--delivery direct\|pr` | delivery mode for a verified DONE: `direct` commits/pushes as today, `pr` puts the work on a `harness/<slug>` branch, pushes it and opens a GitLab merge request (in `pr` mode `--commit`/`--no-commit`/`--push` are ignored - branch, commit and push are implied) |
| `--pi-bin PATH` | use a different pi binary (pi agent only) |
| `--claude-bin PATH` | use a different claude binary (claude agent only) |
| `--copilot-bin PATH` | use a different copilot binary (copilot agent only; ignored with a note for the other agents) |
| `--dry-run` / `--list` | inspect without invoking Pi |

Exit codes: `0` backlog clear (or dry run), `1` a task failed or is blocked, `2` Pi
missing, bad config, incomplete target flags (no `--project`/`--repo`, or `--repo`
without `--data-dir`), or an unresolvable `--project`/`--repo`/`--registry` (unknown key,
missing repo dir, broken registry).

## Watch the model work

By default the runner starts each attempt as `pi --print --mode json` (or
`claude -p --verbose --output-format stream-json --include-partial-messages` for
`agent: "claude"`, or `copilot --output-format json` for `agent: "copilot"`) and renders the agent's events as they arrive, so the console shows
what the model is doing at any moment:

```text
=== 04-csv-backup-restore (attempt 1) ===
[pi] --- turn 1 ---
[thinking] The task asks for CSV backup; let me find the existing export code first.
[tool bash] {"command": "rg -n \"export\" src"}
    -> bash ok 143ms: src/.../ExportService.kt:42 ...
[assistant] I'll add a CSV writer next to the existing JSON exporter.
STATUS: DONE added CsvExporter.kt and CsvExporterTest.kt
```

| Prefix | Source event |
| --- | --- |
| `[thinking]` | `thinking_delta` / `thinking_end` — the model's reasoning, streamed live |
| `[assistant]` | `text_delta` / `text_end` — the model's reply, streamed live |
| `[tool <name>]` | `tool_execution_start` (arguments) and `tool_execution_end` (result, ms, error flag) |
| `[pi]` | runner notes: turns, retries, compaction, Pi `stderr`, agent start/end, verification results. The tag names the active agent: `[claude]` with `agent: "claude"`, `[copilot]` with `agent: "copilot"` |

With `agent: "claude"` the same segments are rendered from Claude's stream-json events
(`system/init` → the session note, `stream_event` token deltas → `[thinking]`/`[assistant]`,
assistant `tool_use` blocks → `[tool <name>]` with arguments, `tool_result` blocks → the
result line, and the final `result` event → the outcome note). Claude's headless stream
is plain colourless JSONL — colour exists only in the interactive TUI — so every colour
below keeps coming from the runner's palette, and the transcript, `logs/` files and the
STATUS/REVIEW parsing behave exactly as with Pi. Thinking blocks are hidden when
`stream_thinking` is false (`--no-thinking`).

With `agent: "copilot"` the segments come from Copilot's `--output-format json` events
(`CopilotEventMapper` in `runner.py`):

| Copilot event | Live view |
| --- | --- |
| `session.start` | `[copilot] session <sessionId> (model ..., copilot <version>, <cwd>)` - the id to find the session in `~/.copilot/session-state/` |
| `session.warning` | `[copilot] warning (...)` |
| `assistant.turn_start` | `[copilot] --- turn N ---` (top-level turns only; these are what `max_turns` counts) |
| `assistant.reasoning_delta` | `[thinking]` (hidden with `--no-thinking`) |
| `assistant.message_delta` | `[assistant]` |
| `tool.execution_start` | `[tool <toolName>]` with the compact `arguments` |
| `tool.execution_complete` | `    -> <tool> ok: <result.content>` (`error` styling when `success` is false) |
| `result` | `[copilot] result: exitCode N (P premium requests)` |

A full `assistant.message` / `assistant.reasoning` is only printed when no deltas were
seen for it (streaming off), so text is never shown twice. Housekeeping events
(`session.mcp_*`, `session.skills_loaded`, `session.tools_updated`, `model.call_*`,
`instruction.update`, `session.usage_checkpoint`, `assistant.idle`, ...), the other
`ephemeral` events and unknown types are ignored, except under `--raw`. Copilot's
stream has no colour of its own and the runner passes `--no-color` so its stderr stays
escape-free; all colour comes from the runner's palette, exactly as for Pi and Claude.

### Colours

Each kind of action is printed in its own colour so the live view is scannable at a glance:

| Kind | Colour | What it covers |
| --- | --- | --- |
| `thinking` | dim grey | the model's reasoning, streamed live |
| `assistant` | green | the model's answer, streamed live (also a plain-text Pi's stdout) |
| `tool` | cyan | a tool call and its arguments, `toolcall_start` |
| `tool_result` | blue | what a tool returned (`tool_execution_update` / `_end`) |
| `pi` | magenta | runner notes: turns, agent start/end, compaction, retries of Pi |
| `prompt` | yellow | what the runner hands the model: the piped prompt, the failing output on a retry |
| `warning` | bright yellow | Pi `stderr`, skipped tasks |
| `error` | red | an error tool result, an assistant/stream error, a failed retry or check |
| `header` | bold | attempt and verification headers |

`PALETTE` in `runner.py` holds the codes; verification output lines are coloured by what they
say (`failed`/`error` red, `passed`/`success` green) via `check_output_color`.

Colours are the **runner's** work, not a shell feature: Pi runs as a child process in
`--mode json`, so its own stdout is JSON and can never be coloured, and the runner is the one
that renders that stream. What it writes are plain ANSI escape codes on its own stdout, which
any modern terminal interprets — Git Bash/MSYS2, macOS Terminal and iTerm2 (bash or zsh),
Windows Terminal / conhost. Nothing bash/zsh/Git-Bash-specific is configured, so the harness
stays repository and shell agnostic. The only real dependency — "is this a terminal that
understands ANSI?" — is detected instead of assumed (`color_requested`):

- output that is not a terminal (a pipe, `> file`, the `logs/` writer) is never coloured,
- `NO_COLOR` (any value) disables colour for everything, `FORCE_COLOR` enables it anyway,
  `TERM=dumb` disables it — the usual conventions, so a wrapper can override the runner,
- on Windows, VT processing is switched on with `SetConsoleMode`
  (`ENABLE_VIRTUAL_TERMINAL_PROCESSING`, stdlib `ctypes`) before anything is coloured; if that
  fails (an old conhost) the runner prints plain text rather than raw escape codes,
- `--color always` forces the codes even when the terminal check fails, except on a Windows
  console whose VT mode cannot be enabled — there it prints plain and says why.

Config keys: `color` (`auto` by default, `always`, `never`).
Colours never reach `logs/`: the transcript the runner writes there is kept escape-free, so a
log is still plain text you can grep, pipe or diff.

Config keys: `stream_output` (default `true`), `stream_thinking` (default `true`, `false`
hides reasoning), `stream_raw` (default `false`, prints the JSONL records verbatim),
`color` (default `auto`).
Tool arguments are truncated to 400 characters and tool results to 1500 in the live view;
nothing is truncated in the logs.

The full raw JSONL stream plus a copy of the rendered live view are always written to
`logs/<slug>-runN.log`, so a run you did not watch is still fully reviewable afterwards. The
prompt piped to Pi is logged too, which is what makes a retry reviewable: you can read exactly
which failing output the next session was told about.
If the installed Pi does not support `--mode json`, the runner falls back to echoing Pi's
plain-text stdout line by line, which still streams but without thinking/tool structure.

## Tests and the verification loop

A `STATUS: DONE` line is only a claim; the runner checks it. After an attempt that claims DONE,
in the repo root and in the same shell:

1. **test-presence check** (`require_tests`): if the attempt changed files matching
   `source_globs` but no file matching `test_globs`, the attempt is rejected — the model had to add
   or update a test. Harness/docs-only tasks are exempt because they touch no source glob.
   `*` in these globs also crosses `/`. Uses `git diff --name-only HEAD` plus untracked files,
   measured against the working tree as it was when the task started.
2. **test commands** (`verify_commands`): each command is run with `verify_timeout_seconds`
   and its output tail printed. Any non-zero exit is a failure.

If either check fails, the task is **not** archived and **not** abandoned: its status goes back
to `todo`, and the next loop iteration hands the *same* task to a fresh Pi session whose prompt
includes the failing output and "only report DONE once the commands are green". That repeats up
to `max_attempts` times (default 3, each session is a separate `sessions/` file and `logs/`
entry); after that the task is marked `failed` and you can pick it up with `--retry-failed`.
An attempt that reports `BLOCKED` is never retried — it waits for you.

`config.json` holds the per-repository settings; the generic parts are the defaults in
`runner.py`. Fill it in from the values recorded in the repository's AGENTS.md:

```json
"max_attempts": 3,
"verify_commands": ["<this repo's test commands, run from the repo root>"],
"commit": false,
"push": false,
"verify_timeout_seconds": 900,
"verify_env_script": "<optional env-setup script, without extension>",
"require_tests": true,
"source_globs": ["<paths that count as production code>"],
"test_globs": ["<paths that count as tests>"],
"pipeline": ["implement", "verify", "review"]
```

`verify_commands` are shell snippets run from the repo root; a leading `./` is rewritten to
`.\` on Windows. `verify_env_script` dot-sources the repo's env-setup script (`.ps1` on Windows,
`.sh` on macOS/Linux) in the same shell as the command, falling back to the committed `.sample`
when the real, gitignored script is absent — otherwise a runner started from a plain terminal is
missing the variables the project needs. Keep commands that need a prerequisite you cannot
guarantee (a running emulator, a live service, network access) out of `verify_commands`,
otherwise every attempt fails for an environmental reason. CLI overrides: `--verify`,
`--no-verify`, `--max-attempts`, `--require-tests`, `--no-require-tests`.

## Task file format

```markdown
---
status: todo          # todo | done | blocked | failed
attempts: 0
title: "copy to clipboard button for IDs"
source: backlog.md
depends_on: ["03-version-the-graph"]   # optional gate: these must be done first
delivery: pr          # optional: override the config delivery mode for this task
pipeline: implement,verify,review:security   # optional: override the stage pipeline
cloud_id: cloud-42    # optional: mirror back-reference, passed to the on_done hook
repos: api,web        # optional, multi-repo projects: the task's edit/delivery scope
---

## Task

copy to clipboard button for IDs

## Definition of done

- [ ] ...              # optional, add it yourself
```

`delivery:`, `pipeline:` and `cloud_id:` are optional frontmatter keys: `delivery:` and
`pipeline:` are per-task overrides (empty/missing → config/CLI, see
[Delivery](#delivery) and [Pipeline and review stages](#pipeline-and-review-stages)),
and `cloud_id:` is passed through untouched to the `on_done` hook's `{{cloud_id}}`
token. The runner never interprets `cloud_id:` itself. `repos:` (multi-repo projects
only) names the repos the task may change and deliver - see
[Multi-repo projects](#multi-repo-projects).

The runner rewrites `status`, `attempts` and a capped `## Run log` section after every
attempt; the prose you write is left alone - including those optional keys, which
`write_task()` keeps untouched like the rest of your frontmatter. `attempts` counts Pi
sessions, so a task whose tests
were red shows `attempts: 2` plus one summary line per attempt
(`... status=todo (model=done) ... check: exited 1: <verify_commands entry>`). Older attempts
keep only their summary line; their full transcript stays in `logs/`. A frontmatter whose closing
`---` an older runner dropped is repaired on the next write.
`## Questions for the human` sections are yours to add (Pi cannot ask you questions in print
mode, so it writes them there instead).

## Selection rules

All `todo` tasks, queued in dependency order: before the first task starts the runner
inspects every `depends_on` edge and places each task after the tasks it depends on, so a
whole chain is worked in one run (ties fall back to filename order). A task is only
skipped when a prerequisite can never be satisfied by this run — it is unknown, or stays
`blocked`/`failed` or filtered out — in which case anything waiting on it is skipped too.
Cycles are reported and then run in filename order rather than dropped. Selection
stops at a `blocked` task unless `--keep-going-blocked` is passed.
When a task finishes with `STATUS: DONE` the runner moves its file to `archived-tasks/`
(done prerequisites there still satisfy `depends_on`), so `tasks/` only holds open work.

## Outcome protocol

The prompt tells every agent to end its final message with exactly one of:

```
STATUS: DONE | BLOCKED | FAILED
```

The runner parses that line from the assistant text (falling back to the process exit code
when it is missing), and maps the result to the frontmatter status. Both the raw stdout and
the rendered live view per attempt land in `logs/`.

`DONE` is then gated by the verification loop above: DONE that does not survive
`verify_commands` becomes `todo` (retry) or, once `max_attempts` is used up, `failed`.

## Delivery

What the harness does with a verified `DONE` is its **delivery** stage. The `delivery`
config key (or `--delivery`) picks the mode, and the task's `delivery:` frontmatter key
overrides it for one task (frontmatter > CLI > config).

**`direct` (default)** - the historic behaviour: after a verified DONE the harness
stages and commits the working tree itself (never the model - agents are told never to
run git write commands). `commit: true` (config or `--commit`) enables the commit,
`push: true` / `--push` additionally pushes (and implies commit). With commit disabled
(the default), you review and commit yourself. Unverified work never reaches git.

**`pr`** - the work goes to a **GitLab merge request** instead. After a verified DONE
the runner, in the repo root:

1. `git switch -c harness/<task-slug>` - or checks the branch out when it already
   exists, so a retried delivery continues on it. The `harness/` branch prefix is
   mandatory (work policy): the runner never force-pushes, never deletes branches and
   never commits on the default branch.
2. Stages and commits with the same task-scoped message as direct mode (skipped when
   nothing is staged - a retried delivery).
3. `git push -u origin harness/<task-slug>` (an up-to-date branch is fine).
4. Creates the merge request through the GitLab REST v4 API
   (`POST /projects/<id>/merge_requests`) with the task title as title and the
   slug/attempt in the description, targeting `default_branch`. By default the call
   goes through [`glab`](https://gitlab.com/gitlab-org/cli) (`glab api --include
   --hostname <gitlab_url host>`, the JSON body on stdin); `gitlab_client: "api"` calls
   `{gitlab_url}/api/v4/...` directly through stdlib `urllib` with a `PRIVATE-TOKEN`
   header instead. A `409` (an open MR for the branch already
   exists - a retried delivery) is resolved through
   `GET .../merge_requests?source_branch=<branch>&state=opened` and the existing MR's
   web URL is used, so a retry never fails on its own earlier progress.
5. Checks out the branch the repo was on before step 1 again (a detached HEAD is
   restored as such). When that original branch *was* `harness/<task-slug>` - a retry
   that started where the failed run left off - it switches to `default_branch`
   instead. A failed switch-back is only a warning; the MR exists and the task is done.

A multi-repo project delivers all of its changed repos all-or-nothing (preflight →
local commits with rollback → pushes → merge requests); see
[Multi-repo projects](#multi-repo-projects).

In `pr` mode `--commit`/`--no-commit`/`--push` are ignored - branch, commit and push
are implied. Opening the MR is part of DONE:

- **Success:** the runner prints the MR web URL, records `mr=<web_url>` in the task's
  Run log and archives the task.
- **Failure** (push error, API error, missing token): the task is marked `failed` and
  never archived. The Run log says exactly how far the delivery got - branch created?
  committed? pushed? API error text, without any token material - so you can fix the
  token or open the MR by hand from the pushed branch. The branch is kept - and stays
  checked out - for that manual recovery; nothing is force-pushed or deleted.

Git hosting is GitLab. The personal access token is read from the env var
`gitlab_token_env` names; when that is unset or empty, the runner falls back to the
top-level `gitlab_token` in the `projects.json` registry, shared by every project (the
env var wins when both are set; `--project` mode only). A `gitlab_token` left in a
project's `config.json` is ignored with a warning.
With the default `gitlab_client: "glab"` the token is handed to glab as `GITLAB_TOKEN`
(never as an argument), and when neither is set glab's own login is used - so a
`glab auth login` is all the setup a `pr` delivery needs. glab uses the operating
system's certificate store, so it also works behind a TLS-inspecting proxy whose root
CA Python's OpenSSL does not know (the `CERTIFICATE_VERIFY_FAILED` error of
`gitlab_client: "api"`).
Config keys (all optional, with safe defaults):

| Key | Default | Meaning |
| --- | --- | --- |
| `delivery` | `"direct"` | `direct` or `pr` |
| `gitlab_client` | `"glab"` | how the GitLab API is called: `glab` (`glab api`; token optional when glab is logged in) or `api` (stdlib `urllib`; token required) |
| `glab_bin` | `"glab"` | the glab executable (name on `PATH` or a path), used with `gitlab_client: "glab"` |
| `gitlab_url` | `"https://gitlab.com"` | the GitLab instance the merge request goes to |
| `gitlab_project_id` | `""` | numeric project id or URL-encoded `group/project` path; empty is reported at delivery time |
| `gitlab_token_env` | `"GITLAB_TOKEN"` | the **env var name** holding the personal access token |
| `default_branch` | `"main"` | the merge request target branch |
| `on_done` | `""` | optional shell command run after a successful delivery (both modes) |

### The `on_done` hook

`on_done` is a shell command template run after a successful delivery (in both modes),
with cwd = the repo root (the workspace of a multi-repo project). Its literal tokens
are substituted before running:

| Token | Value |
| --- | --- |
| `{{slug}}` | the task slug |
| `{{branch}}` | the delivery branch (empty in `direct` mode) |
| `{{mr_url}}` | the MR web URL (empty when there is none; the primary-most delivered repo's in a multi-repo project) |
| `{{mr_urls}}` | every MR web URL, space-separated in repo order (equals `{{mr_url}}` in a single-repo project) |
| `{{status}}` | `done` (the hook only runs after a successful delivery) |
| `{{cloud_id}}` | the task's `cloud_id:` frontmatter value (empty when unset) |

The double braces leave any shell `$`/`{ }` syntax in the command untouched, so the
hook can be e.g. a `curl` that writes the outcome back to an external system (a private
cloud app's REST API, say) without the harness knowing anything about it. A hook
failure is a warning, never a task failure.

## Pipeline and review stages

A task does not have to be one implement session plus verification: the **stage
pipeline** configures what runs around them. The `pipeline` config key is a list of
stage names, default `["implement", "verify", "review"]`; the recognised stages are
`implement`, `verify`, `review`, `review:security` and `review:performance` (an
unknown stage is warned about and dropped, the usual config-validation style).

- `implement` always runs - it is the task itself.
- `verify` gates the harness checks above (test-presence + `verify_commands`).
- the generic `review` stage runs a **fresh code-review session** after
  implement+verify passed - in the default pipeline, directly after verify - and
  before delivery. Its rules file is `rules-review-code.md`: a general code-review
  checklist (code best practices, edge-case test coverage, coding standards,
  consistency with the repo's conventions and AGENTS.md) plus a UI-testing section:
  when the project has a UI and AGENTS.md describes how to run it, the reviewer must
  physically launch the app, exercise the changed flows end-to-end and verify the
  behaviour matches the task's intent (screenshots/artifacts go only outside the
  repo, e.g. the system temp dir). UI testing needs execution, so this reviewer's
  allowlist is the read-only `reviewer_tools` plus `bash` (claude:
  `claude_reviewer_tools` plus `Bash`, with the implement session's headless
  permission handling) - edit/write tools stay off it. The runner enforces the
  read-only contract itself, not just the prompt rules: it snapshots the working
  tree (`changed_files()`) immediately before and after the session, and any
  repo-file change the review caused is an automatic `REVIEW: FAIL` with an explicit
  finding (gitignored build artifacts do not count).
- each `review:<name>` stage runs a **fresh read-only review session** after
  implement+verify passed, in the listed order and before delivery. The first FAIL
  stops the pipeline. `review:security` / `review:performance` keep today's strict
  read-only bounding: a named-review rejection rides `max_attempts` like a red verify
  and does not count toward the generic review's guard.

The generic review also carries the **human-intervention guard**: it may reject at
most 3 times per task run (a `review_rejections` counter of its own, local to one
run - a `--retry-failed` restart starts fresh - and independent of the attempts
accounting: review rejections are not implement attempts, and the guard is not
bounded by how many attempts remain). On the 3rd rejection the task is marked
`BLOCKED` - never auto-retried, it waits for a human - with a run-log entry stating
that 3 review rejections were exhausted and human intervention is required, and the
runner stops retrying the task. Whichever limit trips first wins: exhausting
`max_attempts` still produces `FAILED` as today, and when both trip at the same time
`BLOCKED` wins over `FAILED`. Review-driven retries still go through the normal retry
mechanism: a fresh implement session per rejection, the findings handed over through
the retry note (`prior_note`).

Two places override the config for one task or one run: the task's `pipeline:`
frontmatter key (comma-separated stage names) wins over the `--pipeline STAGES` CLI
override, which wins over the config, e.g. `pipeline: implement,verify,review:security`
(an override that leaves `review` out excludes the generic review for that task).

### Review sessions

Each review stage spawns a separate fresh Pi session - its own session id
(`<slug>-review-<name>-run<attempt>` for the named stages, e.g.
`03-login-review-security-run1`, with the stage's colon spelled out as `-`;
`<slug>-review-run<attempt>` for the generic `review` stage, e.g.
`03-login-review-run1`), its own `sessions/` and `logs/` files, cwd = the repo
root - so no context bleeds between the implementer and the reviewers. Its prompt
carries the task reference and the changed-files list (working tree vs the
task-start baseline), and instructs the session to review only this task's diff.

The stage's rules file travels exactly like `rules.md`: `rules-review-code.md` (the
bare `review` stage maps to it), `rules-review-security.md` and
`rules-review-performance.md` live at the harness install root (generic,
harness-owned, never in the data dir) and are appended via `--append-system-prompt`
(absolute path when the harness lives outside the repo). `rules.md` stays the
implementer's contract; review sessions get their own rules files.

Named reviewers literally cannot edit: their `--tools` allowlist is the
`reviewer_tools` config key, a read-only subset by default (`read,grep,find,ls`). An
explicit override is the escape hatch; an empty one falls back to the read-only
default. Whatever `tools` is set to for implement sessions, reviewers never get it.
With `agent: "claude"` the review session uses the `claude` block's `reviewer_tools`
allowlist instead (default `Read,Grep,Glob,LS` — no Edit/Write/NotebookEdit/Bash or
any other mutating or code-executing tool), runs without `--permission-mode
bypassPermissions` (in headless mode anything that would prompt is denied, so even an
overridden allowlist cannot write or execute), and travels the stage rules file via
`--append-system-prompt` (the file variant when the installed build has one,
otherwise the file's text). The generic `review` stage is the exception to the
read-only allowlist: it appends `bash` (claude: `Bash`) so it can launch and interact
with the app for UI testing — Edit/Write/NotebookEdit still stay off the allowlist,
the claude session gets the implement session's `--permission-mode bypassPermissions`
handling (plus `--allow-dangerously-skip-permissions` when the build knows it) so the
execution proceeds headlessly, and the runner's working-tree snapshot around the
session is the hard guarantee that no repo file changed.

With `agent: "copilot"`, named review sessions see only the `copilot` block's
`reviewer_tools` through `--available-tools=` (default `view,grep,glob`, Copilot's
read-only built-ins - no `create`/`edit`, no `bash`/`powershell`, no web or `task`
tools). They run without `--allow-all`: non-interactive Copilot denies every tool
request that would prompt, so even an overridden allowlist cannot write or execute.
Copilot has no system-prompt flag, so the stage rules file is inlined, clearly
delimited, into the review prompt together with the task file. The generic `review`
stage adds Copilot's shell tool (`bash`, or `powershell` on Windows) to the allowlist.
`create`/`edit` stay off it. It also gets the implement session's `--allow-all`, so it
can launch and test the app. As for the other agents, the working-tree snapshot is the
hard guarantee that no repo file changed.

### The REVIEW verdict protocol

Separate from the STATUS protocol: the review session's reply carries a verdict line
that is exactly `REVIEW: PASS` or `REVIEW: FAIL` (the last one wins; findings may sit
before or after it). Findings are bullets with file:line and a concrete suggestion:

```text
- file:line — severity (high/med/low) — issue — concrete fix
```

A missing or unparseable verdict counts as FAIL ("no verdict").

- **PASS** → the next stage (or delivery) runs.
- **FAIL** → the findings become retry context for the implement stage through the
  existing retry mechanism: the task goes back to `todo`, and the next fresh implement
  session is handed the findings verbatim, exactly like a red verify. Review-driven
  retries stay bounded by `max_attempts` on implement sessions; review sessions
  themselves never increment `attempts` - they are quality gates like verify, not
  implement sessions. Each implement attempt gets at most one round per review stage.
  A generic-`review` FAIL additionally increments the run's `review_rejections`
  counter; after 3 of them the task goes `BLOCKED` for human intervention instead of
  being retried (see the pipeline section above).

## Self-test of the harness itself

The verification loop is covered by a self-contained test that runs the real `runner.py` against a
throwaway repo (its own git repo, a fake `pi`, `claude` and `copilot` - offline, no network or
API calls - and a fake test command) and asserts what the runner
recorded. It never touches your tasks, sessions or logs:

```powershell
python3 selftest.py    # 47 scenarios, exit 0 when all pass (from the harness checkout)
```

(The self-test builds its throwaway repos from wherever the harness lives.)

| Scenario | Asserts |
| --- | --- |
| 01 | DONE with no test + red tests is retried **on the same task**, the next session is handed the failing output, the green attempt archives it |
| 02 | permanently red tests: retried until `max_attempts`, then `failed`, never archived |
| 03 | docs-only change is exempt from the test requirement |
| 04 | a source change backed by a test is accepted in one attempt |
| 05 | `--no-verify --no-require-tests` leaves the STATUS line in charge |
| 06 | `STATUS: BLOCKED` is not retried |
| 07 | a frontmatter whose closing `---` an older runner dropped is read and repaired; `depends_on: nothing` is not a prerequisite |
| 14 | `depends_on`: a task with an unmet prerequisite still queues (after its prerequisite); only a never-satisfiable one is skipped |
| 08 | live-view colours: one ANSI colour per action kind, `NO_COLOR`/`FORCE_COLOR`/`auto` rules, and a transcript with no escape codes |
| 09 | a real runner run: `--color always` paints the console, `--no-color` and the piped default stay plain, `logs/` hold no escape codes |
| 10 | `commit: true`: the harness stages and commits after a verified DONE |
| 11 | commits off: HEAD unchanged after DONE |
| 12 | `commit: true` on a FAILED task: nothing is committed |
| 13 | `max_turns` ends a Pi session at a turn boundary and the task is retried like any failure |
| 15 | external data dir (`--repo`/`--data-dir`): the task is read from and archived into the data dir, sessions/logs land there, and no harness state dirs appear in the repo or the install |
| 16 | `--project KEY` resolves repo+data through the registry (sibling default and explicit `--registry`); bad usage (no target flags, `--project`+`--repo`, `--repo` without `--data-dir`) and unknown keys exit 2 |
| 17 | the `@` task reference is absolute when the task file lives in the external data dir (a relative path cannot leave the repo) |
| 20 | review stage FAIL: the findings go back to the implement session verbatim, the task returns to `todo`, a later `REVIEW: PASS` archives it, and review sessions never add attempts |
| 21 | review gating + tools: the review invocation carries the read-only `--tools` allowlist and the stage rules file, the default pipeline spawns the generic review session (and no named-review sessions), and a review PASS never skips verify |
| 18 | `delivery: pr` happy path (fake GitLab, no network): `harness/<slug>` branch + commit + push, exactly one MR creation with the right source/target branches, the MR web URL in the run log, the task archived, the `on_done` hook runs with its tokens substituted, and no token material leaks; the token falls back to the registry's top-level `gitlab_token` when the env var is unset (the env var wins when both are set; a `gitlab_token` in `config.json` is ignored with a warning); afterwards the repo is back on its original branch |
| 19 | `delivery: pr` failure: a 401 from the API fails the task (never archived) with the failure named in the run log and no token material; `delivery: direct` + `commit: true` still behaves exactly like scenario 10 |
| 22 | agent selection: the config `agent` key and per-agent blocks, the `--agent` override, an invalid value warns and falls back to `pi`, legacy flat Pi keys keep working, and unknown-key validation accepts the new shape; claude `context`: `1m` → the `[1m]` model variant, `--context` overrides it, `200k`/`1m` set/clear `CLAUDE_CODE_DISABLE_1M_CONTEXT` for the session, an invalid `--context` exits 2 |
| 23 | claude end to end (fake claude, offline): a red verify retries with the prior note and bounded attempts, the green attempt archives, STATUS is parsed from the result event, every session is fresh (`--no-session-persistence`) and bypassing, the task file is inlined into the prompt, and the logs stay plain text |
| 24 | claude review sessions: the read-only `--tools` allowlist, no bypass permissions, a fresh session, the stage rules file via `--append-system-prompt` (file variant when a build has one), and the task file inlined into the review prompt; the generic `review` stage adds Bash plus the bypass permission handling (Edit/Write/NotebookEdit stay off the allowlist) |
| 25 | claude `max_turns`: enforced runner-side at a safe tool boundary (there is no CLI flag), failing the task like any other timeout |
| 26 | claude live view: the stream-json events render with the runner's colours and a plain transcript, thinking hides with `stream_thinking` off, and an end-to-end run stays escape-free in `--no-color` and the logs |
| 27 | the generic `review` stage: accepted as a stage and part of the default pipeline after verify, with its own session id/log name, `rules-review-code.md` appended and the read-only+bash allowlist; coexists with named reviews in listed order, and a frontmatter `pipeline:` override can exclude it |
| 28 | generic review FAIL: the findings ride the `prior_note` retry mechanism verbatim and a later PASS archives it, without inflating attempts |
| 29 | the 3-rejection human-intervention guard: `blocked` at 3 generic-review rejections even when attempts remain, `failed` when `max_attempts` exhausts first, `blocked` wins when both trip at the same time |
| 30 | working-tree-change enforcement: a reviewer-caused repo change is an automatic FAIL (the finding rides the retry note); gitignored build artifacts do not count |
| 31 | copilot agent selection: the `copilot` block, `--agent copilot`, an invalid value falls back to `pi`, unknown-key validation accepts the block, `--copilot-bin` (and the other agents' bin flags ignored with a note), `--model`/`--tools`/`--thinking` routing with `off` → `--reasoning-effort none`, the Pi-only notes, `project_trust` → `--trust-folder`, the skip-with-note flag probing, and `context` → `--context <tier>` |
| 32 | copilot end to end (fake copilot, offline): a red verify retries with the prior note and bounded attempts, the green attempt archives, STATUS is parsed from the last non-empty `assistant.message` (not the `result` event), every attempt is a new session (no resume/continue/session-id flags) with `--allow-all` and `--no-ask-user`, the task file and `rules.md` are inlined on stdin, `prompt_mode: arg` is a single-line `-p` plus `--add-dir`, and the logs stay plain text |
| 33 | copilot review sessions: a named stage gets `--available-tools=view,grep,glob` and no `--allow-all`, the generic `review` stage adds the shell tool (`powershell` on Windows) plus `--allow-all` and never `create`/`edit`, and the review rules are inlined |
| 34 | copilot `max_turns`: enforced runner-side at a safe boundary by counting top-level `assistant.turn_start` events (subagent turns do not count), failing the task like any other timeout |
| 35 | copilot live view: colours per segment kind and a plain transcript, thinking hidden when off, text never duplicated when deltas and the full message both arrive, a full message rendered when no deltas came, housekeeping/unknown events ignored (shown with `--raw`), the session-id note, and escape-free `--no-color` runs and logs |
| 36 | multi-repo registry: `repos` + `workspace` resolve and the startup line lists every repo, the workspace defaults to the primary repo, the legacy `repo` line is unchanged; `repo`+`repos`, an empty/non-object `repos`, an invalid repo name and a missing repo or workspace dir exit 2 |
| 37 | per-repo config: the `repos` blocks apply, `default_branch` inherits, `verify_commands`/`verify_env_script`/`source_globs`/`test_globs`/`gitlab_project_id` never inherit, top-level verify is workspace-level; unknown repos and project-level/unknown keys in a repo block (and a `repos` block in a single-repo project) warn and are ignored |
| 38 | verify covers all repos: a `repos: api` task still runs web's and the workspace's commands, each with its own cwd and in repo order; the untouched red repo fails the attempt, every failure note names its repo and reaches the retry prompt, which carries the Repositories block (paths, `AGENTS.md`, verify commands) |
| 39 | test presence per repo: the repo whose source changed without a test is named, the other repo is not |
| 40 | atomic gate (`direct`, commit + push): changes in both repos with web red → no commit and no push in **either** repo; once web is green both get exactly one commit and are pushed |
| 41 | atomic gate (`pr`): a red repo → no branch, push or MR request anywhere; a preflight failure (token unset) writes nothing and logs every repo's preflight result; `direct` + `push` fails the preflight for a branch without an upstream |
| 42 | local-phase rollback: a failing commit in web (rejecting `pre-commit` hook) soft-resets api's commit, keeps its changes and checks out its original branch again; nothing pushed, no MR, task `failed`; the retry delivers the rolled-back work in both repos |
| 43 | `pr` delivery across repos: one `harness/<slug>` branch per changed repo, pushes only after every commit, one MR per repo with its project id and target branch, sibling URLs appended via `PUT`, `mr[api]=… mr[web]=…` in the run log, `{{mr_urls}}` substituted, no branch/MR for the unchanged repo (even one already dirty before the task), no token material; afterwards every repo is back on its original branch (not web's MR target) |
| 44 | idempotent retry: web's MR creation fails after both repos pushed → `failed` with each repo's state; the failed run leaves the repos on the harness branch; the retry makes no duplicate commit, resolves api's `409` to the existing MR's URL and switches the repos to `default_branch` |
| 45 | task scope: a change in a repo outside `repos:` is a retried check problem; an all-unknown `repos:` fails without starting the agent |
| 46 | generic review across repos: a reviewer-caused change in the second repo is the automatic FAIL with a `web/<path>` finding |
| 47 | prompts + commands: Claude/Copilot implement and review commands carry `--add-dir` for in-scope repos outside the workspace (none for an out-of-scope repo), review prompts carry the Repositories block, and single-repo prompts/commands carry neither |
| 48 | single-repo `pr` retry: the MR is created but its answer is lost after the push → `failed`; the retry makes no second commit, resolves the `409` with one `GET` lookup, logs `mr=<existing url>` and switches from the harness branch to `default_branch` |
| 49 | `gitlab_client: "glab"` (a fake glab forwarding to the stub): every call is `glab api --include --hostname <host>`, the token reaches glab only as `GITLAB_TOKEN`, the HTTP status is parsed (a `500` fails the delivery, the retry's `409` resolves via the lookup); without a token glab's login is checked first (not logged in → `failed`, no API call; logged in → delivered); a missing glab binary is named |
| 50 | The modulator role passthrough: the implement session carries the default `--modulator-role build` (`--modulator-witness` when asked for, no role flag when `modulator_role` is empty), every review command carries `--modulator-role review`, Claude Code gets its role via `MODULATOR_ROLE` (a review session runs dormant as `chat` - the adapter knows no `review` role), the Copilot CLI ignores all three keys with a note, and invalid roles / witness misuse warn and fall back |

## Notes

- Pi resolves `@file` references from its working directory, which is pinned to the repo
  root. The task file lives in the project's data dir, outside the repo, so its reference
  is absolute (`@C:/p/harness-data/<key>/tasks/NN-slug.md`) - a relative path cannot
  leave the repo. Claude Code has no `@file` expansion, so with `agent: "claude"` the
  task file contents are inlined into the stdin prompt instead (the prompt still names
  the task file's path). GitHub Copilot CLI has no `@file` expansion either and no
  system-prompt flag, so with `agent: "copilot"` both the task file and the rules file
  are inlined into the stdin prompt.
- The runner resolves the repo root itself (`--project`/`--repo`) and chdirs to it; every
  Pi session, git command and verify command runs with cwd = the repo root, never the
  harness install, so agents edit the real project and see the same paths you do in the
  editor.
- Multiple runners at once share `sessions/`, and Pi 0.15 added an advisory lock per session
  file; keep one runner per worktree, or use `--limit 1` per task from a wrapper.
- Parallelism across worktrees is a wrapper concern: fan out `--only <slug>` invocations.
- The model is told never to run git write commands; you review between runs. The runner
  itself stays out of git too **unless** you opt in: `commit: true` (config or `--commit`)
  makes the harness stage and commit the working tree *after* a task passes verification
  (`--push` / `push: true` additionally pushes; it implies commit). Unverified work never
  reaches git. With commit disabled (the default), you review and commit yourself.
  (`pr` delivery replaces this with a branch + GitLab merge request - see
  [Delivery](#delivery).)
