"""Synthetic cases for the #133 revision-3 corroboration comparator (ADR-0044)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "v3_corroboration.py"
spec = importlib.util.spec_from_file_location("v3_corroboration", SCRIPT)
assert spec is not None and spec.loader is not None
corroboration = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = corroboration
spec.loader.exec_module(corroboration)

HOME = ["1", "2", "3", "4", "5"]
AWAY = ["6", "7", "8", "9", "10"]


def _write(tmp: Path, tables: dict[str, str]) -> None:
    with duckdb.connect() as connection:
        for name, sql in tables.items():
            connection.execute(f"copy ({sql}) to '{tmp / name}.parquet' (format parquet)")


def _fixture(tmp: Path, *, bill_away: list[str], bentes_offense: str) -> dict[str, Path]:
    build, rows = tmp / "build", tmp / "rows"
    build.mkdir()
    rows.mkdir()
    lineup = lambda team, ids: f"'{team}:{'-'.join(ids)}'"  # noqa: E731
    _write(
        build,
        {
            # Two possessions in period 1: H shoots and misses at 11:50, A scores at 11:30.
            "event": """
                select * from (values
                  ('g', 1, 1, 1, 710000, 10000, 'shot', 'H', 0, 0),
                  ('g', 1, 2, 1, 710000, 10000, 'rebound', 'A', 0, 0),
                  ('g', 1, 3, 1, 690000, 30000, 'shot', 'A', 0, 2))
                t(game_id, stream_revision, seq, period, remaining_ms, elapsed_ms, kind,
                  team_id, home_delta, away_delta)""",
            "possession": """
                select * from (values ('g', 1, 1, 1, 1, 2, 'H', 'A', 'miss', 'accepted'),
                                      ('g', 1, 2, 1, 2, 4, 'A', 'H', 'made', 'accepted'))
                t(game_id, stream_revision, possession_seq, period, start_seq, end_seq,
                  offense_team_id, defense_team_id, end_reason, status)""",
            "stint": f"""
                select 'g' game_id, 1 stream_revision, 1 stint_seq, 1 period, 1 start_seq,
                       4 end_seq, 0 start_elapsed_ms, 720000 end_elapsed_ms,
                       {lineup("H", HOME)} home_lineup_id, {lineup("A", AWAY)} away_lineup_id""",
            "lineup": f"""
                select 'g' game_id, 1 stream_revision, {lineup("H", HOME)} lineup_id,
                       'H' team_id, {HOME} player_ids
                union all select 'g', 1, {lineup("A", AWAY)}, 'A', {AWAY}""",
            "game": """select 'g' game_id, 1 revision, 'H' home_team_id, 'A' away_team_id""",
        },
    )
    _write(
        rows,
        {
            "possession_disposition": f"""
                select * from (values
                  ('g', 1, 1, 1, 1, 2, 'accepted', 1, {lineup("H", HOME)}, {lineup("A", AWAY)}),
                  ('g', 1, 2, 1, 2, 4, 'accepted', 1, {lineup("A", AWAY)}, {lineup("H", HOME)}))
                t(game_id, stream_revision, possession_seq, period, start_seq, end_seq,
                  pilot_status, lineup_pairs, offense_lineup_id, defense_lineup_id)"""
        },
    )
    rotation = " union all ".join(
        f"select 'g' game_id, '{team}' team_id, '{player}' player_id, 0.0 in_time, 720.0 out_time"
        for team, ids in (("H", HOME), ("A", bill_away))
        for player in ids
    )
    names = lambda ids: ", ".join(f"{i} Player{i}" for i in ids)  # noqa: E731
    bentes = f"""
        select * from (values
          ('g', 1.0, '11:50', 2.0, 'HOM', 'HOM', 'AWY', '{names(HOME)}', '{names(AWAY)}'),
          ('g', 1.0, '11:30', 1.0, '{bentes_offense}', 'HOM', 'AWY', '{names(HOME)}',
           '{names(AWAY)}'))
        t(game_id, period, clock, msg_type, off_team_abb, team_home, team_away, lineup_home,
          lineup_away)"""
    _write(tmp, {"rotation": rotation, "bentes": bentes})
    return {
        "build": build,
        "rows": rows,
        "rotation": tmp / "rotation.parquet",
        "bentes": tmp / "bentes.parquet",
    }


def _run(paths: dict[str, Path]) -> dict:
    return corroboration.corroborate(
        paths["build"], paths["rows"], [paths["rotation"]], [paths["bentes"]]
    )


def test_agreement_on_matching_sources(tmp_path: Path) -> None:
    result = _run(_fixture(tmp_path, bill_away=AWAY, bentes_offense="AWY"))
    assert result["c1"] == {"agree": 2, "compared": 2, "agreement": 1.0}
    assert result["c2"]["ownership_agree"] == 2 and result["c2"]["lineup_agree"] == 2
    assert result["quarantine"] == [] and result["corroborated_games"] == ["g"]


def test_contradictions_are_counted_and_quarantined(tmp_path: Path) -> None:
    other = [*AWAY[:4], "11"]
    result = _run(_fixture(tmp_path, bill_away=other, bentes_offense="HOM"))
    assert result["c1"]["disagree"] == 2
    assert result["c2"]["ownership_disagree"] == 1
    assert result["quarantine"] == [["g", 1], ["g", 2]]
    assert result["per_game"]["g"]["c2_ownership_disagree"] == 1


def test_ambiguous_rotation_instant_is_not_compared(tmp_path: Path) -> None:
    result = _run(_fixture(tmp_path, bill_away=AWAY[:4], bentes_offense="AWY"))
    assert result["c1"].get("compared", 0) == 0 and result["c1"]["ambiguous_instant"] == 2
    assert result["quarantine"] == []
