"""Repo-wide guard (#691): no module under ``src/`` may use the scipy LAPACK
Cholesky family (``cho_factor``, ``cho_solve``, ``cholesky``,
``cho_solve_banded``, ``cholesky_banded``).

Why: with the local macOS venv (scipy 1.18.1, Accelerate backend),
``scipy.linalg.cho_factor``/``cho_solve``/``cholesky`` corrupt the heap on
large SPD matrices and can silently return wrong fits (see #683 review and
``docs/research/scipy-cholesky-exposure-issue-691.md``). New code must use
``numpy.linalg.cholesky`` + ``scipy.linalg.solve_triangular`` (or the direct
LAPACK path already in ``bil/models/pulse/ridge.py``). ``numpy``'s own
``cholesky`` is not banned.

Detection is alias-aware AST scanning (imports, ``from``-imports including
aliases and star imports, attribute uses such as ``scipy.linalg.cho_factor``
or ``linalg.cho_solve``, bare names bound by a banned from-import,
``getattr(<scipy.linalg>, "<banned>")``, literal dynamic forms
``importlib.import_module("scipy.linalg").<banned>`` /
``__import__("scipy.linalg", ...).<banned>`` (including bound
``import_module`` aliases and assignment aliases such as
``m = import_module("scipy.linalg")``), ``getattr(scipy, "linalg").<banned>``,
and simple assignment aliases at module or function level such as
``linalg = scipy.linalg; linalg.cho_factor`` or
``f = scipy.linalg.cho_factor``). The allowlist is exact per
(file, banned-name): a second test fails if an allowlisted file stops using
a name, so the list cannot rot.

Residual limitation: fully dynamic or computed names are NOT caught — e.g.
attribute or module strings built at runtime (``"cho_" + "factor"``,
f-strings, variables holding computed strings), ``exec``/``eval``,
``__dict__`` lookups, tuple-unpacking aliases, and names bound via
parameters, ``with`` blocks, or loops. Only literal forms are detected.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

BANNED = {
    "cho_factor",
    "cho_solve",
    "cholesky",
    "cho_solve_banded",
    "cholesky_banded",
}

# Freeze-pinned; see #691. lebron/rapm.py is hashed by lebron-freeze-v2 (and
# other freezes), so its solver cannot be edited in place; the replay in
# docs/research/scipy-cholesky-exposure-issue-691.md measured its exposure.
ALLOWLIST: dict[str, set[str]] = {
    "src/bil/models/lebron/rapm.py": {"cho_factor", "cho_solve"},
}


def _dotted_chain(node: ast.AST) -> list[str] | None:
    """``a.b.c`` -> ``[a, b, c]`` when rooted at a plain name, else None."""
    parts: list[str] = []
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
        parts.reverse()
        return parts
    return None


def _scan_file(path: Path, rel: str) -> tuple[set[str], list[str]]:
    """Banned scipy.linalg Cholesky names used in one file, with hit details."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    bindings: dict[str, str] = {}  # local name -> canonical module path
    from_imports: dict[str, str] = {}  # local name -> banned name (scipy.linalg)
    import_funcs: set[str] = set()  # local names bound to importlib.import_module
    found: set[str] = set()
    details: list[str] = []

    def hit(name: str, lineno: int, form: str) -> None:
        found.add(name)
        details.append(f"{rel}:{lineno}: {name} ({form})")

    def resolve(node: ast.AST) -> str | None:
        """Canonical dotted path of an expression, for literal forms only.

        Handles plain/attribute chains via import bindings, assignment-bound
        names (added to ``bindings``/``from_imports``/``import_funcs``),
        ``getattr(<expr>, "<literal>")`` calls, and literal-module
        ``import_module``/``__import__`` calls. Anything computed at runtime
        resolves to None.
        """
        if isinstance(node, ast.Name):
            if node.id in from_imports:
                return f"scipy.linalg.{from_imports[node.id]}"
            if node.id in import_funcs:
                return "importlib.import_module"
            return bindings.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            base = resolve(node.value)
            return f"{base}.{node.attr}" if base is not None else None
        if isinstance(node, ast.Call):
            module = import_call_module(node)
            if module is not None:
                return module
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
            ):
                base = resolve(node.args[0])
                return f"{base}.{node.args[1].value}" if base is not None else None
        return None

    def import_call_module(node: ast.Call) -> str | None:
        """Literal module string of an importlib/__import__ call, if any."""
        func = node.func
        is_import_call = (
            isinstance(func, ast.Name) and (func.id in import_funcs or func.id == "__import__")
        ) or (
            isinstance(func, ast.Attribute)
            and func.attr == "import_module"
            and resolve(func.value) == "importlib"
        )
        if not is_import_call:
            return None
        arg: ast.expr | None = node.args[0] if node.args else None
        if arg is None:  # import_module(name="scipy.linalg")
            for keyword in node.keywords:
                if keyword.arg == "name":
                    arg = keyword.value
                    break
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return arg.value
        return None

    # Pass 1: collect import bindings (whole-tree walk; scope-insensitive is
    # fine for a guard).
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    bindings[alias.asname] = alias.name
                else:
                    bindings[alias.name.split(".")[0]] = alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                local = alias.asname or alias.name
                if mod == "scipy.linalg" and alias.name == "*":
                    hit("*", node.lineno, "star import from scipy.linalg")
                    for banned in BANNED:  # a star import binds every public name
                        from_imports.setdefault(banned, banned)
                elif mod == "scipy.linalg":
                    if alias.name in BANNED:
                        from_imports[local] = alias.name
                        hit(alias.name, node.lineno, f"from scipy.linalg import {alias.name}")
                elif mod == "scipy" and alias.name == "linalg":
                    bindings[local] = "scipy.linalg"
                elif mod == "scipy" and alias.name in BANNED:
                    from_imports[local] = alias.name
                    hit(alias.name, node.lineno, f"from scipy import {alias.name}")
                elif mod == "importlib" and alias.name == "import_module":
                    import_funcs.add(local)

    # Pass 1.5: simple assignment aliases (module- and function-level),
    # iterated to a fixpoint so chains (b = a) resolve. Only plain-name
    # targets (`x = ...`, `x: T = ...`, `x = y = ...`) are followed;
    # tuple unpacking is a documented limitation.
    assignments: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    assignments.append((target.id, node.value))
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            assignments.append((node.target.id, node.value))
    for _ in range(len(assignments) + 1):
        changed = False
        for name, expr_value in assignments:
            resolved = resolve(expr_value)
            if resolved in ("scipy", "scipy.linalg") and bindings.get(name) != resolved:
                bindings[name] = resolved
                changed = True
            elif resolved == "importlib.import_module" and name not in import_funcs:
                import_funcs.add(name)
                changed = True
            elif resolved is not None and resolved.startswith("scipy.linalg."):
                banned = resolved.rsplit(".", 1)[-1]
                if banned in BANNED and from_imports.get(name) != banned:
                    from_imports[name] = banned
                    changed = True
        if not changed:
            break

    # Pass 2: attribute uses, bare from-imported/assigned names, getattr
    # forms, and __import__ fromlist literals.
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in BANNED:
            if resolve(node.value) == "scipy.linalg":
                chain = _dotted_chain(node)
                hit(node.attr, node.lineno, ".".join(chain) if chain else f".{node.attr} (call)")
        elif isinstance(node, ast.Name) and node.id in from_imports:
            hit(from_imports[node.id], node.lineno, f"name {node.id}")
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
            and node.args[1].value in BANNED
            and resolve(node.args[0]) == "scipy.linalg"
        ):
            hit(node.args[1].value, node.lineno, "getattr(scipy.linalg, ...)")
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "__import__"
            and import_call_module(node) == "scipy.linalg"
        ):
            for keyword in node.keywords:
                if keyword.arg == "fromlist" and isinstance(keyword.value, (ast.List, ast.Tuple)):
                    for elt in keyword.value.elts:
                        if isinstance(elt, ast.Constant) and elt.value in BANNED:
                            hit(str(elt.value), node.lineno, "__import__ fromlist")
    return found, details


def _scan_src(src_root: Path) -> tuple[dict[str, set[str]], list[str]]:
    """Map of repo-relative path -> banned names, plus per-hit details."""
    found: dict[str, set[str]] = {}
    details: list[str] = []
    for path in sorted(src_root.rglob("*.py")):
        rel = path.relative_to(src_root.parent).as_posix()
        names, hits = _scan_file(path, rel)
        details.extend(hits)
        if names:
            found[rel] = names
    return found, details


def test_no_scipy_cholesky_outside_allowlist() -> None:
    found, details = _scan_src(SRC)
    offenders = {
        rel: sorted(names) for rel, names in sorted(found.items()) if ALLOWLIST.get(rel) != names
    }
    assert offenders == {}, (
        "scipy.linalg Cholesky-family use outside the freeze-pinned allowlist "
        f"(#691): {offenders}; hits={details}. Use numpy.linalg.cholesky + "
        "scipy.linalg.solve_triangular instead."
    )


def test_scipy_cholesky_allowlist_is_exact_and_current() -> None:
    found, _details = _scan_src(SRC)
    stale = {
        rel: {"allowlisted": sorted(names), "found": sorted(found.get(rel, set()))}
        for rel, names in sorted(ALLOWLIST.items())
        if found.get(rel) != names
    }
    assert stale == {}, (
        "allowlist entries no longer match actual use (update ALLOWLIST; "
        f"freeze-pinned entries: see #691): {stale}"
    )


# --- Scanner self-tests on synthetic sources (data-free, tmp_path only) ------


def _scan_snippet(tmp_path: Path, source: str) -> dict[str, set[str]]:
    src = tmp_path / "src" / "bil"
    src.mkdir(parents=True, exist_ok=True)
    (src / "mod.py").write_text(source, encoding="utf-8")
    found, _details = _scan_src(tmp_path / "src")
    return found


def test_scanner_flags_scipy_forms(tmp_path: Path) -> None:
    cases = {
        "import scipy.linalg\nx = scipy.linalg.cho_factor(a)\n": {"cho_factor"},
        "import scipy.linalg as sla\nx = sla.cho_solve(f, b)\n": {"cho_solve"},
        "from scipy import linalg\nx = linalg.cholesky(a)\n": {"cholesky"},
        "from scipy.linalg import cho_factor\nx = cho_factor(a)\n": {"cho_factor"},
        "from scipy.linalg import cho_solve as cs\nx = cs(f, b)\n": {"cho_solve"},
        "import scipy\nx = scipy.linalg.cholesky_banded(ab)\n": {"cholesky_banded"},
        "from scipy.linalg import *\nx = cho_factor(a)\n": {"*", "cho_factor"},
        "from scipy import linalg\nx = getattr(linalg, 'cho_solve_banded')(f, b)\n": {
            "cho_solve_banded"
        },
        # Literal dynamic forms (review r1 blocker).
        "import importlib\nx = importlib.import_module('scipy.linalg').cho_factor(a)\n": {
            "cho_factor"
        },
        "from importlib import import_module\nx = import_module('scipy.linalg').cho_solve(f, b)\n": {
            "cho_solve"
        },
        "from importlib import import_module as im\nx = im('scipy.linalg').cholesky(a)\n": {
            "cholesky"
        },
        "import importlib as il\nx = il.import_module('scipy.linalg').cho_factor(a)\n": {
            "cho_factor"
        },
        "x = __import__('scipy.linalg').cho_factor(a)\n": {"cho_factor"},
        "x = __import__('scipy.linalg', fromlist=['cho_solve']).cho_solve(f, b)\n": {"cho_solve"},
        "import scipy\nx = getattr(scipy, 'linalg').cho_factor(a)\n": {"cho_factor"},
        "import importlib\nx = getattr(importlib.import_module('scipy.linalg'), 'cho_factor')(a)\n": {
            "cho_factor"
        },
        # Assignment aliases (module- and function-level).
        "import scipy.linalg\nlinalg = scipy.linalg\nx = linalg.cho_factor(a)\n": {"cho_factor"},
        "import scipy.linalg\ndef g():\n    linalg = scipy.linalg\n    return linalg.cho_solve(f, b)\n": {
            "cho_solve"
        },
        "import scipy.linalg\nf = scipy.linalg.cho_factor\nx = f(a)\n": {"cho_factor"},
        "import importlib\nm = importlib.import_module('scipy.linalg')\nx = m.cholesky(a)\n": {
            "cholesky"
        },
    }
    for source, expected in cases.items():
        found = _scan_snippet(tmp_path, source)
        assert found == {"src/bil/mod.py": expected}, (source, found)


def test_scanner_allows_numpy_and_unrelated_names(tmp_path: Path) -> None:
    source = (
        "import importlib\n"
        "import numpy as np\n"
        "from scipy.linalg import solve_triangular\n"
        "npla = np.linalg\n"
        "L = np.linalg.cholesky(a)\n"
        "L2 = npla.cholesky(a)\n"
        "M = importlib.import_module('numpy.linalg')\n"
        "L3 = M.cholesky(a)\n"
        "f = np.linalg.cholesky\n"
        "y = solve_triangular(L, b, lower=True)\n"
        "def _solve_from_cholesky(c, rhs):\n"
        "    return rhs\n"
    )
    assert _scan_snippet(tmp_path, source) == {}
