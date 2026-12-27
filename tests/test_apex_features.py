"""Causality and live-season coverage of the upstream APEX features."""

from datetime import date
from pathlib import Path

import numpy as np
import pytest

from bil.models.apex_upstream.config import BuildConfig
from bil.models.apex_upstream.features import _connect, _live_panel, _schedule_and_candidates


@pytest.fixture
def cfg(tmp_path: Path) -> BuildConfig:
    return BuildConfig(
        root=tmp_path,
        refresh=tmp_path,
        out=tmp_path,
        snapshots=tmp_path,
        panels=tmp_path,
        ft_dir=tmp_path,
        day=date(2027, 1, 2),
        standins=frozenset({"0022600003"}),
    )


def test_live_pbp_prefers_ft_and_rejects_standin_and_future(cfg: BuildConfig) -> None:
    reviewed = cfg.refresh / "season/data/processed/stint-split-v1-reviewed/2026-27"
    reviewed.mkdir(parents=True)
    (cfg.out / "panels").mkdir()
    with _connect(cfg) as db:
        db.execute("""
            CREATE TABLE games AS SELECT * FROM (VALUES
                ('0022600001', DATE '2026-12-31', 2),
                ('0022600002', DATE '2027-01-01', 3),
                ('0022600003', DATE '2027-01-02', 4),
                ('0022600004', DATE '2027-01-03', 5)
            ) g(game_id, game_date, pts)
        """)
        for src in [cfg.ft_dir, reviewed]:
            # Reviewed contains a conflicting result for an existing FT-aware game.
            where = "WHERE game_id <> '0022600002'" if src == cfg.ft_dir else ""
            points = "pts" if src == cfg.ft_dir else "3"
            db.execute(f"""
                COPY (SELECT game_id, game_date, 1 stream_revision, 1 possession_seq, 1 stint_seq,
                    1 period, 'regular' season_type, '1' offense_team_id, '2' defense_team_id,
                    '1:11-12-13-14-15' home_lineup_id, '2:21-22-23-24-25' away_lineup_id,
                    {points} control_points, 1 possession_weight, 1 possession_weight_ftaware
                    FROM games {where}) TO '{src}/possession_segment.parquet'
            """)
            db.execute(f"""
                COPY (SELECT game_id, 1 stream_revision, 1 possession_seq, 1 seq, '1' team_id,
                      'fg3' shot_class, {points} points_delta FROM games {where})
                TO '{src}/attempt_ledger.parquet'
            """)
        shots = cfg.refresh / "season/data/processed/features-v2-1-audited/2026-27"
        shots.mkdir(parents=True)
        db.execute(f"""COPY (SELECT '0022600002' game_id, 1 stream_revision, 1 seq,
                      '1' team_id, 1.5 xpts) TO '{shots}/shot.parquet'""")
        _live_panel(db, cfg)
    with np.load(cfg.out / "panels/2026.npz") as panel:
        assert panel["gid"].tolist() == [22600001, 22600002]
        assert panel["Y"][:, 0].tolist() == [200, 300]
        # The second game's xPTS coverage cannot change the first game's fallback.
        np.testing.assert_allclose(panel["Y"][:, 2], [0.5 * (200 + 106.5), 225])
        np.testing.assert_allclose(panel["Y"][:, 3:].sum(1), panel["Y"][:, 0])
        assert panel["off"][1].tolist() == [11, 12, 13, 14, 15]


def test_pretip_candidates_and_standin_rotation(cfg: BuildConfig) -> None:
    draft = cfg.root / "data/processed/nba-enrich-v2/draft_history.parquet"
    draft.parent.mkdir(parents=True)
    with _connect(cfg) as db:
        db.execute(f"COPY (SELECT 2026 draft_year, 9 player_id) TO '{draft}'")
        db.execute(f"""
            COPY (SELECT 2026 season, '0022600003' game_id, DATE '2027-01-02' game_date,
                1 team_id, true designated_home) TO '{cfg.context}'
        """)
        db.execute(f"""
            COPY (SELECT 2027 season_end, 8 player_id, DATE '2027-01-01' game_date)
            TO '{cfg.out}/minutes_v2_2027.parquet'
        """)
        db.execute("""
            CREATE TABLE boxes AS SELECT * FROM (VALUES
                (2025, DATE '2025-01-01', 22400001, 3),
                (2027, DATE '2026-12-31', 22600001, 1),
                (2027, DATE '2027-01-01', 22600002, 2),
                (2027, DATE '2027-01-01', 22600002, 3),
                (2027, DATE '2027-01-02', 22600003, 4),
                (2027, DATE '2027-01-03', 22600004, 5)
            ) b(season_end, game_date, game_id, player_id)
        """)
        db.execute("""
            CREATE TABLE logs AS SELECT *, 1 team_id, false is_playoffs, true home, 15 m
            FROM boxes WHERE played(game_id, game_date)
        """)
        assert db.execute("SELECT distinct player_id FROM logs ORDER BY 1").fetchall() == [
            (1,),
            (2,),
            (3,),
        ]
        _schedule_and_candidates(db, cfg)
        assert db.execute(f"""
            SELECT player_id FROM '{cfg.out}/skeleton_2027.parquet'
            WHERE game_date=DATE '2027-01-01' AND scale_pool ORDER BY 1
        """).fetchall() == [(1,), (9,)]
        # No same-day debut (2), no 450+ day gap (3). Include T-30 (8) and draft (9).
        assert db.execute(f"""
            SELECT player_id FROM '{cfg.out}/skeleton_2027.parquet'
            WHERE game_date=DATE '2027-01-01' ORDER BY 1
        """).fetchall() == [(1,), (8,), (9,)]
        assert db.execute(f"""
            SELECT player_id FROM '{cfg.out}/skeleton_2027.parquet'
            WHERE game_date=DATE '2027-01-02' ORDER BY 1
        """).fetchall() == [(1,), (2,), (3,), (9,)]
        assert db.execute(f"""
            SELECT count(*), sum(minutes) FROM '{cfg.out}/rotation_2027.parquet'
            WHERE game_id=22600003
        """).fetchone() == (3, pytest.approx(240))
