"""Offline tests for bil.data.nba_enrich_capture."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from bil.data import nba_enrich_capture as nec


def _write_fake_store(store: Path, items: list[tuple[str, dict[str, object], bytes]]) -> None:
    (store / "objects").mkdir(parents=True)
    run_dir = store / "captures" / "20261227T060000Z"
    run_dir.mkdir(parents=True)
    lines = []
    for key, meta, raw in items:
        sha = hashlib.sha256(raw).hexdigest()
        obj = nec.object_path(store, sha)
        obj.parent.mkdir(parents=True, exist_ok=True)
        obj.write_bytes(raw)
        lines.append(
            json.dumps(
                {
                    "key": key,
                    "url": "https://stats.nba.com/stats/test",
                    "observed_utc": "2026-12-27T06:00:00Z",
                    "received_utc": "2026-12-27T06:00:01Z",
                    "ok": True,
                    "status": 200,
                    "sha256": sha,
                    "bytes": len(raw),
                    **meta,
                }
            )
        )
    (run_dir / "observations.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_season_bound_forbids_2026_27() -> None:
    assert nec.season_string(2026) == "2025-26"
    with pytest.raises(nec.NbaEnrichError):
        nec.season_string(2027)


def test_build_requests_counts_and_season_bounds() -> None:
    reqs = nec.build_requests()
    # 2 bio + 26 combine + 156 ptdefend + 180 shotloc + 120 clutch + 208 ptstats = 692
    assert len(reqs) == 692
    assert len({r.key for r in reqs}) == 692
    for r in reqs:
        assert "2026-27" not in r.url
        if "season_end" in r.meta:
            assert int(r.meta["season_end"]) <= 2026


def test_player_index_and_draft_history_exclude_2026_27_rookies() -> None:
    pidx = json.dumps(
        {
            "resultSets": [
                {
                    "name": "PlayerIndex",
                    "headers": [
                        "PERSON_ID",
                        "PLAYER_LAST_NAME",
                        "PLAYER_FIRST_NAME",
                        "POSITION",
                        "HEIGHT",
                        "WEIGHT",
                        "COLLEGE",
                        "COUNTRY",
                        "DRAFT_YEAR",
                        "DRAFT_ROUND",
                        "DRAFT_NUMBER",
                        "FROM_YEAR",
                        "TO_YEAR",
                    ],
                    "rowSet": [
                        [
                            203999,
                            "Jokic",
                            "Nikola",
                            "C",
                            "6-11",
                            "284",
                            None,
                            "Serbia",
                            2014,
                            2,
                            41,
                            "2015",
                            "2026",
                        ],
                        [
                            1643407,
                            "Dybantsa",
                            "AJ",
                            "F",
                            "6-9",
                            "210",
                            "BYU",
                            "USA",
                            2026,
                            1,
                            1,
                            "2026",
                            "2026",
                        ],
                    ],
                }
            ]
        }
    ).encode()
    rows = nec.parse_player_index(pidx)
    assert len(rows) == 1
    assert rows[0]["player_id"] == 203999
    assert rows[0]["height_in"] == 83.0
    assert "to_year" not in rows[0]

    dh = json.dumps(
        {
            "resultSets": [
                {
                    "name": "DraftHistory",
                    "headers": [
                        "PERSON_ID",
                        "PLAYER_NAME",
                        "SEASON",
                        "ROUND_NUMBER",
                        "ROUND_PICK",
                        "OVERALL_PICK",
                        "DRAFT_TYPE",
                        "TEAM_ID",
                        "TEAM_ABBREVIATION",
                        "ORGANIZATION",
                        "ORGANIZATION_TYPE",
                    ],
                    "rowSet": [
                        [
                            1643407,
                            "AJ Dybantsa",
                            "2026",
                            1,
                            1,
                            1,
                            "Draft",
                            1610612764,
                            "WAS",
                            "BYU",
                            "College/University",
                        ],
                        [
                            1642843,
                            "Cooper Flagg",
                            "2025",
                            1,
                            1,
                            1,
                            "Draft",
                            1610612742,
                            "DAL",
                            "Duke",
                            "College/University",
                        ],
                    ],
                }
            ]
        }
    ).encode()
    drows = nec.parse_draft_history(dh)
    assert len(drows) == 1
    assert drows[0]["draft_year"] == 2025
    assert drows[0]["player_id"] == 1642843


def test_shot_locations_two_level_headers_and_duplicates() -> None:
    zones = [
        "Restricted Area",
        "In The Paint (Non-RA)",
        "Mid-Range",
        "Left Corner 3",
        "Right Corner 3",
        "Above the Break 3",
        "Backcourt",
        "Corner 3",
    ]
    player_payload = json.dumps(
        {
            "resultSets": {
                "name": "ShotLocations",
                "headers": [
                    {
                        "name": "SHOT_CATEGORY",
                        "columnsToSkip": 6,
                        "columnSpan": 3,
                        "columnNames": zones,
                    },
                    {
                        "name": "columns",
                        "columnSpan": 1,
                        "columnNames": [
                            "PLAYER_ID",
                            "PLAYER_NAME",
                            "TEAM_ID",
                            "TEAM_ABBREVIATION",
                            "AGE",
                            "NICKNAME",
                            *["FGM", "FGA", "FG_PCT"] * 8,
                        ],
                    },
                ],
                "rowSet": [
                    [203999, "Nikola Jokic", 1610612743, "DEN", 30.0, "Nikola", *[10, 20, 0.5] * 8]
                ],
            }
        }
    ).encode()
    prows = nec.parse_player_shot_locations(player_payload, 2025, "regular")
    assert len(prows) == 1
    assert prows[0]["ra_fgm"] == 10 and prows[0]["c3_fg_pct"] == 0.5

    team_payload = json.dumps(
        {
            "resultSets": {
                "name": "ShotLocations",
                "headers": [
                    {
                        "name": "SHOT_CATEGORY",
                        "columnsToSkip": 2,
                        "columnSpan": 3,
                        "columnNames": zones,
                    },
                    {
                        "name": "columns",
                        "columnSpan": 1,
                        "columnNames": [
                            "TEAM_ID",
                            "TEAM_NAME",
                            *["OPP_FGM", "OPP_FGA", "OPP_FG_PCT"] * 8,
                        ],
                    },
                ],
                "rowSet": [[1610612743, "Denver Nuggets", *[100, 200, 0.5] * 8]],
            }
        }
    ).encode()
    trows = nec.parse_team_shot_locations(team_payload, 2025, "regular", "Opponent")
    assert len(trows) == 1
    assert trows[0]["measure_type"] == "opponent"
    assert trows[0]["ra_fga"] == 200


def test_ptdefend_normalizes_categories_and_rejects_missing_headers() -> None:
    raw = json.dumps(
        {
            "resultSets": [
                {
                    "name": "LeagueDashPTDefend",
                    "headers": [
                        "CLOSE_DEF_PERSON_ID",
                        "PLAYER_NAME",
                        "PLAYER_LAST_TEAM_ID",
                        "PLAYER_LAST_TEAM_ABBREVIATION",
                        "PLAYER_POSITION",
                        "AGE",
                        "GP",
                        "G",
                        "FREQ",
                        "FGM_LT_06",
                        "FGA_LT_06",
                        "LT_06_PCT",
                        "NS_LT_06_PCT",
                        "PLUSMINUS",
                    ],
                    "rowSet": [
                        [
                            201572,
                            "Brook Lopez",
                            1610612749,
                            "MIL",
                            "C",
                            37.0,
                            80,
                            80,
                            0.4,
                            210,
                            400,
                            0.525,
                            0.635,
                            -0.11,
                        ]
                    ],
                }
            ]
        }
    ).encode()
    rows = nec.parse_ptdefend(raw, 2025, "regular", "Less Than 6Ft")
    assert len(rows) == 1
    assert rows[0]["d_fga"] == 400
    assert rows[0]["pct_plusminus"] == -0.11

    split_raw = json.dumps(
        {
            "resultSets": [
                {
                    "name": "LeagueDashPTDefend",
                    "headers": [
                        "CLOSE_DEF_PERSON_ID",
                        "PLAYER_NAME",
                        "PLAYER_LAST_TEAM_ID",
                        "PLAYER_LAST_TEAM_ABBREVIATION",
                        "PLAYER_POSITION",
                        "AGE",
                        "GP",
                        "G",
                        "FREQ",
                        "D_FGM",
                        "D_FGA",
                        "D_FG_PCT",
                        "NORMAL_FG_PCT",
                        "PCT_PLUSMINUS",
                    ],
                    "rowSet": [
                        [
                            202706,
                            "Jordan Hamilton",
                            1610612745,
                            "HOU",
                            "F",
                            23.0,
                            37,
                            37,
                            1.0,
                            102,
                            222,
                            0.459,
                            0.451,
                            0.009,
                        ],
                        [
                            202706,
                            "Jordan Hamilton",
                            1610612745,
                            "HOU",
                            "F-G",
                            23.0,
                            20,
                            20,
                            1.0,
                            60,
                            124,
                            0.484,
                            0.446,
                            0.038,
                        ],
                    ],
                }
            ]
        }
    ).encode()
    srows = nec.parse_ptdefend(split_raw, 2014, "regular", "Overall")
    assert len(srows) == 1
    assert srows[0]["gp"] == 57
    assert srows[0]["d_fgm"] == 162
    assert srows[0]["d_fga"] == 346
    assert srows[0]["freq"] == pytest.approx(1.0)

    # Same-position duplicate must still be rejected even if GP/FGA differ.
    same_pos_dup = json.loads(split_raw)
    same_pos_dup["resultSets"][0]["rowSet"][1][4] = "F"
    with pytest.raises(nec.NbaEnrichError):
        nec.parse_ptdefend(json.dumps(same_pos_dup).encode(), 2014, "regular", "Overall")

    # Season bound must be enforced in parsers too (no 2027 rows).
    with pytest.raises(nec.NbaEnrichError):
        nec.parse_ptdefend(raw, 2027, "regular", "Less Than 6Ft")

    bad = json.dumps(
        {
            "resultSets": [
                {"name": "LeagueDashPTDefend", "headers": ["CLOSE_DEF_PERSON_ID"], "rowSet": []}
            ]
        }
    ).encode()
    with pytest.raises(nec.NbaEnrichError):
        nec.parse_ptdefend(bad, 2025, "regular", "Overall")


def test_offline_build_end_to_end(tmp_path: Path) -> None:
    store = tmp_path / "raw"
    out = tmp_path / "out"
    combine_raw = json.dumps(
        {
            "resultSets": [
                {
                    "name": "DraftCombineStats",
                    "headers": [
                        "SEASON",
                        "PLAYER_ID",
                        "PLAYER_NAME",
                        "POSITION",
                        "HEIGHT_WO_SHOES",
                        "WINGSPAN",
                    ],
                    "rowSet": [["2024", 1642369, "Michael Ajayi", "SF", 77.75, 84.5]],
                }
            ]
        }
    ).encode()
    ptstats_raw = json.dumps(
        {
            "resultSets": [
                {
                    "name": "LeagueDashPtStats",
                    "headers": [
                        "PLAYER_ID",
                        "PLAYER_NAME",
                        "TEAM_ID",
                        "TEAM_ABBREVIATION",
                        "GP",
                        "W",
                        "L",
                        "MIN",
                        *nec.PTSTATS_MEASURES["CatchShoot"][1],
                    ],
                    "rowSet": [
                        [
                            203999,
                            "Nikola Jokic",
                            1610612743,
                            "DEN",
                            70,
                            48,
                            22,
                            2500.0,
                            100,
                            220,
                            0.455,
                            290,
                            90,
                            210,
                            0.429,
                            0.659,
                        ]
                    ],
                }
            ]
        }
    ).encode()
    _write_fake_store(
        store,
        [
            ("combine:2025", {"family": "combine", "season_end": 2025}, combine_raw),
            (
                "ptstats:2025:regular:catchshoot",
                {
                    "family": "ptstats",
                    "season_end": 2025,
                    "season_type": "regular",
                    "pt_measure": "CatchShoot",
                },
                ptstats_raw,
            ),
        ],
    )
    manifest = nec.build(store, out)
    assert manifest["row_counts"] == {"draft_combine": 1, "pt_stats_catch_shoot": 1}
    assert pq.read_table(out / "draft_combine.parquet").num_rows == 1
    assert pq.read_table(out / "pt_stats_catch_shoot.parquet").num_rows == 1


def test_capture_refuses_without_maintainer_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BIL_MAINTAINER_CAPTURE", raising=False)
    with pytest.raises(SystemExit):
        nec.main(["capture", str(tmp_path / "store"), "--families", "bio"])


def test_build_rejects_season_end_2027_and_clutch_parser(tmp_path: Path) -> None:
    store = tmp_path / "raw2027"
    out = tmp_path / "out2027"
    clutch_raw = json.dumps(
        {
            "parameters": {"Season": "2025-26"},
            "resultSets": [
                {
                    "name": "LeagueDashPlayerClutch",
                    "headers": ["PLAYER_ID", "PLAYER_NAME", "TEAM_ID", *nec.CLUTCH_BASE_COLS],
                    "rowSet": [
                        [203999, "Nikola Jokic", 1610612743, *[1.0] * len(nec.CLUTCH_BASE_COLS)]
                    ],
                }
            ],
        }
    ).encode()
    assert len(nec.parse_player_clutch(clutch_raw, 2026, "regular", "Base")) == 1
    with pytest.raises(nec.NbaEnrichError):
        nec.parse_player_clutch(clutch_raw, 2025, "regular", "Base")  # echoed Season mismatch

    _write_fake_store(
        store,
        [
            (
                "clutch:2027:regular:base",
                {
                    "family": "clutch",
                    "season_end": 2027,
                    "season_type": "regular",
                    "measure_type": "Base",
                },
                clutch_raw,
            )
        ],
    )
    with pytest.raises(nec.NbaEnrichError):
        nec.build(store, out)
