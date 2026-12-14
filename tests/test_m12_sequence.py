"""Synthetic FS-free tests for #647 possession sequence models."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from bil.models import m12_sequence as seq


def _poss(
    tokens: list[int],
    *,
    points: float = 2.0,
    credited: list[float] | None = None,
    end_reason: str = "made_shot",
    game_date: date = date(2021, 11, 1),
    game_id: str = "0022100001",
    possession_seq: int = 1,
    actors: list[str | None] | None = None,
    bos_remaining_ms: int = 650000,
    offense_team: str = "OFF",
    offense_players: tuple[str, ...] = ("p1", "p2"),
    defense_players: tuple[str, ...] = ("p3", "p4"),
    first_event_remaining_ms: int | None = None,
) -> seq.Possession:
    if credited is None:
        credited = [float(seq.TOKEN_OFFENSE_POINTS[t]) for t in tokens]
    if actors is None:
        actors = [None] * len(tokens)
    events = tuple(
        seq.SeqEvent(
            token=t,
            credited_pts=float(c),
            remaining_ms=(
                first_event_remaining_ms
                if (i == 0 and first_event_remaining_ms is not None)
                else 720000 - 1000 * i
            ),
            period=1,
            actor1=a,
            actor2_present=False,
            team_rel="O",
            seq=i + 1,
        )
        for i, (t, c, a) in enumerate(zip(tokens, credited, actors, strict=True))
    )
    return seq.Possession(
        game_id=game_id,
        possession_seq=possession_seq,
        game_date=game_date,
        period=1,
        offense_team_id=offense_team,
        defense_team_id="DEF",
        offense_players=offense_players,
        defense_players=defense_players,
        model_points=float(sum(credited)) if points is None else float(points),
        end_reason=end_reason,
        events=events,
        start_remaining_ms=bos_remaining_ms,
        start_period=1,
    )


def _ctx(prefixes: list[list[int]]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(prefixes)
    return (
        np.ones(n, dtype=np.int64),
        np.full(n, 600.0),
        np.zeros(n),
    )


# --- vocabulary / tokenization ---------------------------------------------------


def test_vocab_frozen_and_pinned() -> None:
    assert seq.N_TOKENS == 24
    assert seq.TOKENS[0] == "BOS"
    assert seq.TOKENS[-1] == "EOS"
    assert seq.VOCAB_SHA256 == seq.hashlib.sha256("\n".join(seq.TOKENS).encode()).hexdigest()
    assert len(set(seq.TOKENS)) == 24


def test_tokenize_shot_and_turnover_semantics() -> None:
    ti = seq.TOKEN_INDEX
    assert seq.tokenize_event("shot", "O", 0, None, None, None, False, False) == ti["SHOT_MISS_O"]
    assert seq.tokenize_event("shot", "O", 2, None, None, None, False, True) == ti["SHOT_MAKE2_O"]
    assert seq.tokenize_event("shot", "O", 3, None, None, None, False, False) == ti["SHOT_MAKE3_O"]
    assert seq.tokenize_event("shot", "D", 2, None, None, None, False, False) == ti["SHOT_OTHER"]
    assert (
        seq.tokenize_event("turnover", "O", 0, None, None, None, False, True) == ti["TOV_O_STEAL"]
    )
    assert (
        seq.tokenize_event("turnover", "O", 0, None, None, None, False, False) == ti["TOV_O_DEAD"]
    )
    assert seq.tokenize_event("turnover", "O", 0, None, None, None, True, False) == ti["TOV_O_TEAM"]
    assert seq.tokenize_event("foul", "D", 0, None, None, None, False, False) == ti["FOUL_D"]
    assert seq.tokenize_event("rebound", "O", 0, None, None, None, True, False) == ti["REB_O_TEAM"]
    assert seq.tokenize_event("rebound", "D", 0, None, None, None, False, False) == ti["REB_D_CRED"]


def test_tokenize_repeated_ft_trip_and_technical() -> None:
    ti = seq.TOKEN_INDEX
    # Non-final miss is a distinct token from the final attempt (trip semantics).
    assert (
        seq.tokenize_event("free_throw", "O", 0, "ft", 1, 2, False, False)
        == ti["FT_MISS_NONFINAL_O"]
    )
    assert (
        seq.tokenize_event("free_throw", "O", 1, "ft", 2, 2, False, False) == ti["FT_MAKE_FINAL_O"]
    )
    assert (
        seq.tokenize_event("free_throw", "O", 1, "ft_technical", None, None, False, False)
        == ti["FT_MAKE_TECH_O"]
    )
    assert (
        seq.tokenize_event("free_throw", "O", 1, None, None, None, False, False) == ti["FT_OTHER"]
    )
    assert seq.tokenize_event("free_throw", "D", 1, "ft", 1, 1, False, False) == ti["FT_OTHER"]


# --- prefix masking / features -----------------------------------------------------


def test_prefix_features_do_not_use_future_or_final_total() -> None:
    ti = seq.TOKEN_INDEX
    base = _poss([ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["SHOT_MAKE2_O"]], points=2.0)
    # Same prefix events, different terminal total / future continuation:
    # features of the shared early prefixes must be identical.
    longer = _poss(
        [ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["SHOT_MAKE3_O"], ti["FOUL_D"]],
        points=3.0,
    )
    blocks_a = seq.iter_step_blocks([base])
    blocks_b = seq.iter_step_blocks([longer])
    xa = seq.block_features(blocks_a[0], "recurrent_linear")
    xb = seq.block_features(blocks_b[0], "recurrent_linear")
    # BOS + after-shot-miss features (rows 0-1) identical despite different futures.
    assert np.allclose(xa[:2], xb[:2])
    # Mutating model_points (a terminal total) changes no feature row.
    mutated = _poss([ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["SHOT_MAKE2_O"]], points=99.0)
    xm = seq.block_features(seq.iter_step_blocks([mutated])[0], "recurrent_linear")
    assert np.allclose(xa, xm)


def test_count_features_order_invariant_and_shuffle_preserves_multiset() -> None:
    ti = seq.TOKEN_INDEX
    prefixes = [[seq.BOS, ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["FOUL_D"]]]
    period, rem, pts = _ctx(prefixes)
    x = seq.build_features(prefixes, period, rem, pts, arm="count_only")
    shuffled = seq._shuffled_prefix(prefixes[0], np.random.default_rng(535))
    assert sorted(shuffled[1:]) == sorted(prefixes[0][1:])
    xs = seq.build_features([shuffled], period, rem, pts, arm="count_only")
    assert np.array_equal(x, xs)


def test_recurrent_features_are_order_sensitive() -> None:
    ti = seq.TOKEN_INDEX
    fwd = [[seq.BOS, ti["SHOT_MISS_O"], ti["REB_O_CRED"]]]
    rev = [[seq.BOS, ti["REB_O_CRED"], ti["SHOT_MISS_O"]]]
    period, rem, pts = _ctx(fwd)
    xf = seq.build_features(fwd, period, rem, pts, arm="recurrent_linear")
    xr = seq.build_features(rev, period, rem, pts, arm="recurrent_linear")
    assert not np.allclose(xf, xr)


def test_v_recurrent_features_use_decay_state_not_just_counts() -> None:
    ti = seq.TOKEN_INDEX
    prefixes = [[seq.BOS, ti["SHOT_MISS_O"], ti["REB_O_CRED"]]]
    period, rem, pts = _ctx(prefixes)
    x_count = seq.build_features(prefixes, period, rem, pts, arm="v_count")
    x_rec = seq.build_features(prefixes, period, rem, pts, arm="v_recurrent")
    assert x_rec.shape[1] > x_count.shape[1]
    # Decay block (nonzero beyond counts): reversing order changes v_recurrent.
    rev = [[seq.BOS, ti["REB_O_CRED"], ti["SHOT_MISS_O"]]]
    x_rec_rev = seq.build_features(rev, period, rem, pts, arm="v_recurrent")
    assert not np.allclose(x_rec, x_rec_rev)


def test_preserve_last_shuffle_keeps_last_and_multiset() -> None:
    ti = seq.TOKEN_INDEX
    pref = [seq.BOS, ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["FOUL_D"]]
    out = seq._shuffled_prefix(pref, np.random.default_rng(535), preserve_last=True)
    assert out[-1] == ti["FOUL_D"]
    assert sorted(out[1:]) == sorted(pref[1:])
    poss = _poss([ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["FOUL_D"]])
    block = seq.iter_step_blocks([poss], shuffle="preserve_last")[0]
    assert block.prefixes[-1][-1] == ti["FOUL_D"]


def test_shuffle_blocks_preserve_targets_and_counts() -> None:
    ti = seq.TOKEN_INDEX
    poss = _poss([ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["SHOT_MAKE2_O"]])
    plain = seq.iter_step_blocks([poss])[0]
    shuf = seq.iter_step_blocks([poss], shuffle=True, seed=535)[0]
    assert np.array_equal(plain.y_next, shuf.y_next)
    assert np.array_equal(plain.remaining, shuf.remaining)
    for a, b in zip(plain.prefixes, shuf.prefixes, strict=True):
        assert sorted(a[1:]) == sorted(b[1:])


# --- telescoping / ownership -------------------------------------------------------


def test_telescoping_identity_and_ownership_conservation() -> None:
    ti = seq.TOKEN_INDEX
    poss = _poss(
        [ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["SHOT_MAKE2_O"]],
        credited=[0.0, 0.0, 2.0],
        points=2.0,
        actors=["shooter", "rebounder", "shooter"],
    )
    values = np.asarray([1.1, 0.7, 1.4, 0.2])
    rewards, owners, actors = seq.immediate_rewards(poss, values)
    assert sum(rewards) == pytest.approx(poss.credited_total - values[0], abs=1e-12)
    by_owner: dict[str, float] = {}
    for r, o in zip(rewards, owners, strict=True):
        by_owner[o] = by_owner.get(o, 0.0) + r
    assert sum(by_owner.values()) == pytest.approx(sum(rewards), abs=1e-12)
    assert actors[-1] is None  # EOS closure is team-owned, no actor


def test_immediate_rewards_defense_owned_event() -> None:
    ti = seq.TOKEN_INDEX
    poss = _poss([ti["FOUL_D"], ti["FT_MAKE_FINAL_O"]], credited=[0.0, 1.0], points=1.0)
    values = np.asarray([1.1, 1.2, 0.9])
    _rewards, owners, _actors = seq.immediate_rewards(poss, values)
    assert owners[0] == "D"
    assert owners[1] == "O"


# --- fail-closed dates ---------------------------------------------------------------


def test_fail_closed_dates() -> None:
    ti = seq.TOKEN_INDEX
    train = [_poss([ti["SHOT_MAKE2_O"]], game_date=date(2021, 10, 1))]
    seq.assert_train_before_origin(train, date(2021, 10, 19), label="test")
    with pytest.raises(ValueError, match="strictly before origin"):
        seq.assert_train_before_origin(train, date(2021, 10, 1), label="test")
    late = [_poss([ti["SHOT_MAKE2_O"]], game_date=date(2023, 7, 1))]
    with pytest.raises(ValueError, match="DEV_CUTOFF"):
        seq.assert_train_before_origin(late, date(2023, 10, 1), label="test")
    with pytest.raises(ValueError):
        seq.assert_train_before_origin([], date(2021, 10, 19), label="test")


# --- legality ------------------------------------------------------------------------


def test_legality_state_machine() -> None:
    ti = seq.TOKEN_INDEX
    # After a missed shot only a rebound is legal.
    legal = seq.legal_next_tokens([seq.BOS, ti["SHOT_MISS_O"]])
    assert ti["REB_O_CRED"] in legal
    assert ti["SHOT_MAKE2_O"] not in legal
    assert ti["EOS"] not in legal
    # After a made shot: EOS / and-one foul / FT only.
    legal = seq.legal_next_tokens([seq.BOS, ti["SHOT_MAKE2_O"]])
    assert ti["EOS"] in legal and ti["FOUL_D"] in legal
    assert ti["REB_O_CRED"] not in legal
    # Defensive rebound and turnover are terminal.
    assert seq.legal_next_tokens([seq.BOS, ti["REB_D_CRED"]]) == frozenset({ti["EOS"]})
    assert seq.legal_next_tokens([seq.BOS, ti["TOV_O_STEAL"]]) == frozenset({ti["EOS"]})
    # BOS cannot start with a rebound.
    assert ti["REB_O_CRED"] not in seq.legal_next_tokens([seq.BOS])
    # Non-final FT miss -> team placeholder rebound only.
    assert seq.legal_next_tokens([seq.BOS, ti["FT_MISS_NONFINAL_O"]]) == frozenset(
        {ti["REB_O_TEAM"]}
    )
    # Placeholder after a non-final miss -> next FT attempt (or EOS).
    legal = seq.legal_next_tokens([seq.BOS, ti["FT_MISS_NONFINAL_O"], ti["REB_O_TEAM"]])
    assert ti["FT_MAKE_FINAL_O"] in legal
    assert ti["SHOT_MISS_O"] not in legal


def test_observed_synthetic_sequence_is_legal() -> None:
    ti = seq.TOKEN_INDEX
    poss = _poss(
        [
            ti["SHOT_MISS_O"],
            ti["REB_O_CRED"],
            ti["FOUL_D"],
            ti["FT_MISS_NONFINAL_O"],
            ti["REB_O_TEAM"],
            ti["FT_MAKE_FINAL_O"],
        ],
        credited=[0, 0, 0, 0, 0, 1],
        points=1.0,
        end_reason="final_free_throw",
    )
    report = seq.observed_legality([poss])
    assert report["legal_rate"] == 1.0


# --- gate / bootstrap / tables ----------------------------------------------------------


def test_transformer_gate_thresholds() -> None:
    inner = {"recurrent_linear": 0.90, "count_only": 0.92, "last_event": 0.95}
    gate = seq.transformer_gate(inner)
    assert gate["passes"] is True
    assert gate["torch_present"] is False  # inspected environment (no install)
    assert gate["status"] == "skipped_torch_absent_after_gate_pass"
    inner_bad = {"recurrent_linear": 0.919, "count_only": 0.92, "last_event": 0.95}
    gate_bad = seq.transformer_gate(inner_bad)
    assert gate_bad["passes"] is False
    assert gate_bad["status"] == "skipped_gate_fail_on_earlier_data"


def test_cluster_bootstrap_null_is_centered() -> None:
    losses = np.asarray([1.0, 2.0, 3.0, 4.0])
    clusters = np.asarray([0, 0, 1, 1])
    out = seq.cluster_delta_bootstrap(losses, losses, clusters, draws=200, seed=535)
    assert out["delta_mean_loss"] == 0.0
    assert out["ci95"] == [0.0, 0.0]


def test_last_event_table_rows_sum_to_one() -> None:
    ti = seq.TOKEN_INDEX
    train = [
        _poss([ti["SHOT_MISS_O"], ti["REB_D_CRED"]], credited=[0.0, 0.0], points=0.0),
        _poss([ti["SHOT_MAKE2_O"]], possession_seq=2),
    ]
    marginal = seq.fit_marginal(train)
    assert marginal.sum() == pytest.approx(1.0)
    table = seq.fit_last_event(train, marginal)
    assert np.allclose(table.sum(axis=1), 1.0)
    # After a defensive rebound the table's EOS prob exceeds the marginal.
    assert table[ti["REB_D_CRED"], ti["EOS"] - 1] > marginal[ti["EOS"] - 1]


def test_value_table_and_audit_on_synthetic() -> None:
    ti = seq.TOKEN_INDEX
    train = [
        _poss(
            [ti["SHOT_MAKE2_O"]],
            credited=[
                2.0,
            ][:1],
            points=2.0,
        ),
        _poss([ti["TOV_O_DEAD"]], credited=[0.0], points=0.0, end_reason="turnover"),
    ]
    model = seq.fit_value_model("v_last", train)
    assert model.table is not None
    report = seq.evaluate_value_arm(model, train)
    assert report["n_steps"] > 0
    audit = seq.telescoping_audit(model, train)
    assert audit["max_abs_telescoping_error"] < 1e-9
    assert audit["possessions_checked"] == 2


def test_extended_targets_sign() -> None:
    ti = seq.TOKEN_INDEX
    p1 = _poss([ti["SHOT_MAKE2_O"]], possession_seq=1, credited=[2.0], points=2.0)
    p2 = _poss(
        [ti["SHOT_MAKE3_O"]],
        possession_seq=2,
        credited=[3.0],
        points=3.0,
        game_date=date(2021, 11, 1) + timedelta(days=1),
    )
    # p2 offense is also "OFF" in _poss defaults -> signed +3 for p1.
    ext = seq.extended_targets([p1, p2])
    assert ext[0] == 3.0
    assert np.isnan(ext[1])


# --- B3 BOS clock causality ------------------------------------------------------


def test_bos_features_invariant_to_first_event_timestamp() -> None:
    ti = seq.TOKEN_INDEX
    toks = [ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["SHOT_MAKE2_O"]]
    base = _poss(toks, points=2.0, bos_remaining_ms=650000)
    # Mutate ONLY the first event's timestamp: BOS-step features (row 0)
    # are strictly causal from the preceding-event clock and must not move.
    mutated = _poss(toks, points=2.0, bos_remaining_ms=650000, first_event_remaining_ms=0)
    xb = seq.block_features(seq.iter_step_blocks([base])[0], "count_last")
    xm = seq.block_features(seq.iter_step_blocks([mutated])[0], "count_last")
    assert np.allclose(xb[0], xm[0])
    # The mutated first-event clock DOES affect later steps (observed then).
    assert not np.allclose(xb[1], xm[1])
    # BOS remaining context derives from start_remaining_ms, not event 0.
    blk = seq.iter_step_blocks([base])[0]
    assert blk.remaining_s[0] == pytest.approx(650.0)


def test_count_last_invariant_under_preserve_last_shuffle() -> None:
    ti = seq.TOKEN_INDEX
    pref = [seq.BOS, ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["FOUL_D"], ti["SHOT_MAKE2_O"]]
    period, rem, pts = _ctx([pref])
    x = seq.build_features([pref], period, rem, pts, arm="count_last")
    shuffled = seq._shuffled_prefix(pref, np.random.default_rng(535), preserve_last=True)
    xs = seq.build_features([shuffled], period, rem, pts, arm="count_last")
    # Counts + last token are preserved => features identical (direct assert).
    assert np.array_equal(x, xs)
    x_lgbm = seq.build_features([pref], period, rem, pts, arm="count_last_lgbm")
    xs_lgbm = seq.build_features([shuffled], period, rem, pts, arm="count_last_lgbm")
    assert np.array_equal(x_lgbm, xs_lgbm)


def test_short_history_dedupes_last_onehot() -> None:
    ti = seq.TOKEN_INDEX
    prefixes = [[seq.BOS, ti["SHOT_MISS_O"]]]
    period, rem, pts = _ctx(prefixes)
    x_short = seq.build_features(prefixes, period, rem, pts, arm="short_history")
    x_cl = seq.build_features(prefixes, period, rem, pts, arm="count_last")
    # short_history = counts(23) + last4(96) + ctx(5); count_last = 23+24+5.
    assert x_short.shape[1] == 23 + 96 + 5
    assert x_cl.shape[1] == 23 + 24 + 5
    assert "count_last_lgbm" in seq.NEXT_ARMS


# --- B4 horizon sign through _ext_matrix --------------------------------------------


def test_ext_matrix_opponent_next_sign() -> None:
    ti = seq.TOKEN_INDEX
    p1 = _poss(
        [ti["SHOT_MAKE2_O"]], possession_seq=1, credited=[2.0], points=2.0, offense_team="OFF"
    )
    p2 = _poss(
        [ti["SHOT_MAKE3_O"]],
        possession_seq=2,
        credited=[3.0],
        points=3.0,
        offense_team="DEF",
        game_date=date(2021, 11, 1) + timedelta(days=1),
    )
    poss_list = [p1, p2]
    ext = seq.extended_targets(poss_list)
    assert ext[0] == -3.0  # opponent next: signed -opp_pts
    _x, y = seq._ext_matrix(poss_list, ext, "v_count_last")
    # BOS step of p1: remaining 2 + adj(-3) = -1 (rem - opp_pts).
    assert y[0] == pytest.approx(-1.0)
    # Terminal step of p1: remaining 0 + adj(-3) = -3.
    assert y[1] == pytest.approx(-3.0)


def test_ext_matrix_same_team_next_sign() -> None:
    ti = seq.TOKEN_INDEX
    p1 = _poss(
        [ti["SHOT_MAKE2_O"]], possession_seq=1, credited=[2.0], points=2.0, offense_team="OFF"
    )
    p2 = _poss(
        [ti["SHOT_MAKE3_O"]],
        possession_seq=2,
        credited=[3.0],
        points=3.0,
        offense_team="OFF",
        game_date=date(2021, 11, 1) + timedelta(days=1),
    )
    poss_list = [p1, p2]
    ext = seq.extended_targets(poss_list)
    assert ext[0] == 3.0  # same team next: signed +own_pts
    _x, y = seq._ext_matrix(poss_list, ext, "v_count_last")
    assert y[0] == pytest.approx(5.0)  # rem 2 + own_pts 3
    assert y[1] == pytest.approx(3.0)


# --- B5 ARC sum semantics --------------------------------------------------------------


def test_arc_bos_predictions_sum_semantics_and_prior_fallback() -> None:
    ti = seq.TOKEN_INDEX

    class _FakeEbv:
        pass

    # decayed_ebv_at is monkeypatched via module attribute in production code
    # path: instead directly verify arithmetic by stubbing decayed_ebv_at.
    orig = seq.decayed_ebv_at

    def fake(rows, players, cutoff):  # type: ignore[no-untyped-def]
        # players: [11,12,13] offense-capable, [21,22] defense-capable
        off = np.zeros(len(players))
        dfe = np.zeros(len(players))
        for i, pl in enumerate(players):
            if pl in (11, 12, 13):
                off[i] = 1.0
            if pl in (21, 22):
                dfe[i] = 2.0
        return off, dfe

    seq.decayed_ebv_at = fake  # type: ignore[misc]
    try:
        poss = _poss(
            [ti["SHOT_MAKE2_O"]],
            offense_players=("11", "12", "99"),  # 99 unseen prior -> zero fallback
            defense_players=("21", "22"),
            points=2.0,
        )
        pred = seq.arc_bos_predictions([poss], [11, 12, 13, 21, 22], _FakeEbv(), 738000, 1.0)
        expected = 1.0 + (seq.ARC_FROZEN_S_O * 2.0 - seq.ARC_FROZEN_S_D * 4.0) / 100.0
        assert pred[0] == pytest.approx(expected)  # SUM (2 and 4), not mean
    finally:
        seq.decayed_ebv_at = orig  # type: ignore[misc]


# --- B3 value universe -------------------------------------------------------------------


def test_value_universe_all_includes_period_end() -> None:
    ti = seq.TOKEN_INDEX
    train = [
        _poss([ti["SHOT_MAKE2_O"]], credited=[2.0], points=2.0),
        _poss(
            [ti["SHOT_MISS_O"], ti["REB_D_CRED"]],
            credited=[0.0, 0.0],
            points=0.0,
            end_reason="turnover",
        ),
    ]
    model = seq.fit_value_model("v_last", train)
    test = [
        _poss(
            [ti["SHOT_MAKE2_O"]],
            credited=[2.0],
            points=2.0,
            end_reason="period_end",
            possession_seq=9,
        )
    ]
    rep_all = seq.evaluate_value_arm(model, test, universe="all")
    rep_filt = seq.evaluate_value_arm(model, test, universe="filtered")
    assert rep_all["universe"] == "all"
    assert rep_all["n_possessions"] == 1 and rep_all["n_steps"] > 0
    assert rep_filt["n_possessions"] == 0 and rep_filt["n_steps"] == 0


# --- NB1 cross-block clustering -------------------------------------------------------------


def test_cluster_ids_global_across_blocks() -> None:
    ti = seq.TOKEN_INDEX
    poss_list = [
        _poss([ti["SHOT_MAKE2_O"]], game_id="G1", possession_seq=1),
        _poss([ti["SHOT_MAKE2_O"]], game_id="G1", possession_seq=2),
        _poss([ti["SHOT_MAKE2_O"]], game_id="G2", possession_seq=1),
        _poss([ti["SHOT_MAKE2_O"]], game_id="G2", possession_seq=2),
    ]
    blocks = seq.iter_step_blocks(poss_list, block_size=3)
    assert len(blocks) > 1
    game_ids = seq._cluster_ids(blocks, kind="game")
    # Exactly 2 distinct game clusters despite block splits.
    assert len(set(game_ids.tolist())) == 2
    keys = [k for b in blocks for k in b.game_key]
    for gk in ("G1", "G2"):
        ids = {int(game_ids[i]) for i, k in enumerate(keys) if k == gk}
        assert len(ids) == 1
    week_ids = seq._cluster_ids(blocks, kind="week")
    assert len(week_ids) == len(keys)


# --- B2 sequence-bearing summaries --------------------------------------------------------


def _fake_table_model(arm: str, tov_after: dict[int, float]) -> seq.NextModel:
    table = np.full((seq.N_TOKENS, seq.N_TARGETS), 0.001)
    for last_tok, p_tov in tov_after.items():
        for tok in seq.TOV_TOKENS:
            table[last_tok, tok - 1] = p_tov / max(len(seq.TOV_TOKENS), 1)
    table = table / table.sum(axis=1, keepdims=True)
    return seq.NextModel(arm=arm, kind="table", table=table)


def _fake_value_model(arm: str, bos_value: float, miss_value: float) -> seq.ValueModel:
    vals = np.full(seq.N_TOKENS, 0.5)
    vals[seq.BOS] = bos_value
    vals[seq.TOKEN_INDEX["SHOT_MISS_O"]] = miss_value
    vals[seq.TOKEN_INDEX["SHOT_MAKE2_O"]] = 0.0
    vals[seq.TOKEN_INDEX["SHOT_MAKE3_O"]] = 0.0
    vals[seq.TOKEN_INDEX["TOV_O_DEAD"]] = 0.0
    vals[seq.TOKEN_INDEX["FT_MAKE_FINAL_O"]] = 0.3
    return seq.ValueModel(arm=arm, kind="table", table=vals)


def test_team_game_summaries_sequence_bearing_variance() -> None:
    ti = seq.TOKEN_INDEX
    short = _fake_table_model(
        "short_history", {ti["SHOT_MISS_O"]: 0.80, ti["REB_O_CRED"]: 0.40, seq.BOS: 0.10}
    )
    cl = _fake_table_model("count_last", {seq.BOS: 0.12})
    v_short = _fake_value_model("v_short_hist", 1.2, 0.4)
    v_rec = _fake_value_model("v_recurrent", 1.0, 0.9)
    seqs: list[list[int]] = [
        [ti["SHOT_MISS_O"], ti["REB_O_CRED"], ti["SHOT_MAKE2_O"]],
        [ti["TOV_O_DEAD"]],
        [ti["FOUL_D"], ti["FT_MAKE_FINAL_O"]],
        [ti["SHOT_MAKE3_O"]],
    ]
    poss_list = [
        _poss(
            toks,
            game_id=f"G{i + 1}",
            possession_seq=1,
            credited=[float(seq.TOKEN_OFFENSE_POINTS[x]) for x in toks],
            points=float(sum(seq.TOKEN_OFFENSE_POINTS[x] for x in toks)),
            end_reason="made_shot",
        )
        for i, toks in enumerate(seqs)
    ]
    rows = seq.team_game_summaries(
        poss_list,
        season_year=2021,
        next_short=short,
        next_count_last=cl,
        v_short=v_short,
        v_recurrent=v_rec,
    )
    assert len(rows) == 4
    for name in seq.SUMMARY_FEATURES + ("mean_p_tov_bos_short", "mean_v0_short_bos"):
        assert name in rows[0]
    # Sequence-bearing summaries genuinely vary across team-games (not BOS-constant).
    assert float(np.std([r["mean_delta_p_tov_within"] for r in rows])) > 0
    assert float(np.std([r["mean_logret_short_vs_count_last_within"] for r in rows])) > 0
    assert float(np.std([r["mean_core_reward_short_per_poss"] for r in rows])) > 0
    assert float(np.std([r["mean_core_reward_recurrent_per_poss"] for r in rows])) > 0
    assert all(r["summary_season"] == 2021 for r in rows)
    assert all(r["fit_through_season_start_year"] == 2020 for r in rows)


# --- B1 transfer window ----------------------------------------------------------------------


def test_transfer_diagnostic_fold_windows_and_exported_seasons() -> None:
    all_rows: list[dict[str, object]] = []
    exported: list[dict[str, object]] = []
    for season in (2020, 2021, 2022):
        start = date(season, 10, 19)
        for gi in range(55):
            d = start + timedelta(days=4 * gi)
            for team in ("A", "B"):
                all_rows.append(
                    {
                        "game_id": f"{season}-{gi}",
                        "game_date": d.isoformat(),
                        "team_id": team,
                        "possessions": 100,
                        "tov_count": 14 if team == "A" else 10,
                        "tov_rate": 0.14 if team == "A" else 0.10,
                    }
                )
                exported.append(
                    {
                        "game_id": f"{season}-{gi}",
                        "game_date": d.isoformat(),
                        "team_id": team,
                        "summary_season": season,
                        "possessions": 100,
                        "tov_count": 14 if team == "A" else 10,
                        "tov_rate": 0.14 if team == "A" else 0.10,
                        "mean_delta_p_tov_within": 0.02 if team == "A" else -0.01,
                        "mean_logret_short_vs_count_last_within": 0.05 if team == "A" else -0.02,
                        "mean_core_reward_short_per_poss": 0.3 if team == "A" else 0.1,
                        "mean_core_reward_recurrent_per_poss": 0.25 if team == "A" else 0.08,
                        "mean_p_tov_bos_short": 0.1,
                        "mean_v0_short_bos": 1.1,
                    }
                )
    out = seq.transfer_diagnostic(all_rows, exported, (2021, 2022), draws=100, seed=535)
    assert out["status"] == "ran_bounded_diagnostic"
    assert out["exported_rows_by_summary_season"] == {"2020": 110, "2021": 110, "2022": 110}
    pf = out["per_fold"]
    assert pf["2021"]["n_team_games"] > 0
    assert pf["2022"]["n_team_games"] > 0
    assert "2021-10-01" <= pf["2021"]["date_min"] <= "2022-09-30"
    assert "2021-10-01" <= pf["2021"]["date_max"] <= "2022-09-30"
    assert "2022-10-01" <= pf["2022"]["date_min"] <= "2023-09-30"
    assert "2022-10-01" <= pf["2022"]["date_max"] <= "2023-09-30"
    assert out["n_team_games"] == pf["2021"]["n_team_games"] + pf["2022"]["n_team_games"]
    # Every folded season has exported rows (no zero-feature evaluated season).
    assert pf["2021"]["n_team_games"] <= 110
    assert pf["2022"]["n_team_games"] <= 110


def test_repo_guard_walks_cwd_parents(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    sub = repo / "a" / "b"
    sub.mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname='x'\n")
    monkeypatch.chdir(sub)
    with pytest.raises(ValueError, match="must be outside the repository"):
        seq._require_outside_repo(repo / "evidence.json")
    seq._require_outside_repo(tmp_path / "outside-evidence.json")


# --- CLI guard ---------------------------------------------------------------------------


def test_cli_guard_rejects_repo_internal_output(tmp_path: Path) -> None:
    repo_root = Path(seq.__file__).resolve().parents[2]
    inside = repo_root / "evidence-should-not-write.json"
    with pytest.raises(ValueError, match="must be outside the repository"):
        seq._require_outside_repo(inside)
    # Outside path passes (no file created by the guard itself).
    seq._require_outside_repo(tmp_path / "evidence.json")
    assert not (tmp_path / "evidence.json").exists()


def test_library_availability_records_torch_absent() -> None:
    avail = seq.library_availability()
    assert avail["numpy"]["present"] is True
    assert avail["torch"]["present"] is False
    assert "transformer" in avail["transformer_probe"]["consequence"]
