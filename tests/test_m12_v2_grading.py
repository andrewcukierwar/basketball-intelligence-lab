"""Issue #685 m12_v2_grading fixtures (synthetic, hand-computed where stated)."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pytest

from bil.models.m12_impact import build_panel
from bil.models.m12_possession_grading import RatingDay
from bil.models.m12_v2_grading import (
    CandidateSpec,
    check_reproduction_gate,
    grade_candidates,
    k0_results_for_candidates,
    last_origin_table,
    m11_end_of_season_tables,
    main,
    next_season_correlations,
    next_season_target_for_season,
    opening_ratings,
    player_correlations,
    ratings_header,
    spearman,
    validate_candidate_specs,
    weighted_pearson,
)

GROUP_X = (101, 102, 103, 104, 105)
GROUP_Y = (106, 107, 108, 109, 110)
PLAYERS = GROUP_X + GROUP_Y
MONDAY = date(2023, 10, 23).toordinal()  # a Monday


def _values(
    x_off: float, missing: int | None = None
) -> dict[int, tuple[float, float, float, float, float, float]]:
    # X players: (off=x_off, def=1); Y players: (off=1, def=1).
    # prior components are half the residual components (arbitrary but consistent).
    out: dict[int, tuple[float, float, float, float, float, float]] = {}
    for pid in PLAYERS:
        if pid == missing:
            continue
        off = x_off if pid in GROUP_X else 1.0
        resid_off, resid_def = off - 0.5, 0.5
        out[pid] = (off, 1.0, resid_off / 2, resid_def / 2, resid_off, resid_def)
    return out


def _panel_and_ratings(
    n_poss: int = 24, missing: int | None = None
) -> tuple[Any, dict[tuple[int, int], RatingDay], dict[tuple[int, int], RatingDay], np.ndarray]:
    """24 possessions cycling lineup types A/B/C over 4 Monday weeks.

    A: offense X vs defense Y; B: offense Y vs defense X; C: offense X vs defense X.
    Candidate (x_off=3): signals A=10, B=0, C=10. v1 (x_off=2): A=5, B=0, C=5.
    y is set to the candidate context-matched prediction (matched_hca=100 + signal).
    """
    seg_off: list[list[int]] = []
    seg_def: list[list[int]] = []
    known: list[int] = []
    y: list[float] = []
    signal_cand = {0: 10.0, 1: 0.0, 2: 10.0}
    for i in range(n_poss):
        kind = i % 3
        if kind == 0:
            seg_off.append(list(GROUP_X))
            seg_def.append(list(GROUP_Y))
        elif kind == 1:
            seg_off.append(list(GROUP_Y))
            seg_def.append(list(GROUP_X))
        else:
            seg_off.append(list(GROUP_X))
            seg_def.append(list(GROUP_X))
        week = i // 6
        known.append(MONDAY + 7 * week + (i % 2))
        y.append(100.0 + signal_cand[kind])
    panel = build_panel(
        player_ids=PLAYERS,
        season=np.full(n_poss, 2023, dtype=np.int64),
        known_ord=np.asarray(known, dtype=np.int64),
        game_code=np.asarray([555000 + i // 4 for i in range(n_poss)], dtype=np.int64),
        regular=np.ones(n_poss, dtype=bool),
        y_pp100=np.asarray(y, dtype=np.float64),
        offense_team=np.array(["H"] * n_poss, dtype=object),
        defense_team=np.array(["A"] * n_poss, dtype=object),
        stable=np.ones(n_poss, dtype=bool),
        seg_possession=np.arange(n_poss, dtype=np.int64),
        seg_share=np.ones(n_poss),
        seg_offense=np.asarray(seg_off, dtype=np.int64),
        seg_defense=np.asarray(seg_def, dtype=np.int64),
    )
    days = sorted(set(known))
    v1 = {(2023, d): RatingDay(values=_values(2.0), intercept=100.0) for d in days}
    cand = {
        (2023, d): RatingDay(values=_values(3.0, missing=missing), intercept=100.0) for d in days
    }
    return panel, v1, cand, np.arange(1, n_poss + 1, dtype=np.int64)


def _fixture(y: np.ndarray) -> dict[str, np.ndarray]:
    n = len(y)
    parity = np.array([2.0 if i % 2 == 0 else -2.0 for i in range(n)])
    return {
        "season": np.full(n, 2023, dtype=np.int64),
        "playoff": np.zeros(n, dtype=bool),
        "game_id": np.asarray([555000 + i // 4 for i in range(n)], dtype=np.int64),
        "possession_seq": np.arange(1, n + 1, dtype=np.int64),
        "y": y.copy(),
        "matched_hca": np.full(n, 100.0),
        "ensemble_all": y + parity,
        "ensemble_base": y + 2 * parity,
        "matched_team_daily": y + 1.0,
        "matched_xpm": y + np.array([0.0 if i % 2 == 0 else 4.0 for i in range(n)]),
    }


def _grade(panel: Any, v1: Any, cand: Any, seq: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    return grade_candidates(
        panel,
        seq,
        _fixture(y),
        v1,
        cand,
        folds=(("gold_2023_24", 2023, False),),
        m11_arms=("xpm",),
        draws=200,
        seed=535,
        min_train=5,
        enforce_gate=False,
    )


def test_grade_common_pool_hand_computed() -> None:
    panel, v1, cand, seq = _panel_and_ratings()
    out = _grade(panel, v1, {"cand": cand}, seq, panel.y_pp100)
    fold = out["folds"]["gold_2023_24"]
    assert fold["n_common_graded"] == 24
    assert fold["n_gate_pool"] == 24
    arms = fold["arms"]
    # Candidate context-matched is exact by construction.
    assert arms["cand_context_matched"]["level_free_mse"] == pytest.approx(0.0)
    # v1 errors: A/C -5 (16 poss), B 0 (8 poss): mse 16.667, bias -3.333, LF 5.556.
    assert arms["v1_548"]["level_free_mse"] == pytest.approx(16.6667 - 11.1111, abs=1e-3)
    # Ten-arm errors +/-2 alternating: LF 4. Matched xpm errors 0/+4: LF 4.
    assert arms["ten_arm_possession"]["level_free_mse"] == pytest.approx(4.0)
    assert arms["matched_xpm"]["level_free_mse"] == pytest.approx(4.0)
    contrasts = fold["contrasts"]["cand"]
    delta_ten = contrasts["cand_context_matched_minus_ten_arm_possession"]
    assert delta_ten["delta_level_free_mse"] == pytest.approx(-4.0)
    lo, hi = delta_ten["delta_level_free_week_ci95"]
    assert lo <= -4.0 <= hi
    assert contrasts["cand_context_matched_minus_matched_xpm"][
        "delta_level_free_mse"
    ] == pytest.approx(-4.0)
    assert contrasts["cand_context_matched_minus_v1_548"]["delta_level_free_mse"] == pytest.approx(
        -5.5556, abs=1e-3
    )
    # #607 block reuse: candidate aliased onto bil548 keys is exact.
    block = fold["candidate_blocks"]["cand"]["summary"]
    assert block["arms"]["bil548_context_matched"]["mse"] == pytest.approx(0.0)
    # Gate record is reported (not enforced) with the passed flag computed.
    assert out["reproduction_gate"]["enforced"] is False
    assert out["pooled_gold"]["arms"]["cand_context_matched"]["level_free_mse"] == pytest.approx(
        0.0
    )


def test_grade_candidate_support_shrinks_common_pool_only() -> None:
    panel, v1, cand, seq = _panel_and_ratings()
    _p2, _v2, cand_missing_y, _s2 = _panel_and_ratings(missing=110)
    out = _grade(panel, v1, {"cand": cand, "cand2": cand_missing_y}, seq, panel.y_pp100)
    fold = out["folds"]["gold_2023_24"]
    # Player 110 appears in types A/B only; cand2 support keeps type C (8 poss).
    assert fold["n_common_graded"] == 8
    assert fold["n_gate_pool"] == 24  # gate pool is the #548-only pool, unaffected
    assert fold["candidate_coverage"]["cand2"]["support_rate_on_eval"] == pytest.approx(1 / 3)


def test_grade_absent_candidate_reported_not_fatal() -> None:
    panel, v1, _cand, seq = _panel_and_ratings()
    dev_only = {(2021, MONDAY): RatingDay(values=_values(3.0), intercept=100.0)}
    out = _grade(panel, v1, {"devonly": dev_only}, seq, panel.y_pp100)
    fold = out["folds"]["gold_2023_24"]
    assert fold["candidate_coverage"]["devonly"]["present_this_season"] is False
    assert fold["arms"]["devonly_context_matched"] is None
    assert "devonly" not in fold["contrasts"]
    assert fold["n_common_graded"] == 24  # #548 pool only


def test_reproduction_gate_pass_boundary_and_fail_closed() -> None:
    record = check_reproduction_gate(14259.13, 14251.63)
    assert record["passed"] is True
    assert check_reproduction_gate(14259.17, 14251.59)["passed"] is True  # gaps .04
    with pytest.raises(ValueError, match="reproduction gate"):
        check_reproduction_gate(14259.20, 14251.63)
    with pytest.raises(ValueError, match="reproduction gate"):
        check_reproduction_gate(None, 14251.63)


def test_opening_and_last_origin_pick_extremal_days() -> None:
    ratings = {
        (2023, MONDAY + 30): RatingDay(values={1: (9.0, 9.0, 0, 0, 0, 0)}, intercept=1.0),
        (2023, MONDAY): RatingDay(values={1: (1.0, 2.0, 0, 0, 0, 0)}, intercept=1.0),
        (2024, MONDAY): RatingDay(values={1: (5.0, 5.0, 0, 0, 0, 0)}, intercept=1.0),
    }
    assert opening_ratings(ratings, 2023) == {1: (1.0, 2.0)}
    assert last_origin_table(ratings, 2023) == {1: (9.0, 9.0, 18.0)}
    assert opening_ratings(ratings, 2022) is None
    assert last_origin_table(ratings, 2022) is None


def test_weighted_pearson_and_spearman_hand_computed() -> None:
    a = np.array([0.0, 1.0, 2.0])
    b = np.array([0.0, 1.0, 3.0])
    w = np.array([1.0, 1.0, 2.0])
    assert weighted_pearson(a, b, w) == pytest.approx(4.25 / np.sqrt(18.5625))
    assert spearman(
        np.array([1.0, 2.0, 2.0, 4.0]), np.array([1.0, 2.0, 3.0, 4.0])
    ) == pytest.approx(4.5 / np.sqrt(4.5 * 5.0))
    table_a = {1: (0.0, 0.0, 0.0), 2: (1.0, 1.0, 2.0), 3: (2.0, 2.0, 4.0)}
    table_b = {1: (0.0, 0.0, 0.0), 2: (1.0, 1.0, 2.0), 3: (3.0, 3.0, 6.0)}
    corr = player_correlations(table_a, table_b, {1: 1.0, 2: 1.0, 3: 2.0})
    assert corr["roles"]["offense"]["weighted_pearson"] == pytest.approx(4.25 / np.sqrt(18.5625))
    assert corr["roles"]["offense"]["spearman"] == pytest.approx(1.0)
    assert corr["players"] == 3


def test_next_season_correlations_m11_block_and_skip() -> None:
    rating = {1: (1.0, 1.0, 2.0), 2: (2.0, 2.0, 4.0), 3: (3.0, 3.0, 6.0), 4: (4.0, 4.0, 8.0)}
    target = {p: (2 * o, 2 * d, 2 * t) for p, (o, d, t) in rating.items()}
    out = next_season_correlations({"cand": {2023: rating, 2022: rating}}, {2024: target})
    assert set(out["cand"]) == {"2023"}  # 2022 has no 2023 target supplied
    pair = out["cand"]["2023"]["m11_player_diagnostics"]
    assert pair["offense"]["pearson"] == pytest.approx(1.0)
    assert out["cand"]["2023"]["weighted"]["roles"]["total"]["spearman"] == pytest.approx(1.0)
    assert out["cand"]["2023"]["players"] == 4


def test_next_season_target_wrapper_on_synthetic_rows() -> None:
    from bil.models.rapm.multiseason import Rows

    n = 600
    players = np.arange(1, 11)
    offense = np.array([[players[(i + k) % 10] for k in range(5)] for i in range(n)])
    defense = np.array([[players[(i + 5 + k) % 10] for k in range(5)] for i in range(n)])
    strength = {int(p): float(p) for p in players}
    y = np.array(
        [
            100.0
            + sum(strength[int(p)] for p in offense[i])
            - sum(strength[int(p)] for p in defense[i])
            for i in range(n)
        ]
    )
    rows = Rows(
        season=np.full(n, 2024, dtype=np.int64),
        playoff=np.zeros(n, dtype=bool),
        day=np.full(n, MONDAY, dtype=np.int64),
        game=np.arange(n, dtype=np.int64),
        game_ids=tuple("g1" for _ in range(n)),
        team_game=np.zeros(n, dtype=np.int64),
        possession_seq=np.arange(n, dtype=np.int64),
        period=np.ones(n, dtype=np.int64),
        y=y,
        offense=offense.astype(np.int64),
        defense=defense.astype(np.int64),
        context=np.zeros((n, 8)),
        no_livedata=np.zeros(n, dtype=bool),
    )
    target = next_season_target_for_season(rows, 2024)
    assert len(target) >= 8  # every player has 300 poss/side >= 250 filter
    corr = player_correlations(
        {int(p): (strength[int(p)], 0.0, strength[int(p)]) for p in players}, target
    )
    assert corr["roles"]["offense"]["pearson"] > 0.8


def test_k0_wrapper_absolute_and_vs_v1(monkeypatch: pytest.MonkeyPatch) -> None:
    import bil.models.m12_impact_ftaware as ftaware

    def fake_compare(
        dual: Any, o1: Any, d1: Any, o2: Any, d2: Any, season: int, **kw: Any
    ) -> dict[str, Any]:
        return {
            "season": season,
            "control": dict(o1),
            "candidate": dict(o2),
            "draws": kw.get("draws"),
        }

    monkeypatch.setattr(ftaware, "k0_compare", fake_compare)
    cand = {
        (2022, MONDAY): RatingDay(values={1: (3.0, 4.0, 0, 0, 0, 0)}, intercept=1.0),
        (2023, MONDAY): RatingDay(values={1: (5.0, 6.0, 0, 0, 0, 0)}, intercept=1.0),
    }
    v1 = {(2022, MONDAY): RatingDay(values={1: (1.0, 1.0, 0, 0, 0, 0)}, intercept=1.0)}
    out = k0_results_for_candidates(object(), {"cand": cand}, v1, draws=7, seed=535)
    entry22 = out["cand"]["2022"]
    assert entry22["absolute_candidate_as_control"]["control"] == {1: 3.0}
    assert entry22["vs_v1_548"]["control"] == {1: 1.0}
    assert entry22["vs_v1_548"]["candidate"] == {1: 3.0}
    entry23 = out["cand"]["2023"]
    assert entry23["vs_v1_548"] is None
    assert "no origin" in entry23["vs_v1_548_reason"]


def test_candidate_spec_validation_and_header() -> None:
    good = CandidateSpec(label="a", path=__import__("pathlib").Path("/tmp/x.csv"), sha256="a" * 64)
    validate_candidate_specs([good])
    with pytest.raises(ValueError, match="64 hex"):
        CandidateSpec(label="a", path=good.path, sha256="zz").validate()
    with pytest.raises(ValueError, match="duplicate"):
        validate_candidate_specs([good, good])
    with pytest.raises(ValueError, match="reserved"):
        validate_candidate_specs([CandidateSpec(label="v1_548", path=good.path, sha256="a" * 64)])
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "bad.csv"
        bad.write_text("player_id,origin_date\n1,2023-10-23\n")
        with pytest.raises(ValueError, match="missing required"):
            ratings_header(bad)


def test_cli_refuses_existing_output_and_mismatched_triples(tmp_path: Any) -> None:
    out = tmp_path / "existing.json"
    out.write_text("{}")
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        main(
            [
                "grade",
                "--ratings",
                "/tmp/x.csv",
                "--sha256",
                "a" * 64,
                "--label",
                "cand",
                "--output",
                str(out),
            ]
        )
    with pytest.raises(SystemExit):
        main(
            [
                "grade",
                "--ratings",
                "/tmp/x.csv",
                "--ratings",
                "/tmp/y.csv",
                "--sha256",
                "a" * 64,
                "--label",
                "cand",
                "--output",
                str(tmp_path / "new.json"),
            ]
        )


def test_m11_tables_unavailable_arms_recorded(tmp_path: Any) -> None:
    tables, status = m11_end_of_season_tables(tmp_path / "data", (2023,))
    assert tables == {}
    assert status and all(not v["available"] for v in status.values())
    assert all("reason" in v for v in status.values())
