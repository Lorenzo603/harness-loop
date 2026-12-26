---
status: done
attempts: 1
title: "Run the harness against any repo: --project/--repo, external data dir, project registry"
source: plans/nanobot-pi-orchestration.md (D3, change-list items 1-3)
depends_on: nothing
---

## Task

Make harness-loop runnable from its global checkout against any repository, with all mutable
state outside the repo. This is change-list items 1–3 of the v2 plan (design doc:
`plans/nanobot-pi-orchestration.md`, sections D3 + §4, in the nanobot workspace).

This task edits the harness source itself (`runner.py`) — that is the explicit scope
(dogfooding). The generic rules.md line "do not edit files under `.harness-loop/`" does not
apply to this repo's layout: here the harness source lives at the repo root and IS the
target. Do not touch other files in `tasks/` or `archived-tasks/`. Repo-root-relative paths
throughout; the agent's cwd is the repo root.

### What to build

1. **New CLI flags** (argparse in `main()`, runner.py:1422+):
   - `--project KEY` — resolve the repo and data dir through the project registry.
   - `--repo PATH` — use that directory as the repo root directly.
   - `--registry PATH` — override the registry location (see below).
   - `--data-dir PATH` — override the resolved data dir.
   - `--project` and `--repo` are mutually exclusive; using both is an error (exit 2, clear
     message). With neither flag, behavior is exactly today's legacy in-repo layout.

2. **Project registry** — a JSON file mapping project keys to repos:
   - Default location: the sibling `harness-data` folder next to the global harness
     checkout, i.e. `<harness-install-parent>/harness-data/projects.json` (on this machine:
     harness at `C:\p\harness-loop` → registry at `C:\p\harness-data\projects.json`).
     Override with `--registry PATH` or the `HARNESS_REGISTRY` env var (flag > env > default).
   - Shape: `{"projects": {"<key>": {"repo": "<abs path>", "data": "<abs path, optional>",
     "policy": "personal|work, optional"}}}`. `data` defaults to `<registry-dir>/<key>`.
   - Unknown key → clear error naming the known keys, exit 2. A missing/unreadable registry
     only matters when `--project` is used; legacy mode never reads it.
   - Implement the loader as an importable function in `runner.py` — the self-test imports
     runner.py as a module (`load_runner` in selftest.py), and nanobot skills reuse the
     loader later.
   - Windows paths in the registry may use `/` or `\\`; normalize via `pathlib`.

3. **Data dir (DATA)** — all mutable state moves out of the harness install in external mode:
   - Resolution order: `--data-dir` > registry entry `data` > a new optional `data_dir`
     config key (honored in legacy mode too) > `ROOT` (today's in-repo layout).
   - Under DATA live: `tasks/`, `archived-tasks/`, `backlog/`, `task-assets/`, `sessions/`,
     `logs/`, and the project's `config.json`. `rules.md` stays at ROOT (the global harness
     install) — it is harness-owned, not project-owned.
   - Today these are module constants derived from ROOT (runner.py:44-51: TASKS_DIR,
     ARCHIVED_DIR, CONFIG_FILE, SESSIONS_DIR, LOGS_DIR). Resolve them at startup after arg
     parsing (a `resolve_paths()`-style step setting the module globals) — keep the
     module-level names importable so `selftest.py` keeps working. Resolution must happen
     before anything reads tasks (`--list`, `select_tasks`) or archives (`archive_task`,
     runner.py:371).
   - The resolved repo root (REPO) stays the pin for everything: process cwd, git commands,
     verify commands, Pi sessions. In external mode the runner must chdir to the resolved
     repo root at startup (or pass cwd explicitly to every subprocess) so behavior matches
     today's "started from the repository root" contract.

4. **Paths that cross the repo boundary** — four `relative_to(REPO)` calls break when the
   harness or task files live outside the repo; make each absolute-path aware:
   - `task_reference()` (runner.py:386-388): task file under REPO → repo-relative `@path`
     as today; otherwise → absolute POSIX-style `@C:/...` path (Pi resolves `@file` from
     its cwd, the repo root).
   - `prompt_instructions()` (runner.py:397) and `compact_prompt()` (runner.py:435): the
     rules-file reference in the prompt text — same treatment.
   - `build_command()` (runner.py:466-467): `--append-system-prompt` currently gets
     `RULES_FILE.relative_to(REPO).as_posix()`; pass the absolute path when RULES_FILE is
     outside REPO.
   - `--dry-run` output must show the exact paths used.

5. **Config**: `load_config()` (runner.py:1059) reads `CONFIG_FILE`; point it at DATA's
   `config.json` in external mode. Add `data_dir` (string, optional, default `""`) to
   DEFAULT_CONFIG (runner.py:193) so the unknown-key warning does not fire. Registry
   entries' `policy` is consumed by nanobot later — the runner must not choke on it (expose
   the resolved registry entry if useful; do NOT invent policy enforcement in this task).

### Constraints

- Backwards compatible: no new flags → today's behavior unchanged. All 14 existing
  selftest scenarios (A–N) must stay green — they exercise the legacy layout (selftest.py
  copies runner.py into `<throwaway repo>/.harness-loop/`). New scenarios arrive in task
  `02-selftest-data-dir-scenarios`; do not add them here.
- Stdlib only, Python 3.9+ compatible (matches the rest of runner.py).
- Do not change the task-file frontmatter format or the STATUS protocol.
- Update the runner.py module docstring's usage examples with the new flags (one or two
  lines; the full docs pass is task 05).

## Definition of done

- [ ] `python runner.py --help` documents `--project`, `--repo`, `--registry`, `--data-dir`.
- [ ] Legacy mode (no flags) behaves exactly as before; `python selftest.py` exits 0 with
      all 14 scenarios passing.
- [ ] Manual check (create temp registry + throwaway repo via shell, record the commands and
      output in your summary): `--project` runs `--list` and `--dry-run` against the
      registered repo, reads tasks from the registered data dir, writes sessions/logs there,
      and leaves the repo free of `.harness-loop/` and any state dirs.
- [ ] `--dry-run` shows absolute `@` task references when the task file lives outside the
      repo, and repo-relative ones in legacy mode.
- [ ] Unknown `--project` key exits 2 with a clear message; `--project` together with
      `--repo` is rejected with exit 2.

## Run log

-   The bug: `Path("")` is truthy, so `or None` never fires and the empty `data_dir` becomes cwd. Fixing:
-   Fixed. Re-running the selftest:
-   All 14 scenarios green. Now verify `--help` and legacy-mode behavior:
-   The dbg copy is stale (copied before the fix). Re-copy and retest:
-   Legacy mode is byte-identical in behavior (repo-relative references). Now let me review the full diff before the external-mode manual check:
-   The diff is complete. Now the manual external-mode check — build a temp global harness install, throwaway repo, and registry:
-   Setup complete (note the "other" entry deliberately mixes `/` and `\` separators). Now run the external-mode checks from a neutral cwd:
-   My test fixture had invalid JSON (raw `\` in JSON strings) — the runner correctly rejected it with exit 2. Fixing the fixture to use proper JSON escapes:
-   Windows Python doesn't understand MSYS `/tmp` paths — the file itself is fine. Verifying with cat and running the checks:
-   `--list` reads tasks from the registered data dir. Now `--dry-run` and a full run:
-   Full run passed. Now verify the repo stayed pristine and state landed in DATA:
-   Repo is pristine, state is in DATA. Checking sessions dir + the error cases and remaining resolution paths:
-   All error cases behave. Now `--repo`/`--data-dir` mode, legacy `data_dir` config key, and registry-never-read-in-legacy:
-   Check 8's data dir was empty (the task had already been archived in check 3). Let me redo it with a real task, plus the legacy `data_dir` config key:
-   All resolution paths work. Final checks — missing repo path, `--help` completeness, self-repo legacy run, and the selftest twice:
-   Check 11 was contaminated — I hadn't restored the registry after breaking it in 9b (though the runner correctly rejected the broken JSON with exit 2). Redoing the missing-repo case properly:
-   All error paths verified. Final stability check — selftest twice, plus a scan for any remaining ROOT-derived assumptions:
-   Both runs green. Final edge checks — `--data-dir` flag in legacy mode and `PROJECT_ENTRY` exposure:
-   All good — and the default registry resolves to exactly `C:\p\harness-data\projects.json` per the spec. Cleaning up temp dirs and confirming the final diff scope:
-   All verification complete. The diff is scoped to `runner.py` only (the untracked `tasks/02-05` files predate this session).
-   ## Summary
-   **Changed file:** `C:\p\harness-loop\runner.py` (+229/−10)
-   1. **New CLI flags** in `main()`: `--project KEY`, `--repo PATH`, `--registry PATH`, `--data-dir PATH`; `--project` + `--repo` together → clear error, exit 2. Module docstring usage examples updated.
-   2. **Project registry** (importable, stdlib-only): `RegistryError`, `default_registry_path()` (`<harness-install-parent>/harness-data/projects.json` — on this machine `C:\p\harness-data\projects.json`), `registry_path()` (flag > `HARNESS_REGISTRY` env > default), `load_registry()` (pathlib-normalized `/` and `\` paths, `data` defaults to `<registry-dir>/<key>`, `policy` passed through untouched), `resolve_project()` (unknown key → error naming known keys, exit 2). Legacy mode never reads the registry (verified with missing *and* corrupt registries).
-   3. **Data dir**: `resolve_paths()` sets the `REPO`/`DATA`/`TASKS_DIR`/`ARCHIVED_DIR`/`SESSIONS_DIR`/`LOGS_DIR`/`CONFIG_FILE`/`PROJECT_ENTRY` globals after arg parsing, before any task/config/log access. Order: `--data-dir` > registry `data` > `data_dir` config key > `ROOT`. External mode chdirs to the repo root; `rules.md` stays at ROOT; `data_dir: ""` added to `DEFAULT_CONFIG`.
-   4. **Boundary-crossing paths**: all six `relative_to(REPO)` sites (the four named plus the log/archive messages, which would otherwise crash) now go through `display_path()` — repo-relative inside REPO, absolute POSIX outside.
-   5. `--dry-run` shows the exact paths (task `@ref`, `--session-dir`, `--append-system-prompt`), plus a `[pi] project …: repo=… data=…` line in external mode.
-   **Checks run:** `python selftest.py` → all 14 scenarios green, three times (exit 0); `python runner.py --help` documents all four flags; manual shell check with temp global-install layout + registry + throwaway repo (commands/output above): `--project` `--list`/`--dry-run`/full fake-pi run read and wrote state only in the registered data dir (task archived under `DATA/archived-tasks`, logs/sessions under `DATA`), repo left free of `.harness-loop/` and state dirs; absolute `@C:/…` task refs outside the repo, repo-relative in legacy mode; exit-2 cases all verified.
-   **Assumptions:** (a) no selftest scenarios added here — task 02 owns O/P/Q, so this task's tests are the existing 14-scenario suite plus the recorded manual checks; (b) in legacy mode `config.json` stays at `ROOT/config.json` even when `data_dir` moves the state dirs (avoids bootstrap circularity; external mode puts config under DATA) — documented in the `resolve_paths` docstring.
-   STATUS: DONE runner.py: added --project/--repo/--registry/--data-dir flags, importable projects.json registry loader, resolve_paths() DATA-dir resolution with chdir to repo root, display_path() for all REPO-boundary paths, data_dir config key; selftest.py 14/14 scenarios green (run 3x, exit 0) plus recorded manual external-mode checks
