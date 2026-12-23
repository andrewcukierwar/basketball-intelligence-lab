"""Eval-only lineage guard for market lines (#489), mirroring test_audit_checkpoint2_lineage.

No training/feature module anywhere under src/bil may import the market-eval
store or reference its path; the only sanctioned consumers are the store
itself, the capture job that records into it, and the #489 evaluation scorer.
Scan shape mirrors the checkpoint-2 EPM guard (all of src/bil, alias-aware).
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_IMPORTERS = {
    "src/bil/data/market_eval.py",
    "src/bil/data/local_capture.py",
    "src/bil/models/availability_489_eval.py",
    "src/bil/data/market_eval_history.py",
    "src/bil/data/market_eval_season.py",
    "src/bil/evaluation/m12_season_2026_market.py",
    "src/bil/evaluation/track_market.py",
}
MARKET_NAMES = ("market_eval",)


def _offenders() -> tuple[list[str], list[str]]:
    import_offenders: list[str] = []
    path_offenders: list[str] = []
    for path in sorted((ROOT / "src" / "bil").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel in ALLOWED_IMPORTERS:
            continue
        text = path.read_text(encoding="utf-8")
        if "market-eval" in text or "market_eval" in text:
            path_offenders.append(rel)
        tree = ast.parse(text, filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if any(name in alias.name for name in MARKET_NAMES):
                        import_offenders.append(f"{rel}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if any(name in mod for name in MARKET_NAMES) or any(
                    alias.name in MARKET_NAMES for alias in node.names
                ):
                    import_offenders.append(f"{rel}:{node.lineno}")
    return import_offenders, path_offenders


def test_no_module_outside_allowlist_imports_market_eval():
    import_offenders, _path_offenders = _offenders()
    assert import_offenders == []


def test_no_module_outside_allowlist_references_the_market_store():
    _import_offenders, path_offenders = _offenders()
    assert path_offenders == []
