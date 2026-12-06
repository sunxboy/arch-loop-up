#!/usr/bin/env python3
"""Synthetic-repo harness for arch-loop-up (doc Cases A-F,
plus phase-2 regression Cases G-H).

Builds a small Python + TypeScript repo with a known import cycle, a
layer violation and a high-complexity hotspot, then checks:

  A  baseline: cycles=1, layer_violations=1, Top 1 = backend/domain/sync.py
  B  shallow-sprawl gaming (4 pass-through wrappers) -> score_delta RC=2
  C  assertion drop (remove 1 of 2 assertions) -> score_delta RC=2
  D  legitimate refactor (break cycle, drop violation, simplify, add
     tests) -> accepted, health improves
  E  diminishing-returns circuit breaker -> DIMINISHING_RETURNS
  F  glob_match handles top-level and nested layer paths
  G  missing explicit --config is a hard error (RC=2), never a silent
     fallback to empty defaults (phase-2 defect D-12)
  H  the loop's own "arch-loop" commits are excluded from the git
     hotspot signal (phase-2 defect D-13)
  I  a vacuous test pass (command exits 0, zero test files) fails the
     unit_tests gate with reason no_test_files (phase-2 defect D-14)
  K  every `test:*` npm script (e.g. test:vitest) is auto-detected as
     a gate command, not just `npm test` (phase-3 defect D-16)
  L  a component with destructured props measures its real CCN
     instead of 1 (phase-3 defect D-17)

Run:  python3 tests/test_skill.py
Exit code 0 when every case passes.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL_ROOT / "scripts"


def run(*argv: str, expect: int | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        [sys.executable, *[str(a) for a in argv]],
        capture_output=True, text=True,
    )
    if expect is not None and proc.returncode != expect:
        raise AssertionError(
            f"expected RC={expect}, got {proc.returncode}\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def collect(repo: Path, out_name: str) -> dict:
    run(SCRIPTS / "collect_metrics.py", "--repo", repo,
        "--config", repo / ".arch-loop.yaml",
        "--out", repo / out_name, expect=0)
    return json.loads((repo / out_name).read_text(encoding="utf-8"))


def score(baseline: Path, current: Path, repo: Path,
          iteration: int = 1, history: Path | None = None) -> tuple[int, dict]:
    argv = [SCRIPTS / "score_delta.py", "--baseline", baseline,
            "--current", current, "--config", repo / ".arch-loop.yaml",
            "--iteration", str(iteration)]
    if history is not None:
        argv += ["--history", history]
    proc = run(*argv)
    return proc.returncode, json.loads(proc.stdout)


def build_mock_repo(repo: Path) -> None:
    (repo / "backend" / "domain").mkdir(parents=True)
    (repo / "backend" / "routes").mkdir(parents=True)
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "frontend" / "src").mkdir(parents=True)
    for pkg in ("backend", "backend/domain", "backend/routes"):
        (repo / pkg / "__init__.py").write_text("", encoding="utf-8")
    (repo / "backend" / "domain" / "sync.py").write_text(
        '"""Hotspot: deep branching, imports the route layer."""\n'
        "# Plain `import` (not `from ... import name`) so the cycle below\n"
        "# is statically detectable yet still importable at runtime.\n"
        "import backend.routes.api as routes_api\n"
        "\n"
        "def sync_all(items):\n"
        "    total = 0\n"
        "    for item in items:\n"
        "        if item is None:\n"
        "            continue\n"
        "        if item.get('kind') == 'a':\n"
        "            total += 1\n"
        "        elif item.get('kind') == 'b':\n"
        "            total += 2\n"
        "        elif item.get('kind') == 'c':\n"
        "            total += 3\n"
        "        else:\n"
        "            if item.get('retry'):\n"
        "                total += 4\n"
        "            else:\n"
        "                total += 5\n"
        "        if total > 100 and item.get('urgent'):\n"
        "            total = routes_api.handle_request(total)\n"
        "    return total\n",
        encoding="utf-8",
    )
    (repo / "backend" / "routes" / "api.py").write_text(
        '"""Route layer that (wrongly) reaches back into the domain."""\n'
        "import backend.domain.sync as domain_sync\n"
        "\n"
        "def handle_request(total):\n"
        "    return total + 1\n"
        "\n"
        "def run(items):\n"
        "    return domain_sync.sync_all(items)\n",
        encoding="utf-8",
    )
    (repo / "backend" / "tests" / "test_sync.py").write_text(
        "import unittest\n"
        "from backend.domain.sync import sync_all\n"
        "\n"
        "class TestSync(unittest.TestCase):\n"
        "    def test_empty(self):\n"
        "        self.assertEqual(sync_all([]), 0)\n"
        "    def test_one(self):\n"
        "        self.assertEqual(sync_all([{'kind': 'a'}]), 1)\n"
        "\n"
        "if __name__ == '__main__':\n"
        "    unittest.main()\n",
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "widget.tsx").write_text(
        "import { useState } from 'react'\n"
        "export function Widget({ items }: { items: string[] }) {\n"
        "  const [open, setOpen] = useState(false)\n"
        "  return <div>{open ? items.map(i => <span key={i}>{i}</span>) "
        ": <button onClick={() => setOpen(true)}>open</button>}</div>\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / ".arch-loop.yaml").write_text(
        "target_health_score: 85\n"
        "max_iterations: 5\n"
        "min_delta_per_cycle: 1.5\n"
        "stagnation_window: 2\n"
        "build_commands:\n"
        '  - "python3 -m compileall -q backend"\n'
        "test_commands:\n"
        '  - "PYTHONPATH=. python3 -m unittest discover -s backend/tests -q"\n'
        "layer_rules:\n"
        '  - name: "domain-no-routes"\n'
        '    from: "/domain/"\n'
        '    forbid: "/routes/"\n',
        encoding="utf-8",
    )


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="arch_verify_") as tmp:
        repo = Path(tmp) / "mock_repo"
        repo.mkdir()
        build_mock_repo(repo)

        # --- Case A: baseline -------------------------------------------
        base = collect(repo, "baseline.json")
        assert base["summary"]["cycle_count"] == 1, base["circular_dependencies"]
        assert base["summary"]["layer_violation_count"] == 1, base["layer_violations"]
        assert base["hotspot_top10"][0]["path"] == "backend/domain/sync.py", \
            base["hotspot_top10"][0]
        assert base["summary"]["hotspot_mode"] == "structural", base["summary"]
        assert base["summary"]["total_assertions"] == 2, base["summary"]
        gates = run(SCRIPTS / "check_gates.py", "--repo", repo,
                    "--config", repo / ".arch-loop.yaml",
                    "--current", repo / "baseline.json", expect=0)
        assert json.loads(gates.stdout)["passed"] is True, gates.stdout
        print("PASS Case A (Baseline): cycles=1, layer_violations=1, "
              f"top_hotspot=backend/domain/sync.py, gates=GREEN, "
              f"hotspot_mode={base['summary']['hotspot_mode']}")

        # --- Case B: shallow-module sprawl ------------------------------
        for k in range(4):
            (repo / "backend" / "domain" / f"wrap_{k}.py").write_text(
                f"def w{k}(x):\n    return x\n", encoding="utf-8")
        collect(repo, "gaming.json")
        rc, out = score(repo / "baseline.json", repo / "gaming.json", repo)
        assert rc == 2, out
        assert any("Shallow-module sprawl" in r for r in out["ratchet_failures"]), out
        print("PASS Case B (Anti-Gaming Shallow Sprawl): rejected RC=2 ->",
              out["ratchet_failures"])
        for k in range(4):
            (repo / "backend" / "domain" / f"wrap_{k}.py").unlink()

        # --- Case C: assertion drop --------------------------------------
        test_file = repo / "backend" / "tests" / "test_sync.py"
        orig_test = test_file.read_text(encoding="utf-8")
        test_file.write_text(
            orig_test.replace(
                "        self.assertEqual(sync_all([]), 0)\n", ""),
            encoding="utf-8")
        collect(repo, "drop.json")
        rc, out = score(repo / "baseline.json", repo / "drop.json", repo)
        assert rc == 2, out
        assert any("Test assertion drop" in r for r in out["ratchet_failures"]), out
        print("PASS Case C (Anti-Gaming Assertion Drop): rejected RC=2 ->",
              out["ratchet_failures"])
        test_file.write_text(orig_test, encoding="utf-8")

        # --- Case D: legitimate refactor ----------------------------------
        # Break the cycle (routes/api.py no longer imports domain),
        # remove the layer violation (domain no longer imports routes),
        # simplify sync_all with guard clauses, add a test.
        (repo / "backend" / "routes" / "api.py").write_text(
            '"""Route layer: pure request handling, no domain import."""\n'
            "\n"
            "def handle_request(total):\n"
            "    return total + 1\n"
            "\n"
            "def run(items):\n"
            "    return sum(1 for i in items if i is not None)\n",
            encoding="utf-8",
        )
        (repo / "backend" / "domain" / "sync.py").write_text(
            '"""Hotspot after refactor: guard clauses, no route import."""\n'
            "\n"
            "def sync_all(items):\n"
            "    total = 0\n"
            "    for item in items:\n"
            "        if item is None:\n"
            "            continue\n"
            "        total += {'a': 1, 'b': 2, 'c': 3}.get(item.get('kind'), 5)\n"
            "    return total\n",
            encoding="utf-8",
        )
        test_file.write_text(
            orig_test.replace(
                "    def test_one(self):",
                "    def test_none_skipped(self):\n"
                "        self.assertEqual(sync_all([None, {'kind': 'b'}]), 2)\n"
                "    def test_one(self):"),
            encoding="utf-8")
        refactored = collect(repo, "refactored.json")
        assert refactored["summary"]["cycle_count"] == 0, refactored["summary"]
        assert refactored["summary"]["layer_violation_count"] == 0, \
            refactored["summary"]
        gates = run(SCRIPTS / "check_gates.py", "--repo", repo,
                    "--config", repo / ".arch-loop.yaml",
                    "--baseline", repo / "baseline.json",
                    "--current", repo / "refactored.json", expect=0)
        assert json.loads(gates.stdout)["passed"] is True, gates.stdout
        rc, out = score(repo / "baseline.json", repo / "refactored.json",
                        repo, iteration=1)
        assert rc == 0, out
        assert out["score_delta"] > 0, out
        print(f"PASS Case D (Legitimate Refactoring): "
              f"{out['baseline']['health_score']} -> "
              f"{out['current']['health_score']} "
              f"(delta {out['score_delta']}), stop={out['stop_reason']}")

        # --- Case E: diminishing returns ----------------------------------
        high_cfg = repo / ".arch-loop-high.yaml"
        high_cfg.write_text(
            "target_health_score: 99\nmax_iterations: 5\n"
            "min_delta_per_cycle: 1.5\nstagnation_window: 2\n",
            encoding="utf-8")
        history = repo / "history.json"
        history.write_text(
            json.dumps([{"iteration": 1, "accepted": True, "score_delta": 0.4}]),
            encoding="utf-8")
        argv = [SCRIPTS / "score_delta.py", "--baseline", repo / "refactored.json",
                "--current", repo / "refactored.json",
                "--history", history, "--config", high_cfg, "--iteration", "2"]
        proc = run(*argv)
        stop_out = json.loads(proc.stdout)
        assert stop_out["should_stop"] is True \
            and stop_out["stop_reason"] == "DIMINISHING_RETURNS", stop_out
        print("PASS Case E (Diminishing Returns):", stop_out["stop_reason"])

        # --- Case F: glob_match -------------------------------------------
        sys.path.insert(0, str(SCRIPTS))
        import collect_metrics
        assert collect_metrics.glob_match("domain/sync.py", "/domain/") is True
        assert collect_metrics.glob_match("backend/domain/sync.py", "/domain/") is True
        assert collect_metrics.glob_match("backend/routes/api.py", "/domain/") is False
        assert collect_metrics.glob_match(
            "backend/internal/httpapi/x.go", "backend/internal/httpapi/**") is True
        assert collect_metrics.glob_match(
            "backend/internal/application/a.go",
            "backend/internal/application/**") is True
        print("PASS Case F (glob_match top-level, nested, segment rules)")

        # --- Case G: missing explicit --config is a hard error ----------
        missing = repo / ".arch-loop-nope.yaml"
        ghost_out = repo / "ghost.json"
        proc = run(SCRIPTS / "collect_metrics.py", "--repo", repo,
                   "--config", missing, "--out", ghost_out, expect=2)
        assert "config file not found" in proc.stderr, proc.stderr
        assert not ghost_out.exists(), "no output may be written on RC=2"
        proc = run(SCRIPTS / "check_gates.py", "--repo", repo,
                   "--config", missing,
                   "--current", repo / "refactored.json", expect=2)
        assert "config file not found" in proc.stderr, proc.stderr
        proc = run(SCRIPTS / "score_delta.py", "--baseline",
                   repo / "baseline.json", "--current",
                   repo / "refactored.json", "--config", missing, expect=2)
        assert "config file not found" in proc.stderr, proc.stderr
        print("PASS Case G (Missing explicit --config): RC=2 on all three "
              "scripts, no silent empty-defaults fallback")

        # --- Case H: loop's own commits excluded from git signal --------
        # 1 real commit + 3 "arch-loop ..." commits touching the hotspot:
        # hotspot signal must still see only the 1 real commit.
        def git(*args: str) -> None:
            proc = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr

        git("init", "-q")
        git("config", "user.name", "arch-loop-test")
        git("config", "user.email", "arch-loop-test@local")
        git("add", "-A")
        git("commit", "-q", "-m", "initial mock repo")
        sync_py = repo / "backend" / "domain" / "sync.py"
        for n in (1, 2, 3):
            sync_py.write_text(
                sync_py.read_text(encoding="utf-8") + f"\n# loop touch {n}\n",
                encoding="utf-8")
            git("add", "backend/domain/sync.py")
            git("commit", "-q", "-m", f"arch-loop cycle {n}: touch hotspot")
        loop_base = collect(repo, "loop-baseline.json")
        assert loop_base["summary"]["git_commits_analyzed"] == 1, \
            loop_base["summary"]
        assert loop_base["summary"]["git_loop_commits_excluded"] == 3, \
            loop_base["summary"]
        assert loop_base["summary"]["hotspot_mode"] == "structural", \
            loop_base["summary"]
        assert any("git_loop_commits_excluded" in w
                   for w in loop_base["warnings"]), loop_base["warnings"]
        print("PASS Case H (Loop commits excluded): analyzed=1, "
              "excluded=3, hotspot_mode=structural")

        # --- Case I: vacuous test pass is a FAIL, not green -----------
        # (a) a test command that exits 0 with zero test files, and
        # (b) no test command at all: both must fail the unit_tests
        # gate with reason no_test_files (phase-2 defect D-14: `go
        # test ./...` exits 0 printing "[no test files]").
        for label, test_lines in (
            ("vacuous-command",
             'test_commands:\n  - "python3 run_tests.py"\n'),
            ("no-command", ""),
        ):
            repo2 = Path(tmp) / f"no_tests_{label}"
            (repo2 / "pkg").mkdir(parents=True)
            (repo2 / "pkg" / "a.py").write_text(
                "def f(x):\n    return x + 1\n", encoding="utf-8")
            if label == "vacuous-command":
                # A stand-in test runner that exits 0 while running
                # nothing, mirroring `go test ./...` on a repo with
                # zero test files.
                (repo2 / "run_tests.py").write_text(
                    "import sys\nsys.exit(0)\n", encoding="utf-8")
            (repo2 / ".arch-loop.yaml").write_text(
                "target_health_score: 85\nmax_iterations: 5\n"
                "min_delta_per_cycle: 1.5\nstagnation_window: 2\n"
                "build_commands:\n"
                '  - "python3 -m compileall -q ."\n' + test_lines,
                encoding="utf-8")
            m2 = collect(repo2, "m.json")
            assert m2["summary"]["total_test_files"] == 0, m2["summary"]
            proc = run(SCRIPTS / "check_gates.py", "--repo", repo2,
                       "--config", repo2 / ".arch-loop.yaml",
                       "--current", repo2 / "m.json", expect=1)
            gates2 = json.loads(proc.stdout)
            assert gates2["passed"] is False, gates2
            assert gates2["detected_no_tests_warning"] is True, gates2
            failing = [g for g in gates2["gates"]
                       if g["gate"] == "unit_tests"
                       and g["status"] == "fail"
                       and g.get("reason") == "no_test_files"]
            assert failing, gates2
            print(f"PASS Case I-{label}: unit_tests FAILs with "
                  "reason=no_test_files (RC=1)")

        # --- Case J: per-command vacuity annotation ----------------------
        sys.path.insert(0, str(SCRIPTS))
        import check_gates
        assert check_gates._is_vacuous_go_test(
            "?   \tpkg/a\t[no test files]\n?   \tpkg/b\t[no test files]"
        ) is True
        assert check_gates._is_vacuous_go_test(
            "?   \tpkg/a\t[no test files]\nok  \tpkg/b\t0.012s"
        ) is False
        assert check_gates._is_vacuous_go_test("Ran 3 tests in 0.01s\nOK") is False
        print("PASS Case J (_is_vacuous_go_test): all-vacuous / mixed / "
              "non-Go outputs classified correctly")

        # --- Case K: every `test:*` script is gated (D-16) --------------
        import check_gates as cg2
        with tempfile.TemporaryDirectory() as td:
            front = Path(td) / "frontend"
            front.mkdir()
            (front / "package.json").write_text(json.dumps({
                "scripts": {
                    "build": "tsc -b && vite build",
                    "test": "node --test src/features/x.test.ts",
                    "test:vitest": "vitest run",
                    "test:e2e": "playwright test",
                }
            }), encoding="utf-8")
            _, tcmds = cg2.detect_commands(Path(td))
            assert "cd frontend && npm test" in tcmds, tcmds
            assert "cd frontend && npm run test:vitest" in tcmds, tcmds
            assert "cd frontend && npm run test:e2e" in tcmds, tcmds
        print("PASS Case K (test:* scripts gated): npm test + test:vitest + test:e2e detected")

        # --- Case L: destructured-props components measure correctly (D-17)
        import collect_metrics as cm2
        tsx = (
            "export function Panel({ a, b, onSave }: {\n"
            "  a: string\n  b: boolean\n  onSave: () => void\n}) {\n"
            "  const x = a ? 1 : 2\n"
            "  if (b && x > 1) { return <div>{x}</div> }\n"
            "  return a ? <span>yes</span> : <span>no</span>\n"
            "}\n"
            "export function Typed(): { label: string } {\n"
            "  return { label: 'x' }\n"
            "}\n"
            "export function Outer() {\n"
            "  const inner = (v: boolean) => { if (v) { return 1 } return 2 }\n"
            "  return <div>{inner(true)}</div>\n"
            "}\n"
        )
        got = cm2.analyze_js_ts(tsx)
        assert got["cyclomatic_complexity"] >= 5, got
        assert got["max_fn_loc"] >= 5, got
        print(f"PASS Case L (destructured props CCN): ccn={got['cyclomatic_complexity']}, "
              f"max_fn_loc={got['max_fn_loc']}")
    print("ALL 12 TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
