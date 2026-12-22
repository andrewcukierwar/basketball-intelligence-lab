"""Nothing else in the package may import the #783 line logger or name its store."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "src/bil/data/line_logger.py"
NAMES = ("line_logger", "line-logger")


def test_no_other_module_or_script_names_the_logger_or_its_store():
    paths = [p for p in (ROOT / "src/bil").rglob("*.py") if p != MODULE]
    paths += (ROOT / "scripts").rglob("*.py")
    assert len(paths) > 100
    offenders = [
        str(path.relative_to(ROOT))
        for path in paths
        if any(name in path.read_text(encoding="utf-8") for name in NAMES)
    ]
    assert offenders == []


def test_the_logger_imports_nothing_from_the_package():
    for node in ast.walk(ast.parse(MODULE.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            assert not any(alias.name.split(".")[0] == "bil" for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and (node.module or "").split(".")[0] != "bil"
