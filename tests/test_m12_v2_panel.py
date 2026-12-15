"""Issue #681: m12_v2_panel synthetic fixtures (no data/ required)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from bil.models.m12_impact import build_panel
from bil.models.m12_v2_panel import (
    BRONZE_PINS,
    CONTEXT_COLUMNS,
    GAME_CONTEXT_LEDGER_MANIFEST_SHA256,
    PRIMARY_SEASONS,
    SEASON_STRATUM,
    PanelV2,
    _luck_seed_empty,
    _parse_game_context_rows,
    build_context_columns,
    compare_context_to_xpm,
    load_panel_v2,
    load_panel_v2_from_cache,
    save_panel_v2_cache,
    season_registration,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _chdir_root(monkeypatch: pytest.MonkeyPatch) -> None:
    # season_sources() reads the pinned registration by a repo-relative path
    # (the v1 convention); pytest normally already runs from the root.
    monkeypatch.chdir(REPO_ROOT)


def _synthetic_panel() -> PanelV2:
    players = list(range(1, 11))
    base = build_panel(
        player_ids=players,
        season=np.asarray([2020, 2020, 2021], dtype=np.int64),
        known_ord=np.asarray([738521, 738522, 738886], dtype=np.int64),
        game_code=np.asarray([2200001, 2200001, 2200002], dtype=np.int64),
        regular=np.asarray([True, True, True]),
        y_pp100=np.asarray([200.0, 0.0, 300.0]),
        offense_team=np.asarray(["A", "B", "A"], dtype=object),
        defense_team=np.asarray(["B", "A", "B"], dtype=object),
        stable=np.asarray([True, False, True]),
        seg_possession=np.asarray([0, 1, 2], dtype=np.int64),
        seg_share=np.asarray([1.0, 1.0, 1.0]),
        seg_offense=np.asarray([players[:5], players[:5], players[:5]], dtype=np.int64),
        seg_defense=np.asarray([players[5:], players[5:], players[5:]], dtype=np.int64),
    )
    context = np.asarray(
        [
            [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            [-1.0, 2.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0],
            [0.0, -3.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    return PanelV2(
        base=base,
        possession_seq=np.asarray([10, 11, 12], dtype=np.int64),
        stream_revision=np.asarray([1, 1, 1], dtype=np.int64),
        game_id=np.asarray(["0022000001", "0022000001", "0022000002"], dtype=object),
        stratum_code=np.asarray([2, 2, 2], dtype=np.int64),
        context=context,
        # Row 2 is the neutral-recode case: context 0, designated +1.
        offense_home_designated=np.asarray([1.0, -1.0, 1.0]),
        neutral_unknown=np.asarray([True, True, False]),
        y_luck_pp100=np.asarray([190.0, 10.0, 300.0]),
    )


def test_context_columns_hand_computed() -> None:
    columns, remaining = build_context_columns(
        period=np.asarray([1, 2, 4, 5, 3, 3], dtype=np.int64),
        home_before=np.asarray([0.0, 10.0, 50.0, 20.0, 5.0, 7.0]),
        away_before=np.asarray([0.0, 30.0, 20.0, 22.0, 5.0, 4.0]),
        offense_home=np.asarray([True, False, True, False, True, True]),
        neutral=np.asarray([False, False, False, False, True, False]),
        # row0: tip-off, no prior; row1: 20 s left in P2; row2: 100 s left in P4;
        # row3: 10 s left in OT; row4: mid P3; row5: prior clock in an earlier
        # period (clamped up to the P3 start).
        elapsed_before_ms=np.asarray(
            [0.0, 1_420_000.0, 2_780_000.0, 3_170_000.0, 1_440_000.0, 0.0]
        ),
    )
    assert columns.shape == (6, 8)
    assert remaining.tolist() == [720.0, 20.0, 100.0, 10.0, 720.0, 720.0]
    expected = np.asarray(
        [
            [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            [-1.0, 20.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0],
            [1.0, 20.0, 0.0, 0.0, 1.0, 0.0, 0.0, 1.0],
            [-1.0, 2.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0],
            [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0],
            [1.0, 3.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0],
        ]
    )
    np.testing.assert_array_equal(columns, expected)
    assert CONTEXT_COLUMNS[0] == "offense_home" and len(CONTEXT_COLUMNS) == 8


def test_context_columns_reject_misalignment() -> None:
    with pytest.raises(ValueError, match="misaligned"):
        build_context_columns(
            period=np.asarray([1, 1], dtype=np.int64),
            home_before=np.asarray([0.0]),
            away_before=np.asarray([0.0, 0.0]),
            offense_home=np.asarray([True, True]),
            neutral=np.asarray([False, False]),
            elapsed_before_ms=np.asarray([0.0, 0.0]),
        )


def test_strata_and_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    assert PRIMARY_SEASONS == tuple(range(2002, 2026))
    assert SEASON_STRATUM[2023] == "gold" and SEASON_STRATUM[2024] == "gold"
    assert SEASON_STRATUM[2025] == "silver"
    assert SEASON_STRATUM[2017] == "training_only_partial_season"
    for year in (2002, 2003, 2011, 2013):
        assert SEASON_STRATUM[year] == "continuous_490"
    for year in (2004, 2010, 2012, 2016, 2018, 2022):
        assert SEASON_STRATUM[year] == "canonical_history"

    _chdir_root(monkeypatch)
    reg2017 = season_registration(2017)
    assert reg2017.stratum == "training_only_partial_season"
    assert reg2017.split_root_name == "stint-split-v2-issue666"
    assert reg2017.source.pilot_build == "issue-490-v3v2-fouls-v1"
    assert reg2017.source.pilot_manifest_sha256 == (
        "2cab6c95a7056dcdca0b7ccbb9385bd57649c3d7aad9b43159cc52d513ad37d8"
    )
    bronze = season_registration(1996)
    assert bronze.stratum == "bronze_historical"
    assert bronze.source.pilot_manifest_sha256 == BRONZE_PINS[1996][1]
    with pytest.raises(ValueError, match="not supported"):
        season_registration(1990)


def test_v1_subdesign_works_on_base() -> None:
    from bil.models.m12_impact import _subdesign

    panel = _synthetic_panel()
    matrix, rows = _subdesign(panel.base, panel.base.regular)
    assert matrix.shape == (3, 1 + 2 * len(panel.base.player_ids))
    assert rows.tolist() == [0, 1, 2]


def test_panel_v2_validation() -> None:
    panel = _synthetic_panel()
    assert panel.n_possessions == 3
    assert panel.stratum is panel.stratum_code
    assert panel.stratum_of(2020) == "canonical_history"
    assert panel.season_strata() == {2020: "canonical_history", 2021: "canonical_history"}

    import dataclasses

    with pytest.raises(ValueError, match="aligned"):
        dataclasses.replace(panel, context=np.zeros((2, 8)))
    with pytest.raises(ValueError, match="finite"):
        bad = panel.context.copy()
        bad[0, 0] = np.nan
        dataclasses.replace(panel, context=bad)

    # Range validation (fail closed): offense_home, margin, dummies,
    # designated consistency, and luck sign.
    bad_home = panel.context.copy()
    bad_home[0, 0] = 5.0
    with pytest.raises(ValueError, match="offense_home values"):
        dataclasses.replace(panel, context=bad_home)
    bad_margin = panel.context.copy()
    bad_margin[0, 1] = 99.0
    with pytest.raises(ValueError, match="margin_clipped"):
        dataclasses.replace(panel, context=bad_margin)
    bad_dummy = panel.context.copy()
    bad_dummy[0, 2] = 7.0
    with pytest.raises(ValueError, match="dummy columns"):
        dataclasses.replace(panel, context=bad_dummy)
    with pytest.raises(ValueError, match="equal offense_home_designated or 0"):
        dataclasses.replace(panel, offense_home_designated=np.asarray([-1.0, -1.0, 1.0]))
    with pytest.raises(ValueError, match="nonnegative"):
        dataclasses.replace(panel, y_luck_pp100=np.asarray([-500.0, 0.0, 0.0]))


def test_compare_context_to_xpm_exact_and_mismatch() -> None:
    panel = _synthetic_panel()
    # xpm codes offense_home from the designated home even on neutral rows:
    # panel row 2 is context 0 / designated +1, so the xpm row carries +1.
    xpm_context = panel.context[[0, 2]].copy()
    xpm_context[1, 0] = panel.offense_home_designated[2]
    audit = compare_context_to_xpm(
        panel,
        xpm_game_id=["0022000001", "0022000002"],
        xpm_stream_revision=np.asarray([1, 1], dtype=np.int64),
        xpm_possession_seq=np.asarray([10, 12], dtype=np.int64),
        xpm_context=xpm_context,
    )
    assert audit["overlap_possessions"] == 2
    assert audit["mismatched_cells"] == 0
    assert audit["neutral_recode_overlap"] == 1

    # A genuine designated disagreement (xpm -1 vs panel designated +1 on
    # possession 10) must still fail closed.
    bad_designated = xpm_context.copy()
    bad_designated[0, 0] = -1.0
    with pytest.raises(ValueError, match="mismatches vs xpm-possessions-v3"):
        compare_context_to_xpm(
            panel,
            xpm_game_id=["0022000001", "0022000002"],
            xpm_stream_revision=np.asarray([1, 1], dtype=np.int64),
            xpm_possession_seq=np.asarray([10, 12], dtype=np.int64),
            xpm_context=bad_designated,
        )

    xpm_context[0, 1] = 99.0
    with pytest.raises(ValueError, match="mismatches vs xpm-possessions-v3"):
        compare_context_to_xpm(
            panel,
            xpm_game_id=["0022000001", "0022000002"],
            xpm_stream_revision=np.asarray([1, 1], dtype=np.int64),
            xpm_possession_seq=np.asarray([10, 12], dtype=np.int64),
            xpm_context=xpm_context,
        )


def test_cache_round_trip_hashes_and_exclusive(
    tmp_path: Path,
) -> None:
    panel = _synthetic_panel()
    cache_dir = tmp_path / "cache"
    manifest = save_panel_v2_cache(
        panel,
        cache_dir,
        input_manifest={2020: {"pilot_build": "synthetic"}, 2021: {"pilot_build": "synthetic"}},
    )
    assert set(manifest["seasons"]) == {"2020", "2021"}
    assert manifest["seasons"]["2020"]["inputs"]["pilot_build"] == "synthetic"

    loaded, audits = load_panel_v2_from_cache(cache_dir, [2021, 2020])
    assert loaded.base.season.tolist() == [2021, 2020, 2020]
    assert loaded.possession_seq.tolist() == [12, 10, 11]
    assert loaded.game_id.tolist() == ["0022000002", "0022000001", "0022000001"]
    np.testing.assert_array_equal(loaded.context, panel.context[[2, 0, 1]])
    np.testing.assert_array_equal(loaded.offense_home_designated, np.asarray([1.0, 1.0, -1.0]))
    assert loaded.y_luck_pp100 is not None
    np.testing.assert_array_equal(loaded.y_luck_pp100, np.asarray([300.0, 190.0, 10.0]))
    assert audits["2021"]["cache"]["hash_verified"] is True

    # Exclusive-create: a second save into the same cache dir is refused.
    with pytest.raises(FileExistsError):
        save_panel_v2_cache(panel, cache_dir)

    # v1-format manifests (pre neutral recode) are rejected fail-closed.
    import json

    manifest_path = cache_dir / "manifest.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw["version"] = "m12-v2-panel-cache-v1"
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="panel-cache-v2"):
        load_panel_v2_from_cache(cache_dir, [2020])
    raw["version"] = "m12-v2-panel-cache-v2"
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")

    # Hash verification fails closed on a tampered cache file.
    target = cache_dir / "2020-21.npz"
    with target.open("ab") as handle:
        handle.write(b"tamper")
    with pytest.raises(ValueError, match="SHA-256"):
        load_panel_v2_from_cache(cache_dir, [2020])


def test_game_context_parser_seed_and_pin() -> None:
    assert GAME_CONTEXT_LEDGER_MANIFEST_SHA256 == (
        "a60ea834a2f65bc7df7936f4f04cad654cce4aac73716d0a4efeca80a511b48b"
    )
    neutral, designated = _parse_game_context_rows(
        [
            ("0022000001", 1610612738, False, True),
            ("0022000001", 1610612739, True, True),
            ("0022000002", 1610612740, True, False),
            ("0022000002", 1610612741, False, False),
        ]
    )
    assert neutral == {"0022000001": True, "0022000002": False}
    assert designated == {"0022000001": "1610612739", "0022000002": "1610612740"}
    with pytest.raises(ValueError, match="inconsistent neutral"):
        _parse_game_context_rows([("g1", 1, True, True), ("g1", 2, False, False)])
    with pytest.raises(ValueError, match="designated-home"):
        _parse_game_context_rows([("g1", 1, False, False), ("g1", 2, False, False)])
    with pytest.raises(ValueError, match="must be boolean"):
        _parse_game_context_rows([("g1", 1, True, None), ("g1", 2, False, None)])

    empty_league = {"ft": None, "fg3": None, "fg2": None}
    assert _luck_seed_empty({}, empty_league, None) is True
    assert _luck_seed_empty({("p", "ft"): (1, 2)}, empty_league, None) is False
    assert _luck_seed_empty({}, {"ft": 0.76, "fg3": None, "fg2": None}, None) is False


def test_load_panel_v2_rejects_bad_season_lists(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="nonempty"):
        load_panel_v2(tmp_path, [])
    with pytest.raises(ValueError, match="duplicate"):
        load_panel_v2(tmp_path, [2020, 2020])
