#!/usr/bin/env python3
"""Hotspot-weighted architecture health scorer, ratchet guard, and
stop-condition evaluator.

Health score (0-100), weights from the design doc:
  complexity    30%  p90/max cyclomatic complexity, oversized files
  dependency    25%  cycles, layer violations, high fan-out share
  module_depth  20%  shallow-file ratio, p90 max function LOC
  hotspot_debt  15%  average debt of the top-10 hotspots
  safety_net    10%  test-to-source LOC ratio, assertion count

Ratchet: a cycle is accepted only if no regression rule fires.
Exit codes: 0 = accepted, 2 = RATCHET_REJECTED.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collect_metrics import load_simple_config, resolve_config_path  # noqa: E402


def clamp(val: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, val))


def _log_penalty(over: float, slope: float, divisor: float) -> float:
    """Penalty that behaves like the linear ``slope * over`` near zero
    but compresses logarithmically for large overshoots.

    The doc's linear formula lets a single extreme function (e.g. one
    463-branch TSX component) zero the whole complexity subscore, and
    then fixing that very hotspot moves the score by ~0 -- the ratchet
    cannot see the improvement it is supposed to reward. With
    ``slope * divisor * log1p(over / divisor)`` the derivative at zero
    is exactly ``slope`` (same behaviour in the calibrated range:
    p90 <= ~15, max <= ~30), while large values saturate gently, so
    top-end improvements stay visible.
    """
    if over <= 0:
        return 0.0
    return slope * divisor * math.log1p(over / divisor)


def compute_health_score(metrics: dict[str, Any]) -> dict[str, Any]:
    s = metrics.get("summary", {})
    n_src = max(1, int(s.get("total_source_files", 1)))

    # 1. Complexity Health (30%)
    p90_ccn = float(s.get("p90_ccn", 0.0))
    max_ccn = float(s.get("max_ccn", 0.0))
    oversized_ratio = float(s.get("oversized_file_ratio", 0.0))
    complexity_score = clamp(
        100.0
        - _log_penalty(max(0.0, p90_ccn - 8.0), 3.0, 5.0)
        - _log_penalty(max(0.0, max_ccn - 15.0), 1.2, 10.0)
        - oversized_ratio * 120.0
    )

    # 2. Dependency & Cycle Health (25%)
    cycles = int(s.get("cycle_count", 0))
    layer_violations = int(s.get("layer_violation_count", 0))
    high_fo_ratio = int(s.get("high_fan_out_count", 0)) / n_src
    dependency_score = clamp(
        100.0 - cycles * 18.0 - layer_violations * 12.0 - high_fo_ratio * 80.0
    )

    # 3. Module Depth & Cohesion Health (20%)
    shallow_ratio = float(s.get("shallow_file_ratio", 0.0))
    p90_fn_loc = float(s.get("p90_max_fn_loc", 0.0))
    depth_score = clamp(
        100.0 - shallow_ratio * 140.0 - max(0.0, p90_fn_loc - 50.0) * 0.7
    )

    # 4. Hotspot Debt Health (15%)
    top10_debt = float(s.get("top10_avg_debt", 0.0))
    hotspot_score = clamp(100.0 - top10_debt)

    # 5. Safety Net Health (10%)
    test_ratio = float(s.get("test_to_source_ratio", 0.0))
    assertions = int(s.get("total_assertions", 0))
    ratio_part = min(1.0, test_ratio / 0.5) * 70.0
    assert_part = min(1.0, assertions / max(5.0, n_src * 2.0)) * 30.0
    safety_score = clamp(ratio_part + assert_part)

    total = round(
        0.30 * complexity_score
        + 0.25 * dependency_score
        + 0.20 * depth_score
        + 0.15 * hotspot_score
        + 0.10 * safety_score,
        2,
    )

    return {
        "health_score": total,
        "subscores": {
            "complexity": round(complexity_score, 2),
            "dependency": round(dependency_score, 2),
            "module_depth": round(depth_score, 2),
            "hotspot_debt": round(hotspot_score, 2),
            "safety_net": round(safety_score, 2),
        },
    }


def evaluate_ratchet(
    base_m: dict[str, Any], cur_m: dict[str, Any],
    base_s: dict[str, Any], cur_s: dict[str, Any],
) -> list[str]:
    reasons: list[str] = []
    bs = base_m.get("summary", {})
    cs = cur_m.get("summary", {})

    if cs.get("cycle_count", 0) > bs.get("cycle_count", 0):
        reasons.append(
            f"Cycle regression: {bs.get('cycle_count')} -> {cs.get('cycle_count')}"
        )

    if cs.get("layer_violation_count", 0) > bs.get("layer_violation_count", 0):
        reasons.append(
            "Layer violation regression: "
            f"{bs.get('layer_violation_count')} -> {cs.get('layer_violation_count')}"
        )

    if cs.get("total_assertions", 0) < bs.get("total_assertions", 0):
        reasons.append(
            "Test assertion drop detected: "
            f"{bs.get('total_assertions')} -> {cs.get('total_assertions')}"
        )

    b_files = max(1, int(bs.get("total_source_files", 1)))
    c_files = int(cs.get("total_source_files", 1))
    b_shallow = float(bs.get("shallow_file_ratio", 0.0))
    c_shallow = float(cs.get("shallow_file_ratio", 0.0))
    if (c_files - b_files) / b_files > 0.20 and (c_shallow - b_shallow) > 0.05:
        reasons.append(
            f"Shallow-module sprawl suspected: files {b_files}->{c_files}, "
            f"shallow_ratio {b_shallow:.2f}->{c_shallow:.2f}"
        )
    # Absolute-count variant: on a large repo, a handful of new wrapper
    # files barely moves the ratio above, so the relative rule above
    # cannot fire. Four or more new shallow files with no reduction in
    # the worst complexity is the same gaming pattern at any scale.
    b_shallow_n = int(bs.get("shallow_file_count", 0))
    c_shallow_n = int(cs.get("shallow_file_count", 0))
    b_max_ccn = float(bs.get("max_ccn", 0.0))
    c_max_ccn = float(cs.get("max_ccn", 0.0))
    if (c_shallow_n - b_shallow_n) >= 4 and c_max_ccn >= b_max_ccn:
        reasons.append(
            f"Shallow-module sprawl suspected: +{c_shallow_n - b_shallow_n} "
            f"shallow files, max_ccn unchanged ({b_max_ccn:g} -> {c_max_ccn:g})"
        )

    delta = round(cur_s["health_score"] - base_s["health_score"], 2)
    if delta < 0.0:
        reasons.append(
            f"Net health score regressed: {base_s['health_score']} -> "
            f"{cur_s['health_score']} ({delta})"
        )

    for key, b_val in base_s.get("subscores", {}).items():
        c_val = cur_s.get("subscores", {}).get(key)
        if c_val is not None and c_val - b_val < -5.0:
            reasons.append(
                f"Secondary subscore '{key}' regressed severely: "
                f"{b_val} -> {c_val}"
            )

    return reasons


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Score architecture health delta and enforce the ratchet."
    )
    parser.add_argument("--baseline", required=True, help="Baseline metrics JSON")
    parser.add_argument("--current", required=True, help="Current metrics JSON")
    parser.add_argument("--history", default="",
                        help="Optional history JSON (list of past cycles)")
    parser.add_argument(
        "--config", default=None,
        help="Config YAML/JSON path. Explicit relative paths resolve "
             "against the CWD and must exist (missing file is a hard "
             "error). When omitted, ./.arch-loop.yaml is used if present, "
             "else built-in defaults.",
    )
    parser.add_argument("--iteration", type=int, default=1,
                        help="Current iteration number")
    args = parser.parse_args()

    cfg_path = resolve_config_path(args.config, None)
    if args.config and (cfg_path is None or not cfg_path.exists()):
        print(
            f"error: config file not found: {args.config} "
            f"(resolved to {cfg_path}); refusing to run with silently "
            "empty defaults",
            file=sys.stderr,
        )
        return 2
    cfg = load_simple_config(cfg_path) if cfg_path else {}
    target_score = float(cfg.get("target_health_score", 85.0))
    max_iterations = int(cfg.get("max_iterations", 5))
    min_delta = float(cfg.get("min_delta_per_cycle", 1.5))
    stagnation_window = int(cfg.get("stagnation_window", 2))

    base_m = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
    cur_m = json.loads(Path(args.current).read_text(encoding="utf-8"))
    base_s = compute_health_score(base_m)
    cur_s = compute_health_score(cur_m)
    delta = round(cur_s["health_score"] - base_s["health_score"], 2)

    ratchet_failures = evaluate_ratchet(base_m, cur_m, base_s, cur_s)
    accepted = len(ratchet_failures) == 0

    past_deltas: list[float] = []
    if args.history and Path(args.history).exists():
        try:
            hist = json.loads(Path(args.history).read_text(encoding="utf-8"))
            if isinstance(hist, list):
                past_deltas = [
                    float(item.get("score_delta", 0.0))
                    for item in hist if item.get("accepted")
                ]
        except (OSError, json.JSONDecodeError):
            pass
    recent_deltas = (past_deltas + [delta]) if accepted else past_deltas

    should_stop = False
    stop_reason = "CONTINUE"
    if not accepted:
        stop_reason = "RATCHET_REJECTED"
    elif cur_s["health_score"] >= target_score:
        should_stop = True
        stop_reason = "TARGET_REACHED"
    elif args.iteration >= max_iterations:
        should_stop = True
        stop_reason = "MAX_ITERATIONS"
    elif len(recent_deltas) >= stagnation_window and all(
        d < min_delta for d in recent_deltas[-stagnation_window:]
    ):
        should_stop = True
        stop_reason = "DIMINISHING_RETURNS"

    out = {
        "iteration": args.iteration,
        "baseline": base_s,
        "current": cur_s,
        "score_delta": delta,
        "accepted": accepted,
        "ratchet_failures": ratchet_failures,
        "should_stop": should_stop,
        "stop_reason": stop_reason,
        "thresholds": {
            "target_health_score": target_score,
            "max_iterations": max_iterations,
            "min_delta_per_cycle": min_delta,
            "stagnation_window": stagnation_window,
        },
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if accepted else 2


if __name__ == "__main__":
    raise SystemExit(main())
