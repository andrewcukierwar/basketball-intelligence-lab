"""The daily build boundary, coach publication clock and all-or-nothing publication."""

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest

from bil.data.mirror_capture import sha256_path
from bil.models.apex_upstream import coaches, daily
from bil.models.apex_upstream.config import CONTEXT, RAW, V4, BuildConfig

DAY = date(2026, 12, 27)
GID = "0022600446"
TEAMS = [1610612737, 1610612738]


def _roster(cache: Path, timestamp: str, first: int) -> None:
    folder = cache / datetime.fromisoformat(timestamp).strftime("%Y%m%dT%H%M%SZ")
    folder.mkdir(parents=True)
    path = folder / "coaches.parquet"
    pd.DataFrame(
        {
            "season": 2027,
            "team_id": range(TEAMS[0], TEAMS[0] + 30),
            "coach_id": range(first, first + 30),
            "coach_type": ["Interim Head Coach"] + ["Head Coach"] * 29,
        }
    ).to_parquet(path)
    (folder / "source.json").write_text(
        json.dumps({"published": timestamp, "url": coaches.URL, "sha256": sha256_path(path)})
    )


@pytest.fixture
def cfg(tmp_path: Path) -> BuildConfig:
    refresh = tmp_path / "live"
    ft = tmp_path / "ft"
    ft.mkdir()
    (refresh / RAW).mkdir(parents=True)
    (refresh / CONTEXT).parent.mkdir(parents=True)
    (tmp_path / V4).parent.mkdir(parents=True)
    history = pd.DataFrame(
        {
            "season": 2026,
            "team_id": TEAMS,
            "game_id": "0022600001",
            "game_date": DAY - timedelta(days=2),
            "designated_home": [True, False],
            "neutral_site": False,
            "head_coach_id": ["10", "11"],
        }
    )
    history.to_parquet(tmp_path / V4)
    ctx = pd.concat(
        [
            history.assign(head_coach_id="90"),
            history.assign(
                game_id="0022600002", game_date=DAY - timedelta(days=1), head_coach_id=None
            ),
            history.assign(game_id=GID, game_date=DAY, head_coach_id=None),
        ],
        ignore_index=True,
    )
    ctx.to_parquet(refresh / CONTEXT)
    teams = ctx.rename(columns={"designated_home": "home"}).assign(pts=[90, 80] * 3, min=48.0)
    teams.to_parquet(refresh / RAW / "team_game_logs.parquet")
    (refresh / RAW / "player_game_logs.parquet").touch()
    (refresh / "joint.json").write_text("{}")
    (refresh / "shared.pkl").touch()
    for filename in ("attempt_ledger.parquet", "possession_segment.parquet"):
        (ft / filename).touch()
    processed = refresh / "season/data/processed"
    for filename in (
        "player-age-v2-2026-11-29/player_age",
        "features-v2-1-audited/2026-27/shot",
        "features-v2-1-audited/2026-27/player_game",
        "stint-split-v1-reviewed/2026-27/attempt_ledger",
        "stint-split-v1-reviewed/2026-27/possession_segment",
    ):
        path = processed / f"{filename}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    ext = refresh / "season/extension.json"
    ext.write_text(
        json.dumps(
            {
                "season": "2026-27",
                "through": "2026-12-26",
                "slate": {
                    "day": DAY.isoformat(),
                    "games": [
                        {
                            "game_id": GID,
                            "home": TEAMS[0],
                            "away": TEAMS[1],
                            "tip": "2026-12-28T00:30:00Z",
                        }
                    ],
                },
                "files": {
                    str(p.relative_to(refresh / "season/data")): sha256_path(p)
                    for p in refresh.rglob("*.parquet")
                },
            }
        )
    )
    (refresh / "shared-receipt.json").write_text(
        json.dumps(
            {
                "inputs": {"extension": sha256_path(ext)},
                "files": {"shared.pkl": sha256_path(refresh / "shared.pkl")},
            }
        )
    )
    _roster(tmp_path / "cache", "2026-12-27T01:00:00+00:00", 100)  # Dec 26 ET
    _roster(tmp_path / "cache", "2026-12-27T06:00:00+00:00", 200)
    return BuildConfig(
        tmp_path, refresh, tmp_path / "out", tmp_path, tmp_path, ft, DAY, frozenset({GID})
    )


def test_roster_asof_and_runner_view(cfg: BuildConfig) -> None:
    meta = coaches.prepare_context(cfg, cfg.root / "cache")
    assert meta["coach_sources_2027"] == {"missing": 2, "roster": 2, "v4": 2}
    rows = pd.read_parquet(cfg.context)
    assert rows.head_coach_id.tolist() == ["10", "11", "10", "11", "100", "101"]
    runner = pd.read_parquet(cfg.out / "refresh" / CONTEXT)
    assert runner.head_coach_id.isna().sum() == 2
    assert runner.loc[runner.game_id == GID, "head_coach_id"].sort_values().tolist() == [
        "100",
        "101",
    ]
    assert pd.read_parquet(cfg.refresh / CONTEXT).head_coach_id.isna().sum() == 4
    next((cfg.root / "cache").glob("*/coaches.parquet")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="receipt"):
        coaches.roster_history(cfg.root / "cache", DAY)


def test_refresh_guards(cfg: BuildConfig) -> None:
    assert daily.check_refresh(cfg.refresh, DAY) == cfg.standins
    with pytest.raises(ValueError, match="target ET"):
        daily.check_refresh(cfg.refresh, DAY + timedelta(days=1))
    log = cfg.refresh / RAW / "team_game_logs.parquet"
    df = pd.read_parquet(log)
    df.loc[df.game_id == "0022600001", "min"] = 47.733333
    df.to_parquet(log)
    with pytest.raises(ValueError, match="Incomplete"):
        daily.check_refresh(cfg.refresh, DAY)
    df[df.game_id != GID].to_parquet(log)
    with pytest.raises(ValueError, match="slate"):
        daily.check_refresh(cfg.refresh, DAY)


def _minutes(cfg: BuildConfig) -> None:
    c = pd.read_parquet(cfg.context)
    m = c.loc[c.index.repeat(5), ["game_id", "game_date", "team_id"]].copy()
    m["player_id"] = list(range(1, 11)) * 3
    m["actual_min"] = m["actual_played"] = None
    m["min_t30"] = 48.0
    m["season_end"] = 2027
    m["coach_top5"] = m["coach_top7"] = [0.62, 0.68] * 15
    m.to_parquet(cfg.out / "minutes_v2_2027.parquet", index=False)


def _other_tables(cfg: BuildConfig) -> None:
    m = pd.read_parquet(cfg.out / "minutes_v2_2027.parquet")
    for name, key in (
        ("ratings_apex_daily", "player_id"),
        ("team_apex_daily", "team_id"),
        ("enrich_v2", "player_id"),
    ):
        m[["season_end", "game_date", key]].drop_duplicates().assign(value=1.0).to_parquet(
            cfg.out / f"{name}_2027.parquet", index=False
        )


def test_atomic_bundle(cfg: BuildConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(daily, "build_minutes", _minutes)
    monkeypatch.setattr(daily, "build_features", _other_tables)

    def missing(cfg: BuildConfig) -> None:
        path = cfg.out / "ratings_apex_daily_2027.parquet"
        pd.read_parquet(path).iloc[:-1].to_parquet(path)

    monkeypatch.setattr(daily, "build_ratings", missing)
    with pytest.raises(ValueError, match="join"):
        daily.build(cfg, cfg.root / "cache", offline=True)
    assert not cfg.out.exists()
    monkeypatch.setattr(daily, "build_ratings", lambda cfg: None)
    monkeypatch.setattr(daily, "source_gaps", lambda cfg: {})
    daily.build(cfg, cfg.root / "cache", offline=True)
    record = json.loads((cfg.out / "upstream.json").read_text())
    assert record["games_2027"] == 3
    assert record["standins"] == [GID]
    for relative, digest in record["artifact_sha256"].items():
        assert sha256_path(cfg.out / relative) == digest
    with pytest.raises(FileExistsError):
        daily.build(cfg, cfg.root / "cache", offline=True)


def test_neutral_box_can_omit_home_flags_only(cfg: BuildConfig) -> None:
    coaches.prepare_context(cfg, cfg.root / "cache")
    path = cfg.refresh / RAW / "team_game_logs.parquet"
    logs = pd.read_parquet(path)
    logs["home"] = logs.home.astype("boolean")
    logs.loc[logs.game_id == "0022600001", "home"] = None
    logs.to_parquet(path)
    with pytest.raises(ValueError, match="0022600001"):
        daily.check_context(cfg)
    ctx = pd.read_parquet(cfg.context)
    ctx.loc[ctx.game_id == "0022600001", "neutral_site"] = True
    ctx.to_parquet(cfg.context)
    daily.check_context(cfg)
    logs.loc[logs.game_id == "0022600001", "home"] = [False, True]
    logs.to_parquet(path)
    with pytest.raises(ValueError, match="0022600001"):
        daily.check_context(cfg)


def test_games_without_hustle_or_shot_clock_are_named(tmp_path, capsys):
    out = tmp_path / "out"
    for folder in (out, *(tmp_path / f.parent for f in (daily.TRACKING, daily.SHOT_CLOCK))):
        folder.mkdir(parents=True)
    with duckdb.connect() as db:
        db.execute(f"""COPY (SELECT * FROM (VALUES
            (22600001, DATE '2026-12-23', 2027), (22600002, DATE '2026-12-25', 2027),
            (22500001, DATE '2025-12-25', 2026)) t(game_id, game_date, season_end))
            TO '{out / "logs_2027.parquet"}' (FORMAT parquet)""")
        db.execute(f"""COPY (SELECT * FROM (VALUES
            ('0022600001', 3), ('0022600002', NULL)) t(game_id, hus_deflections))
            TO '{tmp_path / daily.TRACKING}' (FORMAT parquet)""")
        db.execute(f"""COPY (SELECT * FROM (VALUES
            ('0022600001', 9.0), ('0022600002', 4.0)) t(game_id, shot_clock))
            TO '{tmp_path / daily.SHOT_CLOCK}' (FORMAT parquet)""")
    cfg = SimpleNamespace(out=out, root=tmp_path)
    assert daily.source_gaps(cfg) == {
        "hustle": {"games": 2, "missing": 1, "first_missing": "2026-12-25"},
        "shot_clock": {"games": 2, "missing": 0, "first_missing": None},
    }
    said = capsys.readouterr().out
    assert "hustle lacks 1 of 2 games" in said and "shot_clock" not in said
