"""Offline tests for the #672 SportsDataverse tracking mirror (a local git repo stands in)."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from test_boxscore_tracking import Clock, payload

from bil.data import boxscore_tracking as bt
from bil.data import boxscore_tracking_mirror_672 as mirror

REG = "0021300001"
PLAYOFF = "0041300101"
PLAYIN = "0052000101"
LATER = "0021400001"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _with_meta(raw: bytes, time: str | None = "2026-07-23T17:13:21.1321Z") -> bytes:
    doc = json.loads(raw)
    doc["meta"] = {"version": 1} if time is None else {"version": 1, "time": time}
    return json.dumps(doc).encode()


def make_upstream(tmp_path: Path, files: dict[str, bytes]) -> tuple[str, str, str]:
    """A local repo with the mirror's folder layout. Returns (url, commit, tree)."""
    repo = tmp_path / "upstream"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "uploadpack.allowFilter", "true")
    _git(repo, "config", "uploadpack.allowAnySHA1InWant", "true")
    for rel, data in files.items():
        dest = repo / mirror.FOLDER / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    (repo / "README.md").write_text("other content\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "seed")
    commit = _git(repo, "rev-parse", "HEAD")
    return f"file://{repo}", commit, _git(repo, "rev-parse", f"HEAD:{mirror.FOLDER}")


def default_files() -> dict[str, bytes]:
    return {
        f"2014/{REG}.json": _with_meta(payload(bt.TRACK, REG)),
        f"2014/{PLAYOFF}.json": _with_meta(payload(bt.TRACK, PLAYOFF)),
        f"2021/{PLAYIN}.json": _with_meta(payload(bt.TRACK, PLAYIN)),
        f"2015/{LATER}.json": _with_meta(payload(bt.TRACK, LATER)),
        "2014/0011300001.json": _with_meta(payload(bt.TRACK, "0011300001")),
    }


SCHEDULE = [
    {"game_id": REG, "game_date": "2013-10-29"},
    {"game_id": PLAYOFF, "game_date": "2014-04-19"},
    {"game_id": LATER, "game_date": "2014-10-28"},
]


@pytest.fixture
def fetched(tmp_path: Path) -> tuple[Path, str, str]:
    url, commit, tree = make_upstream(tmp_path, default_files())
    clone = tmp_path / "clone"
    fixed = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    mirror.fetch(clone, seasons=[2014], url=url, commit=commit, tree_sha=tree, now_fn=lambda: fixed)
    return clone, commit, tree


def _import(clone: Path, store: Path, commit: str, tree: str, **kw: Any) -> dict[str, Any]:
    clock = kw.pop("clock", Clock(datetime(2026, 12, 21, 13, 0, tzinfo=UTC)))
    schedule = kw.pop("schedule", SCHEDULE)
    return mirror.import_mirror(
        clone, store, schedule, commit=commit, tree_sha=tree, now_fn=clock, **kw
    )


def test_blob_sha_matches_git() -> None:
    out = subprocess.run(
        ["git", "hash-object", "--stdin"], input=b"abc\n", check=True, capture_output=True
    )
    assert mirror.git_blob_sha1(b"abc\n") == out.stdout.decode().strip()


def test_season_of_and_bounds() -> None:
    assert mirror.season_of("0021300987") == 2014
    assert mirror.season_of("0042500101") == 2026
    assert mirror.season_of("0029600001") == 1997
    assert mirror.season_of("0029900001") == 2000
    assert mirror.seasons_between(2014, 2016) == [2014, 2015, 2016]
    with pytest.raises(mirror.MirrorError):
        mirror.seasons_between(2013, 2016)
    with pytest.raises(mirror.MirrorError):
        mirror.seasons_between(2016, 2015)


def test_fetch_checks_out_only_requested_games(fetched: tuple[Path, str, str]) -> None:
    clone, commit, tree = fetched
    got = sorted(p.name for p in (clone / mirror.FOLDER).rglob("*.json"))
    assert got == [f"{REG}.json", f"{PLAYOFF}.json"]
    record = json.loads((clone / "fetch.json").read_text())
    assert record["commit"] == commit and record["tree_sha"] == tree
    assert record["fetched_utc"] == "2026-12-21T12:00:00Z"


def test_fetch_refuses_wrong_tree_pin(tmp_path: Path) -> None:
    url, commit, _tree = make_upstream(tmp_path, default_files())
    with pytest.raises(mirror.MirrorError, match="pinned tree mismatch"):
        mirror.fetch(tmp_path / "c", seasons=[2014], url=url, commit=commit, tree_sha="0" * 40)


def test_fetch_refuses_non_empty_directory(tmp_path: Path) -> None:
    (tmp_path / "c").mkdir()
    (tmp_path / "c" / "x").write_text("x")
    with pytest.raises(mirror.MirrorError, match="not empty"):
        mirror.fetch(tmp_path / "c", seasons=[2014], url="file:///nowhere")


def test_import_writes_track_observations(fetched: tuple[Path, str, str], tmp_path: Path) -> None:
    clone, commit, tree = fetched
    store = tmp_path / "store"
    manifest = _import(clone, store, commit, tree)
    assert manifest["counts"] == {"ok": 2}
    assert manifest["ok_by_season"] == {"2014": 2}
    assert manifest["scheduled_games_without_file"] == []
    first = bt.first_valid_observations(store)
    assert set(first) == {("track", REG), ("track", PLAYOFF)}
    obs = first[("track", REG)]
    assert obs["game_date"] == "2013-10-29"
    assert obs["observed_utc"] == "2026-07-23T17:13:21.132100Z"
    assert obs["received_utc"] == "2026-12-21T12:00:00Z"
    assert obs["source_commit"] == commit
    assert (
        bt.object_path(store, obs["sha256"]).read_bytes()
        == (clone / mirror.FOLDER / f"2014/{REG}.json").read_bytes()
    )


def test_import_is_idempotent(fetched: tuple[Path, str, str], tmp_path: Path) -> None:
    clone, commit, tree = fetched
    store = tmp_path / "store"
    clock = Clock(datetime(2026, 12, 21, 13, 0, tzinfo=UTC))
    _import(clone, store, commit, tree, clock=clock)
    clock.now += timedelta(minutes=5)
    again = _import(clone, store, commit, tree, clock=clock)
    assert again["counts"] == {"already_captured": 2}


def test_import_refuses_edited_working_tree(fetched: tuple[Path, str, str], tmp_path: Path) -> None:
    clone, commit, tree = fetched
    target = clone / mirror.FOLDER / f"2014/{REG}.json"
    target.write_bytes(target.read_bytes().replace(b"Synthetic", b"Edited!!!"))
    with pytest.raises(mirror.MirrorError, match="differ from the pinned blob"):
        _import(clone, tmp_path / "store", commit, tree)


def test_import_refuses_unscheduled_game(fetched: tuple[Path, str, str], tmp_path: Path) -> None:
    clone, commit, tree = fetched
    with pytest.raises(mirror.MirrorError, match="lack a schedule date"):
        _import(clone, tmp_path / "store", commit, tree, schedule=SCHEDULE[:1])


def test_import_reports_scheduled_game_without_file(
    fetched: tuple[Path, str, str], tmp_path: Path
) -> None:
    clone, commit, tree = fetched
    extra = [*SCHEDULE, {"game_id": "0021300002", "game_date": "2013-10-29"}]
    manifest = _import(clone, tmp_path / "store", commit, tree, schedule=extra)
    assert manifest["scheduled_games_without_file"] == ["0021300002"]


def test_import_refuses_mismatched_fetch_record(
    fetched: tuple[Path, str, str], tmp_path: Path
) -> None:
    clone, commit, _tree = fetched
    with pytest.raises(mirror.MirrorError, match="fetch.json"):
        _import(clone, tmp_path / "store", commit, "f" * 40)


def test_missing_meta_time_is_recorded_invalid(tmp_path: Path) -> None:
    files = {f"2014/{REG}.json": _with_meta(payload(bt.TRACK, REG), time=None)}
    url, commit, tree = make_upstream(tmp_path, files)
    clone = tmp_path / "clone"
    mirror.fetch(clone, seasons=[2014], url=url, commit=commit, tree_sha=tree)
    manifest = _import(clone, tmp_path / "store", commit, tree)
    assert manifest["counts"] == {"failed": 1}
    assert bt.first_valid_observations(tmp_path / "store") == {}


def _appearances(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Canonical appearances agreeing with every row (24:30 played, DNP otherwise)."""
    return [
        {
            "game_id": r["game_id"],
            "player_id": r["person_id"],
            "team_id": r["team_id"],
            "canonical_played": bool(r["trk_seconds"]),
            "minutes": (r["trk_seconds"] or 0) / 60 or None,
        }
        for r in rows
    ]


def test_build_writes_parquet_after_crosscheck(
    fetched: tuple[Path, str, str], tmp_path: Path
) -> None:
    clone, commit, tree = fetched
    store = tmp_path / "store"
    _import(clone, store, commit, tree)
    rows, _ = bt.build_rows(store)
    record = mirror.build(store, tmp_path / "out", _appearances(rows))
    assert record["appearance_check"]["blocking"] is False
    assert record["sources"] == [mirror.SOURCE]
    assert record["attribution"] == mirror.ATTRIBUTION
    assert record["coverage"]["games_by_endpoint"] == {"track": 2, "hustle": 0}
    assert (tmp_path / "out" / "player_game.parquet").exists()


def test_build_refuses_disagreement(fetched: tuple[Path, str, str], tmp_path: Path) -> None:
    clone, commit, tree = fetched
    store = tmp_path / "store"
    _import(clone, store, commit, tree)
    rows, _ = bt.build_rows(store)
    apps = _appearances(rows)
    apps[0]["minutes"] = apps[0]["minutes"] + 2  # two minutes off
    with pytest.raises(mirror.MirrorError, match="cross-check"):
        mirror.build(store, tmp_path / "out", apps)
    assert not (tmp_path / "out").exists()


def _row(game: str, person: int, team: int, seconds: int | None) -> dict[str, Any]:
    return {
        "game_id": game,
        "person_id": person,
        "team_id": team,
        "trk_seconds": seconds,
        "trk_received_utc": "2026-12-21T12:00:00Z",
    }


def _app(game: str, person: int, team: int, played: bool, minutes: float | None) -> dict[str, Any]:
    return {
        "game_id": game,
        "player_id": person,
        "team_id": team,
        "canonical_played": played,
        "minutes": minutes,
    }


def test_crosscheck_keys_on_team_for_traded_players() -> None:
    rows = [_row(REG, 7, 2, 867)]
    apps = [_app(REG, 7, 1, False, None), _app(REG, 7, 2, True, 14.45)]
    report = mirror.crosscheck(rows, apps)
    assert report["counts"] == {"agree": 1} and report["blocking"] is False


def test_crosscheck_flags_each_disagreement() -> None:
    rows = [
        _row(REG, 1, 1, 600),  # canonical says not played
        _row(REG, 2, 1, 600),  # 2 minutes apart
        _row(REG, 3, 1, 0),  # canonical played 5 minutes, tracking none
        _row(REG, 4, 1, 0),  # canonical played a few seconds: tolerated
        _row(LATER, 5, 1, 300),  # game missing from appearances
    ]
    apps = [
        _app(REG, 1, 1, False, None),
        _app(REG, 2, 1, True, 12.0),
        _app(REG, 3, 1, True, 5.0),
        _app(REG, 4, 1, True, 0.1),
    ]
    report = mirror.crosscheck(rows, apps)
    assert report["counts"] == {
        "canonical_play_untracked": 1,
        "canonical_play_untracked_under_1min": 1,
        "seconds_disagree": 1,
        "tracked_without_canonical_play": 1,
    }
    assert report["games_tracking_only"] == [LATER]
    assert report["blocking"] is True


def test_rows_as_of_endpoint_subset() -> None:
    row = {
        "game_date": "2014-01-01",
        "trk_received_utc": "2026-12-21T12:00:00Z",
        "hus_received_utc": None,
    }
    origin = datetime(2027, 1, 1, tzinfo=UTC)
    assert bt.rows_as_of([row], date(2014, 2, 1), origin) == []
    assert bt.rows_as_of([row], date(2014, 2, 1), origin, endpoints=["track"]) == [row]
    early = datetime(2026, 12, 1, tzinfo=UTC)
    assert bt.rows_as_of([row], date(2014, 2, 1), early, endpoints=["track"]) == []
    with pytest.raises(bt.TrackingCaptureError):
        bt.rows_as_of([row], date(2014, 2, 1), origin, endpoints=["nope"])
    with pytest.raises(bt.TrackingCaptureError):
        bt.rows_as_of([row], date(2014, 2, 1), origin, endpoints=[])


def test_crosscheck_ignores_hustle_only_rows() -> None:
    tracked = {**_row(REG, 1, 1, 600), "trk_received_utc": "2026-12-21T12:00:00Z"}
    hustle_only = {**_row(LATER, 2, 1, None), "trk_received_utc": None}
    apps = [_app(REG, 1, 1, True, 10.0), _app(LATER, 2, 1, True, 20.0)]
    report = mirror.crosscheck([tracked, hustle_only], apps)
    assert report["games_tracking"] == 1 and report["blocking"] is False


def test_crosscheck_refuses_duplicate_appearance_keys() -> None:
    apps = [_app(REG, 1, 1, True, 10.0), _app(REG, 1, 1, False, None)]
    with pytest.raises(mirror.MirrorError, match="duplicate appearance"):
        mirror.crosscheck([], apps)


def test_select_files_refuses_misplaced_season_folder() -> None:
    with pytest.raises(mirror.MirrorError, match="folder season"):
        mirror.select_files({f"2015/{REG}.json": "0" * 40}, [2015], ["002"])
    # Unselected seasons are never checked, and pre-2000 IDs resolve correctly.
    listing = {"1997/0029600001.json": "0" * 40, f"2014/{REG}.json": "1" * 40}
    assert [f[1] for f in mirror.select_files(listing, [2014], ["002"])] == [REG]
    assert len(mirror.select_files(listing, [1997], ["002"])) == 1
