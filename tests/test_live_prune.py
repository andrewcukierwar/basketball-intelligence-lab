"""Old runs lose their large files and nothing that proves a forecast (#907)."""

from __future__ import annotations

import json
import shutil
from datetime import date, timedelta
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
    for name in ("run.json", "config.json", "v10-receipt.json", "filter.pkl", "ratings.parquet"):
        (folder / name).write_text(name)
    made = None
    if games:
        target = root / "exports" / day.isoformat() / f"{stamp}-{kind}"
        target.mkdir(parents=True)
        game = {"game_id": f"{day:%m%d}", "tip_utc": f"{day}T23:00:00+00:00", "margin": hour}
        manifest = {
            "files": export.save(target, {"games": [game]}), "day": day.isoformat(),
            "as_of": f"{day}T{hour:02d}:00:00+00:00", "written_at": f"{day}T{hour:02d}:20:00+00:00",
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
    make(tmp_path, FIRST + timedelta(days=7))
    assert not prune.plan(tmp_path, 2).remove
    assert len(prune.plan(tmp_path, 1).remove) == 5


def test_a_run_whose_export_is_damaged_stays_whole(season: Path) -> None:
    old = runs(season, 0)
    (season / f"exports/2026-12-01/{old[0].name[8:]}-nightly/games.json").write_text("[]")
    shutil.rmtree(season / "exports/2026-12-02")
    before = files(old[0])
    made = prune.prune(season, 7)
    assert made.damaged == [old[0].name, *(r.name for r in runs(season, 1))]
    assert files(old[0]) == before and "pruned.json" in names(old[1])


def test_an_old_day_on_show_stays_whole(season: Path) -> None:
    pointer = json.loads((season / "latest.json").read_text())
    (season / "latest.json").write_text(json.dumps(pointer | {"day": "2026-12-02"}))
    (season / "site/latest.json").write_text('{"folder": "20261202T130000Z"}')
    made = prune.prune(season, 7)
    assert all("season" in names(r) for r in runs(season, 1)) and len(made.remove) == 4
    assert (season / "site/20261202T130000Z").is_dir()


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


def test_links_are_removed_and_never_followed(season: Path, tmp_path_factory: Any) -> None:
    outside = tmp_path_factory.mktemp("elsewhere")
    (outside / "keep").write_text("mine")
    (runs(season, 0)[0] / "linked").symlink_to(outside)
    (runs(season, 0)[0] / "isolated/raw").mkdir(parents=True)  # as in a real run
    (runs(season, 0)[0] / "isolated/raw/data").symlink_to(outside)
    (runs(season, 0)[0] / "isolated/file").symlink_to(outside / "keep")
    (season / "runs/2026-11-30").symlink_to(outside)
    (season / "runs/notes-of-mine").mkdir()
    prune.prune(season, 7)
    assert (outside / "keep").read_text() == "mine"
    assert not {"linked", "isolated"} & names(runs(season, 0)[0])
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


def test_a_refresh_of_a_pruned_night_says_why_it_cannot_be_replayed(season: Path) -> None:
    night, refresh = runs(season, 0)
    (refresh / "run.json").write_text(json.dumps({"nightly": str(night)}))
    prune.prune(season, 7)
    with pytest.raises(run.RunError, match="was pruned"):
        run.replay(refresh, season / "again")
