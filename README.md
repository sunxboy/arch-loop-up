# arch-loop-up

Measure software architecture health with deterministic metrics and git
hotspots, iteratively refactor in an isolated worktree, and stop upon
hitting target thresholds or diminishing returns.

Rebuilt from the design doc `SOURCE-DOC-EXTRACT.txt` (Google Doc
《架构评估与重构反馈系统设计》, Gemini-generated skill + 6 sandbox
adversarial tests). The code in the doc was flattened by the Google Docs
export (lost indentation/fences), so the scripts here are a clean
re-implementation of the same design, re-validated against the real
project iCloudSpace — see `TEST-REPORT.md` and `CHANGELOG.md`.

## Layout

```text
arch-loop-up/
├── SKILL.md                        # state machine (Phase 0-4), iron laws, circuit breakers
├── README.md                       # this file
├── CHANGELOG.md                    # every real defect found by real runs, with evidence
├── TEST-REPORT.md                  # iCloudSpace baseline + trial-cycle + adversarial results
├── SOURCE-DOC-EXTRACT.txt          # source design doc (reference only)
├── scripts/
│   ├── collect_metrics.py          # multi-language static metrics + dep graph + git hotspots -> JSON
│   ├── check_gates.py              # hard gates (build / tests / no-new-cycles / layer rules)
│   └── score_delta.py              # hotspot-weighted 0-100 health score, ratchet, stop conditions
├── references/
│   ├── arch-rubric.md              # fresh-context judge: deep modules + deletion test
│   ├── refactor-matrix.md          # smell -> refactoring technique + risk
│   └── anti-rationalization.md     # red lines against metric gaming
├── templates/
│   └── arch-config.example.yaml    # thresholds, commands, layer rules
└── tests/
    └── test_skill.py               # synthetic repo harness (doc Cases A-F, re-run locally)
```

## Requirements

Python 3.9+ standard library only. No third-party dependencies.
`git` is used read-only (`git log`) for hotspot mining; the skill never
commits on your behalf except for the explicit Phase 4 ratchet commit.

## Quick start

```bash
# 1. Copy the example config into the target repo and adjust it.
cp templates/arch-config.example.yaml <repo>/.arch-loop.yaml

# 2. Baseline (read-only; writes only the JSON you point it at).
mkdir -p <repo>/.arch-state
python3 scripts/collect_metrics.py --repo <repo> --config <repo>/.arch-loop.yaml \
  --out <repo>/.arch-state/baseline.json
python3 scripts/check_gates.py --repo <repo> --config <repo>/.arch-loop.yaml \
  --current <repo>/.arch-state/baseline.json

# 3. After one refactor cycle, verify the ratchet.
python3 scripts/collect_metrics.py --repo <repo> --config <repo>/.arch-loop.yaml \
  --out <repo>/.arch-state/current.json
python3 scripts/check_gates.py --repo <repo> --config <repo>/.arch-loop.yaml \
  --baseline <repo>/.arch-state/baseline.json --current <repo>/.arch-state/current.json
python3 scripts/score_delta.py --baseline <repo>/.arch-state/baseline.json \
  --current <repo>/.arch-state/current.json --history <repo>/.arch-state/history.json \
  --config <repo>/.arch-loop.yaml --iteration 1
# score_delta exit 0 = accepted, 2 = RATCHET_REJECTED.
# check_gates exit 0 = all pass, 1 = a gate failed, 2 = a gate is UNKNOWN.
```

See `SKILL.md` for the full Phase 0–4 loop. In short: isolate, baseline,
pick the Top 1 hotspot, guard it with tests first (or degrade to a seam /
diagnostic-only cycle when no guard is possible), refactor minimally,
verify with the three scripts, let a fresh-context reviewer check the
diff, then ratchet-commit or roll back.

## Known limits

- **Static only.** No coverage data is collected; the safety-net
  subscore uses test-file LOC ratio + assertion count. Coverage tools
  (`go test -cover`, `c8`, `coverage.py`) are future work.
- **Go import cycles are structurally 0.** Go forbids package import
  cycles at compile time, so the cycle gate is vacuous for pure-Go
  package graphs; fan-out hubs, layer violations and oversized files
  are the real signals there.
- **TSX complexity is approximate.** Ternaries inside template-literal
  interpolations are counted; `?.` and `?:` are not. Regex literals
  are recognised heuristically.
- **Shallow git history (< 3 commits)** disables the commit-frequency
  signal; ranking falls back to pure structural debt and the JSON says
  so (`summary.hotspot_mode == "structural"`).
- **Missing toolchains** make build/test gates UNKNOWN (exit 2), never
  GREEN. Use `--probe-only` when the environment forbids executing the
  project's own build/test commands at all.
- **A test command that exits 0 while running zero tests is not a
  pass.** With 0 test files repo-wide the `unit_tests` gate fails
  with reason `no_test_files` (exit 1) — e.g. `go test ./...`
  printing `[no test files]`. Per-command vacuity is annotated too
  (`vacuous: true`, top-level `vacuous_test_commands`): one stack
  can be uncovered while another runs real tests.
- **Explicit `--config` paths resolve against the CWD and must
  exist** (missing file = hard error, exit 2). With no `--config`,
  `<repo>/.arch-loop.yaml` is used when present. A silently dropped
  config used to report 0 layer violations with no error.
- **The loop's own commits are excluded from the git signal.**
  Commits with `arch-loop` in the subject do not count toward
  `git_commits_analyzed` (reported separately as
  `git_loop_commits_excluded`), so worktree-copy activity can never
  fake a git hotspot signal.
- **No semantic judgement.** Whether a module boundary matches the
  domain, or a name is misleading, is the fresh-context reviewer's job
  (`references/arch-rubric.md`), not the scripts'.
