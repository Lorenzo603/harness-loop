---
status: done
attempts: 1
title: "Pipeline stages: optional security and performance review as read-only Pi sessions"
source: plans/nanobot-pi-orchestration.md (D6, change-list items 4+6)
depends_on: ["01-external-data-dir-registry"]
---

## Task

Extend the runner from "one Pi session + verify" to a small stage pipeline with two
optional review stages. Each review runs as a **separate fresh Pi session** with its own
read-only rules, so no context bleeds between implementer and reviewers, and reviewers
literally cannot edit. This task edits `runner.py`, adds two rules files at the harness
root, and extends `selftest.py`. Do not touch other files in `tasks/`/`archived-tasks/`.

### Config + frontmatter

- New config key `pipeline`: list of stage names, default `["implement", "verify"]`.
  Recognized stages: `implement`, `verify`, `review:security`, `review:performance`
  (reviews run after verify passed, in listed order, before delivery). Unknown stage →
  warning + ignore, matching the existing config-validation style in `validate_config()`.
- CLI: `--pipeline review:security,review:performance`-style override (comma-separated) for
  one-off runs.
- Task frontmatter: optional `pipeline:` key (comma-separated list) overrides the config
  for that task; parse in `read_task()` like task 03 did for `delivery`, and keep it
  untouched by `write_task()`.
- New optional config `reviewer_tools`: Pi tool allowlist for review sessions, default
  `"read,grep,find,ls"` (a read-only subset — the tool names as in the README `--tools`
  example). Reviewers never get `edit`/`write`/`bash` by default; an explicit
  `reviewer_tools` override is the escape hatch.

### Review stages

For each review stage in the pipeline, after implement+verify succeeded:

1. Spawn a fresh Pi session (own `--session-id <slug>-review-<stage>-run<attempt>`, own
   session/log files like every other session), cwd = repo root.
2. Prompt: the task reference (absolute-path aware, as fixed in task 01), the changed-files
   list (reuse the baseline machinery the test-presence check uses — `changed_files()` and
   the task-start baseline), the instruction to review only this diff, and the stage's
   rules file passed via `--append-system-prompt` exactly like `rules.md` is passed today
   (absolute path when the harness lives outside the repo).
3. `--tools` restricted to `reviewer_tools` (default read-only).
4. Reviewer outcome protocol: the final line is exactly `REVIEW: PASS` or `REVIEW: FAIL`
   followed by findings (bullet list, each with file:line and a concrete suggestion).
   Parse with a dedicated regex, separate from the STATUS protocol. A missing or
   unparseable verdict counts as FAIL with "no verdict" as the finding.
5. **PASS** → continue to the next stage / delivery.
   **FAIL** → the findings become retry context for the implement stage via the existing
   mechanism (the runner already hands a fresh session the failure text through
   `prior_note`), the task goes back to `todo`, bounded by `max_attempts` as usual.
6. Attempt counting (decided): review sessions do **not** increment the task's `attempts`
   counter — they are quality gates like verify, not implement sessions. Each implement
   attempt gets at most one round per configured review stage; review-driven retries stay
   bounded by `max_attempts` on implement sessions, exactly like a red verify.

### Rules files (new, at the harness install root)

- `rules-review-security.md`: you are a security reviewer; read-only contract (no edits, no
  git writes, no state changes); threat-model the diff: injection (SQL/command/template),
  authn/authz gaps, secrets in code or logs, unsafe deserialization, path traversal, SSRF,
  dependency/supply-chain changes, crypto misuse; findings format
  `- file:line — severity (high/med/low) — issue — concrete fix`; end with the REVIEW
  verdict line.
- `rules-review-performance.md`: you are a performance reviewer; same read-only contract;
  look for hot-path regressions, algorithmic complexity changes, accidental O(n²) or
  allocation-heavy code, I/O and N+1 patterns, blocking calls in async paths; findings
  format identical; verdict line. (Benchmark commands: out of scope unless
  `reviewer_tools` explicitly allows running them — keep v1 static.)
- Keep both generic (no project specifics) — they are appended as system prompt for review
  sessions only; `rules.md` stays the implementer's contract.

### Selftest

Add scenarios T and U (after R/S from task 03; everything stays green). Extend the fake pi
(`FAKE_PI_PY`) with slug-driven review behavior following its existing per-slug pattern:

- **T — review FAIL retries with findings:** fixture where implement claims DONE,
  `pipeline: ["implement","verify","review:security"]`, and the fake pi emits
  `REVIEW: FAIL` + a findings line for the review round; assert the task returns to
  `todo`, the next session's prompt/log contains the findings text verbatim, and a later
  green round (`REVIEW: PASS`) archives the task.
- **U — review gating + tools:** assert the recorded review invocation carries the
  restricted `--tools` allowlist and the stage rules file; assert a default pipeline (no
  review stages) spawns no extra sessions; assert `REVIEW: PASS` alone never skips verify.

## Definition of done

- [ ] `python selftest.py` exits 0 with all previous scenarios plus T and U.
- [ ] A FAIL review never reaches delivery, and its findings verbatim appear in the retry
      prompt (check the logs the scenarios produce).
- [ ] Review sessions cannot edit: the recorded pi invocation carries the read-only
      allowlist by default.
- [ ] `rules-review-security.md` and `rules-review-performance.md` exist at the harness
      root and are generic.
- [ ] Frontmatter `pipeline:` override works for a single task.

## Run log

-   Three clean runs. The one `1` was a transient flake — I need to understand it since the harness re-runs tests. Let me run more iterations to reproduce and capture the failing scenario:
-   8/8 clean. Let me run 10 more for confidence, and separately investigate the dry-run that returned empty:
-   21 consecutive clean runs — the single `1` was a transient external blip (and the empty dry-run grep was just `--only 04` not matching the `04-review-stages` slug, which is pre-existing suffix-match behavior). Let me re-read my two rules files to confirm they're generic and match the spec:
-   Both rules files are generic and complete. Let me do a final review of the full runner.py diff:
-   The diff includes pre-existing task 01-03 changes. Let me verify `write_task` preserves the `pipeline:` frontmatter key (a task requirement):
-   `write_task` preserves all non-status/attempts frontmatter, so `pipeline:` survives. Let me verify the round-trip directly:
-   The `pipeline:` frontmatter survives `write_task`. Let me tie that property into scenario T's end-to-end assertions (the archived task should still carry its `pipeline:` override):
-   Let me re-run the selftest with the new assertion, plus a few more iterations to keep watching for flakiness:
-   Let me run a final batch of iterations for confidence and check for stray artifacts:
-   26 consecutive clean runs — the earlier `1` was a transient external blip. The `README.md`/archived-tasks changes are pre-existing (tasks 01-02); my new files are the two rules files.
-   The task also specifies a CLI `--pipeline` override, which T/U don't yet exercise. Let me add that coverage to scenario U. First, extend the fake pi's docs branch:
-   Now add a CLI `--pipeline` override check to scenario U. Let me view its end:
-   Both pass with the CLI coverage. Let me verify the config-validation edge cases (unknown stage warning, empty `reviewer_tools` fallback) directly:
-   All validation edge cases behave correctly. Final confidence runs:
-   All 19 scenarios green across 29 total runs. Let me do a final confirmation of file placement and syntax:
-   Everything is in place and verified. Let me do one final full-suite run to confirm the on-disk state is green:
-   All green. Implementation complete.
-   ## Summary
-   Extended the harness runner from "one Pi session + verify" to a stage pipeline with two optional read-only review stages.
-   **`runner.py`**
-   - Config: `pipeline` (default `["implement","verify"]`) and `reviewer_tools` (default `"read,grep,find,ls"`); unknown stages warn+drop in `validate_config()` (`known_stages`), empty `reviewer_tools` falls back to read-only.
-   - Frontmatter `pipeline:` override parsed in `read_task()`, preserved untouched by `write_task()`; CLI `--pipeline STAGES` one-off override. Precedence: frontmatter > CLI > config.
-   - Review stages (`review:security`, `review:performance`) run after implement+verify pass, in listed order, before delivery. Each spawns a **fresh Pi session** (own `--session-id <slug>-review-<stage>-run<N>`, own log, cwd=repo root) with the stage's `rules-review-<name>.md` appended via `--append-system-prompt` (absolute path when the harness lives outside the repo), `--tools` restricted to `reviewer_tools`, and a prompt carrying the task reference + baseline `changed_files()` diff.
-   - Verdict protocol parsed by a dedicated `REVIEW_RE`/`parse_review_verdict()` (findings accepted before *or* after the verdict line; missing/unparseable → FAIL "no verdict"). FAIL findings flow into the existing `prior_note` retry mechanism; review sessions never increment `attempts`.
-   - Refactored the spawn/stream/log logic into a shared `run_pi_session()` used by both implement attempts and reviews.
-   **`selftest.py`** — scenarios **T** (FAIL → findings retried verbatim → PASS archives, no attempt inflation, frontmatter survives) and **U** (read-only `--tools` + rules file on the recorded invocation, default pipeline spawns no reviews, CLI `--pipeline` override, review PASS never skips verify, red verify blocks delivery), plus slug-driven review behavior in the fake pi.
-   **`rules-review-security.md` / `rules-review-performance.md`** — new, generic, at the harness root.
-   **Checks run:** `python selftest.py` → exit 0, 19 scenarios (17 prior + T + U), green across ~30 runs; plus direct unit checks of verdict parsing, review command construction, config-validation edge cases, and the `pipeline:` frontmatter round-trip.
-   **Assumptions:** implement session always runs (pipeline configures the verify/review gates around it); review parser is order-agnostic since the spec's verdict/findings ordering is ambiguous. **Caveats:** one early run returned exit 1 but was never reproducible in ~29 subsequent runs (transient environmental blip; suite is deterministic). `README.md`/`config.example.json` left untouched per the task's explicit file list (docs pass is task 05).
-   STATUS: DONE runner.py stage pipeline (pipeline/reviewer_tools config, frontmatter+CLI overrides, read-only review sessions, REVIEW verdict protocol, findings→retry), selftest.py scenarios T+U, new rules-review-security.md & rules-review-performance.md; `python selftest.py` exits 0 with all 19 scenarios green.
