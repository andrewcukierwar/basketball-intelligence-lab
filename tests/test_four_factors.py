"""The four-factor split of a rating (#916, ADR-0119)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pytest

from bil.data.pilot_sources import sha256_file
from bil.live import factors
from bil.models import bil_xrapm_pure as pure
from bil.models import four_factors as four
from bil.site import profiles
from tests.test_bil_xrapm_pure import CUTOFFS, DAYS, PLAYERS, box, panel


def seen(shots: list[int], thrown: list[int], made: list[int]) -> four.Counts:
    a, b, c = (np.array(x, dtype=float) for x in (shots, thrown, made))
    return four.Counts(np.ones(len(shots), dtype=bool), a, b, c)


def test_points_split_by_hand_and_add_up() -> None:
    # A made three; a turnover; a miss, a rebound and a made two; two free throws, one made.
    points = np.array([300.0, 0.0, 200.0, 100.0])
    made = four.split_points(points, seen([1, 0, 2, 0], [0, 0, 0, 2], [0, 0, 0, 1]))
    assert made.sum(1) == pytest.approx(points)
    assert made[0] == pytest.approx([300, 0, 0, 0])  # three points, less 1.1 for the shot, plus 1.1
    assert made[1] == pytest.approx([110, -110, 0, 0])
    assert made[2] == pytest.approx(
        [200 - 220 + 110, 0, 110, 0]
    )  # the second chance is a rebound's
    assert made[3] == pytest.approx([110, 0, 110 * (0.88 - 1), 100 - 96.8])


def test_possessions_are_matched_by_game_and_number() -> None:
    z = {"game_code": np.array([7, 7, 9]), "possession_seq": np.array([1, 2, 1])}
    found = {"game": [9, 7], "possession": [1, 2], "shots": [3, 1], "free_throws": [0, 2],
             "free_throws_made": [0, 1]}  # fmt: skip
    c = four.match(z, found)
    assert c.known.tolist() == [False, True, True]
    assert c.shots.tolist() == [0, 1, 3] and c.free_throws_made.tolist() == [0, 1, 0]
    assert not four.match(z, None).known.any()
    twice = {k: [v[0], v[0]] for k, v in found.items()}
    with pytest.raises(ValueError, match="two rows"):
        four.match(z, twice)


def test_filled_possessions_still_add_up() -> None:
    rng = np.random.default_rng(1)
    readings = rng.normal(110, 40, (50, 3))
    shots = rng.integers(0, 3, 50).tolist()
    targets = four.split_points(readings.mean(1), seen(shots, [0] * 50, [0] * 50))
    known = np.arange(50) < 30
    line = four.fill_line(targets, readings, known)
    made = four.fill(targets, readings, known, line)
    assert (made[known] == targets[known]).all()
    assert made.sum(1) == pytest.approx(readings.mean(1))


@pytest.mark.parametrize("side", [0, 1])
def test_ledger_adds_up_exactly(side: int) -> None:
    assert sum(four.RULES.share[side]) == pytest.approx(1)
    rng = np.random.default_rng(2)
    rating, pieces = rng.normal(0, 3, 40), rng.normal(0, 1, (40, 4))
    made = four.ledger(rating, pieces, side)
    assert made.sum(1) == pytest.approx(rating)
    pieces[3, 1] = np.nan
    assert np.isnan(four.ledger(rating, pieces, side)[3]).all()


def _season(season: int) -> tuple[dict[str, Any], dict[str, Any]]:
    z = panel(season, DAYS[season], season)
    n = len(z["known_ord"])
    z |= {"game_code": np.arange(n) // 60 + 1000 * season, "possession_seq": np.arange(n) % 60}
    rng = np.random.default_rng(season)
    thrown = rng.integers(0, 3, n)
    return z, {"game": z["game_code"], "possession": z["possession_seq"],
               "shots": rng.integers(0, 3, n), "free_throws": thrown, "free_throws_made": thrown // 2}  # fmt: skip


def test_factor_ratings_see_only_earlier_days() -> None:
    blocks, line = [], None
    for season in DAYS:
        z, found = _season(season)
        made, line = four.season_blocks(
            season, z, PLAYERS, {}, found if season == 2005 else None, line
        )
        blocks += made
    zero = (np.zeros((PLAYERS.size, 4)), np.zeros((PLAYERS.size, 4)))
    prior = {day: zero for days in DAYS.values() for day in days} | {c: zero for _, c in CUTOFFS}
    for f in range(4):
        before = four.factor_ratings(blocks, prior, PLAYERS, CUTOFFS, f)
        day = CUTOFFS[1][1]
        early = [b for b in blocks if b.last_day < day]
        assert before[day].evidence_day < day
        alone = four.factor_ratings(early, prior, PLAYERS, [CUTOFFS[1]], f)[day]
        assert before[day].offense == pytest.approx(alone.offense)
        assert before[day].offense.std() > 0
    with pytest.raises(ValueError, match="no counts"):
        four.season_blocks(2005, _season(2005)[0], PLAYERS, {}, None)


def test_the_future_changes_nothing() -> None:
    """Counts, filling, box prior and filter together, with every later possession and box score changed."""
    season, day = CUTOFFS[1]
    games = [d for days in DAYS.values() for d in days]

    def rated(changed: bool) -> list[pure.Snapshot]:
        z, found = _season(season)
        logs = box(games)
        if changed:
            late = z["known_ord"] >= day
            for k in ("y_pp100", "y_luck_pp100"):
                z[k] = np.where(late, 300 - z[k], z[k])
            found = {
                k: v if k in ("game", "possession") else np.where(late, 2, v)
                for k, v in found.items()
            }
            logs = pure.BoxLogs(
                logs.player, logs.day, np.where((logs.day >= day)[:, None], 5.0, logs.values)
            )
        blocks, _ = four.season_blocks(season, z, PLAYERS, {}, found)
        steps = [(season, d) for d in DAYS[season]]
        prior = pure.stream_box_prior(
            blocks, pure.stream_box_features(logs, PLAYERS, steps, {}, {})
        )
        return [
            four.factor_ratings(blocks, prior, PLAYERS, [(season, day)], f)[day] for f in range(4)
        ]

    for a, b in zip(rated(False), rated(True), strict=True):
        assert a.offense == pytest.approx(b.offense, abs=1e-9)
        assert a.defense == pytest.approx(b.defense, abs=1e-9)


def test_newest_night_needs_a_whole_record_and_an_export(tmp_path: Path) -> None:
    export = {"folder": "x", "manifest_sha256": "y"}
    for name, done in (
        ("2026-12-23/nightly-1", json.dumps({"export": export, "no_games": False})),
        ("2026-12-24/nightly-2", json.dumps({"export": None, "no_games": True})),
        ("2026-12-25/nightly-3", '{"export"'),
        ("2026-12-26/nightly-4", json.dumps({"export": {"folder": "x"}, "no_games": False})),
    ):
        folder = tmp_path / "runs" / name
        folder.mkdir(parents=True)
        (folder / "done.json").write_text(done)
    assert factors.newest(tmp_path).name == "nightly-1"


def test_settings_scale_every_variance() -> None:
    s = four.settings(3)
    assert s.noise == 400 and s.entry_offense == pytest.approx(0.035)
    assert s.keep_player == pure.SETTINGS.keep_player and s.shrink == 0.85


def test_counts_give_makes_and_misses_to_their_possession(tmp_path: Path) -> None:
    rows = tmp_path / "rows"
    rows.mkdir()
    sql = {
        # A miss and a made putback, then a free throw credited to possession 1, then a team heave.
        tmp_path / "event": "SELECT '1' game_id, 1 stream_revision, seq, kind, 'A' team_id, h home_delta, 0 away_delta "
        "FROM (VALUES (1,'shot',0),(2,'rebound',0),(3,'shot',2),(4,'free_throw',1),(5,'free_throw',0),(9,'shot',0)) t(seq,kind,h)",
        tmp_path / "event_actor": "SELECT '1' game_id, 1 stream_revision, seq, 'shooter' AS role FROM (VALUES (1),(3),(4),(5)) t(seq)",
        tmp_path / "possession": "SELECT '1' game_id, 1 stream_revision, n possession_seq, s start_seq, e end_seq, 'A' offense_team_id "
        "FROM (VALUES (1,1,5),(2,6,9)) t(n,s,e)",
        tmp_path / "score_allocation": "SELECT '1' game_id, 1 stream_revision, seq, 1 possession_seq FROM (VALUES (3),(4)) t(seq)",
        rows / "model_row": "SELECT '1' game_id, 1 stream_revision, n possession_seq FROM (VALUES (1),(2)) t(n)",
    }  # fmt: skip
    for path, query in sql.items():
        duckdb.execute(f"COPY ({query}) TO '{path}.parquet'")
    made = four.table_counts(tmp_path, rows)
    got = {int(p): (int(s), int(f), int(m)) for p, s, f, m in zip(
        made["possession"], made["shots"], made["free_throws"], made["free_throws_made"], strict=True)}  # fmt: skip
    assert got == {1: (2, 2, 1), 2: (0, 0, 0)}


def test_a_table_belongs_to_its_night(tmp_path: Path) -> None:
    night = tmp_path / "runs/2026-12-23/nightly-1"
    night.mkdir(parents=True)
    (night / "done.json").write_text("{}")
    assert factors.read(tmp_path, night) is None
    one = pure.Snapshot(date(2026, 12, 23).toordinal(), 1, np.array([7]), np.array([1.5]),
                        np.array([-0.5]), np.zeros(30), np.zeros(30))  # fmt: skip
    path = tmp_path / "factors/2026-12-23/nightly-1.parquet"
    path.parent.mkdir(parents=True)
    factors.pq.write_table(factors.pa.table(factors.table([one] * 4)), path)
    receipt = {"sha256": sha256_file(path), "done_sha256": sha256_file(night / "done.json")}
    path.with_suffix(".json").write_text(json.dumps(receipt))
    held = factors.read(tmp_path, night)
    assert held == {7: {"offense": [1.5] * 4, "defense": [-0.5] * 4}}
    shown = {"offense": 2.31, "defense": -0.77}
    made = profiles.factors(held[7], shown)
    assert made is not None
    assert sum(made["offense"].values()) == pytest.approx(2.3)
    assert sum(made["defense"].values()) == pytest.approx(-0.8)
    assert profiles.factors(None, shown) is None
    (night / "done.json").write_text("[]")
    with pytest.raises(ValueError, match="not the one"):
        factors.read(tmp_path, night)
