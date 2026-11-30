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
        9: "both_located",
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
