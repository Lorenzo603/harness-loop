---
status: done
attempts: 1
title: "Document harness v2: global runs, registry, delivery modes, review pipeline"
source: plans/nanobot-pi-orchestration.md (change-list item 8)
depends_on: ["01-external-data-dir-registry", "02-selftest-data-dir-scenarios", "03-gitlab-pr-delivery", "04-review-stages"]
---

## Task

Docs-only pass making the repo describe harness v2 as implemented by tasks 01–04. No
behavior changes — if you find yourself editing runner.py or selftest.py logic, you found a
defect in an earlier task: report it in your summary instead of fixing it here. Do not
touch other files in `tasks/`/`archived-tasks/`.

### README.md

- New section "Run against any repo (v2)": the global-install model — the harness lives at
  one global checkout (e.g. `C:\p\harness-loop`), all mutable state for a project lives in
  its data dir (e.g. `C:\p\harness-data\<key>`), and `runner.py --project <key>` /
  `--repo <path>` decouples the two. Document the sibling `harness-data/` convention plus
  the `--registry` / `HARNESS_REGISTRY` override, with an example `projects.json`
  (repo/data/policy keys).
- Keep the in-repo `.harness-loop/` integration documented, clearly marked as the legacy
  layout; give `integrate.ps1`/`integrate.sh` a one-line "legacy path — v2 recommends
  running from the global checkout" note (edit the scripts' header comments only if the
  wording fits; no logic changes).
- Update the layout diagram: tasks/archived-tasks/backlog/task-assets/sessions/logs/
  config.json can live in the data dir; rules.md stays with the harness.
- Flags table: add `--project`, `--repo`, `--registry`, `--data-dir`, `--delivery`,
  `--pipeline` (and any other flag tasks 01–04 added that is missing).
- New "Delivery" section: `direct` vs `pr`, the GitLab config keys (`gitlab_url`,
  `gitlab_project_id`, `gitlab_token_env`, `default_branch`), the `harness/*` branch rule,
  MR-failure semantics (task `failed`, branch kept for manual recovery), and the `on_done`
  hook with its `{{slug}}`/`{{branch}}`/`{{mr_url}}`/`{{status}}`/`{{cloud_id}}` tokens.
- New "Pipeline and review stages" section: the `pipeline` config + frontmatter override,
  the two review rules files, read-only `reviewer_tools`, the REVIEW verdict protocol, and
  findings-as-retry-context.
- Task file format section: document the frontmatter keys added by tasks 03/04
  (`delivery:`, `pipeline:`, `cloud_id:`).
- Self-test section: scenario count + table current with everything tasks 02/03/04 added.
- Notes section: update the "runner cwd is the repository root" statement for
  `--repo`/`--project` mode.

### rules.md

- Keep it generic. Fix only layout-specific wording: the verify paragraph references
  "`.harness-loop/config.json`" — make it layout-agnostic ("the project's harness config
  (`config.json` in the harness data dir, or `.harness-loop/` in the legacy layout)").
- Do not add review-stage detail to rules.md (review sessions get their own rules files).

### config.example.json

- Add every new key with its safe default, matching exactly what tasks 01–04 actually
  shipped (expected: `data_dir`, `delivery`, `gitlab_url`, `gitlab_project_id`,
  `gitlab_token_env`, `default_branch`, `on_done`, `pipeline`, `reviewer_tools` — drop any
  that did not make it, add any that are missing). Keep the file valid JSON.

### Consistency sweep

- Grep the repo for stale claims: "14 scenarios", "gh pr", "GitHub", `ROOT.parent` as the
  only repo resolution, `.harness-loop/`-only path assumptions in docs/comments. Fix what
  the docs got wrong; leave code comments that are still true.
- `python selftest.py` must still exit 0 (docs-only change — no test changes required).

## Definition of done

- [ ] README describes v2 accurately: every flag/key/behavior documented matches the code
      tasks 01–04 shipped (verify each against the source, not against this task text).
- [ ] The legacy in-repo layout is still fully documented, marked legacy.
- [ ] rules.md is layout-agnostic and still generic.
- [ ] config.example.json contains exactly the shipped keys with safe defaults.
- [ ] `python selftest.py` exits 0.

## Run log

-   All clean. One precision fix — the review session id uses the stage *name* (without the `review:` prefix), per `build_review_command`:
-   Now run the full selftest to confirm everything is still green:
-   All 21 scenarios green, exit 0. Let me review the final diff and check the remaining stale-claim candidates in code strings:
-   My session's changes are limited to the 5 documentation files (the diffs in runner.py/selftest.py are existing uncommitted work from tasks 01–04). Final verification — anchors, a second self-test run, and a review of the final file state:
-   All anchors resolve and the second run is green (21/21, exit 0). Final review of the smaller changed files:
-   Everything checks out. Let me do one final complete verification run to close:
-   Exit 1 this time — task 04's run log mentioned a transient flake. Let me investigate which scenario failed:
-   Green again. The earlier exit 1 matches the transient flake task 04 documented. Let me run several iterations to confirm stability and catch the failing scenario if it reproduces:
-   5 more consecutive green runs. Let me confirm the docs I changed can't even affect the suite (i.e., the flake is environmental):
-   All verified. The selftest never reads any file I changed (it builds its own throwaway fixtures), confirming the docs-only change cannot affect it — the single transient exit-1 was the environmental flake task 04 documented, and it did not reproduce in 7 subsequent runs.
-   ## Summary
-   **Docs-only pass making the repo describe harness v2 as shipped by tasks 01–04. No behavior changes; `runner.py`/`selftest.py` untouched.**
-   **Changed files:**
-   - **`README.md`**
-   - Intro + layout diagram reworked: harness install (rules files stay with it) vs. per-project **data dir** (`tasks/`, `archived-tasks/`, `backlog/`, `task-assets/`, `sessions/`, `logs/`, `config.json`).
-   - New **"Run against any repo (v2)"** section: global-checkout model, `--project`/`--repo`/`--data-dir`, registry sibling-`harness-data/` convention with `--registry`/`HARNESS_REGISTRY` override (flag > env > default) and an example `projects.json` (repo/data/policy keys) — every claim verified against `resolve_paths()`/`load_registry()`/`registry_path()`/`main()`.
-   - "Integrate into a project" retitled **(legacy)** with a banner; Run section marked as legacy examples; exit-codes line extended for resolution errors.
-   - Flags table: added `--project`, `--repo`, `--registry`, `--data-dir`, `--pipeline` (`--delivery` was already there); **removed the stale `--session-log` row** (the flag never existed in the code).
-   - New **"Delivery"** section: direct vs pr, GitLab keys table with defaults, mandatory `harness/*` branch rule, MR-failure semantics (task `failed`, never archived, branch kept for manual recovery), `on_done` hook with all five `{{...}}` tokens.
-   - New **"Pipeline and review stages"** section: `pipeline` config + frontmatter/CLI precedence, the two `rules-review-*.md` files, read-only `reviewer_tools`, REVIEW verdict protocol, findings-as-retry-context, no attempt inflation.
-   - Task file format: documented `delivery:`, `pipeline:`, `cloud_id:` frontmatter keys.
-   - Self-test section: 17 → **21 scenarios**, added T/U/R/S rows; Notes: cwd statement updated for `--repo`/`--project` mode, absolute vs repo-relative `@` refs.
-   - **`rules.md`** — only the verify paragraph made layout-agnostic ("the project's harness config — `config.json` in the harness data dir, or `.harness-loop/` in the legacy layout"); still generic.
-   - **`config.example.json`** — added `data_dir: ""`, `pipeline: ["implement","verify"]`, `reviewer_tools: "read,grep,find,ls"`; valid JSON; key set now matches `DEFAULT_CONFIG` exactly (verified programmatically).
-   - **`integrate.ps1` / `integrate.sh`** — one-line "legacy path" header comment each; no logic changes (`bash -n` passes).
-   **Checks run:** `python selftest.py` → exit 0, 21/21 scenarios, 7 green runs this session (one transient exit-1 in between, non-reproducing — the same environmental flake task 04 recorded; the suite reads none of the changed files); `python runner.py --help` OK; config JSON validated; consistency sweep clean (no "14/17 scenarios", no GitHub/`gh pr` claims, `ROOT.parent` legacy-framed, remaining `.harness-loop/` mentions all in legacy context).
-   **Defects found in earlier tasks (reported, not fixed, per the docs-only scope):**
-   1. `runner.py` `main()` (~line 2439): the Pi-missing error says "set pi_bin in `.harness-loop/config.json`" — misleading in external mode, where the config lives in the data dir. Code string; left untouched.
-   2. `selftest.py` module docstring: "Run from the repo root" — the self-test is actually cwd-independent and works from the global checkout (README now documents both). Code docstring; left untouched.
-   STATUS: DONE docs-only v2 pass: README (v2 section, registry example, legacy marking, layout diagram, flags table + stale --session-log removed, Delivery + Pipeline/review sections, frontmatter keys, 21-scenario table, Notes), rules.md verify paragraph made layout-agnostic, config.example.json gained data_dir/pipeline/reviewer_tools, integrate.ps1/sh header legacy notes; `python selftest.py` exit 0 with 21/21 scenarios (7 green runs)
