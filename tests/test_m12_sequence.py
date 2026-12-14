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
) -> seq.Possession:
    if credited is None:
        credited = [float(seq.TOKEN_OFFENSE_POINTS[t]) for t in tokens]
    if actors is None:
        actors = [None] * len(tokens)
    events = tuple(
        seq.SeqEvent(
            token=t,
            credited_pts=float(c),
            remaining_ms=720000 - 1000 * i,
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
        offense_team_id="OFF",
        defense_team_id="DEF",
        offense_players=("p1", "p2"),
        defense_players=("p3", "p4"),
        model_points=float(sum(credited)) if points is None else float(points),
        end_reason=end_reason,
        events=events,
        start_remaining_ms=720000,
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
