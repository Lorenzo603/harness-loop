---
status: done
attempts: 1
title: "Delivery mode pr: GitLab merge requests via personal-token API, on-done hook"
source: plans/nanobot-pi-orchestration.md (D6 deliver, change-list items 5-6)
depends_on: ["01-external-data-dir-registry", "02-selftest-data-dir-scenarios"]
---

## Task

Add a delivery stage to the harness: after a task passes verification, either commit
directly (today's `commit`/`push` behavior) or deliver through a **GitLab merge request**.
Git hosting is GitLab with a personal access token (decided) — no GitHub assumptions
anywhere. This task edits `runner.py`, `selftest.py`, `config.example.json` (delivery keys
only) and the README flags table (one row). Do not touch other files in
`tasks/`/`archived-tasks/`.

### Config + CLI

- New config keys (add to DEFAULT_CONFIG so the unknown-key warning stays quiet; follow the
  existing validation style in `validate_config()`):
  - `delivery`: `"direct"` (default; preserves today's `commit`/`push` semantics exactly)
    or `"pr"`.
  - `gitlab_url`: string, default `"https://gitlab.com"`.
  - `gitlab_project_id`: string — numeric project id or URL-encoded `group/project` path.
  - `gitlab_token_env`: string, default `"GITLAB_TOKEN"` — the **env var name** holding the
    personal access token. The token itself is never stored in config.json, never printed,
    never logged.
  - `default_branch`: string, default `"main"` — the MR target branch.
  - `on_done`: string command template, run after a successful delivery (see below).
- CLI: `--delivery direct|pr` overrides config. `--commit`/`--no-commit`/`--push` keep
  working and only affect `delivery: direct`; in `pr` mode the branch+commit+push is
  implied and those flags are ignored (say so in `--help`).
- Task frontmatter: new optional `delivery:` key overrides the config for that task (parse
  in `read_task()` next to `depends_on`; empty/missing → config). `write_task()` must keep
  it untouched, like other unknown frontmatter.

### `delivery: pr` behavior (after a verified DONE, replacing the direct-commit step)

1. `git switch -c harness/<task-slug>` from the current HEAD. The `harness/` branch prefix
   is mandatory (work policy). If the branch already exists, check it out and continue;
   never force-push, never delete branches, never commit on the default branch.
2. Stage + commit with the same task-scoped message `_commit_task()` builds today — reuse
   its mechanics, but the commit must land on the harness branch.
3. `git push -u origin harness/<task-slug>`.
4. Create the merge request through the GitLab REST v4 API using stdlib `urllib.request`:
   `POST {gitlab_url}/api/v4/projects/{gitlab_project_id}/merge_requests`, header
   `PRIVATE-TOKEN: ***`, JSON body with `source_branch`, `target_branch` (=
   `default_branch`), `title` (the task title), `description` (task slug, attempt number,
   "created by harness-loop"). Parse `web_url` from the response.
5. Success: print the MR web URL and append a Run-log entry for the attempt
   (e.g. `... mr=<web_url> ...`).
6. Failure (push error, API error, missing token env var): do **not** archive and do not
   pass silently — mark the task `failed` with a Run-log entry stating exactly what
   happened (branch created? pushed? API error text with no token material) so a human can
   fix the token or open the MR by hand from the pushed branch. MR creation is part of
   DONE; without it the task is not done.

### `--on-done` hook (both delivery modes)

After a successful delivery, if `on_done` is set, run it as a shell command with cwd = repo
root, substituting the literal tokens `{{slug}}`, `{{branch}}` (empty in direct mode),
`{{mr_url}}` (empty when none), `{{status}}`, `{{cloud_id}}`. `cloud_id` is a new optional
task frontmatter key (the mirror back-reference in the user's private cloud app; add it to
`read_task()` as pass-through). Double-brace tokens so shell `$`/`{}` syntax in the command
is untouched. A hook failure is a warning, never a task failure. Purpose: write the outcome
back to the cloud app (e.g. a curl to its REST API) without the harness knowing anything
about it.

### Selftest (fake GitLab, no network)

Add scenarios R and S (after O/P/Q from task 02; everything stays green). They need git, so
guard them with `git_available`:

- **R — pr mode happy path:** throwaway repo with a local **bare** repo as `origin`; a
  stdlib `http.server` thread stubbing the GitLab API (records the request path,
  `PRIVATE-TOKEN` header, and payload; returns a fake `web_url`); config `delivery: "pr"`,
  `gitlab_url` pointed at the stub, `gitlab_project_id`, `gitlab_token_env` naming an env
  var the scenario sets. Assert: branch `harness/<slug>` exists and is checked out, the
  commit is on it (the default branch's HEAD is unchanged), the stub received exactly one
  MR creation with the right source/target branches, the Run log contains the fake
  `web_url`, and the task is archived.
- **S — pr mode failure:** the stub returns 401 (or the token env var is unset): the task
  ends `failed`, never archived, the Run log names the failure without token material;
  branch state as the scenario arranged. Also assert `delivery: "direct"` + `commit: true`
  still behaves exactly like scenario J (regression).

## Definition of done

- [ ] `python selftest.py` exits 0 with all previous scenarios plus R and S passing.
- [ ] No token material appears in config files, logs, or console output (grep the logs the
      scenarios produce for the fake token value).
- [ ] `config.example.json` documents the new keys with safe defaults (`delivery:
      "direct"`, empty `on_done`).
- [ ] Frontmatter `delivery:` and `cloud_id:` overrides work and survive `write_task()`
      untouched.
- [ ] README flags table gains the `--delivery` row (the full docs pass is task 05).

## Run log

-   CLI works. Now `config.example.json` and the README flags table:
-   Now add the GitLab stub, the pr-repo setup helper, and the scenarios. First let me view the area where I'll insert the helpers:
-   Now add the R and S scenarios at the end of selftest.py (after `scenario_u`), plus the token-leak helper:
-   Now register R and S in `main()`:
-   Now let me verify syntax and run the full selftest:
-   Let me smoke-test scenario R in isolation first (faster iteration than the full suite):
-   The delivery flow works — the only issue is that the repository's default branch is `master`, whereas the config's `default_branch` default is `main`. The scenario's setup should point `default_branch` at the repository's actual default branch:
-   The f-string collapsed `{{slug}}` to `{slug}`. Fix with plain string concatenation:
-   Both scenarios pass in isolation. Now the full selftest suite:
-   All self-tests pass. Let me confirm every scenario ran and check the full output:
-   All 21 scenarios are green. Next, let's strengthen S's part 2 to also cover the frontmatter `delivery:` override and the `--delivery` CLI flag (DoD items). First, let's add `28-prcli` to the fake pi's slug list:
-   Both passed. Next up is the DoD verification — grep the entire generated tree for fake token values, and confirm that the new config keys don't trigger unknown-key warnings:
-   Both DoD checks pass. Let me review my final runner.py changes for correctness:
-   Let me check for the project's test command configuration (AGENTS.md / verify commands):
-   Now let me review the final selftest.py additions:
-   The implementation looks solid. Final full test run:
-   All 21 scenarios pass. Final check on the scope of changes:
-   All changes are scoped correctly. The README/config diffs against HEAD include pre-existing work from tasks 01/02/04 (uncommitted in the working tree); my task-03 changes are the `--delivery` flags row, the config example keys, the runner delivery stage, and the selftest scenarios.
-   ## Summary
-   **Task 03 — Delivery mode `pr`: GitLab merge requests via personal-token API, on-done hook**
-   **`runner.py`**
-   - New config keys in `DEFAULT_CONFIG`: `delivery` (`"direct"` default, preserves today's commit/push semantics), `gitlab_url`, `gitlab_project_id`, `gitlab_token_env` (env var *name* only — the token is never stored, printed, or logged), `default_branch`, `on_done`; validated in `validate_config()` config-validation style (unknown `delivery` value warns + falls back; empty GitLab settings fall back to safe defaults).
-   - `Task` dataclass + `read_task()`: new optional frontmatter `delivery:` (override, empty/missing → config) and `cloud_id:` (pass-through). `write_task()` keeps both untouched (verified by tests).
-   - New delivery section: `_git()`, `harness_branch()` (mandatory `harness/<slug>` prefix), `task_delivery()`, `_gitlab_project_segment()` (numeric id or URL-encoded path, no double-encoding), `_gitlab_create_mr()` (stdlib `urllib.request`, `PRIVATE-TOKEN` header, `web_url` parsing, error text without token material), `deliver_merge_request()` (switch -c / checkout-existing branch → commit with the shared `_commit_message()` → `push -u origin` → MR API; progress detail on failure), `run_on_done_hook()` (literal `{{slug}}/{{branch}}/{{mr_url}}/{{status}}/{{cloud_id}}` substitution, cwd = repo root, failure = warning only).
-   - `run_task()`: after verified DONE, `pr` mode replaces the direct-commit step; MR success prints the URL and logs `mr=<web_url>` in the run log before archiving; any delivery failure marks the task `failed` (never archived) with the exact state in the run log. Direct mode is byte-for-byte today's behavior; the `on_done` hook runs after successful delivery in both modes.
-   - CLI: `--delivery direct|pr` override; `--commit`/`--no-commit`/`--push` help now states they only affect `delivery: direct` and are ignored in pr mode.
-   **`selftest.py`** — scenarios R and S (git-guarded, after O/P/Q): `GitLabStub` (stdlib `http.server` thread recording path/`PRIVATE-TOKEN`/payload, fake `web_url` or 401), `setup_pr_repo()` (throwaway repo + local bare `origin`), `assert_no_token_leak()`. **R** asserts branch/commit/push/MR-creation/run-log URL/archive/hook tokens/`cloud_id` survival/no token leaks. **S** asserts a 401 fails the task (never archived, failure named, branch state as arranged), plus the direct+commit J-regression and both override routes (frontmatter `delivery: pr`, `--delivery pr`).
-   **`config.example.json`** — new keys with safe defaults (`"delivery": "direct"`, empty `on_done`). **`README.md`** — one `--delivery` row in the flags table.
-   **Verification:** `python selftest.py` → exit 0, all 21 scenarios green (A–U + R + S); extra manual checks: full-tree grep for the fake token value (zero hits), unknown-key warning stays quiet for the new keys, invalid `delivery` warns + falls back.
-   STATUS: DONE — added GitLab pr delivery + on_done hook to runner.py (config keys, frontmatter delivery/cloud_id overrides, --delivery CLI, harness-branch commit/push/MR via urllib, failure→failed-not-archived), selftest.py scenarios R/S with fake-GitLab stub and token-leak guards, config.example.json keys, README --delivery row; `python selftest.py` exits 0 with all 21 scenarios passing
