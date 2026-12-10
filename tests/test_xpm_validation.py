"""xPM validation (#355): snapshots, native predictor, game layer, pairing and the freeze check."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.evaluation import m11_inputs
from bil.evaluation.m11_ratings import canonical_parquet
from bil.models.team_outcomes import Game
from bil.models.xpm import forecast
from bil.models.xpm import validation as v

needs_source = pytest.mark.skipif(
    not (v.ROOT / "src" / "bil").is_dir(), reason="needs a source checkout (editable install)"
)

DATES = [(2024, date(2024, 10, 22)), (2024, date(2024, 10, 23)), (2024, date(2024, 10, 24))]
HASH = "a" * 64


def _ratings(path: Path, days: int = 3, config: str = HASH, model: str = "xpm") -> Path:
    rows = []
    for k in range(days):
        day = date(2024, 10, 22 + k)
        for player, (o, d) in {1: (1.0 + k, 0.5), 2: (-1.0, 0.25 * k), 3: (0.0, 0.0)}.items():
            rows.append(
                f"('{model}', '{config}', 'pregame', 2024, DATE '{day}', "
                f"DATE '{day}' - INTERVAL 1 DAY, {player}::BIGINT, {o}, {d}, {o + d})"
            )
    with duckdb.connect() as db:
        db.execute(f"""COPY (SELECT * FROM (VALUES {", ".join(rows)}) t(model_id, config_hash,
            clock_type, season, as_of_date, fit_through, player_id, o_impact, d_impact,
            total_impact)) TO '{path}' (FORMAT PARQUET)""")
    return path


def test_model_ids_and_pairs_follow_spec_section_7() -> None:
    assert v.model_id("xpm") == "xpm" and v.model_id("w2-0") == "xpm-w2-0"
    assert set(v.POSSESSION_ABLATIONS) == {
        "w2-0",
        "w2-50",
        "raw",
        "ctx-base",
        "prior-box",
        "static",
        "stack-poss",
        "gt-weight",
        "foul-wide",
    }
    assert set(v.GAME_ABLATIONS) == {*v.ARMS[1:], *v.VARIANTS}
    for a, r in (*v.POSSESSION_ABLATIONS.values(), *v.GAME_ABLATIONS.values()):
        assert r == "xpm" and a != "xpm"
    assert v.OMITTED_ARMS == () and set(v.SUBSTITUTION_ARMS) <= set(v.ARMS)
    # B2B-matched diagnostic (#428): b2b-off against each comparator, and comparators with b-hat
    for name in v.GAME_COMPARATORS:
        assert v.GAME_B2B_MATCHED[f"xpm_b2b_off_vs_{name}"] == ("xpm-b2b-off", name)
        assert v.GAME_B2B_MATCHED[f"xpm_vs_{name}+b2b"] == ("xpm", f"{name}+b2b")
        assert v.GAME_B2B_MATCHED[f"xpm_b2b_matched_vs_{name}+b2b"] == (
            "xpm-b2b-matched",
            f"{name}+b2b",
        )
        assert f"xpm_b2b_refit_vs_{name}+b2b" in v.GAME_B2B_MATCHED_V2
    assert v.BOOTSTRAP_RESAMPLES == 2000 and v.BOOTSTRAP_SEED == 2023


def test_export_filters_to_scored_dates_and_checks_hash(tmp_path: Path) -> None:
    source = _ratings(tmp_path / "ratings_xpm.parquet")
    out = tmp_path / "xpm.parquet"
    with duckdb.connect() as db:
        rows = v.export_snapshots(db, source, DATES[:2], out, HASH)
    assert {d for _, d, *_ in rows} == {date(2024, 10, 22), date(2024, 10, 23)}
    adapter = canonical_parquet("xpm", HASH, out)
    assert adapter.snapshot(2024, date(2024, 10, 23)).player_id.tolist() == [1, 2, 3]
    with duckdb.connect() as db, pytest.raises(ValueError, match="config hash"):
        v.export_snapshots(db, source, DATES, tmp_path / "bad.parquet", "b" * 64)
    with duckdb.connect() as db, pytest.raises(ValueError, match="lack a snapshot"):
        v.export_snapshots(
            db, source, [*DATES, (2024, date(2024, 10, 30))], tmp_path / "gap.parquet", HASH
        )


def test_native_predictor_uses_level_and_zero_cold(tmp_path: Path) -> None:
    source = _ratings(tmp_path / "ratings_xpm.parquet")
    with duckdb.connect() as db:
        rows = v.export_snapshots(db, source, DATES, tmp_path / "x.parquet", HASH)
    levels = {key: 100.0 + i for i, key in enumerate(DATES)}
    adapter = v.native_adapter("xpm", HASH, rows, levels)
    snap = adapter.snapshot(2024, date(2024, 10, 23))
    assert snap.native_level == 101.0 and snap.cold == (0.0, 0.0)
    off, missing = snap.component(np.array([1, 99]), 0, native=True)
    assert off.tolist() == [2.0, 0.0] and missing == 1  # an unrated player gets 0
    # A 2023+ date without a LEBRON level is a hard error.
    with pytest.raises(ValueError, match="No LEBRON level"):
        v.native_adapter("xpm", HASH, rows, {})


def test_replacement_wrapper_sets_xpm_game_cold_only(tmp_path: Path) -> None:
    mine = _ratings(tmp_path / "xpm.parquet")
    other = _ratings(tmp_path / "other.parquet", model="bpm_bpm2")
    before = m11_inputs.canonical_parquet
    with v.xpm_game_replacement():
        a = m11_inputs.load_rating_adapter(
            "xpm", tmp_path, tmp_path, (2024,), canonical=(mine, HASH)
        )
        b = m11_inputs.load_rating_adapter(
            "bpm_bpm2", tmp_path, tmp_path, (2024,), canonical=(other, HASH)
        )
    assert m11_inputs.canonical_parquet is before  # restored
    day = date(2024, 10, 23)
    assert a.snapshot(2024, day).team().cold == -2.0
    assert b.snapshot(2024, day).team().cold == 0.0
    assert a.snapshot(2024, day).cold == (0.0, 0.0)  # the native cold stays 0


def _table(n: int = 8, seed: int = 3) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    t: dict[str, Any] = {
        "b2b_home": rng.integers(0, 2, n),
        "b2b_away": rng.integers(0, 2, n),
        "core_home": rng.normal(3, 2, n),
        "core_away": rng.normal(3, 2, n),
        "load_home": rng.uniform(0, 1, n),
        "load_away": rng.uniform(0, 1, n),
        "cos_home": rng.uniform(0, 0.4, n),
        "cos_away": rng.uniform(0, 0.4, n),
        "gamma_load": np.full(n, 0.7),
        "gamma_cos": np.full(n, 25.0),
        "b_hat": np.full(n, -2.05),
        "home_edge_points": np.full(n, 2.4),
        "neutral_site": np.zeros(n, dtype=bool),
        "game_id": np.array([f"002{i:07d}" for i in range(n)]),
        "game_date": np.array([date(2022, 11, 1 + i).toordinal() for i in range(n)]),
    }
    edge = t["home_edge_points"]
    t["signal"] = v.layer_raw(t, "load", forecast.B2B_X2) - edge
    t["signal_overlap_off"] = v.layer_raw(t, "load", forecast.B2B_X2, 0.0) - edge
    t["signal_overlap_cos"] = v.layer_raw(t, "cos", forecast.B2B_X2) - edge
    t["signal_b2b_refit"] = v.layer_raw(t, "load", t["b_hat"]) - edge
    t["signal_b2b_off"] = v.layer_raw(t, "load", 0.0) - edge
    t["pos"] = {g: i for i, g in enumerate(t["game_id"].tolist())}
    return t


def test_layer_raw_matches_the_forecast_layer_arithmetic() -> None:
    t = _table()
    for i in range(len(t["game_id"])):
        out = forecast.forecast_variants(
            t["core_home"][i],
            t["core_away"][i],
            (t["load_home"][i], t["load_away"][i]),
            (t["cos_home"][i], t["cos_away"][i]),
            (int(t["b2b_home"][i]), int(t["b2b_away"][i])),
            float(t["gamma_load"][i]),
            float(t["gamma_cos"][i]),
            float(t["b_hat"][i]),
        )
        edge = t["home_edge_points"][i]
        assert v.layer_raw(t, "load", forecast.B2B_X2)[i] - edge == pytest.approx(out["xpm"])
        assert v.layer_raw(t, "cos", forecast.B2B_X2)[i] - edge == pytest.approx(out["overlap-cos"])
        assert v.layer_raw(t, "load", t["b_hat"])[i] - edge == pytest.approx(out["b2b-refit"])
    v.check_layers(t)
    t["signal"] = t["signal"] + 1e-3
    with pytest.raises(ValueError, match="differs from the forecast table"):
        v.check_layers(t)
    with pytest.raises(ValueError):
        v.layer_raw(t, "other", 0.0)


def _games(n: int = 8, start: date = date(2022, 11, 1), margins: Any = None) -> list[Game]:
    rng = np.random.default_rng(5)
    values = rng.normal(2, 10, n) if margins is None else margins
    return [
        Game(
            f"002{i:07d}",
            2022,
            date.fromordinal(start.toordinal() + i),
            False,
            "H",
            "A",
            ("H", "A"),
            float(values[i]),
        )
        for i in range(n)
    ]


def test_game_heads_are_fit_on_the_b_hat_layer_never_minus_1_70() -> None:
    t = _table()
    games = _games()
    out = v.xpm_game_raw(t, games, games)
    # The primary scores with -1.70 through the head fit on the b-hat layer.
    from bil.evaluation.m11 import calibrate, daily_head

    head = daily_head(games, v.layer_raw(t, "load", t["b_hat"]))
    expected = calibrate(v.layer_raw(t, "load", forecast.B2B_X2), head)
    np.testing.assert_allclose(out["xpm"][0], expected[0])
    wrong = daily_head(games, v.layer_raw(t, "load", forecast.B2B_X2))
    assert not np.isclose(wrong["a"], head["a"])
    # b2b-refit and b2b-off share the head and differ only in b.
    refit = calibrate(v.layer_raw(t, "load", t["b_hat"]), head)
    np.testing.assert_allclose(out["b2b-refit"][0], refit[0])
    off = calibrate(v.layer_raw(t, "load", 0.0), head)
    np.testing.assert_allclose(out["b2b-off"][0], off[0])
    # overlap-off uses gamma 0 with its own head; overlap-cos uses the cos layer.
    assert not np.allclose(out["overlap-off"][0], out["xpm"][0])
    cos_head = daily_head(games, v.layer_raw(t, "cos", t["b_hat"]))
    np.testing.assert_allclose(
        out["overlap-cos"][0], calibrate(v.layer_raw(t, "cos", forecast.B2B_X2), cos_head)[0]
    )
    assert all(np.all((p > 0) & (p < 1)) for _, p in out.values())


def test_b2b_matched_contribution_is_identical_for_every_model_and_rating_scale() -> None:
    """#464: the B2B term enters every model's margin with coefficient 1 after its own head, so
    halving a comparator's raw signal leaves its B2B contribution equal to xpm's. The #428
    single slope on raw + B2B scaled B2B by each model's rating-scale slope."""
    from bil.evaluation.m11 import calibrate, daily_head

    t = _table()
    games = _games()
    b2b = v.b2b_term(t, games)
    assert np.any(b2b != 0.0)
    raw = np.random.default_rng(11).normal(0, 4, len(games))
    contributions = []
    for scale in (1.0, 0.5):
        head = v.b2b_head(games, scale * raw, b2b)
        with_b2b = v.calibrate_b2b(scale * raw, head, b2b)[0]
        without = v.calibrate_b2b(scale * raw, head, np.zeros_like(b2b))[0]
        contributions.append(with_b2b - without)
        np.testing.assert_allclose(with_b2b, calibrate(scale * raw, head)[0] + b2b)
    np.testing.assert_allclose(contributions[0], b2b)
    np.testing.assert_allclose(contributions[1], b2b)
    # xpm-b2b-matched: xpm's B2B-free layer with the same offset head
    layer = v.layer_raw(t, "load", 0.0)
    xm = v.xpm_b2b_matched(t, games, games)
    head_x = v.b2b_head(games, layer, b2b)
    np.testing.assert_allclose(xm[0], calibrate(layer, head_x)[0] + b2b)
    assert np.all((xm[1] > 0) & (xm[1] < 1))
    # the old construction attenuated a half-scale comparator's B2B by its slope
    old = [daily_head(games, s * raw + b2b)["b"] for s in (1.0, 0.5)]
    assert not np.isclose(old[0], old[1])
    with pytest.raises(ValueError, match="differ in length"):
        v.b2b_head(games, raw, b2b[:-1])
    bad = b2b.copy()
    bad[0] = np.nan
    with pytest.raises(ValueError, match="non-finite"):
        v.b2b_head(games, raw, bad)


def test_forecast_positions_require_every_game_date_and_non_neutral() -> None:
    t = _table()
    games = _games()
    assert v.forecast_positions(t, games).tolist() == list(range(8))
    with pytest.raises(ValueError, match="lack forecast rows"):
        v.forecast_positions(t, _games(9))
    with pytest.raises(ValueError, match="dates differ"):
        v.forecast_positions(t, _games(start=date(2022, 11, 2)))
    t["neutral_site"][2] = True
    with pytest.raises(ValueError, match="neutral-site"):
        v.forecast_positions(t, games)


def _preds() -> tuple[Any, Any, dict[str, Any]]:
    rng = np.random.default_rng(1)
    n = 6000
    clusters = np.repeat(np.arange(400), n // 400)
    truth = rng.normal(0, 3, n)
    y = 100 + truth + rng.normal(0, 12, n)
    preds = {v.model_id(a): 100 + truth * 0.5 + rng.normal(0, 0.4, n) for a in v.ARMS}
    preds["xpm-ctx-base"] = 100 + truth + rng.normal(0, 0.3, n)  # clearly better than xpm
    preds["lebron"] = preds["xpm"].copy()
    return y, clusters, preds


def test_possession_pairing_is_deterministic_and_improves_only_when_interval_below_zero() -> None:
    y, clusters, preds = _preds()
    first = v.possession_block(y, clusters, preds)
    assert first == v.possession_block(y, clusters, preds)
    pair = first["ablations"]["ctx-base"]
    assert pair["verdict"] == "better" and pair["delta"] < 0
    assert first["ablations"]["w2-0"]["verdict"] != "better"
    assert first["structural"]["xpm_vs_lebron"]["delta"] == 0.0
    assert first["structural"]["xpm_vs_lebron"]["verdict"] == "inconclusive"
    assert first["possessions"] == y.size and first["games"] == 400


def test_game_block_reports_margin_mse_with_game_and_week_intervals() -> None:
    games = _games(120, margins=np.random.default_rng(9).normal(2, 11, 120))
    margin = np.array([g.margin for g in games])
    rng = np.random.default_rng(2)
    good = margin + rng.normal(0, 2, 120)
    bad = rng.normal(0, 8, 120)

    def head(m: Any) -> tuple[Any, Any]:
        return m, np.clip(0.5 + m / 40, 0.05, 0.95)

    preds = {"xpm": head(bad), "xpm-static": head(good), "hca": head(np.full(120, 2.0))}
    block = v.game_block(games, preds, {"static": ("xpm-static", "xpm"), "h": ("xpm", "hca")})
    pair = block["paired"]["static"]
    assert pair["mse_delta"] < 0 and pair["verdict_game"] == "better"
    assert set(pair) >= {"mse_ci95_game", "mse_ci95_week", "rmse_delta", "log_loss_delta"}
    assert block["arms"]["xpm"]["margin_mse"] == pytest.approx(np.mean((bad - margin) ** 2))
    assert block["games"] == 120


def test_luck_drift_is_the_adjusted_minus_raw_mean_per_100(tmp_path: Path) -> None:
    root = tmp_path / v.POSSESSIONS
    root.mkdir()
    with duckdb.connect() as db:
        db.execute(f"""COPY (SELECT * FROM (VALUES
            (2023, 'regular', 1.0, 1.01, 1.0025, 1.005), (2023, 'regular', 1.0, 0.99, 0.9975, 0.995),
            (2023, 'playoffs', 1.0, 2.0, 2.0, 2.0), (2022, 'regular', 1.0, 0.5, 0.5, 0.5))
            t(season_start_year, season_type, y_raw, y_w0, y_w25, y_w50))
            TO '{root / "2023-24.parquet"}' (FORMAT PARQUET)""")
        out = v.luck_drift(db, tmp_path)
    assert list(out) == ["2023"]
    assert out["2023"]["w0"] == pytest.approx(0.0)
    assert out["2023"]["possessions"] == 2 and out["2023"]["exceeds_0_2"] == []


def test_arm_parameters_keep_plain_and_ridge_weights() -> None:
    plain = {"2022": {"free": [2.4, -2.0], "weights": {"R_O": 0.5}, "ridge_lambda": 0.0, "mse": 1}}
    entry = {
        "ahead": {"kappa": 0.0, "plain": plain, "selection": None},
        "inseason": {"kappa": 100.0, "plain": plain, "ridge": plain, "selection": {"k": 1}},
        "gamma_load": 0.0,
        "gamma_load_unconstrained": -1.0,
        "gamma_cos": 27.0,
        "gamma_cos_unconstrained": 27.0,
        "gamma_games": 5,
        "plain_parents": {"gamma_cos": 29.0},
    }
    out = v.arm_parameters({"arms": {"xpm": entry}})["xpm"]
    assert out["inseason"]["ridge"]["2022"]["b_hat"] == -2.0
    assert out["ahead"]["ridge"] is None and out["gamma_cos"] == 27.0
    assert out["plain_parents"] == {"gamma_cos": 29.0}


@needs_source
def test_closure_contains_this_module_and_the_harness_but_not_the_report() -> None:
    closure = v.import_closure()
    assert "src/bil/models/xpm/validation.py" in closure
    assert "src/bil/evaluation/m11_run.py" in closure
    assert "src/bil/models/xpm/forecast.py" in closure
    assert not any(path.endswith("xpm/report.py") for path in closure)


@needs_source
def test_closure_reaches_no_other_rating_model() -> None:
    """Edits to BPM or PIPM must not move the xPM freeze (#424)."""
    closure = v.import_closure()
    for package in ("bpm", "pipm", "pulse"):
        assert not any(p.startswith(f"src/bil/models/{package}/") for p in closure), package
    assert "src/bil/evaluation/freeze.py" in closure


@needs_source
def test_neutral_helpers_match_the_bpm_and_pipm_copies() -> None:
    from bil.evaluation import freeze
    from bil.models.bpm import validation as bpm_validation
    from bil.models.pipm import validation as pipm_validation

    assert freeze.import_closure(bpm_validation.ROOTS) == bpm_validation.import_closure()
    assert freeze.ROOT == bpm_validation.ROOT == v.ROOT
    assert freeze.LEVEL_MODEL == pipm_validation.LEVEL_MODEL == v.LEVEL_MODEL
    assert freeze.SEASONS == pipm_validation.SEASONS
    assert v.BPM_COLD == bpm_validation.COLD


@needs_source
def test_adr_text_is_the_accepted_section() -> None:
    text = v.adr_text()
    assert text.startswith("## ADR-0056") and "Zero xPM labels" in text
    assert "## ADR-0057" not in text


def test_adr_text_ignores_a_later_appended_adr() -> None:
    """#455: appending an ADR after the bound one leaves its hashed text unchanged."""
    last = "# Decisions\n\n## ADR-0061 — v2\n\n- body\n"
    appended = last + "\n## ADR-0062 — later\n\n- other\n"
    assert v.adr_text("ADR-0061", last) == v.adr_text("ADR-0061", appended)
    assert v.adr_text("ADR-0061", appended) == "## ADR-0061 — v2\n\n- body\n"
    with pytest.raises(ValueError, match="ADR-0099"):
        v.adr_text("ADR-0099", last)


def test_freeze_record_is_checked_against_the_commit_and_current_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    freeze = root / "docs" / "xpm-freeze-v1.json"
    state = {"code_sha256": {"a.py": "1" * 64}, "arms": ["xpm"], "harness_base_commit": "x"}
    freeze.write_text(json.dumps(state))

    def run(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
            cwd=root,
            check=True,
            capture_output=True,
        )

    run("init", "-q")
    monkeypatch.setattr(v, "ROOT", root)
    monkeypatch.setattr(v, "FREEZE", freeze)
    monkeypatch.setattr(v, "record", lambda *_: json.loads(json.dumps(state)))
    with pytest.raises(subprocess.CalledProcessError):  # nothing committed yet
        v.check_freeze(tmp_path, tmp_path)
    run("add", ".")
    run("commit", "-qm", "freeze")
    assert len(v.check_freeze(tmp_path, tmp_path)) == 64
    # The base commit moves with every commit and is not part of the check.
    state["harness_base_commit"] = "y"
    assert len(v.check_freeze(tmp_path, tmp_path)) == 64
    # Code hashes that moved after the freeze refuse to score.
    state["code_sha256"] = {"a.py": "2" * 64}
    with pytest.raises(ValueError, match="differs from the freeze record.*code_sha256"):
        v.check_freeze(tmp_path, tmp_path)
    state["code_sha256"] = {"a.py": "1" * 64}
    # An edited but uncommitted record refuses to score.
    freeze.write_text(json.dumps({**state, "arms": []}))
    with pytest.raises(ValueError, match="Commit the xPM freeze record"):
        v.check_freeze(tmp_path, tmp_path)


# The squash commit that landed the scored xPM v1 freeze (#355, PR #419).
XPM_FREEZE_COMMIT = "f6aae53cde19dc17ea70692b1f53968494943da5"
# PR #453 was squash-merged as 4278667; the scoring commit ccba48f is not on main (#465).
XPM_FREEZE_V2_COMMIT = "4278667"


def _has_commit(commit: str) -> bool:
    if not (v.ROOT / ".git").exists():
        return False
    probe = subprocess.run(
        ["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=v.ROOT, capture_output=True
    )
    return probe.returncode == 0


@pytest.mark.skipif(
    not _has_commit(XPM_FREEZE_COMMIT), reason="needs a git checkout with the freeze commit"
)
def test_committed_freeze_record_matches_the_hashed_code() -> None:
    """xpm-freeze-v1 is historical: it matches the code at its freeze commit, not HEAD.

    #424 moved the closure off BPM and PIPM, so the v1 closure no longer matches HEAD's and
    `check_freeze` refuses to rescore v1; a rescore needs a replay at that commit.
    """
    frozen = json.loads(v.FREEZE_V1.read_text())
    assert frozen["version"] == "xpm-freeze-v1"
    for path, digest in frozen["code_sha256"].items():
        blob = subprocess.check_output(["git", "show", f"{XPM_FREEZE_COMMIT}:{path}"], cwd=v.ROOT)
        assert hashlib.sha256(blob).hexdigest() == digest, path
    assert frozen["bootstrap"] == {"resamples": 2000, "seed": 2023}
    assert frozen["omitted_arms"]["arms"] == ["gt-weight", "foul-wide"]
    v1_arms = set(v.ARMS) - set(v.SUBSTITUTION_ARMS)
    assert set(frozen["arm_parameters"]) == v1_arms
    assert set(frozen["game_ablations"]) == {*v1_arms - {"xpm"}, *v.VARIANTS}
    assert set(frozen["possession_ablations"]) == set(v.POSSESSION_ABLATIONS) - set(
        v.SUBSTITUTION_ARMS
    )
    for name in ("xpm-possessions-v2", "xpm-rapm-v2", "xpm-prior-v3", "xpm-rolling-v2"):
        assert len(frozen["builds"][name]["manifest_sha256"]) == 64
    assert frozen["selected_parameters"]["b2b_x2"] == forecast.B2B_X2


def test_b2b_term_is_the_pre_2023_schedule_layer() -> None:
    from types import SimpleNamespace

    t = {
        "game_id": np.array(["g1", "g2"]),
        "game_date": np.array([date(2024, 1, 2).toordinal(), date(2024, 1, 3).toordinal()]),
        "b_hat": np.array([-2.0, -2.0]),
        "b2b_home": np.array([1.0, 0.0]),
        "b2b_away": np.array([0.0, 1.0]),
        "neutral_site": np.array([False, False]),
    }
    t["pos"] = {"g1": 0, "g2": 1}
    games = [
        SimpleNamespace(game_id="g2", day=date(2024, 1, 3)),
        SimpleNamespace(game_id="g1", day=date(2024, 1, 2)),
    ]
    term = v.b2b_term(t, games)  # type: ignore[arg-type]
    pace = forecast.FROZEN_PACE / 100.0
    np.testing.assert_allclose(term, [pace * 2.0, -pace * 2.0])


def test_committed_v2_freeze_record_describes_v2() -> None:
    """xpm-freeze-v2 (#428) binds the v3/v4 builds, runs the substitution arms and records the
    B2B-matched diagnostic and ADR-0061."""
    if not v.FREEZE.exists():
        pytest.skip("needs the source checkout")
    frozen = json.loads(v.FREEZE.read_text())
    assert frozen["version"] == v.VERSION == "xpm-freeze-v2" and frozen["issue"] == 428
    assert set(frozen["builds"]) == {*v.UPSTREAM, v.STACK}
    assert frozen["omitted_arms"]["arms"] == []
    assert frozen["substitution_arms"]["arms"] == list(v.SUBSTITUTION_ARMS)
    assert set(frozen["b2b_matched"]["pairs"]) == set(v.GAME_B2B_MATCHED_V2)
    assert set(frozen["arm_parameters"]) == set(v.ARMS)
    assert "adr_0061_text" in frozen["inputs_sha256"]
    for arm in v.SUBSTITUTION_ARMS:
        params = frozen["arm_parameters"][arm]
        assert params["gamma_cos"] == frozen["arm_parameters"]["xpm"]["gamma_cos"]


@pytest.mark.skipif(
    not _has_commit(XPM_FREEZE_V2_COMMIT), reason="needs a git checkout with the v2 squash commit"
)
def test_committed_v2_freeze_record_matches_the_squash_commit() -> None:
    """#465: xpm-freeze-v2 is historical at HEAD. On main its reachable commit is the squash
    merge 4278667 (the scoring commit ccba48f lives only on the #428 branch). At 4278667 every
    hashed source file and research doc matches the record. The one difference is
    ADR-0061: ADR-0062 was appended in the same squash, so the raw ADR-0061 section gained one
    trailing newline. It equals the frozen text after #455's trailing-whitespace
    normalization."""
    if not v.FREEZE.exists():
        pytest.skip("needs the source checkout")
    frozen = json.loads(v.FREEZE.read_text())
    assert frozen["version"] == "xpm-freeze-v2"

    def show(path: str) -> bytes:
        return subprocess.check_output(
            ["git", "show", f"{XPM_FREEZE_V2_COMMIT}:{path}"], cwd=v.ROOT
        )

    for path, digest in frozen["code_sha256"].items():
        assert hashlib.sha256(show(path)).hexdigest() == digest, path
    inputs = frozen["inputs_sha256"]
    for key, digest in inputs.items():
        if key.startswith("doc_"):
            blob = show(f"docs/research/{key[4:]}")
            assert hashlib.sha256(blob).hexdigest() == digest, key
    decisions = show("docs/DECISIONS.md").decode()

    def raw(name: str) -> str:
        match = re.search(rf"^## {name} .*?(?=^## ADR-|\Z)", decisions, re.S | re.M)
        assert match is not None
        return match.group(0)

    sha = v._sha_text
    assert sha(raw("ADR-0056")) == inputs["adr_0056_text"]
    assert sha(raw("ADR-0061")) != inputs["adr_0061_text"]  # the whitespace delta
    assert raw("ADR-0061") == raw("ADR-0061").rstrip() + "\n\n"
    assert sha(v.adr_text("ADR-0061", decisions)) == inputs["adr_0061_text"]
    # the other git-tracked inputs (#473)
    tracked = {
        "xpm_freeze_v1": "docs/research/xpm-freeze-v1.json",
        "bpm_freeze": "docs/research/bpm-freeze-v1.json",
        "m11_context_freeze": "docs/research/m11-context-freeze.json",
        "m11_protocol": "docs/research/m11-benchmark-protocol.md",
        "lebron_freeze": "docs/research/lebron-freeze-v2.json",
        "expected_impact_outer_addendum": "docs/research/expected-impact-outer-addendum.md",
    }
    for key, path in tracked.items():
        assert hashlib.sha256(show(path)).hexdigest() == inputs[key], key
