import hashlib
import importlib.util
from datetime import date
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

from bil.features.defensive_tracking import Tier
from bil.features.defensive_tracking_v2 import (
    AS_OF_COUNT_COLUMNS,
    COUNTS,
    as_of_features,
    build,
    exposure_gate,
    latest,
    matchup_rates,
    permute_dates_within_player,
    permute_feature_vectors,
    permute_feature_vectors_within_date,
)
from bil.models.matchup_v2_anchor import (
    anchor_extension_blockers,
    registered_anchor_spec,
    verify_anchor_archive,
)

ROOT = Path(__file__).resolve().parents[1]


def _frame(rows):
    base = {name: np.nan for name in AS_OF_COUNT_COLUMNS}
    records = []
    for row in rows:
        record = dict(base)
        record["expected_three_attempts"] = row.get("three_fga", np.nan)
        record["expected_three_makes"] = (
            row["three_fga"] * 0.35
            if "three_fga" in row and pd.notna(row.get("three_fga"))
            else np.nan
        )
        record.update(row)
        records.append(record)
    frame = pd.DataFrame(records)
    frame["game_date"] = pd.to_datetime(frame["game_date"])
    return frame


def _requests(pairs):
    return pd.DataFrame(
        {"player_id": [p for p, _ in pairs], "game_date": pd.to_datetime([d for _, d in pairs])}
    )


def test_exposure_gate_zero_partial_and_full():
    gate = exposure_gate(np.array([0.0, 250.0, 500.0, 1500.0, np.nan, -5.0, np.inf]))
    assert gate[0] == 0.0
    assert gate[1] == pytest.approx(250 / 750)
    assert gate[2] == pytest.approx(0.5)
    assert gate[3] == pytest.approx(0.75)
    assert gate[4:].tolist() == [0.0, 0.0, 0.0]
    # Zero exposure retains the exact box prior: any finite correction is gated to zero.
    assert 12.5 * exposure_gate(np.array([0.0]))[0] == 0.0
    for bad in (0.0, -1.0, np.nan, np.inf):
        with pytest.raises(ValueError, match="pseudo-exposure"):
            exposure_gate(np.array([1.0]), pseudo=bad)


def test_matchup_rates_zero_denominators_are_missing():
    counts = pd.DataFrame(
        {
            "rating_weighted": [0.0, 10.0],
            "rating_pp": [0.0, 10.0],
            "usage_weighted": [0.0, np.nan],
            "usage_pp": [0.0, 0.0],
            "creation_weighted": [0.0, 0.0],
            "creation_pp": [0.0, 0.0],
            "rating_time_weighted": [0.0, 0.0],
            "rating_time": [0.0, 0.0],
            "star_pp": [0.0, 0.0],
            "guard_pp": [0.0, 0.0],
            "forward_pp": [0.0, 0.0],
            "center_pp": [0.0, 0.0],
            "position_pp": [0.0, 0.0],
            "switches": [0.0, 2.0],
            "switches_pp": [0.0, 0.0],
            "help_fga": [0.0, 0.0],
            "help_fga_pp": [0.0, 0.0],
            "help_blocks": [0.0, 0.0],
            "help_blocks_pp": [0.0, 0.0],
            "help_fgm": [0.0, 0.0],
            "two_fga": [0.0, 4.0],
            "two_fga_pp": [0.0, 0.0],
            "two_fgm": [0.0, 2.0],
            "three_fga": [0.0, 0.0],
            "three_fga_pp": [0.0, 0.0],
            "three_fgm": [0.0, 0.0],
            "expected_three_attempts": [0.0, 0.0],
            "expected_three_makes": [0.0, 0.0],
            "assists": [0.0, 1.0],
            "assists_pp": [0.0, 5.0],
            "potential_assists": [0.0, 0.0],
            "potential_assists_pp": [0.0, 5.0],
            "fouls": [0.0, 0.0],
            "fouls_pp": [0.0, 0.0],
            "fta": [0.0, 0.0],
            "fta_pp": [0.0, 0.0],
            "tov": [0.0, 0.0],
            "tov_pp": [0.0, 0.0],
            "fgm": [0.0, 6.0],
            "fga": [0.0, 10.0],
        }
    )
    rates = matchup_rates(counts)
    assert rates.iloc[0].isna().drop(labels=["three_residual_pct"]).all()
    assert rates.loc[0, "difficulty_rating"] != rates.loc[0, "difficulty_rating"]  # NaN
    assert rates.loc[1, "difficulty_rating"] == pytest.approx(1.0)
    assert rates.loc[1, "two_fg_pct"] == pytest.approx(0.5)
    assert np.isnan(rates.loc[1, "three_fg_pct"])
    assert rates.loc[1, "potential_assist_rate"] == 0.0


def test_build_statuses_missing_invalid_zero_and_observed(tmp_path):
    game = tmp_path / "current.parquet"
    previous = tmp_path / "previous.parquet"
    source = tmp_path / "matchups.parquet"
    with duckdb.connect() as db:
        db.execute("""
            CREATE TABLE box AS
            SELECT * FROM (VALUES
                ('0022000001', 1,10,20,DATE '2020-12-01',110,100,0.20,50,0),
                ('0022000001', 2,20,10,DATE '2020-12-01',110,220,0.45,50,0),
                ('0022000001', 3,10,20,DATE '2020-12-01',10,100,0.20,0,0),
                ('0022000001', 4,10,20,DATE '2020-12-01',10,100,0.20,0,0),
                ('0022000001', 5,10,20,DATE '2020-12-01',10,100,0.20,0,0)
            ) t(game_id,player_id,team_id,opp_team_id,game_date,min,off_rating,usg_pct,pts,ast)
        """)
        db.execute("ALTER TABLE box ADD COLUMN fg3a INTEGER DEFAULT 10")
        db.execute("ALTER TABLE box ADD COLUMN fg3m INTEGER DEFAULT 3")
        db.execute("COPY box TO ?", [str(game)])
        db.execute("UPDATE box SET game_date=DATE '2020-11-01', off_rating=93, usg_pct=0.22")
        db.execute("COPY box TO ?", [str(previous)])
        values = ", ".join(f"1::DOUBLE AS {field}" for field in COUNTS.values())
        db.execute(
            f"""
            COPY (SELECT '0022000001' AS game_id, def_person_id, 2 AS off_person_id,
                10 AS def_team_id, 20 AS off_team_id, 'G' AS off_position,
                0.5 AS percentage_defender_total_time, partial_possessions::DOUBLE AS partial_possessions,
                {values}
                FROM (VALUES (1,8), (3,0), (4,-1)) AS pair(def_person_id,partial_possessions)) TO ?
        """,
            [str(source)],
        )
        build(db, source, game, previous, date(2020, 12, 2))
        counts = db.sql("SELECT * FROM defender_game ORDER BY player_id").df()
    assert counts.status.tolist() == [
        "observed",
        "missing",
        "zero_exposure",
        "invalid",
        "missing",
    ]
    rates = matchup_rates(counts)
    assert rates.loc[0, "mfg_pct"] == 1.0
    # Invalid and missing rows carry no usable numerator/denominator sums.
    assert np.isnan(rates.loc[3, "mfg_pct"])
    assert np.isnan(rates.loc[1, "mfg_pct"])
    assert np.isnan(rates.loc[3, "assist_rate"])


def test_as_of_excludes_same_day_and_future_for_player_and_league():
    frame = _frame(
        [
            {
                "player_id": 1,
                "game_date": "2020-01-01",
                "partial_possessions": 10.0,
                "fgm": 5.0,
                "fga": 10.0,
                "two_fgm": 3.0,
                "two_fga": 6.0,
                "three_fgm": 2.0,
                "three_fga": 4.0,
            },
            {
                "player_id": 1,
                "game_date": "2020-01-08",
                "partial_possessions": 999.0,
                "fgm": 0.0,
                "fga": 100.0,
                "two_fgm": 0.0,
                "two_fga": 100.0,
                "three_fgm": 0.0,
                "three_fga": 0.0,
            },
            {
                "player_id": 1,
                "game_date": "2020-01-15",
                "partial_possessions": 999.0,
                "fgm": 100.0,
                "fga": 100.0,
                "two_fgm": 100.0,
                "two_fga": 100.0,
                "three_fgm": 0.0,
                "three_fga": 0.0,
            },
            {
                "player_id": 2,
                "game_date": "2020-01-08",
                "partial_possessions": 10.0,
                "fgm": 100.0,
                "fga": 100.0,
                "two_fgm": 100.0,
                "two_fga": 100.0,
                "three_fgm": 0.0,
                "three_fga": 0.0,
            },
        ]
    )
    out = as_of_features(frame, _requests([(1, "2020-01-08")]))
    assert out.loc[0, "partial_possessions"] == 10.0
    assert out.loc[0, "status"] == "observed"
    # League mean is player 1's own prior rate (3/6); same-day/future extremes are excluded.
    assert out.loc[0, "two_fg_pct"] == pytest.approx(0.5)
    assert out.loc[0, "three_fg_pct"] == pytest.approx(0.5)


def test_as_of_365_day_cap_for_player_and_league():
    request = pd.Timestamp("2021-01-08")
    inside = request - pd.Timedelta(days=365)
    outside = request - pd.Timedelta(days=366)
    frame = _frame(
        [
            {
                "player_id": 1,
                "game_date": outside,
                "partial_possessions": 1000.0,
                "two_fgm": 0.0,
                "two_fga": 100.0,
            },
            {
                "player_id": 1,
                "game_date": inside,
                "partial_possessions": 10.0,
                "two_fgm": 3.0,
                "two_fga": 6.0,
                "fgm": 3.0,
                "fga": 6.0,
            },
            {
                "player_id": 2,
                "game_date": outside,
                "partial_possessions": 10.0,
                "two_fgm": 0.0,
                "two_fga": 1000.0,
            },
            {
                "player_id": 2,
                "game_date": inside,
                "partial_possessions": 10.0,
                "two_fgm": 1.0,
                "two_fga": 2.0,
            },
        ]
    )
    out = as_of_features(frame, _requests([(1, request)]))
    assert out.loc[0, "partial_possessions"] == 10.0
    # In-window league two-point mean is (3+1)/(6+2)=0.5; the day-366 rows are excluded.
    assert out.loc[0, "two_fg_pct"] == pytest.approx((3 + 50 * 0.5) / (6 + 50))


def test_as_of_statuses_and_evidence_tier():
    frame = _frame(
        [
            {
                "player_id": 1,
                "game_date": "2020-01-01",
                "partial_possessions": 10.0,
                "two_fgm": 1.0,
                "two_fga": 2.0,
                "evidence_tier": "captured",
            },
            {
                "player_id": 2,
                "game_date": "2020-01-01",
                "partial_possessions": np.nan,
                "two_fgm": 1.0,
                "two_fga": 2.0,
            },
            {
                "player_id": 3,
                "game_date": "2020-01-01",
                "partial_possessions": 0.0,
                "two_fgm": 0.0,
                "two_fga": 0.0,
            },
        ]
    )
    out = as_of_features(
        frame,
        _requests([(1, "2020-01-02"), (2, "2020-01-02"), (3, "2020-01-02"), (9, "2020-01-02")]),
    )
    assert out.status.tolist() == ["observed", "invalid", "zero_exposure", "missing"]
    assert np.isnan(out.loc[1, "partial_possessions"])
    assert out.loc[0, "evidence_tier"] == "captured"
    # Missing tier falls back to the default (retrospective) rather than a stale game tier.
    assert out.loc[3, "evidence_tier"] == Tier.RETROSPECTIVE.value


def test_as_of_preserves_request_order_and_latest_matches():
    frame = _frame(
        [
            {
                "player_id": 1,
                "game_date": "2020-01-01",
                "partial_possessions": 10.0,
                "two_fgm": 3.0,
                "two_fga": 6.0,
            },
            {
                "player_id": 2,
                "game_date": "2020-01-03",
                "partial_possessions": 20.0,
                "two_fgm": 1.0,
                "two_fga": 4.0,
            },
        ]
    )
    requests = _requests([(2, "2020-01-10"), (1, "2020-01-05"), (1, "2020-01-10")])
    out = as_of_features(frame, requests)
    assert out.player_id.tolist() == [2, 1, 1]
    assert out.game_date.tolist() == list(pd.to_datetime(requests.game_date))
    rates, exposure = latest(frame, requests)
    np.testing.assert_allclose(
        rates["two_fg_pct"].to_numpy(dtype=float), out["two_fg_pct"].to_numpy(dtype=float)
    )
    np.testing.assert_allclose(exposure, out["partial_possessions"].to_numpy(dtype=float))


def test_as_of_league_pseudo_variants_and_validation():
    frame = _frame(
        [
            {
                "player_id": 1,
                "game_date": "2020-01-01",
                "partial_possessions": 10.0,
                "two_fgm": 3.0,
                "two_fga": 6.0,
            },
            {
                "player_id": 2,
                "game_date": "2020-01-01",
                "partial_possessions": 10.0,
                "two_fgm": 32.0,
                "two_fga": 94.0,
            },
        ]
    )
    requests = _requests([(1, "2020-01-02")])
    raw = as_of_features(frame, requests, league_pseudo=0.0)
    shrunk = as_of_features(frame, requests, league_pseudo=200.0)
    assert raw.loc[0, "two_fg_pct"] == pytest.approx(0.5)
    # League mean in window is (3+32)/(6+94)=0.35.
    assert shrunk.loc[0, "two_fg_pct"] == pytest.approx((3 + 200 * 0.35) / 206)
    with pytest.raises(ValueError, match="league_pseudo"):
        as_of_features(frame, requests, league_pseudo=-1.0)
    with pytest.raises(ValueError, match="window_days"):
        as_of_features(frame, requests, window_days=0)
    with pytest.raises(ValueError, match="missing required columns"):
        as_of_features(frame.drop(columns=["fga"]), requests)


def test_permutation_placebo_helpers_preserve_marginals():
    frame = _frame(
        [
            {
                "player_id": 1,
                "game_date": "2020-01-01",
                "partial_possessions": 10.0,
                "two_fgm": 1.0,
            },
            {
                "player_id": 1,
                "game_date": "2020-01-02",
                "partial_possessions": 20.0,
                "two_fgm": 2.0,
            },
            {
                "player_id": 2,
                "game_date": "2020-01-01",
                "partial_possessions": 30.0,
                "two_fgm": 3.0,
            },
            {
                "player_id": 2,
                "game_date": "2020-01-02",
                "partial_possessions": 40.0,
                "two_fgm": 4.0,
            },
        ]
    )
    by_date = permute_dates_within_player(frame, seed=7)
    assert by_date.groupby("player_id")["partial_possessions"].sum().tolist() == [30.0, 70.0]
    for player in (1, 2):
        assert sorted(by_date[by_date.player_id == player].game_date) == sorted(
            frame[frame.player_id == player].game_date
        )
    pd.testing.assert_frame_equal(by_date, permute_dates_within_player(frame, seed=7))

    by_feature = permute_feature_vectors(frame, seed=7)
    assert by_feature["partial_possessions"].sum() == frame["partial_possessions"].sum()
    assert by_feature[["player_id", "game_date"]].equals(frame[["player_id", "game_date"]])

    within_date = permute_feature_vectors_within_date(frame, seed=7)
    assert within_date.groupby("game_date")["partial_possessions"].sum().tolist() == [40.0, 60.0]
    assert within_date[["player_id", "game_date"]].equals(frame[["player_id", "game_date"]])


def test_anchor_spec_blockers_and_archive_hashes(tmp_path):
    registered = {
        "contiguous": {
            "folds": [
                {
                    "evaluation_season": 2019,
                    "training_target_set": "contiguous@2019-06-14",
                    "training_seasons": [2018],
                }
            ]
        }
    }
    frozen = {
        "contiguous@2019-06-14": {
            "cutoff": "2019-06-14",
            "seasons": [2018],
            "closes_season": 2018,
        }
    }
    calendar = {
        2018: (date(2018, 10, 16), date(2019, 6, 13)),
        2019: (date(2019, 10, 22), date(2020, 10, 11)),
    }
    spec = registered_anchor_spec(2019, registered=registered, frozen=frozen, calendar=calendar)
    assert spec.origin == "contiguous@2019-06-14"
    assert spec.training_seasons == (2018,)
    blockers = anchor_extension_blockers(
        2023,
        registered=registered,
        frozen=frozen,
        calendar=calendar,
        authorized_seasons=(2018, 2019),
    )
    assert any("AUTHORIZED_SEASONS" in item for item in blockers)
    assert any("no registered contiguous evaluation fold" in item for item in blockers)
    assert any("no frozen #28 origin closing season 2022" in item for item in blockers)
    with pytest.raises(ValueError, match="no registered #249 anchor fold"):
        registered_anchor_spec(2023, registered=registered, frozen=frozen, calendar=calendar)

    folder = tmp_path / "contiguous-2019"
    folder.mkdir(parents=True)
    payload = folder / "fits.json"
    payload.write_bytes(b"{}\n")
    digest = hashlib.sha256(payload.read_bytes()).hexdigest()
    entry = {
        "cutoff": "2019-06-14",
        "opening": "2019-10-22",
        "origin": "contiguous@2019-06-14",
        "inputs_sha256": {"fits.json": digest},
    }
    assert verify_anchor_archive(tmp_path, spec, entry) == {"fits.json": digest}
    entry["inputs_sha256"]["fits.json"] = "0" * 64
    with pytest.raises(ValueError, match="anchor hash differs"):
        verify_anchor_archive(tmp_path, spec, entry)


def test_existing_anchor_folds_reproduce_index_hashes():
    archive = ROOT / "data/processed/tracking_spm/issue-249-shrinkage-v2"
    if not (archive / "index.json").exists():
        pytest.skip("requires a source checkout with pinned #249 archive")
    import json

    from bil.models.matchup_v2_anchor import ANCHOR_INDEX_SHA256
    from bil.models.spm_build import target_inputs

    data = ROOT / "data"
    assert hashlib.sha256((archive / "index.json").read_bytes()).hexdigest() == ANCHOR_INDEX_SHA256
    _, registered, frozen, calendar, _ = target_inputs(data / "processed")
    index = json.loads((archive / "index.json").read_bytes())
    for season in (2019, 2020, 2021, 2022):
        spec = registered_anchor_spec(
            season, registered=registered, frozen=frozen, calendar=calendar
        )
        verified = verify_anchor_archive(archive, spec, index["folds"][str(season)])
        assert verified == index["folds"][str(season)]["inputs_sha256"]


def test_validator_script_reexports_src_api():
    spec = importlib.util.spec_from_file_location(
        "matchup_v2_validate_script", ROOT / "scripts/matchup_v2_validate.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from bil.models.matchup_v2 import opening_correction
    from bil.models.matchup_v2_validate import run

    assert module.opening_correction is opening_correction
    assert module.latest is latest
    assert module.run is run
