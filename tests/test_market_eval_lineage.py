"""Eval-only lineage guard for market lines (#489), mirroring test_audit_checkpoint2_lineage.

No training/feature module may import the market-eval store or reference its
path; the only sanctioned consumers are the store itself, the capture job that
records into it, and the #489 evaluation scorer.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_IMPORTERS = {
    "src/bil/data/market_eval.py",
    "src/bil/data/local_capture.py",
    "src/bil/models/availability_489_eval.py",
}
SCAN_ROOTS = ("src/bil/data", "src/bil/features", "src/bil/models", "src/bil/evaluation")


def _import_offenders() -> list[str]:
    offenders: list[str] = []
    for base in SCAN_ROOTS:
        for path in sorted((ROOT / base).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel in ALLOWED_IMPORTERS:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                modules: list[str] = []
                if isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                elif isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                for module in modules:
                    if module == "bil.data.market_eval" or module.startswith(
                        "bil.data.market_eval."
                    ):
                        offenders.append(f"{rel}:{node.lineno}:{module}")
    return offenders


def test_no_training_or_feature_module_imports_market_eval():
    assert _import_offenders() == []


def test_no_feature_or_model_code_references_the_market_store_path():
    offenders: list[str] = []
    for base in ("src/bil/features", "src/bil/models"):
        for path in sorted((ROOT / base).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel in ALLOWED_IMPORTERS:
                continue
            text = path.read_text(encoding="utf-8")
            if "market-eval" in text or "market_eval" in text:
                offenders.append(rel)
    assert offenders == []
