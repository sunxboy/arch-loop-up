---
name: arch-loop-up
description: Measure software architecture health with deterministic metrics and git hotspots, iteratively refactor in an isolated worktree, and stop upon hitting target thresholds or diminishing returns.
---

# Architecture Feedback & Iterative Refactoring Loop

Measure first, refactor one hotspot at a time, and let deterministic
scripts — not claims — decide whether the architecture actually improved.

## Iron Laws (Anti-Gaming & Safety)

1. **No Metric Gaming**: Never split coherent logic into trivial
   pass-through wrappers just to lower cyclomatic complexity. Every new
   abstraction must pass the Deletion Test
   (`references/arch-rubric.md`).
2. **Behavior First**: Never weaken, skip, or delete existing assertions
   to pass gates. For UI/API code, preserve observable outputs, DOM
   structure, and public contracts.
3. **Evidence Over Claims**: Every score improvement and gate pass must
   come from stdout/JSON of `scripts/collect_metrics.py`,
   `scripts/check_gates.py`, and `scripts/score_delta.py`. Never estimate
   complexity or coupling by reading a file.
4. **One Leverage Target Per Cycle**: Refactor exactly one hotspot module
   or boundary defect per iteration. Unrelated cleanups go back in the
   queue.

## Configuration (`.arch-loop.yaml` in the target repo root, else defaults)

```yaml
target_health_score: 85    # stop when health_score >= this AND gates pass
max_iterations: 5
min_delta_per_cycle: 1.5   # stop after 2 consecutive cycles below this
stagnation_window: 2
max_retries_per_cycle: 2
git_history_days: 180
```

Optional overrides: `build_commands` / `test_commands` (skip
auto-detection), `ignore_dirs` / `ignore_globs`, `layer_rules`
(see `templates/arch-config.example.yaml`), `ts_aliases`.

## How the metrics work

`scripts/collect_metrics.py` (Python 3.9+ stdlib only) produces one JSON
with `summary`, `hotspot_top10`, `circular_dependencies`,
`layer_violations`, `unresolved_imports`, and per-file records.

- **Complexity**: per-function cyclomatic complexity (Go: `if/for/switch/
  case/select/&&/||`; TS/JS: `if/for/while/switch/case/catch/&&/||/??/
  ?:`, counted on comment/string-stripped code; Python: AST). Nesting
  depth counts only braces opened by a control statement, so struct
  literals and JSX expression containers do not inflate it.
- **Dependencies**: local import graph. Go resolves through `go.mod`
  module paths to **package directories** (Go forbids import cycles at
  package level, so file-level Go cycles would be meaningless); Python
  and TS/JS resolve to files. TS `@/` aliases come from
  `tsconfig.json` `compilerOptions.paths`. Unresolvable relative/aliased
  imports are reported in `unresolved_imports` instead of silently
  dropping edges.
- **Cycles**: Tarjan SCCs — file-level for Python/TS/JS, package-level
  for Go.
- **Hotspots**: `debt = 0.40·norm(CCN) + 0.25·norm(fan_out) +
  0.20·change_coupling + 0.15·norm(LOC)`; priority weights debt by
  normalised commit frequency. **When git history has fewer than 3
  commits, `summary.hotspot_mode` is `"structural"`, every file weights
  1.0, and a warning is emitted** — the ranking is still usable, but it
  is honest about having no evolution signal.
- **Health score** (0–100): complexity 30%, dependency 25%,
  module depth 20%, hotspot debt 15%, safety net 10%. See
  `scripts/score_delta.py` for the exact formula. The complexity
  penalties are log-compressed (`slope·divisor·log1p(over/divisor)`),
  so they match the linear design in the calibrated range
  (p90 ≤ ~15, max ≤ ~30) but a single extreme function cannot zero
  the subscore — and fixing that function still moves the score.
- **Safety net**: test-file LOC ratio plus assertion count. Zero test
  files means `safety_net = 0` and a `no_test_files` warning.

## Execution Loop

### Phase 0: Isolate & Baseline

1. Work in an isolated copy — `git worktree add ../wt-arch-loop -b
   refactor/arch-loop` for a normal repo, or a plain filesystem copy
   when the original must not be touched at all (e.g. read-only
   analysis; never let a worktree registration write into the
   original's `.git` in that case).
2. Read `GLOSSARY.md` and `docs/adr/` if present, so refactoring respects
   domain vocabulary and rejected decisions.
3. Run the baseline:
   ```bash
   python3 <skill>/scripts/collect_metrics.py --repo . --config .arch-loop.yaml --out .arch-state/baseline.json
   python3 <skill>/scripts/check_gates.py --repo . --config .arch-loop.yaml --current .arch-state/baseline.json
   ```
   If the baseline itself is red (failing tests, cycles), stop and
   report the broken baseline instead of refactoring on an unstable
   foundation. Exception: a `unit_tests` gate failing with reason
   `no_test_files` is not a broken baseline — it is the guard-first
   trigger. `go test ./...` and friends exit 0 with zero test files
   (a vacuous pass), so `check_gates.py` deliberately fails that
   gate: the loop must then add characterization tests around the
   Phase 1 target (Phase 2 step 1) and may not do any
   behaviour-changing refactor until the test gate passes with real
   test files behind it. A gate that cannot be executed reports
   `status: "unknown"` — never treat UNKNOWN as GREEN. Use
   `--probe-only` when the environment forbids executing the project's
   own build/test commands; every such gate stays UNKNOWN and the run
   cannot be accepted as verified.

### Phase 1: Triage (Hotspot x Debt)

1. Inspect `hotspot_top10`, `circular_dependencies`, and
   `layer_violations` in `.arch-state/baseline.json`.
2. Exclude files/modules explicitly marked as accepted trade-offs in
   `docs/adr/`.
3. Select the single highest-leverage target and write a concise cycle
   plan in `.arch-state/plan-cycle-N.md`: target module or dependency
   defect; exact files expected to change; target metric expected to
   improve; external behaviours and contracts that must remain
   invariant.

### Phase 2: Guard & Refactor

1. Check test protection around the target module. If coverage is
   missing or weak, write characterization tests first and confirm
   they pass before altering production code.
2. Run a lightweight mutation probe: temporarily invert one key
   conditional branch in the target module, verify tests fail, then
   immediately revert the probe. If tests still pass, strengthen the
   test assertions first.
3. **If no test protection can be established** (no test runner, no
   toolchain, untestable seam), the cycle degrades to one of:
   (a) extract a testable seam (inject the clock, HTTP client, or
   repository interface) as the *only* change, or (b) a diagnostic-only
   report with no production-code change. Never refactor behaviour
   blind on a hot module.
4. Consult `references/refactor-matrix.md` to choose the lowest-risk
   structural refactoring for the identified smell. Prefer
   deterministic mechanical edits (formatter, linter autofix, AST or
   LSP refactor) before freeform edits. Keep changes tightly scoped
   to the Phase 1 plan.

### Phase 3: Multi-Level Verification Gate

1. **Level 1 — Hard Gate**: re-collect and run `check_gates.py`:
   ```bash
   python3 <skill>/scripts/collect_metrics.py --repo . --config .arch-loop.yaml --out .arch-state/current.json
   python3 <skill>/scripts/check_gates.py --repo . --config .arch-loop.yaml --baseline .arch-state/baseline.json --current .arch-state/current.json
   ```
   On failure, attempt targeted fixes up to `max_retries_per_cycle`.
   If still failing, `git reset --hard HEAD` and log the blocked
   target. UNKNOWN gates (missing toolchain, `--probe-only`) block
   acceptance exactly like failures.
2. **Level 2 — Ratchet & Anti-Gaming Gate**: run `score_delta.py`:
   ```bash
   python3 <skill>/scripts/score_delta.py --baseline .arch-state/baseline.json --current .arch-state/current.json --history .arch-state/history.json --config .arch-loop.yaml --iteration N
   ```
   Exit code 2 means RATCHET_REJECTED (new cycle, layer violation,
   assertion drop, shallow-module sprawl, net score regression, or a
   subscore regressing > 5 points). Fix the regression or roll back.
3. **Level 3 — Fresh-Context Review**: spawn an independent subagent
   (or a fresh review pass with no implementation scratchpad) given
   only `git diff`, `references/arch-rubric.md`, and
   `references/anti-rationalization.md`. Reject and revise if it flags
   shallow-module sprawl, contract drift, or weakened assertions.

### Phase 4: Ratchet Commit & Termination Check

1. Append the accepted cycle metrics to `.arch-state/history.json` and
   commit atomically with the score delta in the commit message (e.g.
   `refactor(core): decouple sync scheduler (health 68.4 -> 73.1)`).
2. Promote `.arch-state/current.json` to `.arch-state/baseline.json`.
3. Evaluate `should_stop` from `score_delta.py` and halt if any
   condition holds:
   - `TARGET_REACHED`: `health_score >= target_health_score` and all
     hard gates pass.
   - `DIMINISHING_RETURNS`: last `stagnation_window` consecutive
     accepted cycles each gained less than `min_delta_per_cycle`.
   - `MAX_ITERATIONS`: iteration counter reached `max_iterations`.
   - `BLOCKED`: two consecutive cycles rolled back without a valid
     improvement — hand the checkpoint to a human.
4. Write a concise summary report in `.arch-state/report.md`
   comparing initial baseline vs final state, listing commits made,
   rejected ideas for `docs/adr/`, and remaining hotspots. Otherwise
   loop back to Phase 1.

## Gotchas

- **Shallow clones / brand-new repos**: fewer than 3 commits means
  hotspot frequency is flat; the collector falls back to pure
  structural debt weighting and says so in `summary.hotspot_mode`.
- **Repos without automated tests**: `check_gates.py` flags
  `detected_no_tests_warning: true` and the safety-net subscore is 0.
  Do not skip Phase 2; make Cycle 1 add characterization tests around
  the top hotspot first — or take the degraded seam/diagnostic branch.
- **Missing toolchains**: a build/test command whose binary is absent
  reports `status: "unknown"`, `reason: "toolchain_missing"`, exit
  code 2. It is never GREEN.
- **Repos with several test runners**: `check_gates.py` auto-detects
  every `test:*` npm script (e.g. `test:vitest` next to `test`) and
  runs each as its own gate — a declared suite the gates never run
  is a false green (phase-3 defect D-16).
- **Monorepos with multiple stacks**: specify explicit
  `build_commands` and `test_commands` in `.arch-loop.yaml` so
  `check_gates.py` validates both backend and frontend layers.
- **Go import cycles**: Go enforces acyclic package imports at compile
  time, so `cycle_count` from this skill is structurally 0 for pure-Go
  package graphs. The real Go risks are fan-out hubs (the composition
  root), layer violations, and oversized files — that is what the
  hotspot ranking surfaces.
- **TSX complexity is approximate**: ternaries inside template-literal
  interpolations are counted; `?.` optional chaining and `?:`
  optional property markers are not. Regex literals are recognised
  heuristically; an unrecognised one can hide a `//` comment start.
