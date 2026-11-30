"""Clock, attribution and independent solver checks for the #215 history fit."""

import json
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.models.expected_impact import (
    SpmFit,
    as_of_ratings,
    fit_informed,
    predict_informed,
    prepare,
)
from bil.models.rapm import final_history_run
from bil.models.rapm.final_history import WINDOWS, fit_history
from bil.models.rapm.final_history_forecast import KEYS, fit_forecast, write_forecast
from bil.models.rapm.final_history_selection import Specification
from bil.models.rapm.multiseason import Analysis, Rows, Scenario, build_matrix
from bil.models.spm import LinearPrior

CUTOFF = date(2023, 10, 1)
AGES = np.asarray([2300, 1826, 1825, 1096, 1095, 731, 730, 365, 1, 0, -1])
PENALTIES = (30.0, 60.0)


def scenario(*, poison: bool = False) -> Analysis:
    rng = np.random.default_rng(215)
    lineups = np.stack([rng.choice(20, 10, replace=False) + 1 for _ in AGES])
    y = np.asarray([100, 0, 100, 200, 100, 100, 0, 200, 300, 200, 100], dtype=np.float64)
    if poison:
        lineups[-2:] += 500
        y[-2:] += 1_000
    games = np.arange(AGES.size, dtype=np.int64)
    rows = Rows(
        season=np.full(AGES.size, 2023),
        playoff=np.zeros(AGES.size, dtype=np.bool_),
        day=CUTOFF.toordinal() - AGES,
        game=games,
        game_ids=tuple(map(str, games)),
        team_game=games,
        possession_seq=games,
        period=np.ones(AGES.size, dtype=np.int64),
        y=y,
        offense=lineups[:, :5],
        defense=lineups[:, 5:],
        context=np.linspace(-1, 1, AGES.size)[:, None],
        no_livedata=np.zeros(AGES.size, dtype=np.bool_),
    )
    design = build_matrix(rows.offense, rows.defense)
    allowed = np.ones(AGES.size, dtype=np.bool_)
    allowed[0] = False
    return Analysis(rows, design, Scenario("matched", allowed), [], [])


def prepare_w2(analysis: Analysis):
    prior = LinearPrior((), np.array([]), np.array([]), np.array([]), 2.0)
    spm = SpmFit((prior, replace(prior, intercept=-1.0)), "synthetic", "test@2023-07-01")
    return prepare(analysis, CUTOFF, spm, [], [])


@pytest.mark.parametrize(
    ("name", "positions", "half_life"),
    [
        ("W2", [6, 7, 8], None),
        ("W3", [4, 5, 6, 7, 8], None),
        ("W5", [2, 3, 4, 5, 6, 7, 8], None),
        ("W5-H365", [2, 3, 4, 5, 6, 7, 8], 365),
        ("W5-H730", [2, 3, 4, 5, 6, 7, 8], 730),
        ("CAREER-H365", [1, 2, 3, 4, 5, 6, 7, 8], 365),
        ("CAREER-H730", [1, 2, 3, 4, 5, 6, 7, 8], 730),
    ],
)
def test_registered_weights(name, positions, half_life):
    analysis = scenario()
    index, weights = analysis.window(CUTOFF, WINDOWS[name])
    assert index.tolist() == positions
    expected = np.ones(index.size) if half_life is None else 0.5 ** (AGES[index] / half_life)
    np.testing.assert_array_equal(weights, expected)


def test_w2_reproduces_incumbent_and_career_matches_independent_prior_fit():
    analysis = scenario()
    prepared = prepare_w2(analysis)
    old = fit_informed(analysis, prepared, *PENALTIES, "incumbent")
    matched = fit_history(analysis, prepared, "W2", *PENALTIES, label="matched")
    np.testing.assert_array_equal(matched.effects, old.effects)
    assert matched.intercept == old.intercept
    name = "CAREER-H730"
    candidate = fit_history(analysis, prepared, name, *PENALTIES, label="candidate")
    index, weight = analysis.window(CUTOFF, WINDOWS[name])
    matrix = analysis.design.matrix
    context = analysis.rows.context @ prepared.gamma
    target = analysis.rows.y[index] - context[index] - prepared.offset[index]
    root = np.sqrt(weight)
    ridge = np.r_[0.0, np.repeat(np.sqrt(PENALTIES), analysis.design.size)]
    dense = np.vstack((matrix[index].toarray() * root[:, None], np.diag(ridge)))
    rhs = np.concatenate((target * root, np.zeros(ridge.size)))
    oracle = np.linalg.lstsq(dense, rhs, rcond=None)[0]
    assert candidate.intercept == pytest.approx(oracle[0], abs=1e-6)
    np.testing.assert_allclose(candidate.effects, oracle[1:], atol=1e-6, rtol=0)

    scored = np.asarray([9, 10])
    forecast = predict_informed(analysis, prepared, candidate, scored)["ei"]
    expected = matrix[scored] @ oracle + context[scored] + prepared.offset[scored]
    np.testing.assert_allclose(forecast, expected, atol=1e-6, rtol=0)


def test_future_outcomes_and_player_ids_do_not_change_the_as_of_career_fit():
    def run(analysis):
        prepared = prepare_w2(analysis)
        result = fit_history(analysis, prepared, "CAREER-H365", *PENALTIES, label="career")
        return as_of_ratings(prepared, result, analysis.design, {"window": "CAREER-H365"})

    base = run(scenario())
    poisoned = run(scenario(poison=True))
    assert poisoned.snapshot_id == base.snapshot_id
    np.testing.assert_array_equal(poisoned.player_ids, base.player_ids)
    np.testing.assert_allclose(poisoned.rating, base.rating, atol=1e-9, rtol=0)
    assert poisoned.intercept == pytest.approx(base.intercept, abs=1e-9)


def block_data():
    analysis = scenario()
    rows = analysis.rows
    scored = np.asarray([9, 10])
    keys = {
        "game_id": np.asarray(rows.game_ids)[rows.game[scored]],
        "game_revision": np.ones(scored.size, dtype=np.int64),
        "stream_revision": np.ones(scored.size, dtype=np.int64),
        "possession_seq": rows.possession_seq[scored],
        "game_date": (rows.day[scored] - date(1970, 1, 1).toordinal()).astype("datetime64[D]"),
    }
    projection = replace(rows, y=np.where(rows.day < CUTOFF.toordinal(), rows.y, np.nan))
    return projection, scored, keys, prepare_w2(analysis).spm


def test_block_forecast_binds_keys_and_writes_only_predictions(tmp_path):
    rows, scored, keys, spm = block_data()
    arms = {
        "matched": Specification("W2", *PENALTIES),
        "career": Specification("CAREER-H365", *PENALTIES),
    }
    block = fit_forecast(rows, CUTOFF, scored, keys, spm, (), (), arms)

    output = tmp_path / "forecast"
    receipt_pin = write_forecast(output, "2023-R1", CUTOFF, block, {"mode": "synthetic"})
    receipt_path = output / "receipt.json"
    assert sha256_file(receipt_path) == receipt_pin
    receipt = json.loads(receipt_path.read_bytes())
    predictions = output / "predictions.npz"
    assert sha256_file(predictions) == receipt["predictions_sha256"]
    assert receipt["specifications"]["career"]["window"] == "CAREER-H365"
    assert receipt["possessions"] == 2
    assert receipt["w2_context"]["window_rows"] == 3
    career = receipt["window_support"]["CAREER-H365"]
    expected_weights = 0.5 ** (AGES[:9] / 365)
    assert career["total_weight"] == pytest.approx(expected_weights.sum())
    assert career["kish_effective_rows"] == pytest.approx(
        expected_weights.sum() ** 2 / (expected_weights @ expected_weights)
    )
    assert receipt["specifications"]["career"][
        "offense_ridge_per_median_weighted_exposure"
    ] == pytest.approx(PENALTIES[0] / career["median_offense_exposure"])
    support_file = output / career["path"]
    assert sha256_file(support_file) == career["sha256"]
    with np.load(support_file, allow_pickle=False) as support:
        np.testing.assert_array_equal(support["raw"].sum(axis=0), [45, 45])
        np.testing.assert_allclose(support["weighted"].sum(axis=0), 5 * expected_weights.sum())
    for identity in receipt["ratings"].values():
        assert sha256_file(output / identity["path"]) == identity["sha256"]
    with np.load(predictions, allow_pickle=False) as archive:
        assert set(archive.files) == {*KEYS, *arms}
        for name in KEYS:
            np.testing.assert_array_equal(archive[name], keys[name])
        for name in arms:
            np.testing.assert_array_equal(archive[name], block.predictions[name])

    with pytest.raises(FileExistsError):
        write_forecast(output, "2023-R1", CUTOFF, block, {"mode": "synthetic"})


def test_block_forecast_refuses_present_outcomes_misaligned_keys_and_game_overlap():
    rows, scored, keys, spm = block_data()
    arms = {"matched": Specification("W2", *PENALTIES)}
    poisoned = replace(rows, y=np.where(np.isnan(rows.y), 999, rows.y))
    with pytest.raises(ValueError, match="forecast outcomes must be absent"):
        fit_forecast(poisoned, CUTOFF, scored, keys, spm, (), (), arms)

    swapped = {name: values[::-1] for name, values in keys.items()}
    with pytest.raises(ValueError, match="not aligned"):
        fit_forecast(rows, CUTOFF, scored, swapped, spm, (), (), arms)

    repeated = replace(rows, game=np.where(np.isnan(rows.y), 0, rows.game))
    with pytest.raises(ValueError, match="overlaps"):
        fit_forecast(repeated, CUTOFF, scored, keys, spm, (), (), arms)


def test_inner_runner_connects_the_pinned_projections_without_materializing_target_outcomes(
    tmp_path, monkeypatch
):
    rows, scored, keys, spm = block_data()
    events = []

    def verify(path, digest, repo):
        events.append("verify")
        assert path == repo / final_history_run.PROTOCOL
        assert digest == final_history_run.PROTOCOL_SHA256
        return {"head_commit": "synthetic"}

    class SyntheticSource:
        registry = {}

        def __init__(self, data, temporary, repo):
            events.append("project")
            assert data == tmp_path
            assert repo == tmp_path
            assert temporary.is_dir()

        def load_origin(self, origin):
            assert origin in {"2021-R1", "2021-R2"}
            return SimpleNamespace(
                season=2021,
                cutoff=CUTOFF,
                training=(),
                forecast=SimpleNamespace(data=keys),
                assemble=lambda: (rows, scored),
            )

    monkeypatch.setattr(final_history_run, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(final_history_run, "verify_protocol", verify)
    monkeypatch.setattr(final_history_run, "HistorySource", SyntheticSource)
    monkeypatch.setattr(final_history_run, "preflight_budget", lambda _data: (22, 230.0))
    monkeypatch.setattr(
        final_history_run,
        "load_priors",
        lambda *args: (spm, [], [], {"synthetic": True}),
    )
    result = tmp_path / "forecast"
    with pytest.raises(ValueError, match="regular-season inner"):
        final_history_run.fit_inner_block(tmp_path, "2023-R1", result, tmp_path)
    with pytest.raises(ValueError, match="executing checkout"):
        final_history_run.fit_inner_block(tmp_path, "2021-R1", result, tmp_path / "another-repo")
    assert events == []
    with pytest.raises(ValueError, match="freeze 2021-R1"):
        final_history_run.fit_inner_block(tmp_path, "2021-R2", result, tmp_path)
    assert events == ["verify"]
    events.clear()
    pin = final_history_run.fit_inner_block(tmp_path, "2021-R1", result, tmp_path)
    assert events == ["verify", "project"]
    assert pin == sha256_file(result / "receipt.json")
    original_receipt_bytes = (result / "receipt.json").read_bytes()
    receipt = json.loads(original_receipt_bytes)
    assert len(receipt["specifications"]) == len(WINDOWS) * 7
    assert receipt["inputs"]["protocol"]["head_commit"] == "synthetic"
    with np.load(result / "predictions.npz", allow_pickle=False) as archive:
        assert "model_points" not in archive

    later = tmp_path / "later"
    with pytest.raises(ValueError, match="unexpected input digest"):
        final_history_run.fit_inner_block(
            tmp_path, "2021-R2", later, tmp_path, predecessor=(result, "0" * 64)
        )
    assert events.count("project") == 1
    next_pin = final_history_run.fit_inner_block(
        tmp_path, "2021-R2", later, tmp_path, predecessor=(result, pin)
    )
    assert next_pin == sha256_file(later / "receipt.json")
    later_receipt = json.loads((later / "receipt.json").read_bytes())
    assert later_receipt["inputs"]["previous_inner_receipt_sha256"] == pin
    first_budget = receipt["inputs"]["inner_budget"]
    next_budget = later_receipt["inputs"]["inner_budget"]
    assert next_budget["fits_used"] == 2 * first_budget["fits_used"] == 98
    assert next_budget["seconds_used"] >= first_budget["seconds_used"]

    exhausted = dict(receipt)
    exhausted["inputs"]["inner_budget"]["seconds_used"] = final_history_run.MAX_SECONDS
    exhausted_receipt = result / "receipt.json"
    exhausted_receipt.write_text(json.dumps(exhausted))
    with pytest.raises(RuntimeError, match="run budget has been exhausted"):
        final_history_run.fit_inner_block(
            tmp_path,
            "2021-R2",
            tmp_path / "spent",
            tmp_path,
            predecessor=(result, sha256_file(exhausted_receipt)),
        )
    assert events.count("project") == 2
    result_receipt = result / "receipt.json"
    result_receipt.write_bytes(original_receipt_bytes)

    (result / "predictions.npz").write_bytes(b"corrupted after freezing")
    with pytest.raises(ValueError, match="unexpected input digest"):
        final_history_run.fit_inner_block(
            tmp_path, "2021-R2", tmp_path / "retry", tmp_path, predecessor=(result, pin)
        )
    assert events.count("project") == 2


def test_incumbent_replay_uses_unfiltered_w2_and_publishes_archive_comparisons(
    tmp_path, monkeypatch
):
    from bil.models.rapm import final_history_incumbent as incumbent

    rows, scored, keys, spm = block_data()
    seen = []

    class Source:
        registry = {}

        def __init__(self, *_args):
            pass

        def load_origin(self, name, cohort):
            assert cohort == "incumbent"
            seen.append(name)
            return SimpleNamespace(
                cutoff=CUTOFF,
                season=2023,
                forecast=SimpleNamespace(data=keys),
                assemble=lambda: (rows, scored),
            )

    def check(_data, name, predictions):
        assert set(predictions) == {*KEYS, "ei"}
        assert np.isfinite(predictions["ei"]).all()
        return {"origin": name, "maximum_absolute_gap": {"ei": 0.0}}

    monkeypatch.setattr(incumbent, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(incumbent, "verify_protocol", lambda *_args: {"head_commit": "synthetic"})
    monkeypatch.setattr(incumbent, "HistorySource", Source)
    monkeypatch.setattr(incumbent, "load_priors", lambda *_args: (spm, [], [], {}))
    monkeypatch.setattr(incumbent, "verify_possession_replay", check)
    output = tmp_path / "incumbent.json"
    assert incumbent.replay_incumbent_possessions(tmp_path, output, tmp_path) == sha256_file(output)
    receipt = json.loads(output.read_bytes())
    assert seen == list(incumbent.OUTER_ORIGINS)
    assert len(receipt["anchors"]) == 10
    assert all(anchor["solver"]["temporal"] == "W2" for anchor in receipt["anchors"])
    with pytest.raises(FileExistsError):
        incumbent.replay_incumbent_possessions(tmp_path, output, tmp_path)


def test_outer_arms_share_solves_and_hybrid_uses_the_two_role_deviations():
    from bil.models.rapm.final_history_outer import HYBRIDS, _primary

    rows, scored, keys, spm = block_data()
    selection = {name: Specification(name, *PENALTIES) for name in WINDOWS}
    arms = _primary(selection, "CAREER-H730", 0.75)
    assert arms["same-penalty-W5"] == selection["W5-H730"]
    assert arms["scaled-W5"] == Specification("W5-H730", 22.5, 45.0)
    block = fit_forecast(rows, CUTOFF, scored, keys, spm, (), (), arms, hybrids=HYBRIDS)
    assert len(block.solver) == len(set(arms.values()))
    np.testing.assert_array_equal(
        block.predictions["same-penalty-W5"], block.predictions["W5-H730"]
    )
    for name, (offense, defense) in HYBRIDS.items():
        np.testing.assert_array_equal(
            block.ratings[name].player_ids, block.ratings[offense].player_ids
        )
        np.testing.assert_allclose(
            block.ratings[name].deviation,
            np.column_stack(
                (block.ratings[offense].deviation[:, 0], block.ratings[defense].deviation[:, 1])
            ),
            atol=0,
            rtol=0,
        )
