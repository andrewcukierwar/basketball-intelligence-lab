"""Tests for the post-freeze PIPM agreement diagnostic (#405)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.stats import spearmanr  # type: ignore[import-untyped]

from bil.data.pilot_sources import sha256_file
from bil.models.pipm import agreement

COMMITTED = Path(__file__).resolve().parents[1] / "docs/research/pipm-agreement-v1.json"


def published(name: str, mp: float, total: float = 1.0) -> agreement.Published:
    values = {"off": total, "def": 0.0, "total": total, "wa": 1.0}
    return agreement.Published(name, 2016, mp, values)


def test_freeze_guard_refuses_uncommitted_or_mismatched_builds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    freeze = tmp_path / "docs/research/pipm-freeze-v1.json"
    freeze.parent.mkdir(parents=True)
    build = tmp_path / "build"
    build.mkdir()
    (build / "a.parquet").write_bytes(b"a")
    manifest = {"outputs": {"a.parquet": sha256_file(build / "a.parquet")}}
    (build / "manifest.json").write_text(json.dumps(manifest))
    record = {
        "inputs_sha256": {
            "pipm_rating_manifest": sha256_file(build / "manifest.json"),
            "pipm_rating_outputs_verified": "1",
        }
    }
    freeze.write_text(json.dumps(record))
    monkeypatch.setattr(agreement, "FREEZE", freeze)
    monkeypatch.setattr(agreement, "ROOT", tmp_path)
    committed = {"bytes": freeze.read_bytes()}
    monkeypatch.setattr(agreement.subprocess, "check_output", lambda *a, **k: committed["bytes"])
    assert agreement.check_freeze(build) == sha256_file(freeze)

    committed["bytes"] = b"{}"
    with pytest.raises(ValueError, match="not committed"):
        agreement.check_freeze(build)
    committed["bytes"] = freeze.read_bytes()
    (build / "manifest.json").write_text(json.dumps(manifest) + " ")
    with pytest.raises(ValueError, match="manifest differs"):
        agreement.check_freeze(build)


def test_captures_must_match_their_receipts(tmp_path: Path) -> None:
    folder = tmp_path / "github/the-pudding__nba-player-data/input__pipm.csv"
    folder.mkdir(parents=True)
    (folder / "blob.csv").write_bytes(b"x")
    page = tmp_path / "wayback/bball-index-pipm"
    page.mkdir(parents=True)
    (page / "1.html").write_bytes(b"y")
    snapshots = [
        {
            "route": "github",
            "repo": agreement.GITHUB_REPO,
            "path": "input/pipm.csv",
            "file": "blob.csv",
            "sha256": sha256_file(folder / "blob.csv"),
        },
        {
            "route": "wayback",
            "page": agreement.PRIMARY_PAGE,
            "wayback_timestamp": "1",
            "file": "1.html",
            "sha256": sha256_file(page / "1.html"),
        },
    ]
    schema = tmp_path / "manifest.json"
    schema.write_text(json.dumps({"snapshots": snapshots}))
    assert set(agreement.verified_captures(tmp_path, schema)) == {"secondary", "primary_1"}
    (page / "1.html").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="receipt"):
        agreement.verified_captures(tmp_path, schema)


def test_stats_use_tie_aware_spearman_and_drop_missing() -> None:
    ours = np.array([1.0, 2.0, 2.0, 3.0, np.nan, 5.0])
    theirs = np.array([1.0, 1.0, 3.0, 2.0, 9.0, 4.0])
    result = agreement.stats(ours, theirs)
    keep = ~np.isnan(ours)
    assert result["n"] == 5
    assert result["spearman"] == pytest.approx(spearmanr(ours[keep], theirs[keep]).statistic)
    assert result["bias"] == pytest.approx(float(np.mean(ours[keep] - theirs[keep])))
    assert result["sd_ratio"] == pytest.approx(float(np.std(ours[keep]) / np.std(theirs[keep])))


def test_crosswalk_tiers_and_ambiguity() -> None:
    names = {
        1: {"stephen curry"},
        2: {"larry nance jr"},
        3: {"nene hilario"},
        4: {"marcus morris"},
        5: {"markieff morris"},
        6: {"j j redick"},
    }
    candidates = {1: 2600.0, 2: 1500.0, 3: 1000.0, 4: 1800.0, 5: 1700.0, 6: 2000.0}
    rows = [
        published("Stephen Curry", 2590.0),  # exact
        published("Larry Nance", 1500.0),  # suffix
        published("N. Hilario", 1020.0),  # initial + minutes
        published("M. Morris", 1750.0),  # two initial matches within 10%: ambiguous
        published("Nobody Here", 900.0),  # unmatched
        published("JJ Redick", 1200.0),  # initial match but minutes disagree: unmatched
    ]
    matched, counts = agreement.crosswalk(rows, candidates, names)
    assert matched == {0: 1, 1: 2, 2: 3}
    assert counts == {"exact": 1, "suffix": 1, "initial_mp": 1, "ambiguous": 1, "unmatched": 2}


def test_primary_table_parse_and_cross_check() -> None:
    header = "".join(
        f"<th>{c}</th>"
        for c in ("Player", "Pos", "Age", "Team", "MP", "Wins Added", "O-PIPM", "D-PIPM", "PIPM")
    )
    rows = "<tr><td>A B</td><td>G</td><td>30</td><td>X</td><td>2,000</td><td>5.5</td>"
    rows += "<td>2.0</td><td>−1.0</td><td>1.0</td></tr>"
    html = f"<table><tr>{header}</tr>{rows}</table>".encode()
    parsed = agreement.parse_primary(html, 2017)
    assert parsed == [
        agreement.Published("A B", 2017, 2000.0, {"off": 2.0, "def": -1.0, "total": 1.0, "wa": 5.5})
    ]
    copy = [agreement.Published("A B", 2017, 2000.4, parsed[0].values)]
    check = agreement.cross_check(parsed, copy)
    assert check["matched_by_name"] == 1
    assert check["max_abs_diff"]["PIPM"] == 0.0
    assert check["max_abs_diff"]["MP"] == pytest.approx(0.4)


ALLOWED_KEY = re.compile(
    r"^(\d{4}-\d{2}|primary_\d{14}|secondary|[a-z_]+\d*|top20_overlap|O-PIPM|D-PIPM|PIPM|"
    r"Wins Added|MP)$"
)


def _keys(obj: Any) -> list[str]:
    if isinstance(obj, dict):
        return [k for k, v in obj.items() for k in (k, *_keys(v))]
    if isinstance(obj, list):
        return [k for v in obj for k in _keys(v)]
    return []


def test_committed_output_holds_aggregates_only() -> None:
    result = json.loads(COMMITTED.read_text())
    assert result["version"] == agreement.VERSION
    bad = [k for k in _keys(result) if not ALLOWED_KEY.match(k)]
    assert not bad, bad
    # Every per-arm block is a set of summary statistics over many player-seasons.
    for stratum in result["pooled"].values():
        for arm in agreement.ARMS:
            for side in agreement.SIDES:
                block = stratum[arm][side]
                assert block["n"] >= 100
                assert set(block) <= {
                    "n",
                    "pearson",
                    "spearman",
                    "mae",
                    "rmse",
                    "bias",
                    "sd_ratio",
                    "top20_overlap",
                }
    strings = [v for v in _leaves(result) if isinstance(v, str)]
    assert all(len(s) < 400 for s in strings)


def _leaves(obj: Any) -> list[Any]:
    if isinstance(obj, dict):
        return [x for v in obj.values() for x in _leaves(v)]
    if isinstance(obj, list):
        return [x for v in obj for x in _leaves(v)]
    return [obj]
