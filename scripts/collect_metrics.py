#!/usr/bin/env python3
"""Deterministic multi-language architecture metrics collector.

Zero external dependencies (Python 3.9+ stdlib only). Collects:

- File/function LOC, cyclomatic complexity, nesting depth, public exports
- Test file detection and assertion counts (anti-gaming guard)
- Local import dependency graph, fan-in/fan-out, instability
- Tarjan cycle detection (file-level for Python/TS/JS, package-level for Go)
- Configurable layer violation checks (handles top-level and nested paths)
- Git commit frequency and cross-module temporal change coupling
- Hotspot-weighted refactoring priority ranking

Design notes (v1.0, rebuilt from the design doc, not copied verbatim):

- Go imports resolve through go.mod module paths to package directories,
  because Go forbids import cycles at package level and file-level stem
  matching produces false edges when several packages share a file stem
  (e.g. httpapi/accounts.go vs accounts/service.go).
- Python ``from pkg import name`` imports resolve to the submodule first
  and fall back to the package ``__init__`` only when the submodule does
  not exist, so one import never counts as two dependency edges.
- Branch counting runs on comment/string-stripped code, so keywords
  inside string literals or comments never inflate complexity.
- When git history has fewer than 3 commits, hotspot ranking falls back
  to pure structural debt and the output says so explicitly
  (``summary.hotspot_mode == "structural"``) instead of silently
  pretending every file was touched equally often.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import math
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SOURCE_EXTS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".go", ".rs", ".java", ".kt", ".swift", ".zig",
    ".c", ".cpp", ".h", ".hpp",
}

DEFAULT_IGNORE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "dist", "build", "out",
    "target", ".venv", "venv", "env", "__pycache__", ".mypy_cache",
    ".pytest_cache", ".next", ".nuxt", ".arch-state", "vendor",
    "Pods", ".build", "coverage", ".turbo", ".cache", ".idea", ".vscode",
}

# A file is a test file if it lives under a test dir, or its name marks it
# as a test/spec (covers *_test.go, test_*.py, foo.spec.ts, __tests__/x.ts).
TEST_PATH_RE = re.compile(
    r"(^|/)(__tests__|tests?|spec|specs)/"
    r"|(^|/)(test|spec)[_.]"
    r"|(\.|_)(test|spec)\.[^.]+$",
    re.IGNORECASE,
)

# Heuristic assertion counter. Counts assertion *calls* in test files only.
# Go: testify assert/require + testing.T failures; JS/TS: expect(); Py: assert.
ASSERTION_RE = re.compile(
    r"\b(assert\w*|expect\s*\(|XCTAssert\w*|assert_eq!|assert_ne!|assert!"
    r"|require\.\w+|assert\.\w+|t\.(Errorf?|Fatalf?|FailNow)\b"
    r"|should\.\w+)",
)

JS_TS_IMPORT_RE = re.compile(
    r"""(?:import\s+(?:[^'";]+?\s+from\s+)?|export\s+(?:[^'";]+?\s+from\s+)?)"""
    r"""['"]([^'"]+)['"]"""
    r"""|(?:import|require)\s*\(\s*['"]([^'"]+)['"]\s*\)"""
)
JS_TS_REQUIRE_RE = re.compile(r"""require\s*\(\s*['"]([^'"]+)['"]\s*\)""")

GO_IMPORT_BLOCK_RE = re.compile(r"import\s*\((.*?)\)", re.DOTALL)
GO_IMPORT_SINGLE_RE = re.compile(
    r'^\s*import\s+(?:[A-Za-z0-9_.]+\s+)?"([^"]+)"', re.MULTILINE
)
GO_IMPORT_QUOTED_RE = re.compile(r'"([^"]+)"')

GO_CONTROL = {"if", "for", "switch", "select"}
JS_CONTROL = {"if", "for", "while", "switch", "try", "catch", "with"}

MIN_GIT_COMMITS_FOR_HOTSPOTS = 3


# --------------------------------------------------------------------------
# config loading (JSON or a small YAML subset, no external dependency)
# --------------------------------------------------------------------------

def _parse_scalar(val: str) -> Any:
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return val[1:-1]
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(x.strip()) for x in inner.split(",")]
    low = val.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        return val


def resolve_config_path(explicit: str | None, repo: Path | None) -> Path | None:
    """Resolve the ``--config`` argument to a concrete path (or None).

    An explicitly passed path is resolved against the current working
    directory, matching how a user invokes the script from their
    workdir. When no ``--config`` is given, the default is
    ``<repo>/.arch-loop.yaml`` (or ``./.arch-loop.yaml`` when there is
    no repo concept) when that file exists, else None (built-in
    defaults). Callers must fail loudly when an explicitly passed
    path does not exist: silently falling back to {} would drop
    layer_rules and thresholds without any trace (found in phase 2:
    a relative ``--config .arch-loop.yaml`` resolved against the repo
    root silently produced 0 layer violations).
    """
    if explicit:
        p = Path(explicit)
        return p if p.is_absolute() else Path.cwd() / p
    if repo is not None:
        p = repo / ".arch-loop.yaml"
        return p if p.exists() else None
    p = Path.cwd() / ".arch-loop.yaml"
    return p if p.exists() else None


def load_simple_config(config_path: Path | None) -> dict[str, Any]:
    """Load JSON or a clean YAML subset without external dependencies.

    Supports top-level scalars, lists of scalars, lists of flat dicts
    (the shape used by ``layer_rules``), and one level of nested lists
    inside those dicts (e.g. an ``except:`` list under a rule)::

        layer_rules:
          - name: "no-ui-in-domain"
            from: "/domain/"
            forbid: "/ui/"
            except:
              - "/domain/bootstrap/"
    """
    if not config_path or not config_path.exists():
        return {}
    raw = config_path.read_text(encoding="utf-8", errors="ignore")
    if config_path.suffix.lower() == ".json":
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return {}
    cfg: dict[str, Any] = {}
    current_key: str | None = None       # top-level key owning a list
    current_list_item: dict[str, Any] | None = None
    list_item_indent = 0
    nested_key: str | None = None        # key inside the item owning a list
    for line in raw.splitlines():
        stripped = line.split("#", 1)[0].rstrip()
        if not stripped.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        text = stripped.strip()
        if indent == 0 and ":" in text:
            key, val = text.split(":", 1)
            key = key.strip()
            val = val.strip()
            current_list_item = None
            nested_key = None
            if not val:
                cfg[key] = []
                current_key = key
            else:
                cfg[key] = _parse_scalar(val)
                current_key = None
        elif text.startswith("- "):
            item_text = text[2:].strip()
            if (
                nested_key is not None
                and current_list_item is not None
                and indent > list_item_indent
            ):
                current_list_item[nested_key].append(_parse_scalar(item_text))
            elif current_key is not None:
                nested_key = None
                list_item_indent = indent
                if ":" in item_text and not (
                    item_text.startswith('"') or item_text.startswith("'")
                ):
                    k, v = item_text.split(":", 1)
                    current_list_item = {k.strip(): _parse_scalar(v.strip())}
                    cfg[current_key].append(current_list_item)
                else:
                    current_list_item = None
                    cfg[current_key].append(_parse_scalar(item_text))
        elif current_list_item is not None and ":" in text:
            k, v = text.split(":", 1)
            k = k.strip()
            v = v.strip()
            if not v:
                current_list_item[k] = []
                nested_key = k
            else:
                current_list_item[k] = _parse_scalar(v)
                nested_key = None
    return cfg


def glob_match(rel_path: str, pattern: str) -> bool:
    """Match relative paths against patterns like ``/domain/``.

    ``fnmatch`` does not match ``**/domain/**`` against a top-level
    ``domain/sync.py``, so also try the path with a leading slash.
    A bare ``/segment/`` pattern (no wildcards) means "contains this
    path segment", so ``/domain/`` matches both ``domain/x.py`` and
    ``backend/domain/x.py`` but not ``backend/mydomain/x.py``.
    """
    rel = rel_path.replace("\\", "/")
    pat = pattern.replace("\\", "/")
    if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch("/" + rel, pat):
        return True
    if pat.startswith("/") and "*" not in pat and "?" not in pat:
        seg = pat.strip("/")
        if seg and ("/" + seg + "/") in ("/" + rel + "/"):
            return True
    return False


# --------------------------------------------------------------------------
# comment / string stripping (branch counting must not see literals)
# --------------------------------------------------------------------------

def _blank(seg: str) -> str:
    return "".join("\n" if ch == "\n" else " " for ch in seg)


def strip_c_like(text: str, template_literals: bool = False) -> str:
    """Blank out comments and string literals, preserving newlines.

    For JS/TS, template literals keep their ${...} interpolation code
    (ternaries inside interpolations are real branches) and blank the
    literal parts. A heuristic recognises regex literals: a '/' is treated
    as a regex start when the previous significant character cannot end
    an expression.
    """
    out: list[str] = []
    i, n = 0, len(text)
    prev_sig = ""  # previous significant (non-space) char, for regex check
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            if j == -1:
                j = n
            out.append(_blank(text[i:j]))
            i = j
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            out.append(_blank(text[i:j]))
            i = j
            continue
        if template_literals and c == "/" and prev_sig in (
            "", "=", "(", ",", ":", "!", "&", "|", "?", "{", "[", ";",
        ):
            # Possible regex literal: /.../ with escapes and char classes.
            j = i + 1
            in_class = False
            closed = False
            while j < n:
                ch = text[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "\n":
                    break
                elif ch == "/" and not in_class:
                    closed = True
                    j += 1
                    break
                j += 1
            if closed:
                # Consume trailing flags (g, i, m, s, u, y).
                while j < n and text[j] in "gimsuy":
                    j += 1
                out.append(_blank(text[i:j]))
                i = j
                prev_sig = "x"
                continue
            # Not a regex after all; fall through and emit the '/'.
        if c in ("'", '"'):
            quote = c
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == quote:
                    j += 1
                    break
                if text[j] == "\n":
                    break
                j += 1
            out.append(_blank(text[i:j]))
            i = j
            prev_sig = "x"
            continue
        if template_literals and c == "`":
            # Template literal: blank literal parts, keep ${...} code.
            j = i + 1
            buf = [" "]
            while j < n:
                if text[j] == "\\":
                    buf.append("  ")
                    j += 2
                    continue
                if text[j] == "`":
                    buf.append(" ")
                    j += 1
                    break
                if text[j] == "$" and j + 1 < n and text[j + 1] == "{":
                    # Keep the interpolation code verbatim.
                    depth = 1
                    k = j
                    buf.append("${")
                    k += 2
                    start = k
                    while k < n and depth > 0:
                        if text[k] == "{":
                            depth += 1
                        elif text[k] == "}":
                            depth -= 1
                        k += 1
                    buf.append(text[start:k - 1])
                    buf.append("}")
                    j = k
                    continue
                buf.append("\n" if text[j] == "\n" else " ")
                j += 1
            out.append("".join(buf))
            i = j
            prev_sig = "x"
            continue
        if c == "`":  # Go raw string literal.
            j = text.find("`", i + 1)
            j = n if j == -1 else j + 1
            out.append(_blank(text[i:j]))
            i = j
            prev_sig = "x"
            continue
        if c == "'" and not template_literals:
            # Go rune literal: 'x', '\n', '\u1234' -- short, single line.
            j = i + 1
            while j < n and j < i + 8:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == "'":
                    j += 1
                    break
                if text[j] == "\n":
                    break
                j += 1
            out.append(_blank(text[i:j]))
            i = j
            prev_sig = "x"
            continue
        out.append(c)
        if not c.isspace():
            prev_sig = c
        i += 1
    return "".join(out)


def count_loc(stripped: str) -> int:
    """Code lines: non-blank lines after comments/strings are blanked."""
    return sum(1 for line in stripped.splitlines() if line.strip())


def _brace_match(stripped: str, open_idx: int) -> int:
    """Index just past the '}' matching the '{' at open_idx, or -1."""
    depth = 0
    for i in range(open_idx, len(stripped)):
        ch = stripped[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return -1


def control_nesting_depth(stripped: str, control_words: set[str]) -> int:
    """Max nesting of control-statement braces (not object literals).

    For each ``{``, walk backwards over its header (skipping balanced
    parens/brackets) to find the keyword that opened it. The brace
    counts as one nesting level only when that keyword is a control
    word (``if``/``for``/``switch``/``try``/...) or ``else``. Function
    headers, composite/object literals, struct definitions and JSX
    expression containers do not inflate the depth.
    """
    token_re = re.compile(r"[A-Za-z_]\w*|=>|[{}()\[\];]|[^ \t\r\n]")
    tokens = [m.group(0) for m in token_re.finditer(stripped)]
    # Precompute matching brackets.
    match: dict[int, int] = {}
    stack: list[int] = []
    pairs = {"(": ")", "[": "]"}
    closers = {")": "(", "]": "["}
    for i, tok in enumerate(tokens):
        if tok in pairs:
            stack.append(i)
        elif tok in closers and stack and tokens[stack[-1]] == closers[tok]:
            j = stack.pop()
            match[i] = j
            match[j] = i

    barrier = {"return", "throw", "yield", "await"}
    depth = 0
    max_depth = 0
    brace_stack: list[bool] = []  # True when this brace level counts
    for i, tok in enumerate(tokens):
        if tok == "{":
            counts = False
            j = i - 1
            while j >= 0:
                t = tokens[j]
                if t in (")", "]"):
                    j = match.get(j, j) - 1
                    continue
                if t in ("{", "}", "(", "["):
                    break
                if t in control_words or t == "else":
                    counts = True
                    break
                if t in ("func", "function") or t == "=>" or t in barrier:
                    break
                j -= 1  # any other word/operator/literal: keep walking
            brace_stack.append(counts)
            if counts:
                depth += 1
                max_depth = max(max_depth, depth)
        elif tok == "}":
            if brace_stack and brace_stack.pop():
                depth -= 1
    return max_depth


# --------------------------------------------------------------------------
# per-language analysis
# --------------------------------------------------------------------------

def analyze_python(text: str) -> dict[str, Any]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return analyze_generic(text, "py")

    fn_locs: list[int] = []
    fn_ccns: list[int] = []
    public_exports = 0
    imports: list[str] = []
    max_depth = 0

    def walk_depth(node: ast.AST, depth: int) -> None:
        nonlocal max_depth
        if isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While,
                             ast.Try, ast.With, ast.AsyncWith, ast.Match)):
            depth += 1
            if depth > max_depth:
                max_depth = depth
        for child in ast.iter_child_nodes(node):
            walk_depth(child, depth)

    def calc_ccn(node: ast.AST) -> int:
        ccn = 1
        for child in ast.walk(node):
            if isinstance(child, (ast.If, ast.For, ast.AsyncFor, ast.While,
                                  ast.ExceptHandler, ast.With, ast.AsyncWith,
                                  ast.IfExp)):
                ccn += 1
            elif isinstance(child, ast.BoolOp):
                ccn += max(0, len(child.values) - 1)
            elif isinstance(child, ast.comprehension):
                ccn += 1 + len(child.ifs)
            elif hasattr(ast, "match_case") and isinstance(child, ast.match_case):
                ccn += 1
        return ccn

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if not node.name.startswith("_"):
                public_exports += 1

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            start = getattr(node, "lineno", 1)
            end = getattr(node, "end_lineno", start)
            fn_locs.append(max(1, end - start + 1))
            fn_ccns.append(calc_ccn(node))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * (node.level or 0)
            mod = node.module or ""
            # Record the most specific target only: ``from pkg import sub``
            # resolves to pkg/sub first; the resolver falls back to the
            # package __init__ when the submodule does not exist. Recording
            # both ``pkg`` and ``pkg.sub`` would double-count one import.
            for alias in node.names:
                if alias.name == "*":
                    imports.append(f"{prefix}{mod}" if mod else prefix)
                elif mod:
                    imports.append(f"{prefix}{mod}.{alias.name}")
                else:
                    imports.append(f"{prefix}{alias.name}")

    walk_depth(tree, 0)
    total_ccn = sum(fn_ccns) if fn_ccns else calc_ccn(tree)
    max_fn_ccn = max(fn_ccns) if fn_ccns else total_ccn
    return {
        "function_count": len(fn_locs),
        "max_fn_loc": max(fn_locs) if fn_locs else 0,
        "avg_fn_loc": round(sum(fn_locs) / len(fn_locs), 2) if fn_locs else 0.0,
        "cyclomatic_complexity": max_fn_ccn,
        "total_ccn": total_ccn,
        "max_nesting_depth": max_depth,
        "public_exports": public_exports,
        "raw_imports": imports,
    }


GO_FUNC_RE = re.compile(
    r"(?m)^[ \t]*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\("
)
GO_BRANCH_RE = re.compile(
    r"\b(if|for|switch|case|select)\b|&&|\|\|"
)
GO_EXPORT_RE = re.compile(r"(?m)^[ \t]*(?:func|type|var|const)\s+[A-Z]\w*")
GO_PUBLIC_FN_RE = re.compile(
    r"(?m)^[ \t]*func\s+(?:\([^)]*\)\s*)?([A-Z]\w*)\s*\("
)


def analyze_go(text: str) -> dict[str, Any]:
    stripped = strip_c_like(text, template_literals=False)
    loc = count_loc(stripped)
    fn_locs: list[int] = []
    fn_ccns: list[int] = []
    for m in GO_FUNC_RE.finditer(stripped):
        brace = stripped.find("{", m.end())
        if brace == -1:
            continue
        end = _brace_match(stripped, brace)
        if end == -1:
            end = len(stripped)
        span = stripped[m.start():end]
        fn_locs.append(max(1, span.count("\n") + 1))
        fn_ccns.append(1 + len(GO_BRANCH_RE.findall(span)))
    file_ccn = 1 + len(GO_BRANCH_RE.findall(stripped))
    max_fn_ccn = max(fn_ccns) if fn_ccns else file_ccn
    imports: list[str] = []
    for block in GO_IMPORT_BLOCK_RE.findall(text):
        imports.extend(GO_IMPORT_QUOTED_RE.findall(block))
    for m in GO_IMPORT_SINGLE_RE.finditer(text):
        imports.append(m.group(1))
    return {
        "function_count": len(fn_locs),
        "max_fn_loc": max(fn_locs) if fn_locs else loc,
        "avg_fn_loc": round(sum(fn_locs) / len(fn_locs), 2) if fn_locs else float(loc),
        "cyclomatic_complexity": max_fn_ccn,
        "total_ccn": sum(fn_ccns) if fn_ccns else file_ccn,
        "max_nesting_depth": control_nesting_depth(stripped, GO_CONTROL),
        "public_exports": len(GO_EXPORT_RE.findall(stripped)),
        "raw_imports": sorted(set(imports)),
    }


JS_FUNC_RES = [
    # function foo( / async function foo( / export default function foo(
    re.compile(
        r"(?m)^[ \t]*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
        r"function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\("
    ),
    # const foo = ( / const foo: Type = async (
    re.compile(
        r"(?m)^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)"
        r"\s*(?::[^=]+)?=\s*(?:async\s*)?(?:function\s*)?\("
    ),
    # class / object method:  name(...) {
    re.compile(
        r"(?m)^[ \t]*(?:public|private|protected|static|async|get|set\s+)?"
        r"([A-Za-z_$][\w$]*)\s*\([^;{}]*\)\s*(?::\s*[^{]+)?\{"
    ),
]
JS_BRANCH_RE = re.compile(
    r"\b(if|for|while|switch|case|catch)\b|&&|\|\||\?\?|\?(?![.:?])"
)
JS_EXPORT_RE = re.compile(
    r"(?m)^[ \t]*export\s+(?:default\s+)?(?:async\s+)?"
    r"(?:function|class|const|let|var|type|interface|enum)\b"
)



def _find_js_body_brace(stripped: str, start: int) -> int:
    """Index of the '{' opening a JS/TS function body, or -1.

    D-17 (phase 3, real project): the old code took the first '{'
    after the function name. For a component with destructured props
    (``export function Panel({ a, b }: Props) { ... }``) that brace is
    the parameter list itself, so the whole component measured as
    CCN 1-3 / max_fn_loc 1. Skip the parameter list (track paren
    depth); the body brace is then the first '{' at paren depth 0 --
    except a return-type object literal (``): { a: string } {`` or
    ``): { a: string } => {``), which is recognised because its
    matching '}' is followed by another '{' or by '=>'.
    """
    paren = stripped.find("(", start)
    if paren == -1:
        return stripped.find("{", start)
    depth = 0
    i = paren
    param_end = -1
    while i < len(stripped):
        ch = stripped[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                param_end = i + 1
                break
        i += 1
    if param_end == -1:
        return stripped.find("{", start)
    paren_depth = 0
    i = param_end
    while i < len(stripped):
        ch = stripped[i]
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
        elif ch == "{" and paren_depth == 0:
            end = _brace_match(stripped, i)
            if end == -1:
                return -1
            rest = stripped[end:].lstrip()
            if rest.startswith("{") or rest.startswith("=>"):
                # Return-type object literal, not the body: skip it.
                i = end
                continue
            return i
        elif ch == ";" and paren_depth == 0:
            return -1
        i += 1
    return -1


def analyze_js_ts(text: str) -> dict[str, Any]:
    stripped = strip_c_like(text, template_literals=True)
    loc = count_loc(stripped)
    starts: list[int] = []
    for pat in JS_FUNC_RES:
        for m in pat.finditer(stripped):
            name = m.group(1)
            if name in ("if", "for", "while", "switch", "catch", "return"):
                continue
            starts.append(m.start())
    starts = sorted(set(starts))
    fn_locs: list[int] = []
    fn_ccns: list[int] = []
    for start in starts:
        brace = _find_js_body_brace(stripped, start)
        if brace == -1:
            # Arrow function with an expression body, or a signature
            # whose body is on a later line without braces: approximate
            # with the rest of the line.
            eol = stripped.find("\n", start)
            span = stripped[start:] if eol == -1 else stripped[start:eol]
            fn_locs.append(1)
            fn_ccns.append(1 + len(JS_BRANCH_RE.findall(span)))
            continue
        end = _brace_match(stripped, brace)
        if end == -1:
            end = len(stripped)
        span = stripped[start:end]
        fn_locs.append(max(1, span.count("\n") + 1))
        fn_ccns.append(1 + len(JS_BRANCH_RE.findall(span)))
    file_ccn = 1 + len(JS_BRANCH_RE.findall(stripped))
    max_fn_ccn = max(fn_ccns) if fn_ccns else file_ccn
    # Pure `import type` / `export type` statements are erased by the
    # TypeScript compiler, so they are not runtime edges and must not
    # create dependency cycles. (Mixed `import { type X, valueY }`
    # still imports the module at runtime and is kept.)
    no_type_imports = re.sub(
        r"(?m)^[ \t]*(?:import|export)\s+type\s+[^;\n]*?from\s*['\"][^'\"]+['\"]",
        "", text,
    )
    no_type_imports = re.sub(
        r"(?m)^[ \t]*import\s+type\s*['\"][^'\"]+['\"]", "", no_type_imports
    )
    imports: list[str] = []
    for m in JS_TS_IMPORT_RE.finditer(no_type_imports):
        imp = m.group(1) or m.group(2)
        if imp:
            imports.append(imp)
    for m in JS_TS_REQUIRE_RE.finditer(no_type_imports):
        imports.append(m.group(1))
    return {
        "function_count": len(fn_locs),
        "max_fn_loc": max(fn_locs) if fn_locs else loc,
        "avg_fn_loc": round(sum(fn_locs) / len(fn_locs), 2) if fn_locs else float(loc),
        "cyclomatic_complexity": max_fn_ccn,
        "total_ccn": sum(fn_ccns) if fn_ccns else file_ccn,
        "max_nesting_depth": control_nesting_depth(stripped, JS_CONTROL),
        "public_exports": len(JS_EXPORT_RE.findall(stripped)),
        "raw_imports": sorted(set(imports)),
    }


def analyze_generic(text: str, family: str) -> dict[str, Any]:
    """Fallback for languages without a dedicated analyser.

    Counts branch tokens on stripped code; function spans are not
    attempted, so per-function numbers degrade to file-level numbers.
    """
    stripped = strip_c_like(text, template_literals=False)
    loc = count_loc(stripped)
    branch_re = re.compile(
        r"\b(if|else\s+if|elif|for|while|case|catch|except|when|guard)\b"
        r"|&&|\|\||\?(?![.:?])|\bmatch\b"
    )
    file_ccn = 1 + len(branch_re.findall(stripped))
    return {
        "function_count": 0,
        "max_fn_loc": loc,
        "avg_fn_loc": float(loc),
        "cyclomatic_complexity": file_ccn,
        "total_ccn": file_ccn,
        "max_nesting_depth": control_nesting_depth(
            stripped, {"if", "for", "while", "switch", "catch"}
        ),
        "public_exports": 0,
        "raw_imports": [],
    }


def lang_family(ext: str) -> str:
    if ext == ".py":
        return "py"
    if ext in {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"}:
        return "js"
    if ext == ".go":
        return "go"
    if ext == ".rs":
        return "rs"
    if ext in {".java", ".kt"}:
        return "java"
    if ext == ".swift":
        return "swift"
    if ext == ".zig":
        return "zig"
    return "other"


def analyze_file(text: str, family: str) -> dict[str, Any]:
    if family == "py":
        return analyze_python(text)
    if family == "go":
        return analyze_go(text)
    if family == "js":
        return analyze_js_ts(text)
    return analyze_generic(text, family)


# --------------------------------------------------------------------------
# import resolution
# --------------------------------------------------------------------------

CODE_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")


def find_go_modules(repo: Path, ignore_dirs: set[str]) -> dict[str, str]:
    """Map Go module path -> repo-relative directory for every go.mod."""
    modules: dict[str, str] = {}
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in ignore_dirs]
        if "go.mod" in files:
            mod_path = Path(root) / "go.mod"
            try:
                text = mod_path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            m = re.search(r"(?m)^module\s+(\S+)\s*$", text)
            if m:
                rel = Path(root).relative_to(repo).as_posix()
                modules[m.group(1)] = "" if rel == "." else rel
    return modules


def find_ts_aliases(repo: Path, ignore_dirs: set[str],
                    cfg: dict[str, Any]) -> dict[str, str]:
    """Map an import prefix (e.g. ``@/``) to a repo-relative directory.

    Reads ``compilerOptions.paths`` from every tsconfig*.json (``@/*`` ->
    ``./src/*`` is the common shape) and merges explicit
    ``ts_aliases`` from the config file, which win on conflict.
    """
    aliases: dict[str, str] = {}
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in ignore_dirs]
        for fname in files:
            if not (fname.startswith("tsconfig") and fname.endswith(".json")):
                continue
            try:
                data = json.loads((Path(root) / fname).read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            paths = data.get("compilerOptions", {}).get("paths", {})
            if not isinstance(paths, dict):
                continue
            for pattern, targets in paths.items():
                if not isinstance(targets, list) or not targets:
                    continue
                target = str(targets[0]).replace("*", "")
                base = Path(root) / target
                try:
                    rel = base.relative_to(repo).as_posix()
                except ValueError:
                    continue
                prefix = pattern.replace("*", "")
                aliases[prefix] = rel
    for k, v in (cfg.get("ts_aliases") or {}).items():
        aliases[str(k)] = str(v)
    return aliases


def _resolve_ts_file(base: str, all_files_set: set[str]) -> str | None:
    """Resolve a bare module path to a source file, or None."""
    if base in all_files_set:
        return base
    for ext in CODE_EXTS:
        cand = base + ext
        if cand in all_files_set:
            return cand
        cand = f"{base}/index{ext}"
        if cand in all_files_set:
            return cand
    return None


def resolve_local_imports(
    rel_path: str,
    family: str,
    raw_imports: list[str],
    all_files_set: set[str],
    stem_index: dict[str, list[str]],
    go_modules: dict[str, str],
    ts_aliases: dict[str, str],
    unresolved: list[dict[str, str]],
) -> list[str]:
    """Resolve raw imports to local graph nodes.

    Returns graph node ids: source files for Python/JS/TS, package
    directories for Go (Go cycles only exist at package level).
    Unresolvable relative/aliased code imports are recorded in
    ``unresolved`` so parser blind spots stay visible instead of
    silently dropping edges.
    """
    targets: set[str] = set()
    cur_dir = Path(rel_path).parent

    for imp in raw_imports:
        if family == "py":
            if imp.startswith("."):
                dots = len(imp) - len(imp.lstrip("."))
                rem = imp.lstrip(".")
                base = cur_dir
                for _ in range(max(0, dots - 1)):
                    base = base.parent
                parts = rem.split(".") if rem else []
                cand_base = base.joinpath(*parts) if parts else base
            else:
                parts = imp.split(".")
                cand_base = Path(*parts)
            # Try the most specific target first, then progressively
            # shorter prefixes (the last segment may be a symbol imported
            # from the parent package's __init__.py).
            probe = cand_base
            matched = False
            while True:
                for cand in (f"{probe.as_posix()}.py",
                             f"{probe.as_posix()}/__init__.py"):
                    norm = os.path.normpath(cand).replace("\\", "/")
                    if norm in all_files_set and norm != rel_path:
                        targets.add(norm)
                        matched = True
                        break
                if matched or len(probe.parts) <= 1:
                    break
                probe = probe.parent
            if not matched and not imp.startswith("."):
                for prefix in ("backend", "server", "api", "src", "app"):
                    cand = f"{prefix}/{cand_base.as_posix()}.py"
                    norm = os.path.normpath(cand).replace("\\", "/")
                    if norm in all_files_set and norm != rel_path:
                        targets.add(norm)
                        matched = True
                        break
            if not matched and not imp.startswith("."):
                tail = imp.split(".")[-1]
                if tail in stem_index and len(stem_index[tail]) == 1:
                    t = stem_index[tail][0]
                    if t != rel_path and t.endswith(".py"):
                        targets.add(t)

        elif family == "js":
            if imp.startswith("."):
                base = os.path.normpath((cur_dir / imp).as_posix()).replace("\\", "/")
                resolved = _resolve_ts_file(base, all_files_set)
                if resolved and resolved != rel_path:
                    targets.add(resolved)
                elif not any(imp.endswith(e) for e in
                             (".css", ".scss", ".less", ".svg", ".png",
                              ".jpg", ".json", ".html", ".md", ".wasm")):
                    unresolved.append({"from": rel_path, "import": imp,
                                       "reason": "relative target not found"})
            elif any(imp.startswith(p) for p in ts_aliases):
                for prefix, root in ts_aliases.items():
                    if imp.startswith(prefix):
                        base = os.path.normpath(
                            (Path(root) / imp[len(prefix):]).as_posix()
                        ).replace("\\", "/")
                        resolved = _resolve_ts_file(base, all_files_set)
                        if resolved and resolved != rel_path:
                            targets.add(resolved)
                        else:
                            unresolved.append(
                                {"from": rel_path, "import": imp,
                                 "reason": "aliased target not found"})
                        break
            # Bare imports (react, lodash, ...) are external: ignored.

        elif family == "go":
            for mod_path, mod_dir in go_modules.items():
                if imp == mod_path or imp.startswith(mod_path + "/"):
                    rest = imp[len(mod_path):].strip("/")
                    pkg = f"{mod_dir}/{rest}" if mod_dir else rest
                    pkg = os.path.normpath(pkg).replace("\\", "/")
                    if pkg:
                        targets.add(pkg)
                    break
            # Anything else (stdlib, third-party) is external: ignored.

    return sorted(targets)


# --------------------------------------------------------------------------
# cycles, layer rules, git behaviour
# --------------------------------------------------------------------------

def find_tarjan_cycles(graph: dict[str, list[str]]) -> list[list[str]]:
    index_counter = [0]
    stack: list[str] = []
    on_stack: set[str] = set()
    index: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    sys.setrecursionlimit(max(sys.getrecursionlimit(), len(graph) * 4 + 1000))

    def strongconnect(node: str) -> None:
        index[node] = index_counter[0]
        lowlink[node] = index_counter[0]
        index_counter[0] += 1
        stack.append(node)
        on_stack.add(node)
        for nxt in graph.get(node, []):
            if nxt not in index:
                strongconnect(nxt)
                lowlink[node] = min(lowlink[node], lowlink[nxt])
            elif nxt in on_stack:
                lowlink[node] = min(lowlink[node], index[nxt])
        if lowlink[node] == index[node]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == node:
                    break
            if len(comp) > 1:
                sccs.append(sorted(comp))

    for n in sorted(graph.keys()):
        if n not in index:
            strongconnect(n)
    return sccs


def check_layer_rules(
    graph: dict[str, list[str]], rules: list[dict[str, Any]]
) -> list[dict[str, str]]:
    violations: list[dict[str, str]] = []
    for rule in rules:
        src_glob = str(rule.get("from", ""))
        dst_glob = str(rule.get("forbid", ""))
        name = str(rule.get("name", f"{src_glob} -x-> {dst_glob}"))
        except_globs = [str(g) for g in rule.get("except", []) or []]
        if not src_glob or not dst_glob:
            continue
        for src, targets in graph.items():
            if not glob_match(src, src_glob):
                continue
            if any(glob_match(src, g) for g in except_globs):
                continue
            for dst in targets:
                # Intra-package imports (a Go file importing its own
                # package directory) are not layer crossings.
                if str(Path(src).parent) == dst:
                    continue
                # A Go dependency is a bare package directory, so also
                # test it with a trailing slash: the forbid pattern
                # "backend/internal/httpapi/**" must match the directory
                # itself, not only files beneath it.
                if glob_match(dst, dst_glob) or glob_match(dst + "/", dst_glob):
                    violations.append({"rule": name, "from": src, "to": dst})
    return violations


def collect_git_behavior(
    repo: Path, days: int, tracked_files: set[str]
) -> tuple[dict[str, int], dict[str, float], int, int]:
    """Return (commit_freq, change_coupling, total_commits, loop_commits).

    Commits whose subject contains ``arch-loop`` are the feedback
    loop's own scaffolding/refactor commits in the worktree copy; they
    are excluded from the hotspot signal and counted separately, so
    the loop's own activity can never flip a shallow-history repo
    into ``hotspot_mode: git`` or crown its own touched files as
    hotspots.
    """
    freq: dict[str, int] = defaultdict(int)
    cochange: dict[tuple[str, str], int] = defaultdict(int)
    total_commits = 0
    loop_commits = 0
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), "log", f"--since={days} days ago",
             "--name-only", "--pretty=format:__COMMIT__:%H %s"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if proc.returncode != 0:
            return {}, {}, 0, 0
    except (OSError, subprocess.SubprocessError):
        return {}, {}, 0, 0

    commit_files: list[str] = []
    commit_is_loop = False

    def flush_commit(files: list[str]) -> None:
        if commit_is_loop:
            return
        uniq = sorted({f for f in files if f in tracked_files})
        if not uniq or len(uniq) > 40:
            return
        for f in uniq:
            freq[f] += 1
        for i in range(len(uniq)):
            for j in range(i + 1, len(uniq)):
                a, b = uniq[i], uniq[j]
                if Path(a).parent != Path(b).parent:
                    cochange[(a, b)] += 1

    for line in proc.stdout.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("__COMMIT__:"):
            if commit_files:
                flush_commit(commit_files)
            commit_files = []
            subject = s[len("__COMMIT__:"):].strip()
            # subject is "<sha> <subject>"; loop commits are excluded.
            commit_is_loop = "arch-loop" in subject.lower()
            if commit_is_loop:
                loop_commits += 1
            else:
                total_commits += 1
        else:
            commit_files.append(s.replace("\\", "/"))
    if commit_files:
        flush_commit(commit_files)

    max_coupling: dict[str, float] = defaultdict(float)
    for (a, b), count in cochange.items():
        if count < 2:
            continue
        ratio_a = count / max(1, freq[a])
        ratio_b = count / max(1, freq[b])
        max_coupling[a] = max(max_coupling[a], round(ratio_a, 3))
        max_coupling[b] = max(max_coupling[b], round(ratio_b, 3))

    return dict(freq), dict(max_coupling), total_commits, loop_commits


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(float(s[int(k)]), 2)
    return round(float(s[f] * (c - k) + s[c] * (k - f)), 2)


# --------------------------------------------------------------------------
# main collection
# --------------------------------------------------------------------------

def collect(repo: Path, cfg: dict[str, Any]) -> dict[str, Any]:
    ignore_dirs = set(DEFAULT_IGNORE_DIRS) | set(cfg.get("ignore_dirs", []))
    ignore_globs = [str(g) for g in cfg.get("ignore_globs", [])]
    git_days = int(cfg.get("git_history_days", 180))
    warnings: list[str] = []

    discovered: list[Path] = []
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in ignore_dirs and not d.startswith(".git")]
        for fname in files:
            fpath = Path(root) / fname
            if fpath.suffix.lower() not in SOURCE_EXTS:
                continue
            rel = fpath.relative_to(repo).as_posix()
            if any(glob_match(rel, g) for g in ignore_globs):
                continue
            discovered.append(fpath)

    all_rel_set = {p.relative_to(repo).as_posix() for p in discovered}
    stem_index: dict[str, list[str]] = defaultdict(list)
    for rel in all_rel_set:
        stem_index[Path(rel).stem].append(rel)

    go_modules = find_go_modules(repo, ignore_dirs)
    ts_aliases = find_ts_aliases(repo, ignore_dirs, cfg)
    unresolved: list[dict[str, str]] = []

    file_records: dict[str, dict[str, Any]] = {}
    graph: dict[str, list[str]] = {}
    go_package_files: dict[str, list[str]] = defaultdict(list)
    fan_in: dict[str, int] = defaultdict(int)

    for fpath in sorted(discovered):
        rel = fpath.relative_to(repo).as_posix()
        ext = fpath.suffix.lower()
        fam = lang_family(ext)
        text = fpath.read_text(encoding="utf-8", errors="ignore")
        is_test = bool(TEST_PATH_RE.search(rel))
        if is_test:
            # Count assertions on comment/string-stripped code: the word
            # "assertion" inside a comment must not count as an
            # assertion (it did before this fix).
            if fam == "py":
                code_only = re.sub(r"(?m)#.*$", "", text)
            else:
                code_only = strip_c_like(
                    text, template_literals=(fam == "js")
                )
            assertions = len(ASSERTION_RE.findall(code_only))
        else:
            assertions = 0
        stats = analyze_file(text, fam)
        if fam == "py":
            # Python LOC: non-blank, non-comment lines.
            loc = sum(
                1 for line in text.splitlines()
                if line.strip() and not line.strip().startswith("#")
            )
        elif fam in ("go", "js"):
            loc = count_loc(
                strip_c_like(text, template_literals=(fam == "js"))
            )
        else:
            loc = count_loc(strip_c_like(text, template_literals=False))
        local_deps = resolve_local_imports(
            rel, fam, stats.pop("raw_imports", []), all_rel_set,
            stem_index, go_modules, ts_aliases, unresolved,
        )
        if fam == "go":
            pkg_dir = str(Path(rel).parent)
            go_package_files[pkg_dir].append(rel)
        if not is_test:
            graph[rel] = local_deps
            for dep in local_deps:
                fan_in[dep] += 1
        file_records[rel] = {
            "path": rel,
            "lang": fam,
            "is_test": is_test,
            "loc": loc,
            "assertions": assertions,
            "fan_out": len(local_deps),
            "fan_in": 0,
            "deps": local_deps,
            **stats,
        }

    for rel, rec in file_records.items():
        fi = fan_in.get(rel, 0)
        if rec["lang"] == "go":
            # A Go file's fan-in is the fan-in of its package.
            fi = fan_in.get(str(Path(rel).parent), 0)
        fo = rec["fan_out"]
        rec["fan_in"] = fi
        rec["instability"] = round(fo / (fi + fo), 3) if (fi + fo) > 0 else 0.0
        rec["is_shallow_candidate"] = (
            not rec["is_test"]
            and 0 < rec["loc"] <= 20
            and rec["public_exports"] >= 1
            and rec["cyclomatic_complexity"] <= 2
            and not rel.endswith("__init__.py")
            and not rel.endswith("index.ts")
            and not rel.endswith("index.js")
        )

    # Cycle detection: file-level for Python/TS/JS; package-level for Go.
    file_graph = {
        src: [d for d in deps if d in all_rel_set]
        for src, deps in graph.items()
    }
    file_cycles = find_tarjan_cycles(file_graph)
    go_pkg_graph: dict[str, list[str]] = {}
    for pkg, files in go_package_files.items():
        deps: set[str] = set()
        for f in files:
            deps.update(d for d in graph.get(f, []) if d in go_package_files)
        deps.discard(pkg)
        go_pkg_graph[pkg] = sorted(deps)
    go_cycles = find_tarjan_cycles(go_pkg_graph)
    cycles = (
        [{"scope": "file", "nodes": c} for c in file_cycles]
        + [{"scope": "go-package", "nodes": c} for c in go_cycles]
    )

    layer_violations = check_layer_rules(graph, cfg.get("layer_rules", []))
    source_files = [r for r in file_records.values() if not r["is_test"]]
    test_files = [r for r in file_records.values() if r["is_test"]]

    git_freq, git_coupling, total_commits, loop_commits = collect_git_behavior(
        repo, git_days, {r["path"] for r in source_files}
    )
    if loop_commits:
        warnings.append(
            f"git_loop_commits_excluded: {loop_commits} commit(s) with "
            "'arch-loop' in the subject were excluded from the hotspot "
            "signal (loop's own scaffolding/refactor commits)"
        )
    git_usable = total_commits >= MIN_GIT_COMMITS_FOR_HOTSPOTS
    hotspot_mode = "git" if git_usable else "structural"
    if not git_usable:
        warnings.append(
            f"git_history_too_shallow: only {total_commits} commit(s) in "
            f"the last {git_days} days (< {MIN_GIT_COMMITS_FOR_HOTSPOTS}); "
            "hotspot ranking falls back to pure structural debt "
            "(commit_freq is ignored, every file weights 1.0)"
        )
    if not test_files:
        warnings.append(
            "no_test_files: 0 test files found; safety_net subscore is 0 "
            "and Phase 2 must add characterization tests before any "
            "behaviour-changing refactor"
        )
    if unresolved:
        warnings.append(
            f"unresolved_imports: {len(unresolved)} relative/aliased "
            "import(s) could not be resolved to a local file; see "
            "unresolved_imports in this JSON"
        )

    max_freq = max(git_freq.values(), default=1) or 1
    max_ccn = max((r["cyclomatic_complexity"] for r in source_files), default=1) or 1
    max_fo = max((r["fan_out"] for r in source_files), default=1) or 1
    max_loc = max((r["loc"] for r in source_files), default=1) or 1

    for rec in source_files:
        p = rec["path"]
        cf = git_freq.get(p, 0)
        cc = git_coupling.get(p, 0.0)
        rec["commit_freq"] = cf
        rec["change_coupling"] = cc
        norm_freq = cf / max_freq if max_freq > 0 else 0.0
        norm_ccn = min(1.0, rec["cyclomatic_complexity"] / max(15.0, float(max_ccn)))
        norm_fo = min(1.0, rec["fan_out"] / max(8.0, float(max_fo)))
        norm_loc = min(1.0, rec["loc"] / max(300.0, float(max_loc)))
        debt = 0.40 * norm_ccn + 0.25 * norm_fo + 0.20 * cc + 0.15 * norm_loc
        weight = 0.30 + 0.70 * norm_freq if git_usable else 1.0
        rec["debt_score"] = round(debt * 100.0, 2)
        rec["hotspot_priority"] = round(weight * debt * 100.0, 2)

    hotspots = sorted(
        source_files, key=lambda r: r["hotspot_priority"], reverse=True
    )[:10]
    ccns = [float(r["cyclomatic_complexity"]) for r in source_files]
    fn_locs = [float(r["max_fn_loc"]) for r in source_files]
    oversized = [r for r in source_files if r["loc"] > 400]
    shallow = [r for r in source_files if r["is_shallow_candidate"]]
    high_fan_out = [r for r in source_files if r["fan_out"] >= 10]
    total_src_loc = sum(r["loc"] for r in source_files)
    total_test_loc = sum(r["loc"] for r in test_files)
    total_assertions = sum(r["assertions"] for r in test_files)

    summary = {
        "total_source_files": len(source_files),
        "total_test_files": len(test_files),
        "total_source_loc": total_src_loc,
        "total_test_loc": total_test_loc,
        "total_assertions": total_assertions,
        "test_to_source_ratio": round(total_test_loc / max(1, total_src_loc), 3),
        "avg_ccn": round(sum(ccns) / max(1, len(ccns)), 2),
        "p90_ccn": percentile(ccns, 90),
        "max_ccn": max(ccns) if ccns else 0.0,
        "p90_max_fn_loc": percentile(fn_locs, 90),
        "oversized_file_count": len(oversized),
        "oversized_file_ratio": round(len(oversized) / max(1, len(source_files)), 4),
        "shallow_file_count": len(shallow),
        "shallow_file_ratio": round(len(shallow) / max(1, len(source_files)), 4),
        "high_fan_out_count": len(high_fan_out),
        "cycle_count": len(cycles),
        "layer_violation_count": len(layer_violations),
        "git_commits_analyzed": total_commits,
        "git_loop_commits_excluded": loop_commits,
        "git_history_usable": git_usable,
        "hotspot_mode": hotspot_mode,
        "top10_avg_debt": round(
            sum(h["debt_score"] for h in hotspots) / max(1, len(hotspots)), 2
        ),
        "unresolved_import_count": len(unresolved),
        "go_modules": go_modules,
        "ts_aliases": ts_aliases,
    }

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "repo": str(repo.resolve()),
        "summary": summary,
        "warnings": warnings,
        "circular_dependencies": cycles,
        "layer_violations": layer_violations,
        "unresolved_imports": unresolved[:50],
        "hotspot_top10": [
            {
                "path": h["path"],
                "loc": h["loc"],
                "cyclomatic_complexity": h["cyclomatic_complexity"],
                "max_fn_loc": h["max_fn_loc"],
                "fan_in": h["fan_in"],
                "fan_out": h["fan_out"],
                "commit_freq": h["commit_freq"],
                "change_coupling": h["change_coupling"],
                "debt_score": h["debt_score"],
                "hotspot_priority": h["hotspot_priority"],
            }
            for h in hotspots
        ],
        "files": file_records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect deterministic architecture metrics."
    )
    parser.add_argument("--repo", default=".", help="Path to repository root")
    parser.add_argument(
        "--config", default=None,
        help="Config YAML/JSON path. Explicit relative paths resolve "
             "against the CWD and must exist (missing file is a hard "
             "error). When omitted, <repo>/.arch-loop.yaml is used if "
             "present, else built-in defaults.",
    )
    parser.add_argument(
        "--out", default="", help="Output JSON file path (default: stdout)"
    )
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    if not repo.exists():
        print(
            json.dumps({"error": f"Repo path does not exist: {repo}"}),
            file=sys.stderr,
        )
        return 1

    cfg_path = resolve_config_path(args.config, repo)
    if args.config and (cfg_path is None or not cfg_path.exists()):
        print(
            f"error: config file not found: {args.config} "
            f"(resolved to {cfg_path}); refusing to run with silently "
            "empty defaults (layer_rules/thresholds would be dropped)",
            file=sys.stderr,
        )
        return 2
    cfg = load_simple_config(cfg_path) if cfg_path else {}

    result = collect(repo, cfg)
    if cfg_path is None:
        result.setdefault("warnings", []).append(
            "no_config_file: no .arch-loop.yaml found; using built-in "
            "defaults (no layer_rules, target_health_score 85)"
        )
    result["config_file"] = str(cfg_path) if cfg_path else None
    payload = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
