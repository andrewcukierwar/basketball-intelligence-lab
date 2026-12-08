"""Model-neutral helpers for frozen M11 validations: code closure and harness dates.

A freeze record hashes the transitive `bil.*` import closure of a validation module. If one
model's validation imports another model's package for a helper, every edit to that package
breaks the first model's freeze. These helpers live here, outside any model package, so a
validation can use them without pulling `bil.models.bpm`, `bil.models.pipm` or any other
model into its closure (#424).

`import_closure` matches `bil.models.bpm.validation.import_closure`; `level_heads` and
`needed_dates` match `bil.models.pipm.validation`'s. Those copies stay where they are so the
BPM and PIPM freezes keep their hashes.
"""

from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# The M11 harness's LEBRON level series anchors every native possession head.
LEVEL_MODEL = "lebron"
# The seasons the M11 harness snapshots: 2021-22 to 2025-26.
SEASONS = (2021, 2022, 2023, 2024, 2025)


def _module_file(name: str) -> Path | None:
    base = ROOT / "src" / Path(*name.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def _imports(path: Path) -> set[str]:
    """Every `bil.*` module named by an import statement anywhere in the file."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names if a.name.split(".")[0] == "bil")
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            if node.module.split(".")[0] == "bil":
                found.add(node.module)
                found.update(f"{node.module}.{a.name}" for a in node.names)
    return found


def import_closure(roots: tuple[str, ...]) -> list[str]:
    """Sorted repo-relative paths of every module reachable from `roots`, with parent packages."""
    seen: set[str] = set()
    todo = list(roots)
    while todo:
        name = todo.pop()
        file = _module_file(name)
        if file is None or name in seen:
            continue  # an attribute imported from a module, not a module
        seen.add(name)
        todo.extend(_imports(file))
        if "." in name:
            todo.append(name.rsplit(".", 1)[0])  # the parent package's __init__
    files = [_module_file(n) for n in seen]
    return sorted(str(f.relative_to(ROOT)) for f in files if f is not None)


def _season(day: date) -> int:
    return day.year if day.month >= 8 else day.year - 1


def level_heads(cache: Path, model: str = LEVEL_MODEL) -> dict[tuple[int, date], float]:
    """The M11 cache's daily possession-head level for `model`, keyed by (season, date)."""
    import duckdb

    with duckdb.connect(str(cache / "replay.duckdb"), read_only=True) as db:
        rows = db.execute(
            "SELECT as_of_date, level FROM heads WHERE model_id = ?", [model]
        ).fetchall()
    return {(_season(d), d): float(level) for d, level in rows}


def needed_dates(cache: Path, seasons: tuple[int, ...] = SEASONS) -> list[tuple[int, date]]:
    """Every regular-season date the M11 harness snapshots in `seasons`."""
    import duckdb

    with duckdb.connect(str(cache / "replay.duckdb"), read_only=True) as db:
        days = db.execute(
            "SELECT DISTINCT as_of_date FROM heads WHERE model_id IN ('lebron', 'lebron_native')"
        ).fetchall()
    out = sorted({(_season(d), d) for (d,) in days})
    return [(s, d) for s, d in out if s in seasons]
