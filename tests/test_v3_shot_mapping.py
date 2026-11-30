"""V3 shot mapping (#254). Synthetic fixtures only; no pinned data and no network."""

from __future__ import annotations

import csv
import io
import sys
import tarfile
from pathlib import Path

import pytest

duckdb = pytest.importorskip("duckdb")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import v3_shot_mapping_validate as validate  # noqa: E402

from bil.data import v3_shot_mapping as m  # noqa: E402
from bil.data.pilot_inputs import shot_rows  # noqa: E402

TEAM_A, TEAM_B = 1610612737, 1610612738  # synthetic pairing of real team IDs


def action(number: int, team: int = TEAM_A, x: object = 0, y: object = 0, **extra: object):
    base: dict[str, object] = {
        "actionNumber": number,
        "teamId": team,
        "xLegacy": x,
        "yLegacy": y,
        "shotDistance": 99,
        "isFieldGoal": 1,
        "gameId": "22300001",
        "actionType": "Made Shot",
        "description": "synthetic",
    }
    return base | extra


def test_distance_is_whole_feet_of_tenths() -> None:
    assert m.shot_distance(0, 0) == 0
    assert m.shot_distance(0, 99) == 9
    assert m.shot_distance(0, 100) == 10
    assert m.shot_distance(-219, 15) == 21  # hypot 219.5
    assert m.shot_distance(300, 400) == 50
    assert m.shot_distance(299, 400) == 49  # hypot 499.4 floors


def test_v3_shot_distance_field_is_ignored() -> None:
    mapped = m.map_action(action(7, x=0, y=250, shotDistance=3))
    assert mapped == ("0022300001", TEAM_A, (7, 0, 250, 25))


def test_non_shots_are_skipped() -> None:
    assert m.map_action(action(1, isFieldGoal=0)) is None
    assert m.map_action(action(2, isFieldGoal="0", actionType="Heave")) is None
    assert m.map_shots([action(1, isFieldGoal=0)]) == {}


@pytest.mark.parametrize("bad", [None, "", " ", "1.0", "true", "TRUE", 2, "yes"])
def test_malformed_field_goal_flag_raises(bad: object) -> None:
    with pytest.raises(ValueError, match="isFieldGoal"):
        m.is_shot({"isFieldGoal": bad})
    with pytest.raises(ValueError, match="isFieldGoal"):
        m.map_shots([{"gameId": "22300001"}])


@pytest.mark.parametrize("flag", [1, "1", True])
def test_field_goal_flag_forms(flag: object) -> None:
    assert m.map_action(action(1, isFieldGoal=flag)) is not None


def test_text_and_number_inputs_map_identically() -> None:
    numbers = m.map_action(action(5, x=-12, y=34))
    text = m.map_action(
        {k: str(v) for k, v in action(5, x=-12, y=34).items()} | {"gameId": "22300001"}
    )
    assert numbers == text == ("0022300001", TEAM_A, (5, -12, 34, 3))


def test_game_id_padding_matches_the_adapter() -> None:
    from bil.data.pilot_inputs import nba_game_id

    for value in ("22300001", "0022300001", "42300101"):
        assert m.game_id(value) == nba_game_id(value)
    with pytest.raises(ValueError):
        m.game_id("22300001x")
    with pytest.raises(ValueError):
        m.game_id("12345678901")


@pytest.mark.parametrize("field", ["xLegacy", "yLegacy", "actionNumber", "teamId"])
@pytest.mark.parametrize("bad", ["", None, "abc", "1.5", True])
def test_malformed_values_raise(field: str, bad: object) -> None:
    with pytest.raises(ValueError):
        m.map_action(action(1) | {field: bad})


def test_repeated_event_raises_and_blocks_sharing_a_number_are_ignored() -> None:
    block = action(10, isFieldGoal=0, actionType="")
    chart = m.map_shots([action(10, x=1, y=2), block])
    assert chart == {"0022300001": {TEAM_A: [(10, 1, 2, 0)]}}
    with pytest.raises(ValueError, match="Repeated V3 shot event 10"):
        m.map_shots([action(10), action(10, team=TEAM_B)])


def test_same_event_number_in_different_games_is_allowed() -> None:
    chart = m.map_shots([action(1), action(1, gameId="22300002")])
    assert set(chart) == {"0022300001", "0022300002"}


def test_sentinel_is_a_diagnostic_and_never_filters() -> None:
    assert m.is_sentinel(223, 2) and m.is_sentinel(-223, 2)
    assert not m.is_sentinel(219, 2) and not m.is_sentinel(223, 3)
    assert m.map_action(action(1, x=223, y=2)) == ("0022300001", TEAM_A, (1, 223, 2, 22))


def test_output_has_the_adapter_shape_and_order() -> None:
    chart = m.map_shots(
        [action(3, x=1, y=1), action(4, team=TEAM_B, x=2, y=2), action(5, x=3, y=3)]
    )
    assert chart == {"0022300001": {TEAM_A: [(3, 1, 1, 0), (5, 3, 3, 0)], TEAM_B: [(4, 2, 2, 0)]}}


# --- validation script on synthetic archives ----------------------------------------------

V3_COLUMNS = (
    "actionNumber",
    "teamId",
    "xLegacy",
    "yLegacy",
    "shotDistance",
    "isFieldGoal",
    "gameId",
    "actionType",
    "description",
)
SHOT_COLUMNS = (
    "GAME_ID",
    "GAME_EVENT_ID",
    "TEAM_ID",
    "LOC_X",
    "LOC_Y",
    "SHOT_DISTANCE",
)


def archive(path: Path, rows: list[dict[str, object]], columns: tuple[str, ...]) -> Path:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    data = buffer.getvalue().encode()
    with tarfile.open(path, "w:xz") as tar:
        info = tarfile.TarInfo(path.name.replace(".tar.xz", ".csv"))
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return path


def v3_row(number: int, x: int, y: int, team: int = TEAM_A, flag: int = 1, **extra: object):
    row: dict[str, object] = {
        "actionNumber": number,
        "teamId": team,
        "xLegacy": x,
        "yLegacy": y,
        "shotDistance": 0,
        "isFieldGoal": flag,
        "gameId": 22300001,
        "actionType": "Missed Shot",
        "description": "MISS Synthetic",
    }
    return row | extra


def shot_row(number: int, x: int, y: int, team: int = TEAM_A, game: str = "0022300001"):
    return {
        "GAME_ID": game,
        "GAME_EVENT_ID": number,
        "TEAM_ID": team,
        "LOC_X": x,
        "LOC_Y": y,
        "SHOT_DISTANCE": m.shot_distance(x, y),
    }


def test_compare_classifies_every_kind_of_difference(tmp_path: Path) -> None:
    v3 = archive(
        tmp_path / "v3.tar.xz",
        [
            v3_row(1, 10, 20),  # agrees
            v3_row(2, 223, 2),  # v3 placeholder, shotdetail located
            v3_row(3, 100, 100),  # shotdetail placeholder
            v3_row(4, 50, 60),  # both located, different
            v3_row(5, 0, 0, flag=0, actionType=""),  # shares number 6 with the next shot
            v3_row(6, 5, 5),  # v3 only
            v3_row(6, 5, 5, flag=0, actionType="", description="BLOCK"),
            v3_row(8, 223, 2),  # placeholder in both, identical
            v3_row(9, 30, 30, team=TEAM_B),  # team differs
        ],
        V3_COLUMNS,
    )
    shots = archive(
        tmp_path / "shot.tar.xz",
        [
            shot_row(1, 10, 20),
            shot_row(2, 219, 40),
            shot_row(3, 223, 2),
            shot_row(4, 55, 60),
            shot_row(7, 1, 1),  # shot only, no V3 action
            shot_row(8, 223, 2),
            shot_row(9, 30, 30),
        ],
        SHOT_COLUMNS,
    )
    report = validate.compare(v3, shots)
    assert report["matched"] == 6
    assert report["only_v3"] == 1 and report["only_shot"] == 1
    assert report["field_agreement"] == {
        "TEAM_ID": 5,
        "LOC_X": 3,
        "LOC_Y": 4,
        "SHOT_DISTANCE": 4,
        "all_fields": 2,
    }
    assert {d["game_event_id"]: d["category"] for d in report["disagreements"]} == {
        2: "v3_placeholder",
        3: "shotdetail_placeholder",
        4: "both_located",
        9: "team_id_only",
    }
    assert report["unmatched_v3"][0]["v3_actions_with_this_number"] == [
        ["Missed Shot", "1", "MISS Synthetic"],
        ["", "0", "BLOCK"],
    ]
    assert report["unmatched_shot"][0]["v3_actions_with_this_number"] == []
    assert report["placeholder_coordinates"]["identical_placeholder_in_both"] == 1
    assert report["distance_rule_exact_on_shot_rows"] == report["shot_rows"] == 7


def test_compare_is_exact_when_the_sources_agree(tmp_path: Path) -> None:
    v3 = archive(
        tmp_path / "v3.tar.xz",
        [v3_row(n, n * 7, n * 3, team=TEAM_B if n % 2 else TEAM_A) for n in range(1, 30)],
        V3_COLUMNS,
    )
    shots = archive(
        tmp_path / "shot.tar.xz",
        [shot_row(n, n * 7, n * 3, team=TEAM_B if n % 2 else TEAM_A) for n in range(1, 30)],
        SHOT_COLUMNS,
    )
    report = validate.compare(v3, shots)
    assert report["matched"] == 29
    assert report["disagreements"] == [] and report["only_v3"] == report["only_shot"] == 0
    assert report["field_disagreement"]["all_fields"] == 0
    assert report["adapter_chart_games_equal"] == report["adapter_chart_games"] == 1
    # The mapping reproduces the adapter's own structure.
    assert m.map_shots(validate.archive_rows(v3)) == {
        g: {t: sorted(r) for t, r in teams.items()} for g, teams in shot_rows(shots).items()
    }


# --- threshold, pins, run totals, determinism ------------------------------------------------


def passing_result(**changes: object) -> dict[str, object]:
    result: dict[str, object] = {
        "shot_rows": 10000,
        "v3_field_goals": 10000,
        "matched": 10000,
        "field_disagreement": {"TEAM_ID": 0, "all_fields": 0},
        "distance_rule_exact_on_shot_rows": 10000,
        "repeated_shot_keys": 0,
        "max_game_discrepancies": 0,
        "disagreements": [],
    }
    return result | changes


def test_threshold_passes_and_fails_each_condition() -> None:
    ok = validate.check_threshold(passing_result())
    assert ok["adopt_allowed"] and all(ok["conditions"].values())
    fails = {
        "1_key_coverage": {"matched": 9990},
        "2_field_agreement": {"field_disagreement": {"TEAM_ID": 0, "all_fields": 6}},
        "3_team_and_distance_rule": {"field_disagreement": {"TEAM_ID": 1, "all_fields": 0}},
        "4_no_repeated_shot_keys": {"repeated_shot_keys": 1},
        "5_no_concentrated_failure": {"max_game_discrepancies": 6},
        "6_no_unexplained_both_located_rows": {"disagreements": [{"category": "both_located"}]},
    }
    for name, change in fails.items():
        verdict = validate.check_threshold(passing_result(**change))
        assert not verdict["adopt_allowed"], name
        assert not verdict["conditions"][name], name
        assert sum(not v for v in verdict["conditions"].values()) >= 1
    # Boundaries: 0.05% disagreement and 5 per game still pass; placeholders are not both-located.
    edge = passing_result(
        field_disagreement={"TEAM_ID": 0, "all_fields": 5},
        max_game_discrepancies=5,
        disagreements=[{"category": "v3_placeholder"}],
    )
    assert validate.check_threshold(edge)["adopt_allowed"]
    assert not validate.check_threshold(passing_result(shot_rows=0))["adopt_allowed"]


def test_compare_reports_game_concentration_and_threshold(tmp_path: Path) -> None:
    v3 = archive(
        tmp_path / "v3.tar.xz",
        [v3_row(n, 10, 20) for n in range(1, 9)] + [v3_row(20, 5, 5)],
        V3_COLUMNS,
    )
    shots = archive(
        tmp_path / "shot.tar.xz",
        [shot_row(n, 10 + n, 20) for n in range(1, 9)],
        SHOT_COLUMNS,
    )
    report = validate.compare(v3, shots)
    assert report["max_game_discrepancies"] == 9  # eight disagreeing rows and one V3-only row
    assert not report["threshold"]["conditions"]["5_no_concentrated_failure"]
    assert not report["threshold"]["adopt_allowed"]


def test_pbpstats_shot_type_flips_are_recorded(tmp_path: Path) -> None:
    v3 = archive(
        tmp_path / "v3.tar.xz",
        [
            v3_row(1, 223, 2, description="MISS Synthetic 3PT Jump Shot"),
            v3_row(2, 10, 20),
            v3_row(3, 0, 405),
        ],
        V3_COLUMNS,
    )
    shots = archive(
        tmp_path / "shot.tar.xz",
        [shot_row(1, 195, 133), shot_row(2, 60, 50), shot_row(3, 0, 395)],
        SHOT_COLUMNS,
    )
    flips = {
        d["game_event_id"]: (d["pbpstats_shot_type"], d["pbpstats_heave_distance"])
        for d in validate.compare(v3, shots)["disagreements"]
    }
    assert flips[1] == (["Corner3", "Arc3"], [False, False])
    assert flips[2] == (["AtRim", "ShortMidRange"], [False, False])
    assert flips[3][1] == [True, False]  # 40.5 ft against 39.5 ft


def test_verify_pins_accepts_a_match_and_rejects_a_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pins = {}
    for name in ("nbastatsv3", "nbastatsv3_po", "shotdetail", "shotdetail_po"):
        path = tmp_path / f"{name}_2023.tar.xz"
        path.write_bytes(name.encode())
        pins[name] = (validate.pilot_sources.sha256_file(path), path.stat().st_size)
    monkeypatch.setattr(validate.pilot_sources, "_pins", lambda year, conditional: pins)
    digests = validate.verify_pins(tmp_path, 2023)
    assert set(digests) == {f"{n}_2023.tar.xz" for n in pins}
    (tmp_path / "shotdetail_2023.tar.xz").write_bytes(b"other")
    with pytest.raises(ValueError, match="does not match its pin"):
        validate.verify_pins(tmp_path, 2023)


def _two_season_root(tmp_path: Path) -> Path:
    root = tmp_path / "raw"
    for year, rows in ((2023, 3), (2024, 4)):
        folder = root / f"{year}-x"
        folder.mkdir(parents=True)
        for suffix in ("", "_po"):
            archive(
                folder / f"nbastatsv3{suffix}_{year}.tar.xz",
                [v3_row(n, n, n) for n in range(1, rows)],
                V3_COLUMNS,
            )
            archive(
                folder / f"shotdetail{suffix}_{year}.tar.xz",
                [shot_row(n, n, n + (n == 1 and suffix == "")) for n in range(1, rows)],
                SHOT_COLUMNS,
            )
    return root


def test_run_totals_and_byte_identical_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(validate, "verify_pins", lambda folder, year: {str(year): "pin"})
    root = _two_season_root(tmp_path)
    commit = {"commit": "abc", "tracked_files_modified": False}
    seasons = validate.parse_seasons(["2023=2023-x", "2024=2024-x"])
    report = validate.run(root, seasons, commit)
    assert report["code"] == commit
    assert sorted(report["seasons"]) == [
        "2023-playoffs",
        "2023-regular",
        "2024-playoffs",
        "2024-regular",
    ]
    assert report["totals"]["matched"] == 2 * 2 + 2 * 3 == 10
    assert report["totals"]["disagreeing_rows"] == 2  # event 1 in both regular seasons
    assert report["totals"]["coordinate_disagreeing_rows"] == 2
    assert report["seasons"]["2023-playoffs"]["threshold"]["conditions"]["2_field_agreement"]
    outputs = []
    for name in ("a.json", "b.json"):
        out = tmp_path / name
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "x",
                "--raw-root",
                str(root),
                "--out",
                str(out),
                "--season",
                "2023=2023-x",
                "--season",
                "2024=2024-x",
            ],
        )
        monkeypatch.setattr(validate, "code_commit", lambda: commit)
        validate.main()
        outputs.append(out.read_bytes())
    assert outputs[0] == outputs[1]


def test_parse_seasons_rejects_malformed_pairs() -> None:
    assert validate.parse_seasons(["2025=a/b"]) == {2025: "a/b"}
    for bad in ("2025", "x=dir", "2025="):
        with pytest.raises(ValueError):
            validate.parse_seasons([bad])
