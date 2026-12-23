"""Old runs lose their large files and nothing that proves a forecast (#907)."""

from __future__ import annotations

import json
import re
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bil.data.pilot_sources import sha256_file
from bil.live import export, prune, run
from bil.site.source import sealed_forecasts

FIRST = date(2026, 12, 1)
KEPT = {"capture", "inputs", "logs", "steps", "run.json", "config.json", "v10-receipt.json"}


def make(root: Path, day: date, kind: str = "nightly", hour: int = 13, games: bool = True) -> Path:
    """A finished run with its export and site edition."""
    stamp = f"{day:%Y%m%d}T{hour:02d}0000Z"
    folder = root / "runs" / day.isoformat() / f"{kind}-{stamp}"
    for name in ("capture", "inputs/reports", "logs", "steps", "season/684"):
        (folder / name).mkdir(parents=True)
        (folder / name / "file.json").write_text("{}")
    for name in ("config.json", "v10-receipt.json", "filter.pkl", "ratings.parquet"):
        (folder / name).write_text(name)
    night = next((root / "runs" / day.isoformat()).glob("nightly-*"), None)
    (folder / "run.json").write_text(json.dumps({
        "kind": kind, "day": day.isoformat(), "now": f"{day}T{hour:02d}:00:00+00:00",
        "nightly": str(night) if kind == "refresh" else None,
    }))  # fmt: skip
    (folder / "steps/prepare.json").write_text(
        json.dumps({"files": {"ratings.parquet": sha256_file(folder / "ratings.parquet")}})
    )
    made = None
    if games:
        target = root / "exports" / day.isoformat() / f"{stamp}-{kind}"
        target.mkdir(parents=True)
        game = {"game_id": f"{day:%m%d}", "tip_utc": f"{day}T23:00:00+00:00", "margin": hour}
        manifest = {
            "files": export.save(target, {"games": [game]}), "day": day.isoformat(),
            "as_of": f"{day}T{hour:02d}:00:00+00:00", "written_at": f"{day}T{hour:02d}:20:00+00:00",
            "steps": {"prepare": sha256_file(folder / "steps/prepare.json")},
            "made_before_tip": {game["game_id"]: True}, "clock_given": False, "model": "joint",
        }  # fmt: skip
        (target / "manifest.json").write_text(json.dumps(manifest))
        made = {"folder": str(target), "manifest_sha256": sha256_file(target / "manifest.json")}
        site = root / "site" / stamp
        site.mkdir(parents=True)
        (site / "edition.json").write_text(json.dumps({"day": day.isoformat()}))
        (root / "site/latest.json").write_text(json.dumps({"folder": stamp}))
    (folder / "done.json").write_text(json.dumps({"no_games": not games, "export": made}))
    if games:
        run.serve(root, folder)
    return folder


@pytest.fixture
def season(tmp_path: Path) -> Path:
    """Ten days with a night and a refresh each."""
    for i in range(10):
        make(tmp_path, FIRST + timedelta(days=i))
        make(tmp_path, FIRST + timedelta(days=i), "refresh", 18)
    return tmp_path


def names(folder: Path) -> set[str]:
    return {p.name for p in folder.iterdir()}


def files(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def runs(root: Path, day: int) -> list[Path]:
    return sorted((root / "runs" / (FIRST + timedelta(days=day)).isoformat()).iterdir())


def test_old_runs_shrink_and_every_forecast_stays(season: Path) -> None:
    exports, before = files(season / "exports"), sealed_forecasts(season, "joint")
    recent = [files(r) for d in range(3, 10) for r in runs(season, d)]
    made = prune.prune(season, 7)
    assert (made.before, len(made.remove), made.damaged) == ("2026-12-04", 6, [])
    for day in range(3):
        for r in runs(season, day):
            assert names(r) == KEPT | {"done.json", "pruned.json"}
            assert json.loads((r / "pruned.json").read_text())["removed"] == [
                "filter.pkl", "ratings.parquet", "season",
            ]  # fmt: skip
    assert [files(r) for d in range(3, 10) for r in runs(season, d)] == recent
    assert files(season / "exports") == exports
    assert len(before) == 10 and sealed_forecasts(season, "joint") == before
    assert not prune.prune(season, 7).remove  # nothing is left to do


def test_each_old_day_keeps_its_last_site_edition(season: Path) -> None:
    prune.prune(season, 7)
    held = names(season / "site") - {"latest.json"}
    assert {n for n in held if n < "20261204"} == {f"2026120{d}T180000Z" for d in (1, 2, 3)}
    assert len(held) == 3 + 7 * 2


def test_only_days_with_a_full_build_count(tmp_path: Path) -> None:
    make(tmp_path, FIRST)
    for i in range(1, 5):
        make(tmp_path, FIRST + timedelta(days=i), games=False)
    failed = tmp_path / "runs/2026-12-06/nightly-20261206T130000Z"
    failed.mkdir(parents=True)
    (failed / "run.json").write_text(json.dumps({
        "kind": "nightly", "day": "2026-12-06", "now": "2026-12-06T08:00:00-05:00"}))  # fmt: skip
    (failed / "season").mkdir()
    (tmp_path / "runs/2026-12-06/nightly-20261206T140000Z").mkdir()  # cut off at once
    make(tmp_path, FIRST + timedelta(days=7))
    assert not prune.plan(tmp_path, 2).remove
    assert len(prune.plan(tmp_path, 1).remove) == 6


def test_a_run_whose_export_is_damaged_stays_whole(season: Path) -> None:
    old = runs(season, 0)
    (season / f"exports/2026-12-01/{old[0].name[8:]}-nightly/games.json").write_text("[]")
    shutil.rmtree(season / "exports/2026-12-02")
    (season / "exports/2026-12-03/20261203T180000Z-refresh/games.json").unlink()
    before = files(season / "runs")
    made = prune.prune(season, 7)
    assert made.damaged == [
        old[0].name,
        *(r.name for r in runs(season, 1)),
        runs(season, 2)[1].name,
    ]
    assert files(season / "runs") == before  # also the intact night behind a damaged refresh


def test_an_old_day_on_show_stays_whole(season: Path) -> None:
    pointer = json.loads((season / "latest.json").read_text())
    back = season / "exports/2026-12-02/20261202T180000Z-refresh"
    put = {"folder": str(back.relative_to(season)), "manifest_sha256": sha256_file(back / "manifest.json")}  # noqa: E501  # fmt: skip
    (season / "latest.json").write_text(json.dumps(pointer | put))  # its day still says the newest
    (season / "site/latest.json").write_text('{"folder": "20261202T130000Z"}')
    made = prune.prune(season, 7)
    assert all("season" in names(r) for r in runs(season, 1)) and len(made.remove) == 4
    assert (season / "site/20261202T130000Z").is_dir()


@pytest.mark.parametrize("wrong", [{"manifest_sha256": "0"}, {"folder": "exports/x/y"}, {"folder": "../exports/2026-12-10/20261210T180000Z-refresh"}])  # noqa: E501  # fmt: skip
def test_nothing_goes_while_the_export_on_show_is_unclear(season: Path, wrong: Any) -> None:
    pointer = json.loads((season / "latest.json").read_text())
    (season / "latest.json").write_text(json.dumps(pointer | wrong))
    before = files(season / "runs")
    with pytest.raises(prune.PruneError):
        prune.prune(season, 7)
    assert files(season / "runs") == before


@pytest.mark.parametrize("harm", ["record", "export", "file", "content", "receipt", "pruned"])
def test_a_broken_recent_build_does_not_count(season: Path, harm: str) -> None:
    night = runs(season, 8)[0]
    if harm == "record":
        (night / "done.json").write_text('{"no_games": false, "export": {"garbage": 1}}')
    elif harm == "export":
        shutil.rmtree(season / "exports/2026-12-09/20261209T130000Z-nightly")
    elif harm == "file":
        (night / "ratings.parquet").unlink()
    elif harm == "content":
        (night / "ratings.parquet").write_text("")
    elif harm == "receipt":
        (night / "steps/prepare.json").write_text('{"files": {}}')
    else:
        (night / "pruned.json").write_text("{}")
    made = prune.prune(season, 7)
    assert made.before == "2026-12-03" and len(made.remove) == 4


def test_only_what_the_runner_made_goes(season: Path) -> None:
    day = season / "runs/2026-12-01"
    copy = day / "nightly-backup"
    shutil.copytree(runs(season, 0)[0], copy)
    renamed = season / "runs/2026-12-02/nightly-20261202T150000Z"  # its record has another clock
    shutil.copytree(runs(season, 1)[0], renamed)
    for r in (copy, renamed):
        (r / "done.json").unlink()
    (runs(season, 2)[0] / "my-notes.txt").write_text("mine")
    before = files(copy), files(renamed)
    made = prune.prune(season, 7)
    assert (files(copy), files(renamed)) == before and len(made.remove) == 6
    assert made.unknown == {"my-notes.txt"} and "my-notes.txt" in names(runs(season, 2)[0])


@pytest.mark.parametrize("name", ["runs", "site"])
def test_a_linked_folder_is_refused(season: Path, tmp_path_factory: Any, name: str) -> None:
    outside = tmp_path_factory.mktemp("elsewhere") / name
    (season / name).rename(outside)
    (season / name).symlink_to(outside)
    before = files(outside)
    with pytest.raises(prune.PruneError, match="is a link"):
        prune.prune(season, 7)
    assert files(outside) == before


def test_a_marker_is_never_written_through_a_link(season: Path, tmp_path: Path) -> None:
    run_, target = runs(season, 0)[0], tmp_path / "written"
    (run_ / "pruned.json").symlink_to(target)
    prune.prune(season, 7)
    assert not target.exists() and "season" in names(run_)


def test_the_large_files_are_all_that_a_run_makes() -> None:
    """A step that writes a new file must say whether pruning may remove it."""
    source = (Path(prune.__file__).parent / "steps.py").read_text()
    made = set(re.findall(r'"([a-z0-9-]+\.(?:pkl|npz|parquet))"', source))
    assert made and made <= prune.LARGE | {"players.parquet"}


def test_an_interrupted_pruning_goes_on(season: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done, delete = [], prune._delete

    def stop(path: Path) -> None:
        if done:
            raise OSError("the disk went away")
        done.append(path)
        delete(path)

    with monkeypatch.context() as m, pytest.raises(OSError):
        m.setattr(prune, "_delete", stop)
        prune.prune(season, 7)
    first = runs(season, 0)[0]
    said = (first / "pruned.json").read_text()
    prune.prune(season, 7)
    assert names(first) == KEPT | {"done.json", "pruned.json"}
    assert (first / "pruned.json").read_text() == said


def test_half_a_removed_edition_goes_the_next_time(season: Path, monkeypatch: Any) -> None:
    delete = prune._delete

    def cut_off(path: Path) -> None:
        if path.parent.name == "site":
            (path / "edition.json").unlink()
            raise OSError("cut off")
        delete(path)

    mine = season / "site/.pruned-by-me"
    mine.mkdir()
    with monkeypatch.context() as m, pytest.raises(OSError):
        m.setattr(prune, "_delete", cut_off)
        prune.prune(season, 7)
    half = season / "site/.pruned-20261201T130000Z"
    assert half.is_dir() and half in prune.plan(season, 7).editions
    prune.prune(season, 7)
    assert not half.exists() and mine.is_dir()


def test_an_export_inside_a_run_is_safe(season: Path) -> None:
    day, inside = season / "exports/2026-12-01", runs(season, 0)[0] / "season/exports"
    day.rename(inside)
    day.symlink_to(inside)
    before = files(inside)
    with pytest.raises(prune.PruneError, match="is a link"):
        prune.prune(season, 7)
    (season / "exports").chmod(0o111)  # its files can be opened by name, but not listed
    try:
        with pytest.raises(prune.PruneError, match="cannot be read"):
            prune.prune(season, 7)
    finally:
        (season / "exports").chmod(0o755)
    assert files(inside) == before


@pytest.mark.parametrize("trace", ["done.new", "steps/export.json", None])
def test_a_run_cut_off_after_its_export_keeps_its_day(season: Path, trace: str | None) -> None:
    refresh = runs(season, 0)[1]
    done = refresh / "done.json"
    if trace:  # this alone must be enough
        done.rename(refresh / trace)
        shutil.rmtree(season / "exports/2026-12-01/20261201T180000Z-refresh")
    else:
        done.unlink()
    before = files(season / "runs/2026-12-01")
    assert prune.prune(season, 7).damaged == [refresh.name]
    assert files(season / "runs/2026-12-01") == before


def test_links_are_removed_and_never_followed(season: Path, tmp_path_factory: Any) -> None:
    outside = tmp_path_factory.mktemp("elsewhere")
    (outside / "keep").write_text("mine")
    shutil.rmtree(runs(season, 0)[0] / "season")
    (runs(season, 0)[0] / "season").symlink_to(outside)
    (runs(season, 0)[0] / "isolated/raw").mkdir(parents=True)  # as in a real run
    (runs(season, 0)[0] / "isolated/raw/data").symlink_to(outside)
    (runs(season, 0)[0] / "isolated/file").symlink_to(outside / "keep")
    (season / "runs/2026-11-30").symlink_to(outside)
    (season / "runs/notes-of-mine").mkdir()
    prune.prune(season, 7)
    assert (outside / "keep").read_text() == "mine"
    assert not {"season", "isolated"} & names(runs(season, 0)[0])
    assert (season / "runs/notes-of-mine").is_dir()


def test_the_runner_keeps_fewer_days_on_a_full_disk(season: Path, monkeypatch: Any) -> None:
    for i in range(10, 16):
        make(season, FIRST + timedelta(days=i))
    free = SimpleNamespace(free=100e9)
    monkeypatch.setattr(run.shutil, "disk_usage", lambda _: free)
    assert run.tidy(season) == []
    assert (
        "pruned 4 runs and 2 site editions from before 2026-12-03; 100 GB free"
        in (season / "live.log").read_text()
    )
    free.free = 30e9
    run.tidy(season)
    assert prune.plan(season, 7).remove == {}
    monkeypatch.setattr(prune, "plan", lambda *_: 1 / 0)
    assert run.tidy(season) == ["old runs were not pruned"]  # told, and the run goes on


def test_a_full_disk_never_stops_the_runner(season: Path, monkeypatch: Any, capsys: Any) -> None:
    real = Path.open

    def full(self: Path, mode: str = "r", *a: Any, **k: Any) -> Any:
        if mode[0] in "axw":
            raise OSError(28, "No space left on device")
        return real(self, mode, *a, **k)

    before = files(season / "runs")
    monkeypatch.setattr(run.shutil, "disk_usage", lambda _: SimpleNamespace(free=1e9))
    monkeypatch.setattr(Path, "open", full)
    assert run.tidy(season) == ["old runs were not pruned"]
    assert "No space left" in capsys.readouterr().err
    monkeypatch.undo()
    assert files(season / "runs") == before


def test_a_pruned_night_says_why_it_cannot_go_on(season: Path) -> None:
    night, refresh = runs(season, 0)
    prune.prune(season, 7)
    with pytest.raises(run.RunError, match="was pruned"):
        run.replay(refresh, season / "again")
    c: Any = SimpleNamespace(output=season)
    now = datetime(2026, 12, 1, 20, tzinfo=UTC)
    assert run.due(c, FIRST, now) is None
    with pytest.raises(run.RunError, match="was pruned"):
        run.refresh(c, season / "config.json", FIRST, now)
    (night / "season/684").mkdir(parents=True)  # as when pruning was cut off
    (night / "season/684/ratings.csv").write_text("")
    assert run.last_night(season, FIRST + timedelta(days=1)) is None
