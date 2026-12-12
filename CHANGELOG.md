# CHANGELOG — arch-loop-up

Every entry is a defect found by actually running the skill, with the
evidence that exposed it and the re-test that confirmed the fix.
Doc = the design doc `SOURCE-DOC-EXTRACT.txt` (flattened Google Docs
export; its code could not be copied verbatim). "Synthetic" = the
`tests/test_skill.py` harness (doc Cases A–F). "Real" = iCloudSpace
(`~/workspace/analysis/iCloudSpace`, Go 1.26 + React 19/TS, v1.6.0,
1 git commit, 0 test files, no Go toolchain, no `node_modules`).

## v1.3 — renamed arch-feedback-loop → arch-loop-up (2026-12-06)

- **Rename, no behaviour change:** skill name, directory, `SKILL.md`
  frontmatter, README, scripts' docstrings and test harness all renamed
  from `arch-feedback-loop` to `arch-loop-up`. `SOURCE-DOC-EXTRACT.txt`
  is kept verbatim under the old name as the historical design source.
  Regression tests re-run after the rename: 12/12 passing.
- Cycle 4 (detail-banners split of `AccountDetailPage`) was paused
  mid-flight for this rename; its uncommitted work in the iCloudSpace
  test copy was preserved and later closed out — see TEST-REPORT §9.
  Mutation probe verified 2026-12-07 (evidence:
  `~/workspace/analysis/arch-feedback-loop-test/.arch-state/mutation-probe-cycle4.json`);
  blind review REJECT → remediation → APPROVE and copy-only commit
  `14ab93d` during icloudspace-eval-loop Cycle 5 (2026-12-12 JST),
  not pushed. No longer awaiting go-ahead.

## v1.0 — rebuilt from the doc + validated on iCloudSpace (2026-12-06)

### D-1. `glob_match` was broken for `/segment/` patterns (synthetic, Case A)
- **Symptom:** `glob_match("backend/domain/sync.py", "/domain/")` returned
  `False`; Case A found 0 layer violations instead of 1.
- **Cause:** the doc's flattened code had `fnmatch(rel, pat[3:])` —
  `"/domain/"[3:]` is `"main/"`, nonsense. The original logic was
  unrecoverable from the extract.
- **Fix:** rewrote `glob_match`: fnmatch against the path with and
  without a leading slash, plus segment containment for bare
  `/segment/` patterns (`"/domain/"` matches `domain/x.py` and
  `backend/domain/x.py`, but not `backend/mydomain/x.py`).
- **Re-test:** `tests/test_skill.py` Case A + Case F pass.

### D-2. `check_gates` misread `VAR=value cmd` as a missing binary (synthetic, Case A)
- **Symptom:** `PYTHONPATH=. python3 -m unittest ...` reported
  `toolchain_missing: PYTHONPATH=.`, exit 2, although Python exists.
- **Cause:** `_command_binary` took the first whitespace token.
- **Fix:** skip leading `VAR=value` assignments (and `cd <dir> &&`)
  before picking the binary.
- **Re-test:** synthetic Case A gates GREEN.

### D-3. Mock repo's circular import failed at runtime (synthetic, Case A)
- **Symptom:** `unittest discover` failed with `ImportError: cannot
  import name 'sync_all' from partially initialized module` — the
  mock's `from ... import name` cycle is unimportable, so the doc's
  claim "gates GREEN" could not have held for that mock shape.
- **Cause:** `from X import name` during partial initialisation.
- **Fix:** mock uses plain `import backend.routes.api as ...` for the
  cycle (statically detectable, runtime-safe). The skill itself needed
  no change; the harness now reflects reality.
- **Re-test:** synthetic Case A passes end to end.

### D-4. YAML subset parser broke on nested lists (`except:`) (real)
- **Symptom:** `collect_metrics.py` crashed on the iCloudSpace config:
  `AttributeError: 'str' object has no attribute 'get'` in
  `check_layer_rules` — `layer_rules` contained a bare string.
- **Cause:** a `key:` with an empty value inside a list item
  (`except:`) stored `""`, and the following `- ...` items were then
  appended to the top-level `layer_rules` list instead of the nested
  `except` list.
- **Fix:** rewrote `load_simple_config` as a small state machine with
  explicit `current_key` / `current_list_item` / `nested_key` tracking.
- **Re-test:** iCloudSpace config parses to 4 correct rules; synthetic
  tests still pass.

### D-5. Layer rules missed Go package-directory deps (real)
- **Symptom:** `backend/internal/installationresources/resources.go`
  imports `icloudspace/internal/httpapi` (confirmed in the JSON
  `deps`), but `internal-must-not-import-httpapi` found 0 violations.
- **Cause:** a Go dep is the bare directory `backend/internal/httpapi`,
  which does not match the forbid glob
  `backend/internal/httpapi/**` (the pattern requires a trailing
  segment).
- **Fix:** `check_layer_rules` also tests `dst + "/"` against the
  forbid pattern. Intra-package imports (file importing its own
  package dir) are still excluded.
- **Re-test:** real baseline now reports 3 violations, including
  `installationresources/resources.go -> backend/internal/httpapi`.

### D-6. Nesting depth was always 0 for Go (real)
- **Symptom:** `backend/internal/intake/pipeline.go` (104 `if`s)
  reported `max_nesting_depth: 0`.
- **Cause:** the doc's pending-flag scanner cleared its "control"
  marker on the first identifier after the keyword, but conditions
  (`if err != nil {`) contain identifiers before the `{`.
- **Fix:** rewrote `control_nesting_depth` as a backward walk: for
  each `{`, scan back over its header (skipping balanced parens /
  brackets) to the keyword that opened it; only control keywords and
  `else` count. Function headers, composite/object literals, struct
  definitions and JSX expression containers do not count.
- **Re-test:** pipeline.go depth 0 → 5, blobstore/store.go 4,
  accounts.tsx 3, repo max 8. Synthetic tests still pass.

### D-7. `import type` created a phantom TS cycle (real)
- **Symptom:** baseline reported 2 cycles; the second
  (`credential-contracts.ts` ↔ `credential-copy.ts`) rested on
  `credential-copy.ts` importing `type { CredentialBundle }` only.
- **Cause:** `import type` is erased by the TS compiler — it is not a
  runtime edge.
- **Fix:** `analyze_js_ts` strips pure `import type` / `export type`
  statements before import extraction (mixed
  `import { type X, valueY }` is kept: the module is imported at
  runtime).
- **Re-test:** real baseline cycles 2 → 1 (the remaining
  `client-state-handoff.ts` ↔ `entry-handoff.ts` cycle uses value
  imports on both sides and is real). Fan-out also corrected
  (accounts.tsx 24 → 21, high_fan_out_count 9 → 8).

### D-8. Health formula saturated: one outlier zeroed complexity (real)
- **Symptom:** baseline `complexity` subscore was 0.0
  (p90_ccn 38, max_ccn 463 → `100 - 90 - 537.6 - 5.6`, clamped).
  Fixing the Top 1 hotspot (463 → ~130) would have moved it by ~0 —
  the ratchet could not see the improvement it exists to reward.
- **Cause:** the doc's linear penalties assume p90 ≤ 8 / max ≤ 15;
  this repo's real distribution (Go p50 CCN 18, p90 39; TSX
  conditional rendering) is far outside that range.
- **Fix:** log-compressed penalties in `score_delta.py`:
  `slope·divisor·log1p(over/divisor)` with the same derivative at zero
  (p90: slope 3.0/divisor 5; max: slope 1.2/divisor 10), so behaviour
  in the calibrated range is unchanged and top-end improvements stay
  visible. Verified the counts are real first: accounts.tsx raw
  `if` = 145, `&&` = 171, `?` = 241 — identical to the stripped
  counts, so this is genuine branch density, not a counting bug.
- **Re-test:** baseline complexity 0.0 → 19.33, health 31.0 → 38.53;
  Cycle 1 (463 → 451) moves health +0.08 as predicted; synthetic
  Case D still reaches TARGET_REACHED with identical numbers
  (76.47 → 92.39).

### D-9. Shallow-sprawl ratchet could not fire on a large repo (real, adversarial B')
- **Symptom:** adding 4 trivial wrapper files to a 343-file repo
  grows file count by 1.2% and shallow ratio by 0.011 — below the
  doc's relative thresholds (20% / 0.05), so the rule could never
  fire at real-repo scale.
- **Cause:** the rule is purely relative.
- **Fix:** added an absolute-count variant in `evaluate_ratchet`:
  `+4` or more new shallow files with `max_ccn` not reduced →
  "Shallow-module sprawl suspected".
- **Re-test:** adversarial B' on the iCloudSpace copy rejected with
  exit 2 (`+4 shallow files, max_ccn unchanged (451 -> 451)`); the
  original relative rule still fires on the small synthetic repo.

### D-10. Assertion count included the word "assertion" in comments (real, adversarial C')
- **Symptom:** a fixture test file with 2 real `t.Errorf` calls
  counted 3 assertions — the comment "assertion-drop ratchet"
  matched `assert\w*`.
- **Cause:** assertions were counted on raw file text.
- **Fix:** count assertions on comment/string-stripped code
  (`strip_c_like` for Go/JS/TS, `#`-comment stripping for Python).
- **Re-test:** fixture now counts 2; dropping one is still rejected
  with `Test assertion drop detected: 2 -> 1`. Synthetic tests pass.

### D-11. `detected_no_tests_warning` was false with zero test files (real)
- **Symptom:** `check_gates` reported `detected_no_tests_warning:
  false` while the metrics showed `total_test_files: 0` — because a
  `go test ./...` command was auto-detected, even though it would
  pass vacuously ("no test files").
- **Fix:** the warning is now also true when the metrics show zero
  test files.
- **Re-test:** real baseline gates now report the warning as true.

## v1.1 — real gates + Cycle 2 on iCloudSpace (2026-12-06)

Go 1.26.11 installed from the official tarball (SHA-256 verified)
to `~/workspace/tools/go1.26/`; `npm install` (247 packages, no
errors) in the copy's `frontend/`; first verified refactor cycle
(Cycle 2, health 38.61 → 38.69). Original repo untouched throughout.

### D-12. Explicit `--config` could be silently dropped (real)
- **Symptom:** phase-2 re-baseline reported `layer_violation_count:
  0` (was 3) with no error, although no code had changed. The call
  used `--config .arch-loop.yaml` from the workdir; the scripts
  resolved relative paths against the *repo* root, where the file
  does not exist, and `load_simple_config` returned `{}` silently —
  dropping all layer rules and thresholds.
- **Cause:** two compounding defaults: repo-relative resolution of
  explicit paths, and silent `{}` on a missing file.
- **Fix:** new `resolve_config_path()` in `collect_metrics.py`,
  used by all three scripts: explicit paths resolve against the
  CWD; a missing explicitly-passed file is a hard error (exit 2,
  `error: config file not found: ...`); with no `--config`, the
  default is `<repo>/.arch-loop.yaml` when present, else built-in
  defaults (and `collect_metrics.py` now records `config_file` in
  its JSON and warns when no config was loaded). `SKILL.md` Phase 0
  documents the rule.
- **Re-test:** re-baseline with the correct config restores 3
  violations; a missing explicit config now exits 2 with no output
  file. New regression Case G in `tests/test_skill.py` (all three
  scripts).

### D-13. The loop's own commits polluted the git hotspot signal (real)
- **Symptom:** after two scaffolding commits in the copy (`arch-loop
  cycle 1`, `chore(copy): npm install`), the phase-2 baseline
  reported `git_commits_analyzed: 3`, `hotspot_mode: "git"` — the
  loop's own activity flipped a 1-commit upstream repo into
  git-mode and gave `accounts.tsx` a `commit_freq` of 1.
- **Cause:** `collect_git_behavior` counted every commit in range,
  including the loop's own.
- **Fix:** commits whose subject contains `arch-loop` are excluded
  from frequency/coupling/total and counted separately as
  `git_loop_commits_excluded` (summary field + warning). After the
  fix the copy reports 2 real commits, 1 excluded, mode structural.
- **Re-test:** new regression Case H (1 real + 3 `arch-loop` commits
  → analyzed 1, excluded 3, mode structural).

### D-14. A vacuous test pass read as a green safety net (real)
- **Symptom:** first real gate run on the copy reported `passed:
  true`, 0 failed, 0 unknown — while the repo had **zero** test
  files. `go test ./...` exits 0 printing `[no test files]` per
  package; the skill's own warning flag existed but `passed` still
  read green.
- **Cause:** `check_gates.py` only failed gates on non-zero exit
  codes or UNKNOWN; a 0-exit test command was `pass` regardless of
  whether any test ran.
- **Fix:** when the metrics show 0 test files (or no test command
  was detected at all), each passing `unit_tests` gate is flipped
  to `status: fail, reason: no_test_files` (a synthetic failing
  gate is appended when no test command exists), so the report
  exits 1. `SKILL.md` Phase 0 now states the exception explicitly:
  `no_test_files` at baseline is not a broken baseline but the
  guard-first trigger — add characterization tests; no
  behaviour-changing refactor until the test gate passes with real
  test files behind it.
- **Re-test:** the same baseline now fails with exit 1 and reason
  `no_test_files`; after Cycle 2 added the first real test file,
  gates pass for real. New regression Case I (vacuous command and
  no-command variants).

### D-15. Per-stack vacuity was invisible (real)
- **Symptom:** after Cycle 2, `go test ./...` still ran zero tests
  while `npm test` ran 8 real ones — but the gate report showed two
  identical `unit_tests: pass` entries, implying both stacks were
  covered.
- **Cause:** vacuity was only tracked repo-wide (`total_test_files`),
  never per command.
- **Fix:** `check_gates.py` now classifies each passing
  `unit_tests` gate with `_is_vacuous_go_test()` (every package
  `[no test files]`, no `ok` line) and annotates it `vacuous: true`
  with an explanatory detail; the report gains a top-level
  `vacuous_test_commands` list. Overall `passed` still requires a
  real test somewhere (D-14's repo-wide rule), so a mixed repo
  passes honestly with the uncovered stack named.
- **Re-test:** Cycle 2 gates list `vacuous_test_commands: ["cd
  backend && go test ./..."]` while `npm test` is `vacuous: false`.
  New regression Case J (unit tests of the classifier).

### Design changes vs the doc (not bugs, recorded deliberately)
- **Go graph is package-level, not file-level.** Go forbids import
  cycles at package level, and file-stem matching creates false edges
  when packages share a stem (`httpapi/accounts.go` vs
  `accounts/service.go`). Imports resolve through `go.mod` module
  paths to package directories; Tarjan runs on the package graph for
  Go and on the file graph for Python/TS/JS. Verified: aliased import
  `upstream "icloudspace/internal/provider/imap"` resolves, and
  package fan-in is attributed to member files.
- **Python `from pkg import sub` resolves to the submodule first,**
  falling back to the package `__init__` only when the submodule does
  not exist (the doc's own test trace showed the double-count bug:
  1 expected violation, 2 found).
- **`check_gates.py` gains `--probe-only` and exit code 2 for
  UNKNOWN.** A gate that cannot run (missing toolchain, or execution
  forbidden) is UNKNOWN, never GREEN. `passed` is false whenever any
  gate is unknown.
- **`collect_metrics.py` reports `hotspot_mode`, `git_history_usable`,
  `warnings`, and `unresolved_imports`.** With < 3 commits the
  hotspot ranking falls back to structural debt and says so
  (iCloudSpace: 1 commit → `hotspot_mode: "structural"`).
- **TS import extraction covers dynamic `import('...')` and
  `require('...')`; `@/` aliases come from `tsconfig.json` paths.**
  iCloudSpace: 0 unresolved imports across 343 files.
- **Refactor matrix gains two rows:** composition-root fan-out hubs
  (do not split wiring to lower fan-out) and long-but-linear
  procedures (`p90_max_fn_loc > 50` with low CCN is not debt).

## v1.2 — render-test guard + Cycle 3 split of AccountDetailPage (2026-12-06)

### D-16. `check_gates` never ran `test:*` npm scripts (real, Cycle 3)
- **Symptom:** after adding 12 vitest render tests under
  `"test:vitest": "vitest run"`, the gates still only ran `npm test`
  (node:test, 8 tests). The render suite was invisible to the gates:
  a green gate report implied 13 tests ran that never did.
- **Cause:** `detect_commands` in `check_gates.py` only looked for a
  `test` script; `test:vitest`, `test:e2e`, etc. were never collected.
- **Fix:** auto-detect every `test:*` script in `package.json` as an
  additional test command (sorted, alongside `npm test`).
- **Re-test:** `tests/test_skill.py` Case K (synthetic package.json with
  `test` + `test:vitest` + `test:e2e` → all three detected); and in
  production, `.arch-state/gates-cycle3.json` now lists
  `cd frontend && npm run test:vitest` PASS (13/13).

### D-17. JS/TS analyzer measured destructured-props components as CCN 1 (real, Cycle 3)
- **Symptom:** after splitting `AccountDetailPage`, the four new
  components reported CCN 1–3 and `max_fn_loc` 1 — e.g. the 47-line
  Apple auth modal, full of ternaries, measured CCN 3. The split
  looked like a bigger win than it was.
- **Cause:** `analyze_js_ts` took the first `{` after the function
  name as the body brace. For `export function Panel({ a, b }: Props)
  { ... }` that brace is the destructured parameter list, so the
  "function span" was just the props object.
- **Fix:** new `_find_js_body_brace`: skip the parameter list by
  paren depth, then take the first `{` at paren depth 0 — except a
  return-type object literal (`): { a: string } {` / `=> {`), which
  is recognised because its matching `}` is followed by another `{`
  or by `=>`. (A first attempt that took the furthest-matching `{`
  was wrong: it stretched nested functions to the end of the enclosing
  function — `accounts.tsx` spuriously measured 411. Replaced before
  any baseline was taken with it.)
- **Re-test:** `tests/test_skill.py` Case L (destructured-props
  component + return-type object literal + nested function → CCN 5,
  max_fn_loc 9); and the pre-split file re-measures exactly as the
  cycle-2 baseline (CCN 451, max_fn_loc 437), while the split files
  now measure plausibly (modal 73, apple-panel 37, imap-panel 17,
  keys-modal 25).
- **Consequence (recorded, not hidden):** the ruler changed mid-cycle,
  so the cycle-2 baseline (old ruler) could not be compared with the
  cycle-3 current (new ruler) — the first comparison rejected the
  cycle on a phantom `hotspot_debt` regression (top10_avg_debt 29.04
  → 35.41 was mostly re-measurement). The baseline was re-collected
  from a worktree at the cycle-2 commit with the fixed analyzer
  (`.arch-state/baseline-cycle2-fixed.json`, health 37.83, p90 CCN
  42) and the cycle scored against that. Rule added to practice, not
  yet to code: **after any analyzer fix, re-collect the baseline on
  the pre-change code before scoring**. The stagnation window also
  mixes deltas measured under two ruler versions (cycle 2's +0.08
  used the old ruler); the stop decision is still sound (both
  < 1.5), but history deltas are not strictly comparable after a
  ruler fix.
