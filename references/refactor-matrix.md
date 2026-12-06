# Smell-to-Refactoring Decision Matrix

Select the lowest-risk structural refactoring matching the top hotspot
defect in `baseline.json`. When two rows match, pick the one with the
lower risk; when none matches, write a diagnostic-only cycle plan
instead of improvising a large restructure.

| Detected signal in metrics | Likely architectural smell | Preferred refactoring technique | Risk | Prerequisite |
|---|---|---|---|---|
| `cycle_count > 0` | Circular dependency between modules | Extract shared types/interface module, invert dependency via callback/DI, or introduce a domain event | Medium | Characterization tests on both sides of the cycle |
| `layer_violation_count > 0` | Lower layer importing UI/route, or cross-domain direct DB call | Move shared contract to the domain layer; wrap the external boundary with an Anti-Corruption Layer (ACL) | Medium | Verify import graph with `collect_metrics.py` |
| `cyclomatic_complexity > 15` and `max_nesting_depth > 4` | Deeply nested conditionals / flag-driven branching | Guard clauses (early returns), replace conditionals with a dispatch table or polymorphism | Low | Mutation probe on key branches |
| `loc > 400` and high `fan_in` + `fan_out` | God module mixing I/O, orchestration, and pure rules | Separate pure domain logic (functional core) from I/O adapters (imperative shell) | Medium | Golden master / characterization tests |
| High `change_coupling` (> 0.4) across folders | Shotgun surgery / split cohesive feature by technical layer | Co-locate tightly co-changing files into a vertical feature slice; consolidate duplicated contracts | Medium | Full integration test pass |
| High `shallow_file_ratio` (> 0.15) | Over-fragmented pass-through layers | Inline trivial wrappers; merge tightly coupled shallow modules into one deep module | Low | Deletion Test passes |
| Low `test_to_source_ratio` in a hot module | Untestable tightly coupled side effects | Extract a seam (inject clock, HTTP client, or repository interface) and add unit tests first | Low | None (this IS the prerequisite step) |
| `fan_out >= 10` on a composition-root file (e.g. Go `assembly.go`, DI container) | Wiring hub, not a smell by itself | Do NOT split the hub to lower fan-out; instead check whether the hub also holds business logic — extract only the logic, keep wiring together | Low | Confirm the file holds logic, not just wiring |
| `p90_max_fn_loc > 50` with low `cyclomatic_complexity` | Long straight-line procedure (setup, mapping, schema) | Extract named steps only if each step is independently meaningful; otherwise leave long-but-linear code alone — length without branching is not debt | Low | Deletion Test per extracted step |
