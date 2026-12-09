"""Unit tests for ARC/LOKI freeze verification, benchmark binding, and paired ablation views (#459)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import bil.models.arc_loki.validation as val_mod
from bil.models.arc_loki.validation import (
    _sha256_file,
    compute_paired_possession_views,
    score_frozen,
    verify_benchmark_binding,
    verify_freeze,
)


def test_verify_freeze_detects_tampered_file(tmp_path: Path) -> None:
    code_file = tmp_path / "model.py"
    doc_file = tmp_path / "spec.md"
    man_file = tmp_path / "manifest.json"
    code_file.write_text("x = 1\n")
    doc_file.write_text("# spec\n")
    man_file.write_text("{}\n")

    freeze_path = tmp_path / "freeze.json"
    freeze_path.write_text(
        json.dumps(
            {
                "code_sha256": {"model.py": _sha256_file(code_file)},
                "docs_sha256": {"spec.md": _sha256_file(doc_file)},
                "manifests_sha256": {"manifest.json": _sha256_file(man_file)},
            }
        )
    )
    rec, sha = verify_freeze(freeze_path, root=tmp_path)
    assert len(sha) == 64
    assert rec["code_sha256"]["model.py"] == _sha256_file(code_file)

    # Tamper with code file -> verify_freeze must reject
    code_file.write_text("x = 2\n")
    with pytest.raises(ValueError, match="Freeze hash mismatch"):
        verify_freeze(freeze_path, root=tmp_path)


def test_verify_benchmark_binding_rejects_mismatched_freeze(tmp_path: Path) -> None:
    m11_out = tmp_path / "m11_results"
    m11_out.mkdir()
    (m11_out / "benchmark.json").write_text("{}")
    (m11_out / "manifest.json").write_text(
        json.dumps(
            {
                "adapter_config_hashes": {
                    "arc": "aaaa1111",
                    "loki": "aaaa1111",
                }
            }
        )
    )
    manifest = verify_benchmark_binding(m11_out, ("arc", "loki"), "aaaa1111")
    assert manifest["adapter_config_hashes"]["arc"] == "aaaa1111"

    # Reproduces the #459 bug: cached benchmark bound to old freeze hash must fail
    with pytest.raises(ValueError, match="Benchmark binding mismatch"):
        verify_benchmark_binding(m11_out, ("arc", "loki"), "bbbb2222")


def test_paired_possession_views_separate_level_offset_from_variance() -> None:
    rng = np.random.default_rng(123)
    n = 400
    y = rng.normal(112.0, 12.0, size=n)
    base_pred = 112.0 + rng.normal(0.0, 2.0, size=n)
    # Candidate has identical variance signal as reference, but a +5.0 constant level bias
    pred_cand = base_pred + 5.0
    pred_ref = base_pred.copy()
    clusters = np.repeat(np.arange(40, dtype=np.int64), 10)

    views = compute_paired_possession_views(
        y,
        pred_cand,
        pred_ref,
        intercept_cand=-5.0,
        intercept_ref=0.0,
        clusters=clusters,
    )
    # Matched view suffers ~+25 MSE from the +5 constant level bias
    assert views["matched"]["delta"] > 15.0
    # Calibrated view (with -5 dev intercept) cancels the constant bias identically
    assert views["calibrated"]["delta"] == pytest.approx(0.0, abs=1e-12)
    # Demeaned (var_mse analogue) cancels the constant bias identically
    assert views["demeaned"]["delta"] == pytest.approx(0.0, abs=1e-12)


def test_score_frozen_clears_stale_cache_and_enforces_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "val_out"
    stale_dir = out_dir / "m11_results"
    stale_dir.mkdir(parents=True)
    stale_marker = stale_dir / "stale.txt"
    stale_marker.write_text("old")

    monkeypatch.setattr(val_mod, "verify_freeze", lambda _p: ({"ablation_pairs": []}, "deadbeef"))
    monkeypatch.setattr(val_mod, "export_canonical_parquets", lambda _o, _h: {})

    saw_cleared = False

    def _fake_run(_dr: Path, _cache: Path, _base: Path, m11_out: Path, **_kw: object) -> None:
        nonlocal saw_cleared
        saw_cleared = not stale_marker.exists()
        m11_out.mkdir(parents=True, exist_ok=True)
        (m11_out / "benchmark.json").write_text("{}")
        (m11_out / "manifest.json").write_text(
            json.dumps({"adapter_config_hashes": {"loki": "wronghash"}})
        )

    monkeypatch.setattr(val_mod.m11_run, "run", _fake_run)

    with pytest.raises(ValueError, match="Benchmark binding mismatch"):
        score_frozen(tmp_path / "freeze.json", out_dir=out_dir, results_path=tmp_path / "out.json")
    assert saw_cleared
