"""Unit tests for ARC/LOKI freeze verification, benchmark binding, and paired ablation views (#459)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

import bil.models.arc_loki.validation as val_mod
from bil.models.arc_loki.validation import (
    CODE_FILES,
    _sha256_file,
    compute_paired_possession_views,
    score_frozen,
    verify_benchmark_binding,
    verify_build_manifest_code_hashes,
    verify_freeze,
    write_freeze,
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


def test_write_freeze_enforces_build_manifest_code_hashes_and_resolves_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Create minimal fake repo tree with code, doc, and manifests
    for rel in (*CODE_FILES, "docs/research/arc-loki-methodology.md"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {rel}\n")

    code_hashes = {rel: _sha256_file(tmp_path / rel) for rel in CODE_FILES}
    arc_dir = tmp_path / "arc"
    loki_dir = tmp_path / "loki"
    aev_dir = tmp_path / "action_ev"
    for d in (arc_dir, loki_dir, aev_dir):
        d.mkdir(parents=True, exist_ok=True)

    (aev_dir / "manifest.json").write_text(
        json.dumps({"frozen_parent_year": 2022, "alpha_ast": 0.25, "alpha_foul": 0.5})
    )
    (arc_dir / "dev_selection.json").write_text(
        json.dumps(
            {
                "activity_window_days": 365,
                "h_lineup_seasons": 1.5,
                "h_box_seasons": 1.5,
                "k_ebv": 4000.0,
                "lambda_o": 2000.0,
                "lambda_d": 8000.0,
                "frozen_s_o": 1.46,
                "frozen_s_d": 2.33,
                "box_reg_h_box_seasons": 6.0,
                "box_reg_k_box": 500.0,
                "box_reg_frozen_s_o": 1.75,
                "box_reg_frozen_s_d": 3.55,
            }
        )
    )
    loki_base = {
        "code_sha256": code_hashes,
        "frozen_loki_scales": {"s_o": 0.79, "s_d": 1.11},
        "frozen_arm_scales": {"loki": {"s_o": 0.79, "s_d": 1.11}},
        "cov_beats_diag_pre2023": True,
        "cov_dev_mse": 0.84,
        "diag_dev_mse": 0.92,
    }
    (loki_dir / "manifest.json").write_text(json.dumps(loki_base))
    (loki_dir / "loki_fit.json").write_text("{}")

    man_files = (
        "action_ev/manifest.json",
        "arc/manifest.json",
        "arc/dev_selection.json",
        "loki/manifest.json",
        "loki/loki_fit.json",
    )

    # 0. Dirty working tree -> write_freeze must refuse before hashing or writing
    (arc_dir / "manifest.json").write_text(json.dumps({"code_sha256": code_hashes}))
    monkeypatch.setattr(val_mod, "_git_is_dirty", lambda *, root=tmp_path: True)
    with pytest.raises(RuntimeError, match="dirty working tree"):
        write_freeze(
            tmp_path / "freeze.json",
            root=tmp_path,
            arc_dir=arc_dir,
            loki_dir=loki_dir,
            action_ev_dir=aev_dir,
            manifest_files=man_files,
        )

    monkeypatch.setattr(val_mod, "_git_is_dirty", lambda *, root=tmp_path: False)

    # 1. Missing code_sha256 in arc manifest -> write_freeze must refuse
    (arc_dir / "manifest.json").write_text(json.dumps({"contract": "test"}))
    with pytest.raises(ValueError, match="missing 'code_sha256'"):
        write_freeze(
            tmp_path / "freeze.json",
            root=tmp_path,
            arc_dir=arc_dir,
            loki_dir=loki_dir,
            action_ev_dir=aev_dir,
            manifest_files=man_files,
        )

    # 2. Mismatched code_sha256 in arc manifest -> write_freeze must refuse
    bad_hashes = {**code_hashes, CODE_FILES[0]: "0" * 64}
    (arc_dir / "manifest.json").write_text(json.dumps({"code_sha256": bad_hashes}))
    with pytest.raises(ValueError, match="code_sha256 mismatch"):
        verify_build_manifest_code_hashes(
            {"code_sha256": bad_hashes}, code_hashes, label="arc/manifest.json"
        )
    with pytest.raises(ValueError, match="code_sha256 mismatch"):
        write_freeze(
            tmp_path / "freeze.json",
            root=tmp_path,
            arc_dir=arc_dir,
            loki_dir=loki_dir,
            action_ev_dir=aev_dir,
            manifest_files=man_files,
        )

    # 3. Matching code_sha256 -> succeeds and resolves tag SHAs via _git_rev_parse
    (arc_dir / "manifest.json").write_text(json.dumps({"code_sha256": code_hashes}))
    fake_refs = {
        "HEAD": "a" * 40,
        "m11c-prescoring-freeze": "d3dc1ea9cd33fe61bab4a2d475615c3f5bbfa765",
        "m11c-prescoring-freeze-initial": "0796efb8d3f0b66aa7f39378a6927a82e96b409f",
    }
    monkeypatch.setattr(val_mod, "_git_rev_parse", lambda ref, *, root=tmp_path: fake_refs[ref])
    rec = write_freeze(
        tmp_path / "freeze.json",
        root=tmp_path,
        arc_dir=arc_dir,
        loki_dir=loki_dir,
        action_ev_dir=aev_dir,
        manifest_files=man_files,
    )
    assert rec["prescoring_tags"]["m11c-prescoring-freeze"] == fake_refs["m11c-prescoring-freeze"]
    assert (
        rec["prescoring_tags"]["m11c-prescoring-freeze-initial"]
        == fake_refs["m11c-prescoring-freeze-initial"]
    )

    # 4. Existing freeze file -> write_freeze must refuse to overwrite
    with pytest.raises(FileExistsError, match="Refusing to overwrite existing freeze record"):
        write_freeze(
            tmp_path / "freeze.json",
            root=tmp_path,
            arc_dir=arc_dir,
            loki_dir=loki_dir,
            action_ev_dir=aev_dir,
            manifest_files=man_files,
        )


def test_cli_accepts_explicit_freeze_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tmp_path / "custom-freeze.json"
    seen: list[tuple[str, Path]] = []

    def _fake_write(fp: Path = val_mod.FREEZE_PATH) -> dict[str, object]:
        seen.append(("freeze", fp))
        fp.write_text("{}\n")
        return {"git_head_at_freeze": "a" * 40}

    def _fake_score(fp: Path = val_mod.FREEZE_PATH) -> dict[str, object]:
        seen.append(("score", fp))
        return {"freeze_sha256": "b" * 64, "outcome_status": "outcome_informed"}

    monkeypatch.setattr(val_mod, "write_freeze", _fake_write)
    monkeypatch.setattr(val_mod, "score_frozen", _fake_score)

    assert val_mod.main(["freeze", "--freeze-path", str(custom)]) == 0
    assert val_mod.main(["score", "--freeze-path", str(custom)]) == 0
    assert seen == [("freeze", custom), ("score", custom)]
