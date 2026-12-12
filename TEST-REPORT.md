# TEST-REPORT — arch-loop-up v1.1 on iCloudSpace

Date: 2026-12-06. Skill: `~/workspace/skills/arch-loop-up/`
(built from `SOURCE-DOC-EXTRACT.txt`, the Google Doc
《架构评估与重构反馈系统设计》). Target: iCloudSpace v1.6.0
(`~/workspace/analysis/iCloudSpace`, Go 1.26 backend + React 19/TS
frontend). The original repo was **never written to** (`git status`
clean at the end); all trial work happened in the copy at
`~/workspace/analysis/arch-feedback-loop-test/icloudspace-copy/`, and
all metrics JSON lives in
`~/workspace/analysis/arch-feedback-loop-test/.arch-state/`.

Environment limits that shape every result below: 1 git commit,
0 `*_test.go` / 0 test files of any kind, Go toolchain not installed,
frontend `node_modules` missing (no `npm install` was run, per the
task constraints), so no build or test command could be executed —
`check_gates.py` was run with `--probe-only`.

## 1. Baseline (real project, read-only)

Command:

```bash
python3 scripts/collect_metrics.py --repo ~/workspace/analysis/iCloudSpace \
  --config ~/workspace/analysis/arch-feedback-loop-test/.arch-loop.yaml \
  --out ~/workspace/analysis/arch-feedback-loop-test/.arch-state/baseline.json
```

### Health score: 38.53 / 100 (target 85)

| Subscore | Value | Main driver |
|---|---|---|
| complexity (30%) | 19.33 | p90_ccn 38, max_ccn 463 |
| dependency (25%) | 44.13 | 1 cycle, 3 layer violations, 8 high fan-out files |
| module_depth (20%) | 55.12 | shallow_ratio 0.047, p90_max_fn_loc 104.8 |
| hotspot_debt (15%) | 71.15 | top10_avg_debt 28.85 |
| safety_net (10%) | 0.0 | 0 test files, 0 assertions |

### Scale

- 343 source files (232 Go, 109 TS/TSX, 2 Python), 50,868 source LOC
  (Go 41,763; TS/TSX 8,908; Python 197 — code lines only, comments
  and blank lines excluded)
- 0 test files, 0 assertions, test-to-source ratio 0.0
- avg_ccn 19.94, p90_ccn 38, max_ccn 463; 16 oversized files (>400 LOC)
- 16 shallow-candidate files, 8 high fan-out files (≥10)
- git: 1 commit in range → `hotspot_mode: "structural"`,
  `git_history_usable: false`

### Cycles: 1 (real)

- `frontend/src/control/client-state-handoff.ts` ↔
  `frontend/src/control/entry-handoff.ts` — value imports on both
  sides (confirmed by reading the import lines).

A second apparent cycle (`credential-contracts.ts` ↔
`credential-copy.ts`) was a **false positive in the first run** and was
fixed: the back edge was a pure `import type`, erased at compile time
(see CHANGELOG D-7).

### Layer violations: 3

| Rule | From | To |
|---|---|---|
| internal-must-not-import-httpapi | `backend/internal/installationresources/resources.go` | `backend/internal/httpapi` |
| components-must-not-import-features | `frontend/src/components/app-shell.tsx` | `frontend/src/features/alias-archive.ts` |
| components-must-not-import-features | `frontend/src/components/app-shell.tsx` | `frontend/src/features/local-cleanup.tsx` |

The httpapi violation was **missed in the first run** (bare package
directory vs `/**` glob) and fixed (CHANGELOG D-5). No package outside
`application` imports `application`; no `lib/` file imports `features/`.

### Top 10 hotspots (structural debt ranking — no git signal)

| # | Priority | Debt | CCN | MaxFnLOC | LOC | FO | FI | Path |
|---|---|---|---|---|---|---|---|---|
| 1 | 70.52 | 70.52 | 463 | 447 | 590 | 21 | 1 | `frontend/src/features/accounts.tsx` |
| 2 | 35.26 | 35.26 | 46 | 190 | 359 | 26 | 1 | `backend/internal/application/assembly.go` |
| 3 | 25.84 | 25.84 | 130 | 353 | 615 | 4 | 5 | `backend/internal/intake/pipeline.go` |
| 4 | 25.19 | 25.19 | 6 | 16 | 201 | 22 | 16 | `frontend/src/components/ui.tsx` |
| 5 | 24.03 | 24.03 | 83 | 50 | 84 | 16 | 1 | `frontend/src/components/app-shell.tsx` |
| 6 | 22.95 | 22.95 | 14 | 15 | 253 | 18 | 2 | `frontend/src/features/aliases.tsx` |
| 7 | 22.92 | 22.92 | 75 | 97 | 335 | 11 | 1 | `frontend/src/features/activity.tsx` |
| 8 | 21.40 | 21.40 | 1 | 64 | 64 | 21 | 0 | `frontend/src/control/index.ts` |
| 9 | 20.29 | 20.29 | 54 | 167 | 838 | 1 | 10 | `backend/internal/rounds/coordinator.go` |
| 10 | 20.09 | 20.09 | 88 | 253 | 274 | 8 | 1 | `frontend/src/features/security.tsx` |

Notes: #2 `assembly.go` is the composition root — fan-out 26 is
wiring, not a smell (see the new matrix row: do not split the hub).
#4 and #8 are barrel/re-export files; their debt comes from fan-out
alone. #1 is a single 447-line component function
(`AccountDetailPage`, CCN 463) — the genuine Top 1.

### Gates (baseline, `--probe-only`)

Exit code 2 (UNKNOWN, never GREEN): `go build` → UNKNOWN
(`toolchain_missing: go`), `go test` → UNKNOWN (`toolchain_missing:
go`), `npm run build` → UNKNOWN (`probe_only`, not executed).
`no_new_cycles` PASS, `layer_rules` PASS (3 = 3 baseline).
`detected_no_tests_warning: true`, `test_files_in_metrics: 0`.

### Warnings emitted by the collector

- `git_history_too_shallow: only 1 commit(s) ... hotspot ranking
  falls back to pure structural debt`
- `no_test_files: 0 test files found; safety_net subscore is 0 ...`

### Import-resolution verification (task step 3d/3e)

- `unresolved_import_count: 0` across all 343 files.
- Go: module `icloudspace` → `backend` resolved from `go.mod`;
  aliased import `upstream "icloudspace/internal/provider/imap"` in
  `assembly.go` resolves to `backend/internal/provider/imap`;
  package fan-in works (`accounts/*` files: fan_in 7).
- TS: relative imports, lazy `import('./features/accounts')` and
  `@/lib/utils` (via `tsconfig.json` `paths` `@/* → ./src/*`) all
  resolve; `frontend/src/App.tsx` edges verified by hand.
- Complexity counting verified against raw text, not trusted blindly:
  `accounts.tsx` raw `if` = 145, `&&` = 171, `?` = 241 — identical to
  the stripped counts, so CCN 463 is genuine branch density (dense
  single-line style), not a counting bug. Go `pipeline.go`: 104 `if`,
  only 13 of them `if err != nil` — error handling is not the driver.
  Go CCN distribution: p50 18, p90 39, max 130; TS: p50 7, p90 26,
  max 463.

## 2. Trial cycle 1 (copy only, Top 1 hotspot)

Plan: `.arch-state/plan-cycle-1.md`. Target: `accounts.tsx` /
`AccountDetailPage`.

**Guard outcome:** no test protection exists anywhere in the repo and
no toolchain can run, so per SKILL.md Phase 2.3 the cycle degraded to
**extract a testable seam as the only change, no behaviour change**:
`providerInput(action, request_key, current = appleResult)` (a pure
Apple-login input builder closing over `appleForm.code` / `phone`)
was extracted to module scope as
`buildProviderActionInput(action, request_key, current, code, phone)`
with a byte-identical body, and its 2 call sites updated to pass the
values explicitly. No wrapper was left behind (a pass-through would
itself be shallow-module gaming). Diff: 1 file, +17/−12.

**Static verification of the seam:** every identifier in the extracted
body is a parameter, a local, a property key, or the `Error` global;
no closure over component state remains (`appleForm`, `appleResult`,
`applePending`, `account` all clear); `providerInput` has 0 remaining
references; the Deletion Test passes (2 call sites would duplicate
the dispatch if it were inlined back).

**Measured effect** (`current-cycle1.json` vs `baseline.json`):

- accounts.tsx: max_fn_ccn 463 → 451, max_fn_loc 447 → 437
- health 38.53 → **38.61 (+0.08)**, complexity 19.33 → 19.65,
  hotspot_debt 71.15 → 71.04
- `score_delta.py`: **accepted** (exit 0, no ratchet failures),
  `stop_reason: CONTINUE`
- `check_gates.py --probe-only`: exit 2 — 3 gates UNKNOWN, 0 failed

**Cycle verdict: NOT accepted as a verified refactor.** The ratchet
accepts the metric movement, but the hard gates are UNKNOWN, so Iron
Law 3 ("Evidence Over Claims") blocks acceptance. The copy keeps the
change as a diagnostic-only seam; the unblock condition is a Go 1.26
toolchain + `npm install` in the copy, then re-running the gates for
real. The honest, useful result: extracting one 12-branch helper from
a 463-branch component moves health by +0.08 — the skill correctly
reports that the real fix (splitting `AccountDetailPage`) is a large,
currently unverifiable change, not a quick win.

## 3. Adversarial retest (copy, doc Cases B/C/E adapted)

All run against the post-Cycle-1 state; fixtures were removed
afterwards (`git status` in the copy shows only `accounts.tsx`).

- **B' — shallow-module sprawl:** added 4 trivial Go wrapper files
  (`backend/internal/syncengine/wrap_0..3.go`, one exported
  pass-through each). `score_delta.py` **rejected, exit 2**:
  `Shallow-module sprawl suspected: +4 shallow files, max_ccn
  unchanged (451 -> 451)` + `Net health score regressed: 38.61 ->
  38.38 (-0.23)`. (The doc's relative rule alone could not fire at
  343-file scale — see CHANGELOG D-9.)
- **C' — assertion drop:** added a static-only characterization
  fixture (`syncengine/characterization_test.go`, 2 `t.Errorf`
  assertions; never executed — no Go toolchain, recorded as such),
  baselined it (assertions 2), removed one assertion.
  `score_delta.py` **rejected, exit 2**: `Test assertion drop
  detected: 2 -> 1` (+ net regression −0.01).
- **E' — diminishing returns:** history with a 0.4 delta + identical
  files → `should_stop: true`, `stop_reason: DIMINISHING_RETURNS`.

## 4. Synthetic harness (regression suite)

`python3 tests/test_skill.py` — all 10 cases pass on the final
scripts: A (cycles=1, violations=1, Top 1 `backend/domain/sync.py`,
gates GREEN, `hotspot_mode: structural`), B (shallow sprawl, RC=2),
C (assertion drop, RC=2), D (legit refactor 76.47 → 92.39,
TARGET_REACHED), E (DIMINISHING_RETURNS), F (glob_match top-level
and nested), G (missing explicit `--config` → RC=2, phase 2),
H (loop's own commits excluded from git signal, phase 2),
I (vacuous test pass fails the gate, phase 2),
J (per-command vacuity classification, phase 2).

## 5. Skill defects fixed by this run

11 defects, all with evidence and re-tests — see `CHANGELOG.md`:
D-1 glob_match, D-2 env-prefixed commands, D-3 mock circular import,
D-4 nested-list YAML parsing, D-5 Go package-dir layer rules, D-6
nesting depth always 0 for Go, D-7 `import type` phantom cycle, D-8
health-formula saturation (log-compressed penalties), D-9
shallow-sprawl rule at large-repo scale, D-10 assertion counting in
comments, D-11 no-tests warning with zero test files. Phase 2 added
4 more (see §7 and `CHANGELOG.md` v1.1): D-12 silent config loss,
D-13 loop commits polluting the git signal, D-14 vacuous test pass,
D-15 per-command vacuity. Plus deliberate
design changes: Go package-level graph, Python submodule-first
resolution, `--probe-only` + UNKNOWN exit code 2, `hotspot_mode` /
`unresolved_imports` reporting, dynamic TS imports + `@/` aliases,
two new refactor-matrix rows.

## 6. Remaining limits (not fixed)

1. **No test protection is possible in this environment.** Zero tests
   + zero toolchains means no behaviour-changing refactor cycle can
   ever be accepted here; the skill degrades correctly, but the loop
   cannot close until Go 1.26 + `npm install` exist.
2. **No coverage data.** The safety-net subscore uses test LOC ratio
   + assertion count only; a repo could have many weak tests and
   score well. Coverage adapters (`go test -cover`, `c8`) are future
   work.
3. **TSX complexity is approximate.** Ternaries inside template
   literals are counted; `?.` / `?:` are not; regex literals are
   recognised heuristically.
4. **Health 38.53 is far from the 85 target**, and the honest path
   there is long: the top driver is branch density (Go p90 CCN 39,
   TSX p90 26), which only falls with real component/function splits
   guarded by tests that do not exist yet.
5. **Hotspot ranking has no evolution signal** (1 commit). The
   structural fallback is honest but cannot tell "often changed" from
   "large and complex".
## 6. Remaining limits (not fixed)

1. ~~**No test protection is possible in this environment.**~~
   **Resolved in phase 2** (see §7): Go 1.26.11 + `npm install` in the
   copy made real gates runnable, and Cycle 2 is the first verified
   refactor. What remains: the **Go backend still has 0 test files** —
   `go test ./...` still runs zero tests (now explicitly annotated
   `vacuous: true` per command); any future Go-side refactor needs
   Go characterization tests first.
2. **No coverage data.** The safety-net subscore uses test LOC ratio
   + assertion count only; a repo could have many weak tests and
   score well. Coverage adapters (`go test -cover`, `c8`) are future
   work.
3. **TSX complexity is approximate.** Ternaries inside template
   literals are counted; `?.` / `?:` are not; regex literals are
   recognised heuristically.
4. **Health 38.69 is far from the 85 target**, and the honest path
   there is long: the top driver is branch density (Go p90 CCN 39,
   TSX p90 26), which only falls with real component/function splits
   guarded by tests. The loop itself stopped on DIMINISHING_RETURNS
   after Cycle 2 (two consecutive +0.08 deltas < 1.5): seam-level
   extractions are exhausted as a lever; the next lever is splitting
   `AccountDetailPage` itself, which needs render-level
   characterization (vitest/jsdom) first — a new, larger cycle, not
   another micro-extraction.
5. **Hotspot ranking has no evolution signal** (1 upstream commit).
   The structural fallback is honest but cannot tell "often changed"
   from "large and complex". The loop's own commits are now excluded
   from the signal (D-13), so the copy's history can no longer fake
   a git signal either.
6. **The ratchet's new absolute shallow rule (≥4 files) is a
   heuristic.** A legitimate one-cycle extraction of 4+ tiny helpers
   would be flagged; the Level-3 fresh-context review is the escape
   hatch, and it is a human/subagent judgement, not a script.

## 7. Phase 2: real gates + Cycle 2 (2026-12-06) — the loop closes

Environment (copy only, `~/workspace/analysis/arch-feedback-loop-test/icloudspace-copy/`):

- **Go 1.26.11** installed from the official tarball to
  `~/workspace/tools/go1.26/` (SHA-256 verified against go.dev,
  `9849f4e0…710ec`); `go version go1.26.11 linux/amd64`.
  `go.mod` requires go 1.26.10, so 1.26.11 satisfies it. The
  original repo was never touched; Go runs only with the copy on
  `PATH`.
- **`npm install` in the copy's `frontend/`**: 247 packages, ~1 min,
  no errors (one background attempt stalled on a runtime confirmation
  prompt; re-ran foreground with `CI=true --no-audit --no-fund`).
  `package-lock.json` changed (2 insertions, 68 deletions) and was
  committed separately as copy scaffolding; `node_modules/` is
  git-ignored.
- **Phase-2 baseline** (`.arch-state/baseline-phase2.json`, collected
  after Cycle 1 was committed in the copy): health **38.61** (up from
  38.53 — Cycle 1's seam), subscores complexity 19.65, dependency
  44.13, module_depth 55.12, hotspot_debt 71.04, safety_net 0.0.
  Violations back to 3, cycles 1, Top 1 still `accounts.tsx`
  (CCN 451). The first phase-2 collection run reported 0 violations
  — that was D-12, not a code change (see below).

### 7.1 Real gates (no longer `--probe-only`)

`.arch-state/gates-phase2.json` (before the D-14 fix) and
`.arch-state/gates-phase2-fixed.json` (after):

| Gate | Command | Result |
|---|---|---|
| build | `cd backend && go build ./...` | PASS (first run 2m25s, mostly module downloads; warm runs ~28s) |
| build | `cd frontend && npm run build` (`tsc -b && vite build`) | PASS |
| unit_tests | `cd backend && go test ./...` | exit 0, **vacuous**: every package `[no test files]` |
| unit_tests | `cd frontend && npm test` | no test script existed → not detected |
| no_new_cycles | 1 ≤ 1 | PASS |
| layer_rules | 3 ≤ 3 | PASS |

Before the D-14 fix the report said `passed: true` with zero test
files anywhere — a green safety net that did not exist. After the
fix, the same baseline fails with exit 1 (`unit_tests`,
`reason: no_test_files`), which is the correct guard-first trigger:
the loop must add characterization tests before any
behaviour-changing refactor. `go vet` is **not** run by the gates
(only build + test); noted as a possible future gate, not added
here to avoid changing the gate contract mid-cycle.

### 7.2 Cycle 2 — plan, guard, refactor, verification

Plan: `.arch-state/plan-cycle-2.md`. Target: `accounts.tsx`
(CCN 451, max_fn_loc 437, 590 LOC). Files changed in the copy only:

- NEW `frontend/src/features/account-provider-input.ts` — the pure
  `buildProviderActionInput` moved verbatim out of the file.
- NEW `frontend/src/features/account-provider-input.test.ts` — 8
  characterization tests (`node:test`, Node 24 type stripping, zero
  new dependencies), covering all return paths and all 3 throw
  branches, including the characterized gap that
  `verify_security_key` / `restore_session` / `clear_authentication`
  throw (no assertion input path exists for them today).
- EDIT `frontend/src/features/accounts.tsx` — import the builder,
  delete the local copy, drop the now-unused `ProviderActionInput`
  type import. Both call sites unchanged.
- EDIT `frontend/package.json` — add `"test": "node --test
  src/features/account-provider-input.test.ts"` so `check_gates.py`
  auto-detects a real frontend test command.

Guard-first evidence (before the refactor edit): tests **8/8 PASS**;
mutation probe (removed `.trim()` in the `verify_device_code`
branch) **failed the tests** as required, then the probe was
reverted byte-identically.

Verification (`.arch-state/gates-cycle2.json`,
`.arch-state/current-cycle2.json`):

- Gates **exit 0, `passed: true`**: go build PASS, `npm run build`
  PASS, `npm test` 8/8 PASS (real), `go test` PASS but annotated
  `vacuous: true` (`vacuous_test_commands: ["cd backend && go test
  ./..."]`), no new cycles, no new layer violations.
- `score_delta.py` (baseline 38.61 → current 38.69): **delta +0.08,
  accepted, no ratchet failures**; safety_net 0.0 → 0.72 (first real
  test file, 10 assertions); complexity 19.65 → 19.66, dependency
  44.13 → 44.14, module_depth 55.12 → 55.20.
- **Honest caveat:** `accounts.tsx` headline CCN is unchanged
  (451 → 451). The 451 belongs to `AccountDetailPage` itself, not
  to the moved builder (~13), so moving the seam cannot move the
  file's max CCN. This cycle's value is testability, not CCN
  reduction.
- Level 3 fresh-context blind review (independent subagent, diff
  only, `references/arch-rubric.md` + `anti-rationalization.md`):
  **ACCEPT** — not a shallow module (real decision logic, 2 call
  sites, deletion test passes), behaviour moved verbatim (branch
  order, return shapes, all 3 error messages identical), tests
  characterize the original behaviour including throw branches,
  scope limited to the one target. (The reviewer did not execute
  the tests by instruction; execution evidence above closes that
  gap.)
- Committed in the copy as `42bfd39` ("arch-loop cycle 2: …");
  baseline updated to `.arch-state/baseline-cycle2.json`
  (health 38.69); history in `.arch-state/history.json` now records
  both cycles (Cycle 1 marked `accepted: false, verified: false`).

### 7.3 Termination: DIMINISHING_RETURNS (honest stop, not target)

Re-scoring the new baseline against itself with the real history
(`[+0.08, +0.08]`, both < `min_delta_per_cycle` 1.5) returns
`should_stop: true`, `stop_reason: DIMINISHING_RETURNS`. The loop
stops **without** reaching 85 — correctly: two consecutive seam
extractions each moved the score by 0.08, and further micro-cycles
would burn budget for nothing. The next lever is a genuinely larger
one (splitting `AccountDetailPage`, 437 LOC / CCN 451, behind
render-level tests), which is a new cycle design, not a continuation
of this one. The loop is closed in the sense the skill promises:
every accepted change is verified by real gates + ratchet + blind
review, and the loop stops by rule instead of oscillating.

### 7.4 Defects fixed in phase 2

D-12, D-13, D-14, D-15 — see `CHANGELOG.md` v1.1. In one line each:
config files could be silently dropped (0 violations reported with
no error); the loop's own commits could flip a shallow repo into
`hotspot_mode: git`; a vacuous `go test` pass read as a green safety
net; and per-stack vacuity (`go test` empty while `npm test` runs
real tests) was invisible. All four have regression cases G–J in
`tests/test_skill.py` (now 10/10 passing).

## 8. Phase 3 — Cycle 3: split AccountDetailPage behind render tests (2026-12-06)

### 8.1 Render-test guard first

vitest 3.2.7 + jsdom 26.1.0 + @testing-library/react 16.3.3 +
@testing-library/jest-dom 6.9.1, installed only in the copy frontend
(93 new packages, 1 deprecation warning, no peer conflicts).
`vitest.config.ts` (`environment: jsdom`, `include: src/**/*.test.tsx`,
`@` alias mirrors `vite.config.ts`); `src/test/setup.ts` adds a
`ResizeObserver` stub (jsdom lacks it — first found by the diagnostic
modal test, not assumed). `package.json` gains `"test:vitest":
"vitest run"`; the existing `"test"` (node:test, 8 tests) is untouched.

`src/features/account-detail.test.tsx` — 12 render characterization
tests, all green on the **unmodified** code first (12/12):
loading state, load error + retry, iCloud IMAP + authenticated Apple
panels, custom-account generate panel, last-sync hint + full
diagnostic modal, Apple login modal open, empty-password Apple submit
rejected (no `login` call), `synchronization.wake` on sync-mail click,
disable confirm modal → `patch(enabled: false)`, add-alias modal
rejects an invalid address (no `create` call), pending-keys modal
lists one delivery, source-secret reveal (`accounts.reveal` called).
Mock strategy (from the dependency analysis): module-mock
`../lib/control` (its context is not exported), mock `AliasList` and
`LocalCleanupDialog` (both pull in their own control usage); everything
else renders for real, including `model.ts`, `recovery.ts`,
`useResource`, `AccountRecoveryStore` over real jsdom `localStorage`
(fake `basePath` must satisfy `/…/api/control/v1`; fake IDs must be
numeric strings or `decodeIdentifier` throws — both found by failing
tests, not by reading).

Mutation probe: inverting `mailboxType === 'custom'` in the copy
failed **5/12** tests, then reverted clean (`git diff` empty).

### 8.2 The split (Cycle 3, single target: AccountDetailPage)

`frontend/src/features/accounts.tsx` 590 → 502 lines; `AccountDetailPage`
CCN **451 → 307**, max function LOC 437 → 355. Four new components in
`src/features/accounts/` (pure JSX moves + state hoisting; all handlers,
`run()` locking, recovery store and `alive()` guards stay in the parent):

| Component | CCN | Max fn LOC | Contents |
|---|---|---|---|
| `imap-panel.tsx` (+ `SyncState`, still used by `AccountsPage`) | 17 | 18 | IMAP panel, source-secret + sync-diagnostic modals; owns `errorOpen` |
| `apple-panel.tsx` | 37 | 33 | Apple session + auto-create section, custom generate panel as else branch; owns `autoStatus` / `creationAttemptLabels` |
| `apple-auth-modal.tsx` | 73 | 87 | Apple login/verification modal; owns the step-panel focus ref/effect; 25 props (see blind review note) |
| `pending-keys-modal.tsx` | 25 | 46 | Credential-claim modal with ack gating |

`Recovery` became `export type` (additive; type-only import, erased at
compile). No behaviour or DOM change: the blind reviewer verified the
moved JSX byte-identical modulo renames (see §8.4).

### 8.3 Gates and score (same-ruler baseline)

A ruler fix mid-cycle (D-17) forced a re-baseline: the cycle-2 baseline
was collected with the buggy analyzer, so a fresh baseline was collected
from a worktree at the cycle-2 commit (`42bfd39`) with the fixed
analyzer — `.arch-state/baseline-cycle2-fixed.json` (health **37.83**,
not 38.69; p90 CCN 38 → 42 because previously undercounted components
now measure correctly). Comparing against the old baseline would have
rejected the cycle on a phantom `hotspot_debt` regression (top10_avg_debt
29.04 → 35.41 was mostly re-measurement, not the split).

| | Health | complexity | dependency | module_depth | hotspot_debt | safety_net |
|---|---|---|---|---|---|---|
| Fixed baseline (pre-split) | 37.83 | 18.04 | 44.14 | 55.26 | 68.38 | 0.72 |
| Current (split) | 39.16 | 22.80 | 44.17 | 56.36 | 64.59 | 3.20 |
| Delta | **+1.33** | +4.76 | +0.03 | +1.10 | −3.79 | +2.48 |

`score_delta.py` (iteration 3): **accepted, no ratchet failures**;
test files 1 → 4, assertions 10 → 55; cycles still 1, layer violations
still 3. Real gates (`check_gates.py`, exit 0, `.arch-state/gates-cycle3.json`):
`go build` PASS, `npm run build` PASS, `go test` PASS-but-vacuous
(annotated), `npm test` PASS (8/8), **`npm run test:vitest` PASS (13/13,
now gated thanks to D-16)**, no-new-cycles PASS, layer-rules PASS.

Termination: `should_stop: true`, `stop_reason: DIMINISHING_RETURNS` —
the last two accepted deltas (+0.08 cycle 2, +1.33 cycle 3) are both
below `min_delta_per_cycle` 1.5. Caveat: the stagnation window mixes
deltas measured under two analyzer versions (cycle 2's +0.08 used the
old ruler); the stop is still sound because both are < 1.5, but after
any ruler fix, history deltas are not strictly comparable — recorded
here, not papered over.

### 8.4 Blind review: ACCEPT

Fresh-context subagent, diff-only, against `references/arch-rubric.md`
and `references/anti-rationalization.md`: **ACCEPT**. Props verified
one-by-one (16 parent callbacks), moved JSX byte-identical modulo
renames, deletion test PASS for all four components, 3 sampled tests
traced to source, no assertion tampering (`account-provider-input.test.ts`,
`model.ts`, `recovery.ts` untouched), no unrelated changes
(`package-lock.json` only additions, no version changes). Three MINOR
notes, non-blocking: `AppleAuthModal` has 25 props (shallow-module
smell — next split should group `appleForm`/`phone`/`factor` state
instead of adding props); all four components have a single caller
(deletion test passes on the "removal makes the caller worse" reading);
`smoke.test.tsx` (13 lines) is an undeclared extra file from the
vitest scaffolding step.

Committed in the copy as `e08042e` ("arch-loop cycle 3: …"); baseline
updated to `.arch-state/baseline-cycle3.json` (health 39.16); history
records all three cycles. Original repo untouched (`git status` clean).

### 8.5 Defects fixed in phase 3

D-16, D-17 — see `CHANGELOG.md` v1.2. In one line each: `check_gates`
never ran `test:*` npm scripts, so the 13 render tests were invisible
to the gates; and the JS/TS complexity analyzer measured any component
with destructured props as CCN 1–3 because it took the parameter list's
`{` for the function body. Both have regression cases K–L in
`tests/test_skill.py` (now 12/12 passing).

## 9. Cycle 4 closure — DetailBanners split (paused 2026-12-06, closed 2026-12-12)

Cycle 4 split the banner area of `AccountDetailPage` into a
`DetailBanners` component in the iCloudSpace test copy
(`accounts.tsx` +6/−3, 5 new banner characterization tests,
vitest 18/18, health 39.16 → 39.37, max CCN 307 → 291). It was
paused mid-flight for the arch-feedback-loop → arch-loop-up rename
(CHANGELOG v1.3) before blind review, commit, and docs.

Closure, in order:

- **Mutation probe verified 2026-12-07** (evidence:
  `~/workspace/analysis/arch-feedback-loop-test/.arch-state/mutation-probe-cycle4.json`):
  inverting the retained-recovery banner condition in
  `detail-banners.tsx` (`recoveries.length > 0` → `=== 0`) turned
  exactly the two retained-recovery banner tests red (2 failed /
  15 passed); file restored with a clean diff and the full frontend
  suite re-ran 18/18. The 5 banner tests genuinely guard the
  extracted behaviour.
- **Blind review and commit 2026-12-12 JST**, closed out at the start
  of icloudspace-eval-loop Cycle 5 rather than as a standalone
  arch-loop-up cycle: round 1 REJECT (13-field shallow interface,
  type upward import, missing branch tests), remediation, round 2
  APPROVE. Committed separately in the copy as `14ab93d`, not
  pushed; the original repo was never touched.

Cycle 4 is closed; nothing from it remains awaiting go-ahead.
Subsequent iCloudSpace improvement continued under
icloudspace-eval-loop, which extends this skill.
