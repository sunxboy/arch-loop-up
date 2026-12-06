# Anti-Rationalization Rules (Red Lines)

When running iterative refactoring, reject these common agent
rationalizations immediately. The ratchet script enforces the
measurable ones; the rest are enforced by the fresh-context reviewer.

| Common rationalization | Why it fails | Mandatory action |
|---|---|---|
| "I extracted 6 small helper files so p90_ccn dropped." | Trades local complexity for cross-file cognitive load (Goodhart's Law). | Merge back into a cohesive deep module unless each file passes the Deletion Test. |
| "The old test was brittle after my refactor, so I removed one assertion." | Silently weakens the safety net and hides regressions. | Restore the assertion or prove with contract evidence why behaviour intentionally changed, and keep total assertions non-decreasing. |
| "Tests aren't set up in this repo, so I skipped Phase 2 guards and refactored directly." | Blind refactoring on hot code causes silent breakage. | Add at least minimal characterization tests or smoke verification for the target module first — or take the degraded seam/diagnostic branch and change no production behaviour. |
| "While editing Module A, I also cleaned up Modules B and C." | Violates One Leverage Target Per Cycle and muddies rollback attribution. | Revert unrelated changes in B and C; queue them for later cycles if they rank at the top. |
| "The score went up by 0.2 points, let's keep running 5 more cycles." | Causes low-value churn and token waste. | Obey `min_delta_per_cycle` and `stagnation_window` circuit breakers. |
| "Static metrics look fine to me by reading the file." | LLM estimation drifts and hallucinates counts. | Always cite exact JSON fields from `collect_metrics.py` and `score_delta.py`. |
| "The build gate is UNKNOWN because the toolchain is missing, so I'll treat it as passing." | UNKNOWN is not GREEN; an unverified refactor is an unaccepted refactor. | Leave the cycle unaccepted, record the toolchain gap, and either install the toolchain or downgrade the cycle to diagnostic-only. |
| "This file has no git history, so its hotspot rank doesn't matter." | A shallow history means the ranking fell back to structural debt — the rank is still the best available signal, and the fallback is recorded in `summary.hotspot_mode`. | Use the structural ranking, and say so in the cycle plan. |
