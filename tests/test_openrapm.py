from datetime import date

import numpy as np
import pytest

from bil.features.box import Appearance
from bil.models.openrapm.development import _box_record
from bil.models.openrapm.reallocation import hold_team_totals


def test_box_record_preserves_shot_counts_and_uses_end_year() -> None:
    row = Appearance(
        "0022100001",
        "7",
        "1",
        "2",
        "regular",
        date(2021, 10, 22),
        30 * 60_000,
        7,
        15,
        3,
        8,
        2,
        4,
        19,
        1,
        7,
        5,
        3,
        2,
        1,
        4,
    )
    box = _box_record(row, 2022)
    assert box["season"] == 2022
    assert [box[k] for k in ("fg3m", "fg3_miss", "fg2m", "fg2_miss", "ftm", "ft_miss")] == [
        3,
        5,
        4,
        3,
        2,
        2,
    ]


def test_reallocation_preserves_each_team_with_trades_and_rank_deficiency() -> None:
    weights = np.array([[400.0, 200, 0, 0], [0, 200, 500, 0], [0, 20, 50, 0]])
    anchor = np.array([1.0, 0.5, -2, -1])
    line = np.array([4.0, -0.5, -1, 2])
    actual = hold_team_totals(line, anchor, weights)
    np.testing.assert_allclose(weights @ actual, weights @ anchor, atol=1e-10)
    assert actual[-1] == line[-1]
    assert not np.array_equal(actual, anchor)


def test_reallocation_refuses_negative_exposure() -> None:
    with pytest.raises(ValueError, match="nonnegative"):
        hold_team_totals(np.zeros(2), np.ones(2), np.array([[10.0, -2]]))


@pytest.mark.parametrize("held", [None, (0.81, 1.07)])
def test_season_ridge_matches_augmented_dense_objective(held: tuple[float, float] | None) -> None:
    from scipy.sparse import csr_matrix

    from bil.models.openrapm.season_ridge import fit_season_ridge

    rng = np.random.default_rng(340)
    n = 12
    p = 2 * n
    lineups = np.zeros((140, p))
    for lineup in lineups:
        lineup[rng.choice(n, size=5, replace=False)] = 1
        lineup[n + rng.choice(n, size=5, replace=False)] = 1
    prior = rng.normal(size=p)
    context = np.column_stack((np.ones(len(lineups)), rng.normal(size=len(lineups))))
    weight = rng.uniform(1, 6, size=len(lineups))
    response = rng.normal(112, 10, len(lineups))
    prediction = fit_season_ridge(
        csr_matrix(lineups), context, response, weight, prior, held_scales=held
    )
    sums = np.column_stack((lineups[:, :n] @ prior[:n], lineups[:, n:] @ prior[n:]))
    free = np.column_stack((context, sums)) if held is None else context
    adjusted = response if held is None else response - sums @ np.asarray(held)
    design = np.column_stack((lineups, free))
    scaled = design * np.sqrt(weight[:, None])
    gram = scaled.T @ scaled + np.diag([13_037.0] * p + [0.0] * free.shape[1])
    expected = np.linalg.solve(gram, scaled.T @ (adjusted * np.sqrt(weight)))
    scales = expected[-2:] if held is None else held
    np.testing.assert_allclose(
        prediction.ratings, expected[:p] + prior * np.repeat(scales, n), atol=1e-8, rtol=0
    )
    np.testing.assert_allclose(prediction.scales, scales, atol=1e-8, rtol=0)


def test_free_scale_ridge_is_stable_under_large_prior_level_shifts() -> None:
    from scipy.sparse import csr_matrix

    from bil.models.openrapm.season_ridge import fit_season_ridge

    rng = np.random.default_rng(343)
    n = 22
    rows = 400
    players = np.zeros((rows, 2 * n))
    for lineup in players:
        lineup[rng.choice(n, 5, replace=False)] = 1
        lineup[n + rng.choice(n, 5, replace=False)] = 1
    matrix = csr_matrix(players)
    context = np.column_stack((np.ones(rows), rng.normal(size=(rows, 3))))
    weight = rng.uniform(0.5, 13, rows)
    response = rng.normal(115, 30, rows)
    prior = rng.normal(size=2 * n)
    baseline = fit_season_ridge(matrix, context, response, weight, prior)
    shifted = fit_season_ridge(matrix, context, response, weight, prior + np.repeat([1e6, -5e5], n))
    np.testing.assert_allclose(
        players @ baseline.ratings + context @ baseline.context,
        players @ shifted.ratings + context @ shifted.context,
        atol=1e-8,
        rtol=0,
    )
    np.testing.assert_array_equal(shifted.positive_good[n:], -shifted.ratings[n:])


def test_team_reallocation_accepts_integer_exposure_counts() -> None:
    np.testing.assert_allclose(
        hold_team_totals(np.array([1.0, 2.0]), np.zeros(2), np.array([[2, 2]])),
        [-0.5, 0.5],
    )


def test_whole_game_folds_are_balanced_and_order_independent() -> None:
    from bil.models.openrapm.held_back import game_folds

    games = [f"002220{i:04d}" for i in range(51)]
    for folds in (4, 10):
        groups = game_folds(games, 2023, 0, folds)
        assert groups == game_folds([*reversed(games), *games[:4]], 2023, 0, folds)
        sizes = np.bincount(list(groups.values()))
        assert max(sizes) - min(sizes) <= 1
        assert len(groups) == len(games)
        assert groups != game_folds(games, 2023, 1, folds)
        for i in range(folds):
            held = {g for g, f in groups.items() if f == i}
            fit = set(games) - held
            assert not held & fit
            assert held | fit == set(games)


def test_whole_game_folds_refuse_empty_holdbacks() -> None:
    from bil.models.openrapm.held_back import game_folds

    with pytest.raises(ValueError, match="one distinct game"):
        game_folds(["g1", "g1", "g2"], 2023, 0, 3)


def test_shrink_equations_remove_fold_specific_team_game_controls() -> None:
    from bil.models.openrapm.held_back import profile_team_game_controls

    rng = np.random.default_rng(342)
    expected = np.array([0.7, 0.8, 0.9, 1.1])
    gram = np.zeros((4, 4))
    rhs = np.zeros(4)
    for offset in (110.0, 120.0):
        parts = rng.normal(size=(50, 4))
        home = rng.integers(0, 2, 50)
        # Include a redundant column and an empty playoff column.
        controls = np.column_stack((np.ones(50), home, home, np.zeros(50)))
        target = offset + 3 * home + parts @ expected
        g, b = profile_team_game_controls(target, parts, controls, rng.uniform(1, 9, 50))
        gram += g
        rhs += b
    np.testing.assert_allclose(np.linalg.solve(gram, rhs), expected, atol=1e-10)


def test_played_date_cutoff_excludes_entire_same_day() -> None:
    from bil.models.openrapm.reference import played_before

    dates = np.array(["2023-01-01", "2023-01-02", "2023-01-02", "2023-01-03"])
    assert played_before(dates, date(2023, 1, 2)).tolist() == [True, False, False, False]


def test_adjusted_shot_pools_ignore_held_games_and_leave_the_scored_game_out() -> None:
    from bil.models.openrapm.targets import ShotTargets

    targets = ShotTargets.__new__(ShotTargets)
    targets.points = np.ones(4)
    targets.games = np.array([0, 1, 0, 1])
    targets.game_ids = np.array(["a", "b"])
    targets.event_game = np.array([0, 1, 0, 1])
    targets.shooter = np.zeros(4, dtype=int)
    targets.shooter_game = targets.event_game
    targets.n_shooter_games = 2
    targets.n_shooters = 1
    targets.cls = np.array(["ft", "ft", "fg3", "fg3"])
    targets.made = np.array([1, 0, 0, 1])
    targets.row = np.arange(4)
    targets.late = np.array([False, False, True, False])
    targets.half = np.array([0, 1])

    def padding(made, attempts, *, min_att, fallback_rate):
        return 0.6, 10

    first = targets.for_games({"a"}, np.ones(4), padding)
    assert first.offense[0] == pytest.approx(0.6)
    assert first.offense[2] == 1
    assert first.defense[[0, 2]].sum() == 2
    targets.made[[1, 3]] = 1 - targets.made[[1, 3]]
    second = targets.for_games({"a"}, np.ones(4), padding)
    np.testing.assert_array_equal(first.offense, second.offense)
    np.testing.assert_array_equal(first.defense, second.defense)


def test_reference_uses_all_completed_parents_and_only_eight_mature_shrink_donors(tmp_path) -> None:
    import json

    from bil.models.openrapm.reference import _donors, _parents

    for year in range(2010, 2025):
        folder = tmp_path / f"training-{year}"
        folder.mkdir()
        last = f"{year + 1}-06-30" if year != 2021 else "2023-10-24"
        (folder / "manifest.json").write_text(json.dumps({"last_played": last}))
        (tmp_path / f"donor-{year}.json").write_text(
            json.dumps(
                {
                    "last_played": last,
                    "line_parent_years": [2004, 2005, 2006],
                    "scale": {"box": [2.0, 2.0], "adj": [1.0, 1.0]},
                }
            )
        )
    assert _parents(tmp_path, 2023, "2023-10-24") == [*range(2010, 2021), 2022]
    assert _parents(tmp_path, 2023, None) == [*range(2010, 2023), 2024]
    assert [year for year, _ in _donors(tmp_path, 2023, "2023-10-24")] == [
        2022,
        *range(2020, 2013, -1),
    ]


def test_regular_schedule_share_ignores_playoffs_and_uses_shortened_2020() -> None:
    from bil.models.openrapm.reference import Season

    season = Season.__new__(Season)
    season.end_year = 2020
    season.regular_games = {"a", "b", "c"}
    assert season.share({"a", "b", "playoff"}) == pytest.approx(2 / 1059)


def test_opening_carry_first_games_and_returning_player() -> None:
    pd = pytest.importorskip("pandas")

    from bil.models.openrapm.reference import ARMS, _carry

    columns = {
        f"{arm}_{kind}": [2.0, 4.0]
        for arm in (
            *ARMS,
            "box_anchor",
            "box_adj_delta",
            "scaled_prior",
            "on_court",
            "shrunk_prior",
            "shrunk_on_court",
        )
        for kind in ("off", "def", "total")
    }
    old = pd.DataFrame(
        {
            "player_id": [1, 2],
            "possessions": 200,
            "poss_def": 200,
            "fit_through": pd.Timestamp("2022-06-01"),
            "poss_points_per100": 110.0,
            **columns,
        }
    )
    opening, level = _carry(None, old, 0.0, elapsed=0, games=0, enable=True, pd=pd)
    assert level == 110
    assert opening.possessions.tolist() == [0, 0]
    assert opening.source_clock.tolist() == ["prior-season-terminal"] * 2
    pd.testing.assert_series_equal(opening.openrapm_off, old.openrapm_off)

    raw = old.assign(
        player_id=[1, 3],
        possessions=30,
        poss_def=30,
        openrapm_off=20.0,
        source_clock="current-season",
        fit_through=pd.Timestamp("2022-10-18"),
        carryover_fit_through=pd.NaT,
        max_team_credit_residual=4e-9,
    )
    after, level = _carry(raw, old, 100.0, elapsed=1, games=2, enable=True, pd=pd)
    after = after.set_index("player_id")
    assert 108 < level < 110
    assert after.loc[1, "source_clock"] == "current-and-prior-season"
    assert after.loc[1, "carryover_fit_through"] == pd.Timestamp("2022-06-01")
    assert after.loc[2, "source_clock"] == "prior-season-terminal"
    assert after.loc[2, "openrapm_off"] == 4.0
    assert after.loc[2, "possessions"] == 0
    assert after.loc[3, "source_clock"] == "current-season"
    assert after.loc[3, "openrapm_off"] < after.loc[1, "openrapm_off"]
    late, level = _carry(raw, old, 100.0, elapsed=46, games=100, enable=True, pd=pd)
    assert level == 100
    np.testing.assert_array_equal(
        late.set_index("player_id").loc[[1, 3], "openrapm_off"], raw.openrapm_off
    )
    assert late.set_index("player_id").loc[2, "openrapm_off"] == 4.0


def test_reference_ratings_use_positive_good_defense_and_decompose(monkeypatch) -> None:
    from types import SimpleNamespace

    pd = pytest.importorskip("pandas")
    from bil.models.openrapm import reference

    fit = SimpleNamespace(design=SimpleNamespace(y=np.array([100.0, 120.0]), w=np.ones(2)))
    box = {"O": pd.Series({1: 1.0, 2: -1.0}), "D": pd.Series({1: -2.0, 2: 2.0})}
    adj = {side: values * 2 for side, values in box.items()}

    def rate(fit, priors, mod, **kwargs):
        return pd.DataFrame(
            {
                "player_id": [1, 2],
                "possessions": [100, 100],
                "poss_def": [100, 100],
                "offense": priors["O"].to_numpy() * 3,
                "defense": priors["D"].to_numpy() * 3,
                "prior_offense": priors["O"].to_numpy() * 2,
                "prior_defense": priors["D"].to_numpy() * 2,
                "prior_scale_off": 2.0,
                "prior_scale_def": 2.0,
            }
        )

    monkeypatch.setattr(reference, "adjusted", lambda *args: (adj, box, 0.0))
    monkeypatch.setattr(reference, "rate", rate)
    monkeypatch.setattr(reference, "_main_teams", lambda *args: None)
    monkeypatch.setattr(reference, "_shrunk", lambda ratings, *args: ratings * 1)
    rows, level, residual = reference._ratings(
        SimpleNamespace(mod={}, year=2022),
        fit,
        {},
        object(),
        None,
        precomputed=(box, None, None),
    )
    assert level == 110 and residual == 0
    assert rows.openrapm_def.tolist() == [12.0, -12.0]
    np.testing.assert_array_equal(rows.openrapm_total, rows.openrapm_off + rows.openrapm_def)
    np.testing.assert_array_equal(rows.box_adj_def, rows.box_anchor_def + rows.box_adj_delta_def)
    np.testing.assert_array_equal(rows.prior_adj_def, rows.scaled_prior_def + rows.on_court_def)
    np.testing.assert_array_equal(
        rows.openrapm_def, rows.shrunk_prior_def + rows.shrunk_on_court_def
    )


def test_hustle_uses_event_padding_and_verifies_assets(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    import duckdb

    pd = pytest.importorskip("pandas")
    from bil.data.pilot_sources import sha256_file
    from bil.models.openrapm import hustle

    asset = tmp_path / "hustle.parquet"
    with duckdb.connect() as db:
        frame = pd.DataFrame(
            {
                "player_id": [7, 7],
                "min": [15, 0],
                **{name: [3, 99] for name in hustle.HUSTLE.values()},
            }
        )
        db.register("frame", frame)
        db.table("frame").write_parquet(str(asset))
    pin = sha256_file(asset)
    monkeypatch.setattr(hustle, "_assets", lambda *_: [(asset, pin)])

    def padded(count, poss, *, measured):
        assert measured is False
        return count / poss

    monkeypatch.setattr(
        hustle.importlib, "import_module", lambda _: SimpleNamespace(padded_relative=padded)
    )
    frame = pd.DataFrame(
        {"player_id": [7, 8], "possessions": [100, 100], "deflections_vs_league_avg": 0.0}
    )
    result, pins = hustle.overlay(frame, tmp_path, 2021)
    assert pins == {asset.name: pin}
    assert result.deflections_vs_league_avg.iloc[0] == 0.03
    assert np.isnan(result.deflections_vs_league_avg.iloc[1])
    assert frame.deflections_vs_league_avg.iloc[0] == 0.0


def test_event_archive_parsing_for_v2_and_v3(tmp_path) -> None:
    import io
    import tarfile

    from bil.models.openrapm.targets import _events

    for name, data, expected in (
        (
            "v2",
            "GAME_ID,EVENTNUM,EVENTMSGTYPE,HOMEDESCRIPTION\n1,1,1,26' 3PT Jump Shot\n1,2,2,MISS 3PT Jump Shot\n1,3,3,Free Throw Technical\n",
            [
                ("0000000001", "1", "fg3", 26.0),
                ("0000000001", "2", "fg3", None),
                ("0000000001", "3", "ft_technical", None),
            ],
        ),
        (
            "v3",
            "gameId,actionNumber,actionType,isFieldGoal,shotValue,shotDistance,subType,description\n2,1,Jump Shot,1,3,28,,three\n2,2,Free Throw,0,,,Flagrant,FT\n",
            [("0000000002", "1", "fg3", 28.0), ("0000000002", "2", "ft_flagrant", None)],
        ),
    ):
        path = tmp_path / f"{name}.tar.xz"
        with tarfile.open(path, "w:xz") as archive:
            item = tarfile.TarInfo("events.csv")
            item.size = len(data)
            archive.addfile(item, io.BytesIO(data.encode()))
        assert list(_events(path)) == expected


def test_event_ownership_and_verified_distance_fallback(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace

    import duckdb

    pd = pytest.importorskip("pandas")
    from bil.models.openrapm import targets

    with duckdb.connect() as db:
        db.execute("""
          CREATE TABLE events AS SELECT '0000000001' game_id, 'r' stream_revision, seq,
              seq::VARCHAR source_event_id, 1 period, 3000 remaining_ms, '10' team_id,
              CASE WHEN seq < 3 THEN 'free_throw' ELSE 'shot' END kind,
              CASE WHEN seq=4 THEN 0 ELSE 1 END home_delta, 0 away_delta
          FROM (VALUES (1), (2), (3), (4), (5)) t(seq);
          CREATE TABLE classes AS SELECT game_id,source_event_id,
              CASE WHEN seq=1 THEN 'ft_technical' WHEN seq=2 THEN 'ft_flagrant' ELSE 'fg3' END cls,
              NULL::DOUBLE distance FROM events;
          CREATE TABLE shooters AS SELECT game_id,stream_revision,seq,'7' player_id FROM events;
          CREATE TABLE scores AS SELECT game_id,stream_revision,seq, 8 possession_seq FROM events WHERE seq IN (3,5);
          CREATE TABLE possessions AS SELECT '0000000001' game_id, 'r' stream_revision, 8 possession_seq,
              '10' offense_team_id, 1 period, 2 start_seq, 5 end_seq;
          CREATE TABLE model_rows AS SELECT *, DATE '2023-11-01' game_date FROM possessions;
        """)
        records = db.sql(targets.EVENT_SQL).df()
        assert records.possession_seq.tolist() == [8] * 5
        assert records.stable.all()
        one = {"GAME_ID": "1", "PLAYER_ID": "7", "SHOT_TYPE": "3PT", "TEAM_ID": "10"}
        examples = [
            dict(one, GAME_EVENT_ID="3", SHOT_DISTANCE="28", SHOT_MADE_FLAG="1"),
            dict(one, GAME_EVENT_ID="4", SHOT_DISTANCE="26", SHOT_MADE_FLAG="1"),
            dict(one, GAME_EVENT_ID="5", SHOT_DISTANCE="25", SHOT_MADE_FLAG="1"),
            dict(one, GAME_EVENT_ID="5", SHOT_DISTANCE="25", SHOT_MADE_FLAG="1"),
        ]
        monkeypatch.setattr(targets, "_artifact", lambda home, label, pin: pin)
        monkeypatch.setattr(targets, "_csv_rows", lambda pin: [] if "po_" in pin else examples)
        audit = targets._recover_distance(
            db, records, SimpleNamespace(year=2023, label="gold"), tmp_path, pd
        )
        assert audit["stable_fg3_distance_missing_before"] == 3
        assert audit["stable_fg3_distance_recovered"] == 1
        assert audit["stable_fg3_distance_unresolved"] == 2
        assert records.loc[records.seq == 3, "distance"].item() == 28.0


def test_shot_counts_keep_zone_edges_and_preserve_unresolved_threes() -> None:
    pd = pytest.importorskip("pandas")
    from bil.models.openrapm.targets import ShotTargets

    targets = ShotTargets.__new__(ShotTargets)
    targets.events = pd.DataFrame({"distance": [3, 4, 13, 14, 26, 27, None, 28]})
    targets.cls = np.array(["fg2"] * 4 + ["fg3"] * 4)
    targets.made = np.array([1, 0, 1, 1, 1, 0, 1, 0])
    targets.row = np.array([0, 0, 0, 0, 1, 1, 1, -1])
    targets.points = np.zeros(2)
    counts = targets.counts()
    assert counts["rim_made"].tolist() == [1, 0]
    assert counts["short_mid_missed"].tolist() == [1, 0]
    assert counts["short_mid_made"].tolist() == [1, 0]
    assert counts["long_mid_made"].tolist() == [1, 0]
    assert counts["zone_three_made"].tolist() == [0, 1]
    assert counts["long_three_missed"].tolist() == [0, 1]
    assert counts["threes_made"].tolist() == [0, 2]


def test_freeze_rejects_uncommitted_bytes_and_changed_pins(tmp_path, monkeypatch) -> None:
    import json

    from bil.models.openrapm import validation

    freeze = tmp_path / "freeze.json"
    monkeypatch.setattr(validation, "FREEZE", freeze)
    monkeypatch.setattr(validation, "REPO_ROOT", tmp_path)
    with pytest.raises(ValueError, match="Commit"):
        validation.require_freeze(tmp_path, tmp_path)
    frozen = json.dumps({"pins": {"revision": "v2"}}).encode()
    freeze.write_bytes(frozen)
    monkeypatch.setattr(validation.subprocess, "check_output", lambda *_: frozen + b"\n")
    with pytest.raises(ValueError, match="differs from the committed"):
        validation.require_freeze(tmp_path, tmp_path)
    monkeypatch.setattr(validation.subprocess, "check_output", lambda *_: frozen)
    monkeypatch.setattr(validation, "_pins", lambda *_: {"revision": "v3"})
    with pytest.raises(ValueError, match="configuration differ"):
        validation.require_freeze(tmp_path, tmp_path)
    monkeypatch.setattr(validation, "_pins", lambda *_: {"revision": "v2"})
    assert validation.require_freeze(tmp_path, tmp_path) == json.loads(frozen)


def test_possession_predictions_align_keys_and_subtract_positive_defense(
    tmp_path, monkeypatch
) -> None:
    from types import SimpleNamespace

    import duckdb

    pd = pytest.importorskip("pandas")
    from bil.models.openrapm import validation

    path = tmp_path / "model_row.parquet"
    with duckdb.connect() as db:
        db.sql("""
          SELECT 'a' game_id, 1 possession_seq, DATE '2023-10-25' game_date, 'regular' season_type,
                 [1,2,3,4,5] offense_player_ids, [6,7,8,9,10] defense_player_ids, 1.0 model_points
        """).write_parquet(str(path))
    pin = SimpleNamespace(label="gold", row_set="rows", row_manifest_sha256="pin")
    monkeypatch.setattr(validation, "_registered_pins", lambda _: {2023: pin})
    monkeypatch.setattr(validation, "_pinned_table", lambda *_: path)
    columns = {f"{name}_{side}": [2.0, 3.0] for name in validation.ARMS for side in ("off", "def")}
    days = {
        date(2023, 10, 25): pd.DataFrame(
            {"player_id": [1, 6], "poss_points_per100": 110.0, **columns}
        )
    }
    capture = {"game_id": ["a"], "possession_seq": [1], "y": np.array([100.0])}
    assert validation.possession_predictions(tmp_path, [2023], capture, days)[
        "openrapm"
    ].tolist() == [109.0]
    with pytest.raises(ValueError, match="keys or outcomes"):
        validation.possession_predictions(
            tmp_path, [2023], dict(capture, y=np.array([101.0])), days
        )


def test_season_ridge_jitters_rank_deficient_context() -> None:
    from scipy.sparse import csr_matrix

    from bil.models.openrapm.season_ridge import fit_season_ridge

    players = np.array([[1.0, 0.0], [0.0, 1.0], [1.0, 1.0], [0.0, 0.0]])
    context = np.ones((4, 2))
    y = np.array([5.0, 6.0, 8.0, 4.0])
    penalty = 13_037.0
    design = np.column_stack((players, context))
    gram = design.T @ design
    jitter = 1e-9 * (np.trace(gram) + 2 * penalty) / design.shape[1]
    expected = np.linalg.solve(gram + np.diag([penalty, penalty, jitter, jitter]), design.T @ y)
    result = fit_season_ridge(
        csr_matrix(players), context, y, np.ones(4), np.zeros(2), held_scales=(0.0, 0.0)
    )
    np.testing.assert_allclose(result.deviations, expected[:2], atol=1e-10)
    np.testing.assert_allclose(np.sum(result.context), np.sum(expected[2:]), atol=1e-10)


def test_daily_snapshots_read_a_verified_prior_without_refitting_it(tmp_path, monkeypatch) -> None:
    from types import SimpleNamespace

    pd = pytest.importorskip("pandas")

    from bil.models.openrapm import reference, validation

    cache = tmp_path / "cache"
    cache.mkdir()
    params = tmp_path / "params.json"
    params.write_text("{}")
    output = tmp_path / "states"
    stage_calls = []
    settings = SimpleNamespace(PriorSettings=lambda: SimpleNamespace(booster_file=params.name))
    mod = {
        "pandas": pd,
        "settings": settings,
        "prior_rapm": SimpleNamespace(blend_weight=lambda *args: 0.0),
    }

    def train(cache, upstream, year, mod, *, before, descriptive_raw):
        stage_calls.append((year, before))
        return {}, {"2020": "training-pin"}, {}

    def make_season(year, opening):
        dates = [date(year, 10, opening), date(year, 10, opening + 1)]
        obj = reference.Season.__new__(reference.Season)
        obj.data = tmp_path
        obj.year = year
        obj.mod = mod
        obj.first_played, obj.last_played = (day.isoformat() for day in dates)
        obj.receipt = {"last_played": obj.last_played}
        obj.schedule_days = dates
        obj.stints = pd.DataFrame({"game_id": ["a", "b", "c"]})
        obj.game_ids = obj.regular_games = {"a", "b", "c"}
        obj.end_year = year + 1
        obj.day = np.array([dates[0], dates[0], dates[1]], dtype="datetime64[D]")
        obj.loaded = SimpleNamespace(pin=SimpleNamespace(label="development"))
        obj.select = lambda games, share: games
        return obj

    def rating(season, games, *_args, **_kwargs):
        ids = [1, 2] if season.year == 2021 else [1]
        values = {
            f"{arm}_{kind}": float(season.year - 2020)
            for arm in (
                *reference.ARMS,
                "box_anchor",
                "box_adj_delta",
                "scaled_prior",
                "on_court",
                "shrunk_prior",
                "shrunk_on_court",
            )
            for kind in ("off", "def", "total")
        }
        assert games == ({"a", "b", "c"} if season.year == 2021 else {"a", "b"})
        return (
            pd.DataFrame({"player_id": ids, "possessions": 10, "poss_def": 10, **values}),
            110.0,
            0.0,
        )

    monkeypatch.setattr(reference, "train", train)
    monkeypatch.setattr(
        reference, "_donors", lambda *args: [(2020, {"scale": {"box": [1, 1], "adj": [1, 1]}})]
    )
    (cache / "donor-2020.json").write_text("{}")
    (cache / "line-2020.json").write_text("{}")
    monkeypatch.setattr(
        reference,
        "_line_parents",
        lambda *args: [(2020, {"column_order": {"O": ["box_prior"], "D": ["box_prior"]}})],
    )
    monkeypatch.setattr(
        reference, "_line_coefficients", lambda *args: {"O": np.ones((1, 1)), "D": np.ones((1, 1))}
    )
    monkeypatch.setattr(reference, "_parameters", lambda *args: {})
    monkeypatch.setattr(reference, "_multipliers", lambda *args: object())
    monkeypatch.setattr(reference, "_ratings", rating)
    reference._daily(make_season(2021, 19), cache, tmp_path, output, stage="terminal")
    receipt = reference._daily(make_season(2022, 18), cache, tmp_path, output, stage="asof")

    assert stage_calls == [(2021, "2021-10-19"), (2022, "2022-10-18")]
    assert receipt["coverage"]["2022-10-18"] == {"prior-season-terminal": 2}
    assert receipt["coverage"]["2022-10-19"] == {
        "current-and-prior-season": 1,
        "prior-season-terminal": 1,
    }
    assert receipt["opening_parent"]
    rows = validation._ratings(output, "asof", 2022)
    prior = rows.loc[rows.cutoff == date(2022, 10, 18)]
    assert prior.possessions.tolist() == [0, 0]
    assert prior.openrapm_off.tolist() == [1.0, 1.0]
    assert (rows.fit_through < rows.cutoff).all()


def test_agreement_reports_available_offense_defense_and_total_scales(
    tmp_path, monkeypatch
) -> None:
    import importlib.util
    import json

    pd = pytest.importorskip("pandas")

    from bil.models.openrapm import REPO_ROOT

    spec = importlib.util.spec_from_file_location(
        "openrapm_agreement", REPO_ROOT / "scripts/openrapm_agreement.py"
    )
    assert spec is not None and spec.loader is not None
    agreement = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agreement)
    ratings = pd.DataFrame(
        {
            "player_id": [1, 2, 3],
            "openrapm_off": [0.0, 2.0, 4.0],
            "openrapm_def": [-1.0, 0.0, 1.0],
            "poss_def": [500, 1200, 2000],
            "openrapm_total": [-1.0, 2.0, 5.0],
        }
    )
    monkeypatch.setattr(agreement, "_ratings", lambda *args: ratings)
    monkeypatch.setattr(agreement, "FREEZE", tmp_path / "freeze.json")
    agreement.FREEZE.write_text("{}")
    descriptive = tmp_path / "descriptive" / "2023"
    descriptive.mkdir(parents=True)
    (descriptive / "manifest.json").write_text('{"target_hustle_assets": {}}')
    published = tmp_path / "published.json"
    published.write_text(
        json.dumps(
            {
                "rows": [
                    {"s": 2024, "id": 1, "o": 0.0, "d": -2.0, "t": -2.0},
                    {"s": 2024, "id": 2, "o": 1.0, "d": 0.0, "t": 1.0},
                    {"s": 2024, "id": 3, "o": 2.0, "d": None, "t": 4.0},
                ]
            }
        )
    )
    result = agreement.compare(tmp_path, published)["seasons"]["2024"]["components"]
    assert result["off"]["scale_slope"] == pytest.approx(2.0)
    assert result["def"]["scale_slope"] == pytest.approx(0.5)
    assert result["def"]["players"] == 2
    assert result["total"]["scale_slope"] == pytest.approx(1.0)
    assert result["total"]["mae"] == pytest.approx(1.0)


def test_opening_spread_matches_defense_only_players_and_rejects_missing_players() -> None:
    pd = pytest.importorskip("pandas")
    from bil.models.openrapm.validation import _opening_spread

    control = pd.DataFrame(
        {
            "player_id": [1, 2],
            "possessions": [15, 0],
            "poss_def": [15, 10],
            "box_total": [3.0, -1.0],
            "prior_rapm_total": [8.0, -4.0],
            "poss_points_per100": [109.0, 109.0],
        }
    )
    candidate = pd.DataFrame(
        {
            "player_id": [3, 2, 1],
            "box_total": [100.0, 0.0, 2.0],
            "prior_rapm_total": [-500.0, 1.0, 3.0],
            "poss_points_per100": 110.0,
        }
    )
    result = _opening_spread(control, candidate)
    assert result["matched_players"] == 2
    assert result["candidate_observed_prior_rapm_sd"] == 1.0
    assert result["raw_prior_rapm_sd"] == 6.0
    with pytest.raises(ValueError, match="omitted"):
        _opening_spread(control, candidate[candidate.player_id != 2])


def test_yoy_final_observations_exclude_carry_and_keep_defense_only() -> None:
    pd = pytest.importorskip("pandas")
    from bil.models.openrapm.validation import _observed_final

    frame = pd.DataFrame(
        {
            "cutoff": [1, 2, 2, 2],
            "player_id": [1, 1, 2, 3],
            "possessions": [5, 5, 0, 0],
            "poss_def": [0, 0, 7, 0],
        }
    )
    observed, excluded = _observed_final(frame)
    assert observed.player_id.tolist() == [1, 2]
    assert excluded == 1


@pytest.mark.parametrize(
    ("stem", "scale", "within"),
    [("warmup", -20.402, 0.0524), ("warmup", 3.0, 0.0524), ("donor", 0.36, 0.9)],
)
def test_invalid_active_donor_fails_before_pooling(tmp_path, stem, scale, within) -> None:
    import json

    from bil.models.openrapm.reference import _donors

    (tmp_path / f"{stem}-2018.json").write_text(
        json.dumps(
            {
                "last_played": "2019-06-01",
                "box_parents": {str(year): "" for year in range(2004, 2008)},
                "line_parent_years": [2008, 2009, 2010],
                "scale": {"box": [3.0, scale if stem == "warmup" else 3.0], "adj": [1.0, scale]},
                "within": [1.0, 1.0, within, 1.0],
            }
        )
    )
    with pytest.raises(ValueError, match=f"Unhealthy {stem}"):
        _donors(tmp_path, 2021, "2021-10-20", warmup=stem == "warmup")


def test_v3_low_possession_rookie_and_carry_are_bounded() -> None:
    pd = pytest.importorskip("pandas")
    from bil.models.openrapm.reference import ARMS, _carry

    def panel(player_id, possessions, total):
        arms = {
            f"{name}_{side}": total if side == "total" else total / 2
            for name in ARMS
            for side in ("off", "def", "total")
        }
        pieces = {
            f"{name}_{side}": total / 4
            for name in (
                "box_adj_delta",
                "box_anchor",
                "scaled_prior",
                "on_court",
                "shrunk_prior",
                "shrunk_on_court",
            )
            for side in ("off", "def")
        }
        return pd.DataFrame(
            {
                "player_id": [player_id],
                "possessions": possessions,
                "poss_def": possessions,
                "source_clock": "current-season",
                "fit_through": pd.Timestamp("2022-06-16"),
                "carryover_fit_through": pd.NaT,
                "max_team_credit_residual": 0.0,
                "poss_points_per100": 110.0,
                **arms,
                **pieces,
            }
        )

    prior = panel(1, 500, 7.0)
    prior[["prior_shrink_off", "prior_shrink_def"]] = 1.0
    prior["prior_shrink_total"] = 2.0
    rookie = panel(2, 3, -20.0)
    early, _ = _carry(rookie, prior, 110.0, elapsed=2, games=14, enable=True, pd=pd)
    early = early.set_index("player_id")
    assert 0 < abs(early.loc[2, "openrapm_total"]) < 1
    assert early.loc[1, "openrapm_total"] <= 5.0
    assert early.loc[1, "prior_shrink_total"] == 2.0
    np.testing.assert_allclose(early.box_adj_off, early.box_adj_delta_off + early.box_anchor_off)
    np.testing.assert_allclose(
        early.openrapm_off, early.shrunk_on_court_off + early.shrunk_prior_off
    )
    returning = rookie.assign(player_id=1)
    returning, _ = _carry(returning, prior, 110.0, elapsed=8, games=50, enable=True, pd=pd)
    assert returning.openrapm_total.item() > 6.0
    later, _ = _carry(rookie, prior, 110.0, elapsed=45, games=400, enable=True, pd=pd)
    assert later.set_index("player_id").loc[2, "openrapm_total"] == -20.0


def test_shot_detail_pins_cover_all_registered_v2_cohorts() -> None:
    from bil.models.openrapm.coverage import DEFAULT_REGISTRATION, _registered_pins
    from bil.models.openrapm.targets import SHOT_DETAIL_PINS

    assert set(SHOT_DETAIL_PINS) == set(_registered_pins(DEFAULT_REGISTRATION)) - {2025}
    assert all(
        len(batch) == 2 and all(len(pin) == 64 for pin in batch)
        for batch in SHOT_DETAIL_PINS.values()
    )


def test_freeze_binds_the_candidate_control_and_original_comparator(tmp_path, monkeypatch) -> None:
    from bil.data.pilot_sources import sha256_file
    from bil.models.openrapm import validation

    previous = {"2021": "p1", "2022": "p2"}
    monkeypatch.setattr(validation, "_v2_development_manifests", lambda: previous)
    seasons = {}
    for year, v2 in previous.items():
        entries = {}
        for stage in ("asof", "early-control"):
            path = tmp_path / stage / year / "manifest.json"
            path.parent.mkdir(parents=True)
            path.write_text(f"{year} {stage}")
            entries[stage] = sha256_file(path)
        seasons[year] = {"v2_manifest": v2, "manifests": entries}
    receipt = {"seasons": seasons}
    validation._verify_development_receipt(tmp_path, receipt)
    changed = tmp_path / "early-control" / "2021" / "manifest.json"
    changed.write_text("different")
    with pytest.raises(ValueError, match="early-control differs"):
        validation._verify_development_receipt(tmp_path, receipt)
    seasons["2021"]["v2_manifest"] = "different"
    with pytest.raises(ValueError, match="not the published replay"):
        validation._verify_development_receipt(tmp_path, receipt)


def test_box_adj_spread_reprojects_exact_team_credit_for_traded_players() -> None:
    from types import SimpleNamespace

    pd = pytest.importorskip("pandas")

    from bil.models.openrapm.reference import adjusted

    features = pd.DataFrame(
        {"box_prior": [3.0, 1.0, -1.0], "context": [1.0, 2.0, -1.0]},
        index=pd.Index([1, 2, 3], name="player_id"),
    )
    exposure = pd.DataFrame(
        {"team": [10, 10, 20, 20], "player_id": [1, 2, 2, 3], "poss": [60.0, 40.0, 40.0, 60.0]}
    )
    weights = (
        exposure.pivot(index="team", columns="player_id", values="poss").fillna(0.0).to_numpy()
    )

    def hold_spread(line, anchor, team_poss):
        assert team_poss is exposure
        # A main-team spread change can move credit on a traded player's other team.
        changed = line + pd.Series([2.0, -3.0, 1.0], index=line.index)
        assert np.max(np.abs(weights @ (changed - anchor))) > 1
        return changed, 0.5

    inputs = {side: features for side in ("O", "D")}
    line = {side: np.array([[1.0, 1.0]]) for side in inputs}
    ratings, anchors, error = adjusted(
        {},
        inputs,
        {side: exposure for side in inputs},
        line,
        {"pandas": pd, "second_prior": SimpleNamespace(hold_spread=hold_spread)},
    )
    assert error < 1e-8
    for side in inputs:
        np.testing.assert_allclose(weights @ ratings[side], weights @ anchors[side])
