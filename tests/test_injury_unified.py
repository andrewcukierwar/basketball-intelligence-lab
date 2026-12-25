"""The unified pregame injury ledger (#937), on synthetic files."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pytest

from bil.data import injury_unified as unified


def write(path: Path, query: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    duckdb.execute(f"COPY ({query}) TO '{path}'")


@pytest.mark.parametrize(
    ("printed", "listed"),
    [
        ("Porzingis, Kristaps", "Kristaps Porziņģis"),
        ("Butler III, Jimmy", "Jimmy Butler"),
        ("Anunoby, OG", "O.G. Anunoby"),
        ("Gilgeous-Alexander, Shai", "Shai Gilgeous-Alexander"),
        ("Hilario, Nene", "Nene"),
        ("Kanter, Enes", "Enes Freedom"),
    ],
)
def test_printed_and_listed_names_agree(printed: str, listed: str) -> None:
    assert unified.folded(printed) == unified.folded(listed)


def test_a_name_needs_one_listed_player_near_the_season() -> None:
    names = {"a green": {1: {2018}, 2: {2010}}, "b hill": {3: {2019}, 4: {2020}}}
    assert unified.who(names, "Green, A", 2020) == 1
    assert unified.who(names, "Green, A", 2021) is None  # nobody near
    assert unified.who(names, "Hill, B", 2020) is None  # two of them
    assert unified.who(names, "Nobody, X", 2020) is None


def world(data: Path) -> None:
    columns = (
        "season, report_datetime, game_date, game_id, report_matchup, team_id, team, report_player_name, "
        "person_id, current_status, reason, category, match_method"
    )
    for season in unified.SEASONS:
        rows = "(2030, TIMESTAMP '2030-01-01', '', '', '', 1, 'Magic', 'Late, Too', 9, 'Out', 'x', '-', 'exact')"
        if season == 2019:
            rows = """
            (2019, TIMESTAMP '2019-01-02 17:30:00', '2019-01-02', '0021800555', 'A@B', 1, 'Magic',
             'Mozgov, Timofey', NULL, 'Out', 'Right knee surgery', 'Injury/Illness', NULL),
            (2019, TIMESTAMP '2019-01-02 17:30:00', '2019-01-02', '0021800555', 'A@B', 1, 'Magic',
             'Bamba, Mo', 5, 'Questionable', '-', '-', 'exact'),
            (2019, TIMESTAMP '2019-01-02 17:30:00', '2019-01-02', '0021800555', 'A@B', 2, 'Bulls',
             NULL, NULL, NULL, 'NOT YET SUBMITTED', NULL, NULL),
            (2019, TIMESTAMP '2019-01-02 17:30:00', '2019-01-02', '', 'C@B', 1, 'Magic',
             NULL, NULL, NULL, 'NOT YET SUBMITTED', NULL, NULL),
            (2019, TIMESTAMP '2019-07-02 17:30:00', '2019-07-02', '0021800556', 'A@B', 2, 'Bulls',
             'Unknown, Player', NULL, 'Out', '-', '-', NULL)"""
        if season == 2022:  # the first report is in the PDF set, the second is not
            rows = """
            (2022, TIMESTAMP '2021-10-19 17:30:00', '2021-10-19', '0022100001', 'A@B', 3, 'Nets',
             'Irving, Kyrie', 8, 'Out', 'Not With Team', '-', 'exact'),
            (2022, TIMESTAMP '2021-10-19 18:30:00', '2021-10-19', '0022100001', 'A@B', 3, 'Nets',
             'Irving, Kyrie', 8, 'Out', 'Not With Team', '-', 'exact')"""
        write(data / unified.SDV / f"injury_report_{season}.parquet",
              f"SELECT * FROM (VALUES {rows}) t({columns})")  # fmt: skip
    write(data / unified.MIRROR / "box.parquet", "SELECT 'Timofey Mozgov' player, 7 player_id, 2018 season_end")  # fmt: skip
    write(data / unified.MIRROR / "inactive.parquet", "SELECT 'Mo Bamba' player, 5 player_id, 2019 season_end UNION ALL "
          "SELECT 'Too Late', 6, 2027")  # fmt: skip
    write(data / unified.ROSTERS / "rosters_2019.parquet", "SELECT 'Mo Bamba' player, 5 player_id")
    write(data / unified.OFFICIAL / "players.parquet",
          "SELECT '2021-10-19T21:30:00+00:00' publication_utc, '2021-10-19' game_date, '0022100001' game_id, "
          "'3' team_id, 'Irving, Kyrie' printed_name, '8' player_id, 'team' match_scope, 'out' status, "
          "'Not With Team' reason, 'unknown' severity")  # fmt: skip
    write(data / unified.OFFICIAL / "submissions.parquet",
          "SELECT '2021-10-19T21:30:00+00:00' publication_utc, '2021-10-19' game_date, '0022100001' game_id, "
          "'3' team_id, 'Nets' team_name, 'reported' status")  # fmt: skip


def test_a_season_after_the_ledger_names_nobody(tmp_path: Path) -> None:
    world(tmp_path)
    with duckdb.connect() as db:
        assert set(unified.listed_players(db, tmp_path)) == {"timofey mozgov", "mo bamba"}


def test_both_sources_become_one_ledger(tmp_path: Path) -> None:
    world(tmp_path / "data")
    made = unified.build(tmp_path / "data", tmp_path / "out")
    assert made["seasons"][2019] == {"rows": 3, "without_id": 1, "games": 2, "repaired": 1, "sdv": 3}  # fmt: skip
    assert made["seasons"][2022]["rows"] == 2 and made["seasons"][2022]["sdv"] == 1
    assert made["unmatched"] == ["2019 Unknown, Player"]
    assert set(made["seasons"]) == {2019, 2022}  # a season outside the ledger is left out
    with duckdb.connect() as db:
        db.execute("SET TimeZone = 'UTC'")
        players = db.sql(
            "SELECT printed_name, player_id, match, status, severity, source, published_at "
            f"FROM '{tmp_path / 'out/players.parquet'}' ORDER BY published_at, player_id"
        ).fetchall()
        states = db.sql(
            f"SELECT DISTINCT team_name, game_id, state FROM '{tmp_path / 'out/submissions.parquet'}' "
            "WHERE published_at < TIMESTAMPTZ '2019-02-01' ORDER BY ALL"
        ).fetchall()
    assert players[0][:4] == ("Bamba, Mo", 5, "exact", "questionable")
    assert players[1][:3] == ("Mozgov, Timofey", 7, "listed_near")
    assert players[1][4] == "major_surgery_return"
    # 17:30 in New York is 22:30 UTC in winter.
    assert players[1][6].astimezone(UTC) == datetime(2019, 1, 2, 22, 30, tzinfo=UTC)
    assert [p[5] for p in players[3:]] == ["official_pdf", "sportsdataverse"]
    assert players[3][4] == "personal_suspension"  # today's tier, not the stored "unknown"
    # A missing report for one match-up says nothing about the team's other one.
    assert states == [
        ("Bulls", "0021800555", "not_submitted"),
        ("Magic", "0021800555", "reported"),
        ("Magic", None, "not_submitted"),
    ]
    assert json.loads((tmp_path / "out/manifest.json").read_text())["version"] == unified.VERSION
