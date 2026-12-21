"""Offline tests for the #673 dribble-count splits (synthetic fixtures, no network)."""

from __future__ import annotations

import hashlib
from pathlib import Path

import duckdb
import pytest
from test_closest_defender_673 import OVERALL, _appearances, _json

from bil.data import closest_defender_673 as cd
from bil.data import dribble_splits_673 as ds

HEADER = (
    "PLAYER_ID,PLAYER,TEAM,AGE,GP,G,FREQ%,FGM,FGA,FG%,EFG%,2FG FREQ%,2FGM,2FGA,2FG%,"
    "3FG FREQ%,3PM,3PA,3P%,dribbles,year\n"
)
SEASON = 2025
# Each player's five bins split his overall shots (OVERALL: 1 -> (8,20,4,12), 2 -> (4,8,0,4)).
BIN_SPLITS = {
    "0": {1: (4, 8, 2, 6), 2: (2, 4, 0, 2)},
    "1": {1: (2, 4, 1, 2), 2: (1, 2, 0, 1)},
    "2": {1: (1, 4, 1, 2), 2: (1, 1, 0, 1)},
    "3_6": {1: (1, 2, 0, 1), 2: (0, 1, 0, 0)},
    "7+": {1: (0, 2, 0, 1), 2: (0, 0, 0, 0)},
}


def _line(pid: int, split: tuple[int, int, int, int], term: str, year: int) -> str:
    m2, a2, m3, a3 = split
    return (
        f"{pid}.0,P{pid},AAA,25.0,10,10.0,25.0,{m2 + m3},{a2 + a3},50.0,50.0,10.0,{m2},{a2},"
        f"1.0,10.0,{m3},{a3},1.0,{term},{year}\n"
    )


def _csv(splits: dict[str, dict[int, tuple[int, int, int, int]]] = BIN_SPLITS) -> bytes:
    lines = [HEADER]
    for term, players in splits.items():
        lines += [_line(pid, split, term, SEASON) for pid, split in players.items()]
    # A partial later season and an earlier one, both outside the requested seasons.
    lines.append(_line(1, (1, 1, 0, 0), "0", 2027))
    lines.append(_line(9, (1, 1, 0, 0), "0", 2013))
    return "".join(lines).encode()


def _setup(
    tmp_path: Path, gabriel: dict[str, bytes] | None = None
) -> tuple[Path, dict[str, tuple[int, str]], dict[cd.PinKey, tuple[int, str]]]:
    gabriel = gabriel or {name: _csv() for name in ds.FILES.values()}
    sdv = {("sdv", SEASON, t, "overall"): _json(SEASON, t, OVERALL) for t in cd.SEASON_TYPES}
    gpins = {n: (len(b), hashlib.sha256(b).hexdigest()) for n, b in gabriel.items()}
    spins = {k: (len(b), hashlib.sha256(b).hexdigest()) for k, b in sdv.items()}
    by_url = {ds.gabriel_url(n): b for n, b in gabriel.items()}
    by_url |= {cd.raw_url(k): b for k, b in sdv.items()}
    out = tmp_path / "capture"
    ds.capture(out, gabriel_pins=gpins, sdv_pins=spins, fetch=by_url.__getitem__)
    return out, gpins, spins


def _build(tmp_path: Path, name: str = "v1", players: tuple[int, ...] = (1, 2), **kw: object):  # type: ignore[no-untyped-def]
    capture_dir, gpins, spins = kw.pop("setup", None) or _setup(tmp_path)  # type: ignore[misc]
    return ds.build(
        tmp_path / name,
        capture_dir=capture_dir,
        appearances=_appearances(tmp_path, players),
        gabriel_pins=gpins,
        sdv_pins=spins,
        seasons=[SEASON],
    )


def test_real_pins_cover_both_files_and_every_overall_season() -> None:
    assert set(ds.GABRIEL_PINS) == set(ds.FILES.values())
    assert {(k[1], k[2]) for k in ds.SDV_PINS} == {
        (s, t) for s in ds.SEASONS for t in cd.SEASON_TYPES
    }
    assert ds.gabriel_url("dribbleshot.csv").startswith(
        f"https://raw.githubusercontent.com/gabriel1200/site_Data/{ds.GABRIEL_COMMIT}/"
    )


def test_parse_keeps_requested_seasons_and_maps_bins() -> None:
    rows = ds.parse_dribble_csv(_csv(), "regular-season", "x", [SEASON])
    assert {r["season_end"] for r in rows} == {SEASON}
    assert {r["range_value"] for r in rows} == set(ds.BINS.values())
    assert {r["player_id"] for r in rows} == {1, 2}


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda b: b.replace(b",3_6,2025", b",3-6,2025"), "unknown dribbles term"),
        (lambda b: b.replace(b",7+,2025", b",7+,2024"), "no rows"),
        (lambda b: b + b.splitlines(keepends=True)[1], "duplicate"),
        (lambda b: b.replace(b",dribbles,year", b",drib,year"), "missing columns"),
    ],
)
def test_parse_refuses_bad_files(mutate, match) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises((ds.DribbleSplitsError, cd.ClosestDefenderError), match=match):
        ds.parse_dribble_csv(mutate(_csv()), "playoffs", "x", [SEASON])


def test_capture_refuses_bytes_off_pin(tmp_path: Path) -> None:
    good = _csv()
    gpins = {n: (len(good), hashlib.sha256(good).hexdigest()) for n in ds.FILES.values()}
    with pytest.raises(ds.DribbleSplitsError, match="does not match its pin"):
        ds.capture(tmp_path / "c", gabriel_pins=gpins, sdv_pins={}, fetch=lambda _u: good + b"x")
    assert not (tmp_path / "c").exists()


def test_build_end_to_end(tmp_path: Path) -> None:
    setup = _setup(tmp_path)
    record = _build(tmp_path, setup=setup)
    again = _build(tmp_path, "v2", setup=setup)
    assert record["files"] == again["files"]
    assert record["rows"] == 2 * 5 * 2
    assert record["join"]["match_rate"] == 1.0
    table = tmp_path / "v1" / "dribble_player_season.parquet"
    got = (
        duckdb.connect()
        .execute(f"select distinct dimension, season_fga_ratio_to_overall from '{table}'")
        .fetchall()
    )
    assert got == [("dribbles", 1.0)]


def test_build_refuses_short_season(tmp_path: Path) -> None:
    splits = {t: dict(p) for t, p in BIN_SPLITS.items()}
    splits["0"][1] = (0, 0, 0, 0)  # drops 14 of 44 league FGA -> ratio 0.68
    gabriel = {n: _csv(splits) for n in ds.FILES.values()}
    with pytest.raises(ds.DribbleSplitsError, match="short seasons"):
        _build(tmp_path, setup=_setup(tmp_path, gabriel))
    assert not (tmp_path / "v1").exists()


def test_build_refuses_player_without_appearance(tmp_path: Path) -> None:
    with pytest.raises(ds.DribbleSplitsError, match="no canonical appearance"):
        _build(tmp_path, players=(1,))


def test_build_refuses_pins_for_other_seasons(tmp_path: Path) -> None:
    capture_dir, gpins, spins = _setup(tmp_path)
    with pytest.raises(ds.DribbleSplitsError, match="exactly the requested seasons"):
        ds.build(
            tmp_path / "v1",
            capture_dir=capture_dir,
            appearances=_appearances(tmp_path, (1, 2)),
            gabriel_pins=gpins,
            sdv_pins=spins,
            seasons=[SEASON, SEASON + 1],
        )


def test_verify_detects_tampering(tmp_path: Path) -> None:
    capture_dir, gpins, spins = _setup(tmp_path)
    target = capture_dir / "files" / "gabriel" / "dribbleshot.csv"
    target.chmod(0o644)
    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(ds.DribbleSplitsError, match="does not match its pin"):
        ds.verify(capture_dir, gpins, spins)


def test_build_wraps_helper_errors_and_refuses_player_over_overall(tmp_path: Path) -> None:
    splits = {t: dict(p) for t, p in BIN_SPLITS.items()}
    # League total unchanged; player 1 is 5 shots over (37 vs 32), beyond the 2% + 1 tolerance.
    splits["7+"][1] = (0, 7, 0, 1)
    splits["0"][2] = (0, 0, 0, 1)
    gabriel = {n: _csv(splits) for n in ds.FILES.values()}
    with pytest.raises(ds.DribbleSplitsError, match="bands sum to"):
        _build(tmp_path, setup=_setup(tmp_path, gabriel))
    assert not (tmp_path / "v1").exists()


def test_build_reports_players_slightly_over_overall(tmp_path: Path) -> None:
    splits = {t: dict(p) for t, p in BIN_SPLITS.items()}
    # League total unchanged; player 1 is one shot over, inside the 2% + 1 tolerance.
    splits["7+"][1] = (0, 3, 0, 1)
    splits["0"][2] = (2, 3, 0, 2)
    gabriel = {n: _csv(splits) for n in ds.FILES.values()}
    record = _build(tmp_path, setup=_setup(tmp_path, gabriel))
    assert record["players_over_overall"] == {
        f"{SEASON}:playoffs": 1,
        f"{SEASON}:regular-season": 1,
    }


def test_build_refuses_appearance_table_without_the_season(tmp_path: Path) -> None:
    capture_dir, gpins, spins = _setup(tmp_path)
    path = tmp_path / "app.parquet"
    duckdb.connect().execute(
        "copy (select 2024::smallint as season_end, 1::bigint as player_id, "
        "1500.0 as minutes, true as canonical_played, 'regular' as season_type) "
        f"to '{path}'"
    )
    with pytest.raises(ds.DribbleSplitsError, match="no canonical games"):
        ds.build(
            tmp_path / "v1",
            capture_dir=capture_dir,
            appearances=path,
            gabriel_pins=gpins,
            sdv_pins=spins,
            seasons=[SEASON],
        )


def test_build_refuses_wrong_gabriel_pin_set(tmp_path: Path) -> None:
    capture_dir, gpins, spins = _setup(tmp_path)
    partial = {"dribbleshot.csv": gpins["dribbleshot.csv"]}
    with pytest.raises(ds.DribbleSplitsError, match="both dribble files"):
        ds.read_rows(capture_dir, partial, spins, [SEASON])
