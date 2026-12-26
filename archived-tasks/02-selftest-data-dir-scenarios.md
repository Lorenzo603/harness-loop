---
status: done
attempts: 1
title: "Selftest scenarios: external data dir, registry resolution, absolute task references"
source: plans/nanobot-pi-orchestration.md (change-list item 7, part 1)
depends_on: ["01-external-data-dir-registry"]
---

## Task

Extend `selftest.py` with scenarios covering the v2 external-data-dir/registry work from
task `01-external-data-dir-registry`. The self-test builds a throwaway repo (own git repo,
fake `pi`, fake test command) and runs the real runner.py against it. Follow the existing
patterns exactly: the `TASKS_MD` task fixtures, `fake_pi_launcher`, the `Harness`
class (`run`/`read`/`log`), `check(name, fn, h, failures)` registration in `main()`, and
the `git_available` guard for anything touching git.

This task edits `selftest.py` (and README.md's scenario table — see below). Touch
`runner.py` only if a scenario exposes a real defect: report it in your summary rather than
papering over it. Do not touch other files in `tasks/`/`archived-tasks/`.

### Scenarios to add (letters O, P, Q — keep A–N untouched and green)

The existing `setup()` copies runner.py into `<repo>/.harness-loop/` (legacy layout). The
new scenarios need the **global-install** layout, so add a setup helper, e.g.
`setup_global(base: Path)`, creating under one temp `base`:

- `harness/` — a copy of runner.py + rules.md (the "global install"),
- `repo/` — a throwaway git repo (reuse the seed pattern from `setup()`),
- `data/` — the external data dir with `config.json` (fake pi, verify command, globs,
  `max_attempts: 2`) and `tasks/` holding fixture task files,
- `harness-data/projects.json` — registry mapping a key (e.g. `demo`) to that repo + data.
  Place it exactly at the sibling-default convention (`<base>/harness-data/projects.json`,
  i.e. ROOT.parent of the copied harness) so scenario P also exercises the default
  resolution, not just `--registry`.

Runner invocations then run `python <base>/harness/runner.py ...` with cwd = `<base>/repo`.
Extend `Harness` with a parameterized harness/runner path (keep `Harness.run` working for
the legacy scenarios).

- **O — external data dir via `--repo`/`--data-dir`:** run with `--repo <base>/repo
  --data-dir <base>/data --only <slug>`; assert: the task is read from `<base>/data/tasks`,
  a DONE outcome archives into `<base>/data/archived-tasks`, sessions/logs land under
  `<base>/data`, and the repo root gains no `.harness-loop/` and no state dirs (the fake pi
  still writes its src/ changes — that is expected work, not harness state).
- **P — registry resolution via `--project demo`:** same assertions as O but resolved
  through the registry (once via the sibling default, once via explicit `--registry`).
  Also assert: unknown key → exit code 2 with a message naming the known keys; `--project`
  together with `--repo` → exit code 2.
- **Q — absolute task reference:** with the task file outside the repo, `--dry-run` output
  contains the absolute `@<data>/tasks/<slug>.md` reference (assert on the slug + `.md`
  suffix and that it is not the repo-relative form); in legacy mode the reference stays
  repo-relative (`.harness-loop/tasks/...`).

### Also

- Register the new scenarios in `main()` with `check(...)`. Keep them git-free where
  possible (the data-dir mechanics and `--dry-run` do not need git) so they run even when
  `git_available` is False; guard only the assertions that genuinely need git.
- Update the scenario list in the `selftest.py` module docstring and the scenario table in
  README.md ("Self-test of the harness itself": the "14 scenarios" count and one row per
  new scenario).
- Every scenario must clean up after itself (temp dirs under the same `tempfile.mkdtemp`
  base; the existing `finally: shutil.rmtree` pattern).

## Definition of done

- [ ] `python selftest.py` exits 0: all 14 original scenarios plus O, P, Q pass.
- [ ] The scenarios would fail loudly if the runner regressed to writing state inside the
      repo in external mode (spot-check by asserting the absence of state dirs in the repo,
      not just the presence in DATA).
- [ ] README scenario table and the selftest docstring list the new scenarios.
- [ ] No existing scenario was weakened or left flaky — run the suite twice to confirm.

## Run log

-   Now update the README scenario table and count:
-   Let me review the full changed file for coherence, then run the suite:
-   Syntax is fine. Now run the full suite:
-   Exit 1 — let me see what failed:
-   O and Q pass; P's resolution 2 failed. Let me inspect the P section of the output:
-   Found the cause — `data2/tasks` was empty: `setup_global` creates the directory, but it was only writing fixtures to `data/tasks`, so `--only 04-delta` couldn't find anything. (Note that `--registry` itself was working — `data=.../global/data2` was being resolved correctly.) Fix:
-   All 17 scenarios pass. Now let me do the DoD spot-check: verify the scenarios fail loudly if the runner regressed to writing state inside the repo in external mode. I'll temporarily introduce that regression in `runner.py` (backing it up first), confirm O/P fail, then restore:
-   The regression was detected (O/P/Q failed, and as expected for the legacy layout, A–N remained green). Next, I'll also verify the more subtle variant — the case where logs/sessions are written to the wrong location — where the `assert_clean_states` guard actually kicks in:
-   Both regressions are caught with precise messages. Now restore `runner.py` and verify byte-identity:
-   I've restored `runner.py` so that it matches byte-for-byte (the diff remains unchanged from Task 01, +229/−10). Next is the stability check — I'll run the test suite two more times:
-   Both runs green: 17/17. Final review of the complete diff:
-   The diff is complete and coherent. Final checks — leftover references and repo cleanliness:
-   Everything is in place. The remaining "14 scenarios" mentions are in the archived task 01's historical run log, the task files themselves (task 02's own description, task 05's future grep list) — all out of scope per the task's "do not touch other files in `tasks/`/`archived-tasks/`" rule.
-   ## Summary
-   **Changed files:**
-   - `C:/p/harness-loop/selftest.py` — added the three new scenarios and the global-install test layout:
-   - `setup_global(base)` builds the v2 layout under one temp base: `harness/` (copied runner.py + rules.md), `repo/` (seeded throwaway git repo), `data/` (external data dir: config.json + TASKS_MD fixtures), `data2/` (second data dir so the explicit `--registry` run can't pass by silently using the default), `harness-data/projects.json` at the sibling-default convention (`ROOT.parent` of the copied harness), and `registry-alt.json` sending `demo` to `data2/`.
-   - `Harness` now takes optional `harness=`/`data=` paths (legacy default unchanged; `run`/`read`/`log` keep working for A–N). Shared setup pieces extracted into `selftest_config()`, `write_task_fixtures()`, `seed_git()` — mechanical refactor, `setup()` behavior identical.
-   - **O** — `--repo`/`--data-dir`: task read from `DATA/tasks`, DONE archives into `DATA/archived-tasks` (done/2 via the retry path), sessions/logs under `DATA`, fake pi's `src/` work in the repo, and `assert_clean_states()` proves the repo *and* the harness install gained no `.harness-loop/`/state dirs.
-   - **P** — `--project demo`: `--project`+`--repo` → exit 2 ("mutually exclusive"); unknown key → exit 2 naming `demo`; resolution via the sibling default (no flag) and via explicit `--registry` (pointing at the alt registry → `data2/`, catching a runner that ignores the flag).
-   - **Q** — `--dry-run` shows the absolute `@<data>/tasks/<slug>.md` reference outside the repo (and not the repo-relative form); a minimal legacy `<repo>/.harness-loop/` fixture (hermetic bogus `--pi-bin`, git-free) keeps the reference repo-relative.
-   - All three registered unconditionally in `main()` (git-free), under the same `mkdtemp` base with the existing `finally: shutil.rmtree` cleanup; `HARNESS_REGISTRY` popped/restored so default resolution can't be shadowed by the environment. Docstring scenario list completed (it was missing J–M) and extended with O/P/Q.
-   - `C:/p/harness-loop/README.md` — scenario count 14 → 17 plus one table row per new scenario.
-   - `runner.py` — **not touched** (no defect exposed; the one failure I hit mid-development was a missing fixture in my own `data2/`, fixed in selftest.py).
-   **Verification:**
-   - `python selftest.py` from `C:/p/harness-loop`: exit 0, 17/17 `ok` — run 3 times total (twice consecutively after the last edit, plus the initial green run).
-   - Regression spot-check (DoD): temporarily injected two regressions into a backed-up copy of runner.py — (1) state dirs resolved from ROOT instead of DATA → O/P/Q failed loudly (exit 2); (2) sessions/logs alone sent to ROOT → O and P failed with precise messages ("sessions/ must be created under DATA", "the attempt log must land under DATA/logs"). runner.py restored byte-identical (sha256 verified `8bbd586c…`), backup deleted, suite re-run green twice.
-   - `git status`: only `README.md` + `selftest.py` modified by me; `runner.py`'s diff is exactly task 01's (+229/−10), untouched.
-   **Caveat:** the selftest docstring previously omitted scenarios J, K, L, M; since the task asked me to update that list, I added them alongside O/P/Q so it is complete (docstring-only). No existing scenario was weakened.
-   STATUS: DONE selftest.py: added setup_global() global-install layout, parameterized Harness, and scenarios O (external data dir via --repo/--data-dir), P (registry resolution via --project, sibling default + explicit --registry, exit-2 error cases), Q (absolute vs repo-relative @task reference); README scenario table 14→17 with O/P/Q rows; `python selftest.py` exit 0 with 17/17 scenarios green (run 3x), regression spot-checks confirm O/P fail loudly if state leaks into the repo, runner.py untouched
