#!/usr/bin/env python3
"""Deterministic hard-gate runner for arch-loop-up.

Gates:
  build         -- detected or configured build commands
  unit_tests    -- detected or configured test commands
  no_new_cycles -- cycle_count must not grow vs baseline
  layer_rules   -- layer_violation_count must not grow vs baseline

Exit codes: 0 = all gates pass, 1 = at least one gate FAILED,
2 = at least one gate UNKNOWN (toolchain missing, or --probe-only
mode where commands are detected but never executed).

A gate is UNKNOWN, never GREEN, when its command cannot be executed
or was not executed: a missing Go/Node toolchain, or probe-only mode
used on a machine where running the project's own build/test is
forbidden (e.g. read-only analysis of a third-party checkout).
``passed`` is false whenever any gate is unknown, so UNKNOWN can
never be mistaken for a green build.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from collect_metrics import load_simple_config, resolve_config_path  # noqa: E402


def _command_binary(cmd: str) -> str:
    """First real binary of a possibly `cd <dir> && ...` command.

    Skips leading ``VAR=value`` environment assignments
    (e.g. ``PYTHONPATH=. python3 -m pytest`` -> ``python3``).
    """
    rest = cmd.strip()
    while True:
        m = re.match(r"cd\s+\S+\s+&&\s+", rest)
        if not m:
            break
        rest = rest[m.end():]
    for tok in rest.split():
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):
            continue
        return tok
    return ""


def detect_commands(repo: Path) -> tuple[list[str], list[str]]:
    """Auto-detect build and test commands for single/dual-stack repos."""
    build_cmds: list[str] = []
    test_cmds: list[str] = []

    candidates = [repo]
    for sub in ("backend", "server", "api", "frontend", "web", "client", "app"):
        p = repo / sub
        if p.is_dir():
            candidates.append(p)

    for folder in candidates:
        rel = "." if folder == repo else folder.relative_to(repo).as_posix()
        prefix = "" if rel == "." else f"cd {rel} && "

        pkg = folder / "package.json"
        if pkg.exists():
            try:
                data = json.loads(pkg.read_text(encoding="utf-8"))
                scripts = data.get("scripts", {})
                if "build" in scripts:
                    build_cmds.append(f"{prefix}npm run build")
                if "typecheck" in scripts:
                    build_cmds.append(f"{prefix}npm run typecheck")
                if "test" in scripts and "no test specified" not in str(scripts["test"]):
                    if "react-scripts" in str(scripts["test"]):
                        test_cmds.append(f"{prefix}npm test -- --watchAll=false")
                    else:
                        test_cmds.append(f"{prefix}npm test")
                # D-16 (phase 3, real project): a repo can declare extra
                # test runners under `test:*` scripts (e.g. `test:vitest`
                # for render tests alongside node:test under `test`).
                # Only running `npm test` left the render suite invisible
                # to the gates — green while 13 render tests never ran.
                # Run every `test:*` script too; a suite the repo declares
                # is a suite the gates must execute.
                for name in sorted(scripts):
                    if name.startswith("test:"):
                        test_cmds.append(f"{prefix}npm run {name}")
            except (OSError, json.JSONDecodeError):
                pass

        if (folder / "pyproject.toml").exists() or (folder / "pytest.ini").exists() \
                or (folder / "requirements.txt").exists():
            build_cmds.append(f"{prefix}python3 -m compileall -q .")
            if (folder / "tests").exists() or list(folder.glob("test_*.py")):
                if shutil.which("pytest"):
                    test_cmds.append(f"{prefix}pytest -q")
                else:
                    test_cmds.append(f"{prefix}python3 -m unittest discover -q")

        if (folder / "Cargo.toml").exists():
            build_cmds.append(f"{prefix}cargo check")
            test_cmds.append(f"{prefix}cargo test")

        if (folder / "go.mod").exists():
            build_cmds.append(f"{prefix}go build ./...")
            test_cmds.append(f"{prefix}go test ./...")

        if (folder / "Package.swift").exists():
            build_cmds.append(f"{prefix}swift build")
            test_cmds.append(f"{prefix}swift test")

    return build_cmds, test_cmds


def _is_vacuous_go_test(output_tail: str) -> bool:
    """True when a `go test ./...` run executed zero tests.

    Go exits 0 while printing ``?  \tpkg\t[no test files]`` for every
    package. A run with real tests prints at least one ``ok`` line.
    """
    lines = output_tail.splitlines()
    if not any("[no test files]" in ln for ln in lines):
        return False
    return not any(re.match(r"^ok\s", ln) for ln in lines)


def run_shell(cmd: str, repo: Path, timeout: int) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            cmd, cwd=str(repo), shell=True, capture_output=True,
            text=True, timeout=timeout, check=False,
        )
        tail = (proc.stdout + "\n" + proc.stderr).strip().splitlines()[-15:]
        return {
            "command": cmd,
            "passed": proc.returncode == 0,
            "status": "pass" if proc.returncode == 0 else "fail",
            "exit_code": proc.returncode,
            "output_tail": "\n".join(tail),
        }
    except subprocess.TimeoutExpired:
        return {
            "command": cmd,
            "passed": False,
            "status": "fail",
            "exit_code": 124,
            "output_tail": f"Timed out after {timeout}s",
        }


def probe_command(cmd: str, probe_only: bool) -> dict[str, Any]:
    """Detect what a command *would* do, without executing it.

    Returns status ``unknown`` with a machine-readable reason:
    ``toolchain_missing`` when the command's binary is not on PATH,
    ``probe_only`` when execution was deliberately skipped.
    """
    binary = _command_binary(cmd)
    if binary and not shutil.which(binary):
        return {
            "command": cmd,
            "passed": False,
            "status": "unknown",
            "reason": "toolchain_missing",
            "detail": f"binary not found on PATH: {binary}",
        }
    if probe_only:
        return {
            "command": cmd,
            "passed": False,
            "status": "unknown",
            "reason": "probe_only",
            "detail": "command detected but not executed (--probe-only)",
        }
    return {
        "command": cmd,
        "passed": False,
        "status": "unknown",
        "reason": "not_executed",
        "detail": "command was not executed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run deterministic architecture hard gates."
    )
    parser.add_argument("--repo", default=".", help="Path to repository root")
    parser.add_argument(
        "--config", default=None,
        help="Config file path. Explicit relative paths resolve against "
             "the CWD and must exist (missing file is a hard error). "
             "When omitted, <repo>/.arch-loop.yaml is used if present.",
    )
    parser.add_argument("--baseline", default="", help="Optional baseline metrics JSON")
    parser.add_argument("--current", required=True, help="Current metrics JSON")
    parser.add_argument("--timeout", type=int, default=180,
                        help="Per-command timeout in seconds")
    parser.add_argument(
        "--probe-only", action="store_true",
        help="Detect build/test commands but never execute them; "
             "each such gate reports status=unknown instead of pass/fail.",
    )
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    cfg_path = resolve_config_path(args.config, repo)
    if args.config and (cfg_path is None or not cfg_path.exists()):
        print(
            f"error: config file not found: {args.config} "
            f"(resolved to {cfg_path}); refusing to run with silently "
            "empty defaults",
            file=sys.stderr,
        )
        return 2
    cfg = load_simple_config(cfg_path) if cfg_path else {}

    current = json.loads(Path(args.current).read_text(encoding="utf-8"))
    baseline = (
        json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        if args.baseline and Path(args.baseline).exists()
        else None
    )

    build_cmds = [str(c) for c in cfg.get("build_commands", [])]
    test_cmds = [str(c) for c in cfg.get("test_commands", [])]
    if not build_cmds and not test_cmds:
        build_cmds, test_cmds = detect_commands(repo)

    gates: list[dict[str, Any]] = []
    for cmd in build_cmds:
        entry: dict[str, Any] = {"gate": "build"}
        probed = probe_command(cmd, args.probe_only)
        if probed["status"] == "unknown" and (
            probed["reason"] == "toolchain_missing" or args.probe_only
        ):
            entry.update(probed)
        else:
            entry.update(run_shell(cmd, repo, args.timeout))
        gates.append(entry)
    for cmd in test_cmds:
        entry = {"gate": "unit_tests"}
        probed = probe_command(cmd, args.probe_only)
        if probed["status"] == "unknown" and (
            probed["reason"] == "toolchain_missing" or args.probe_only
        ):
            entry.update(probed)
        else:
            entry.update(run_shell(cmd, repo, args.timeout))
            # Per-command vacuity: a test command can pass while
            # running zero tests for its own stack (`go test ./...`
            # on a backend with no Go tests) even when another stack
            # has real tests. Record it explicitly instead of letting
            # the green gate imply that stack is covered.
            if entry.get("status") == "pass" and _is_vacuous_go_test(
                entry.get("output_tail", "")
            ):
                entry["vacuous"] = True
                entry["detail"] = (
                    "test command exited 0 but ran zero tests for its "
                    "stack (every package reports '[no test files]'); "
                    "this stack has no safety net."
                )
        gates.append(entry)

    cur_cycles = current.get("summary", {}).get("cycle_count", 0)
    base_cycles = (
        baseline.get("summary", {}).get("cycle_count", cur_cycles)
        if baseline else cur_cycles
    )
    gates.append({
        "gate": "no_new_cycles",
        "passed": cur_cycles <= base_cycles,
        "status": "pass" if cur_cycles <= base_cycles else "fail",
        "baseline_cycles": base_cycles,
        "current_cycles": cur_cycles,
    })

    cur_layers = current.get("summary", {}).get("layer_violation_count", 0)
    base_layers = (
        baseline.get("summary", {}).get("layer_violation_count", cur_layers)
        if baseline else cur_layers
    )
    gates.append({
        "gate": "layer_rules",
        "passed": cur_layers <= base_layers,
        "status": "pass" if cur_layers <= base_layers else "fail",
        "baseline_violations": base_layers,
        "current_violations": cur_layers,
    })

    # A test command that exits 0 while the repo has zero test files
    # is a VACUOUS pass (`go test ./...` prints "[no test files]" per
    # package and exits 0). Phase-2 evidence in iCloudSpace: overall
    # `passed: true` with 0 test files. That must never read as a
    # green safety net: flip each passing unit_tests gate to fail with
    # an explicit reason, so the loop is forced into the Phase 2
    # guard-first path (add characterization tests) instead of
    # refactoring unprotected.
    no_tests = len(test_cmds) == 0 or current.get("summary", {}).get(
        "total_test_files", 0) == 0
    if no_tests:
        for g in gates:
            if g.get("gate") == "unit_tests" and g.get("status") == "pass":
                g["status"] = "fail"
                g["passed"] = False
                g["reason"] = "no_test_files"
                g["detail"] = (
                    "test command exited 0 but the metrics show 0 test "
                    "files: vacuous pass, no safety net. Add "
                    "characterization tests before any behaviour-changing "
                    "refactor (Phase 2 guard-first)."
                )
        if not any(g.get("gate") == "unit_tests" for g in gates):
            # No test command was even detected: record the missing
            # safety net as an explicit failing gate instead of
            # letting the report read as green.
            gates.append({
                "gate": "unit_tests",
                "passed": False,
                "status": "fail",
                "reason": "no_test_files",
                "detail": (
                    "no test command detected and metrics show 0 test "
                    "files: no safety net. Add characterization tests "
                    "before any behaviour-changing refactor (Phase 2 "
                    "guard-first)."
                ),
            })

    n_failed = sum(1 for g in gates if g.get("status") == "fail")
    n_unknown = sum(1 for g in gates if g.get("status") == "unknown")
    all_passed = n_failed == 0 and n_unknown == 0
    report = {
        "passed": all_passed,
        "failed_count": n_failed,
        "unknown_count": n_unknown,
        "probe_only": args.probe_only,
        "config_file": str(cfg_path) if cfg_path else None,
        "gates": gates,
        # No test commands at all, or commands exist but the metrics
        # show zero test files (e.g. `go test ./...` would pass
        # vacuously with "no test files"): either way there is no
        # safety net, and Phase 2 must not assume one.
        "detected_no_tests_warning": no_tests,
        "vacuous_test_commands": [
            g.get("command", "") for g in gates
            if g.get("gate") == "unit_tests" and g.get("vacuous")
        ],
        "test_files_in_metrics": current.get("summary", {}).get(
            "total_test_files", 0
        ),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if n_failed:
        return 1
    if n_unknown:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
