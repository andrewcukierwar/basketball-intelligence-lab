"""Features and counts for the recovered seasons (#942)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import duckdb
import numpy as np
import pytest

from bil.data import stint_split
from bil.data.pilot_sources import sha256_file
from bil.features import recovered
from bil.live import factors
from bil.models import four_factors as four
from bil.models.lebron.luck import season_sources


def test_seasons_that_learn_from_a_recovered_one_are_built_again() -> None:
    own = recovered.recovered_sources()
    assert [s.year for s in own] == [2003, 2011, 2013, 2017]
    building = [s.year for s in recovered.changed(season_sources(), own)]
    assert building == [2003, 2004, 2005, 2006, 2011, 2012, 2013, 2014, 2015, 2016, 2017,
                        2018, 2019, 2020]  # fmt: skip
    everything = sorted([*season_sources(), *own], key=lambda s: s.year)
    assert [s.year for s in recovered.previous(2018, everything)] == [2015, 2016, 2017]
    # Seasons after 2022 share one fixed training window, as in the canonical store.
    assert [s.year for s in recovered.previous(2025, everything)] == [2020, 2021, 2022]
    with pytest.raises(ValueError, match="canonical already"):
        recovered.changed(own, own)


def world(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A panel of one season, whose build has a miss, a made two and a made free throw."""
    build = tmp_path / "data/processed/2017-18/old"
    build.mkdir(parents=True)
    sql = {
        "event": "SELECT '7' game_id, 1 stream_revision, seq, kind, 'A' team_id, h home_delta, "
        "0 away_delta FROM (VALUES (1,'shot',0),(2,'shot',2),(3,'free_throw',1)) t(seq,kind,h)",
        "event_actor": "SELECT '7' game_id, 1 stream_revision, seq, 'shooter' AS role "
        "FROM (VALUES (1),(2),(3)) t(seq)",
        "possession": "SELECT '7' game_id, 1 stream_revision, n possession_seq, s start_seq, "
        "e end_seq, 'A' offense_team_id FROM (VALUES (1,1,3),(2,4,5)) t(n,s,e)",
        "score_allocation": "SELECT '7' game_id, 1 stream_revision, seq, 1 possession_seq "
        "FROM (VALUES (2),(3)) t(seq)",
    }
    listed = []
    for name, query in sql.items():
        path = build / f"{name}.parquet"
        duckdb.execute(f"COPY ({query}) TO '{path}'")
        listed.append({"filename": path.name, "sha256": sha256_file(path)})
    (build / "manifest.json").write_text(json.dumps({"output_artifacts": listed}))
    panel = tmp_path / "panel"
    panel.mkdir()
    inputs = {"pilot_build": "old", "pilot_manifest_sha256": sha256_file(build / "manifest.json")}
    seasons = {"2017": {"label": "2017-18", "inputs": inputs}}
    (panel / "manifest.json").write_text(json.dumps({"seasons": seasons}))
    return tmp_path / "data", panel, build


def test_the_pages_read_the_counts_of_every_possession(tmp_path: Path) -> None:
    data, panel, _ = world(tmp_path)
    output = data / factors.MORE_COUNTS
    made = recovered.build_counts(data, panel, output, [2017])["seasons"]["2017-18"]
    assert (made["possessions"], made["shots"], made["free_throws"]) == (2, 2, 1)
    found = factors.counts(data, tmp_path, panel, 2017)
    z = {"game_code": np.array([7, 7, 8]), "possession_seq": np.array([1, 2, 1])}
    c = four.match(z, found)
    assert c.known.tolist() == [True, True, False]
    assert c.shots.tolist() == [2, 0, 0] and c.free_throws_made.tolist() == [1, 0, 0]


def test_counts_from_another_build_or_a_changed_file_are_refused(tmp_path: Path) -> None:
    data, panel, build = world(tmp_path)
    store = data / factors.MORE_COUNTS
    # Another build: the same game and possession numbers, but the miss is gone.
    other = tmp_path / "other"
    shutil.copytree(build, other / "processed/2017-18/new")
    event = other / "processed/2017-18/new/event.parquet"
    duckdb.execute(f"COPY (SELECT * FROM '{build / 'event.parquet'}' WHERE seq > 1) TO '{event}'")
    manifest = event.with_name("manifest.json")
    listed = json.loads(manifest.read_text())["output_artifacts"]
    listed[0]["sha256"] = sha256_file(event)
    manifest.write_text(json.dumps({"output_artifacts": listed}))
    inputs = {"pilot_build": "new", "pilot_manifest_sha256": sha256_file(manifest)}
    theirs = tmp_path / "their-panel"
    theirs.mkdir()
    seasons = {"2017": {"label": "2017-18", "inputs": inputs}}
    (theirs / "manifest.json").write_text(json.dumps({"seasons": seasons}))
    recovered.build_counts(other, theirs, store, [2017])
    with pytest.raises(ValueError, match="from the panel's build"):
        factors.counts(data, tmp_path, panel, 2017)
    assert factors.counts(data, tmp_path, theirs, 2017)["shots"].tolist() == [1, 0]
    duckdb.execute(f"COPY (SELECT 1 AS x) TO '{store / '2017-18.parquet'}'")
    with pytest.raises(ValueError, match="differs from its receipt"):
        factors.counts(data, tmp_path, theirs, 2017)


def test_counts_need_the_build_that_the_panel_names(tmp_path: Path) -> None:
    data, panel, build = world(tmp_path)
    duckdb.execute(f"COPY (SELECT 1 AS x) TO '{build / 'possession.parquet'}'")
    with pytest.raises(ValueError, match="differs from its manifest"):
        recovered.build_counts(data, panel, tmp_path / "a", [2017])
    (build / "manifest.json").write_text("{}")
    with pytest.raises(ValueError, match="not the build"):
        recovered.build_counts(data, panel, tmp_path / "b", [2017])


def test_every_registered_season_is_named_once() -> None:
    history = recovered.recovered_sources(part="history")
    assert [s.year for s in history] == list(range(1996, 2003))
    years = [s.year for s in [*history, *recovered.recovered_sources(), *season_sources()]]
    assert sorted(years) == list(range(1996, 2026))


def split(folder: Path, value: str = "0.5", points: int = 2) -> None:
    folder.mkdir(parents=True)
    key = "'7' AS game_id, 1 AS stream_revision, 1 AS possession_seq"
    for name in stint_split.TABLES:
        extra = f"{value}::DOUBLE AS weight, {points} AS points_delta"
        duckdb.execute(f"COPY (SELECT {key}, {extra}) TO '{folder / f'{name}.parquet'}'")


def test_a_split_store_must_match_its_builds(tmp_path: Path) -> None:
    build = tmp_path / "build"
    build.mkdir()
    duckdb.execute(f"COPY (SELECT 'accepted' AS status) TO '{build / 'possession.parquet'}'")
    duckdb.execute(f"COPY (SELECT 2 AS points_delta) TO '{build / 'score_allocation.parquet'}'")
    split(tmp_path / "good/2016-17")
    split(tmp_path / "good/2026-27")
    both = {"2016-17": build, "2026-27": build}
    found = recovered.check_splits(tmp_path / "good", both)
    assert found == dict.fromkeys(both, {"possessions": 1, "points": 2})
    for wrong in ({"2016-17": build}, {**both, "2018-19": build}):  # one too many, one missing
        with pytest.raises(ValueError, match="seasons differ"):
            recovered.check_splits(tmp_path / "good", wrong)
    split(tmp_path / "points/2016-17", points=3)
    with pytest.raises(ValueError, match="differ from"):
        recovered.check_splits(tmp_path / "points", {"2016-17": build})
    for n, value in enumerate(("'nan'", "'inf'", "NULL")):
        split(tmp_path / f"value{n}/2016-17", value)
        with pytest.raises(ValueError, match="finite number"):
            recovered.check_splits(tmp_path / f"value{n}", {"2016-17": build})
    split(tmp_path / "schema/2016-17")
    split(tmp_path / "schema/2017-18", "0.5::DOUBLE AS more, 1")
    with pytest.raises(ValueError, match="another schema"):
        recovered.check_splits(tmp_path / "schema", {"2016-17": build, "2017-18": build})


def test_a_split_store_needs_every_registered_season(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="needs the build"):
        recovered.build_splits(tmp_path, tmp_path / "a", live=tmp_path / "2026-27")
    held = [s.label for s in season_sources() if s.year != 2018]
    for label in held:
        (tmp_path / "processed" / recovered.SPLITS / label).mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="2018-19"):
        recovered.build_splits(tmp_path, tmp_path / "b")
