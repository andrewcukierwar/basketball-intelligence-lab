"""Independent audit Checkpoint 2 (#171): leakage, late-parent, and EPM-isolation regressions."""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pytest

from bil.data.player_identity import EASTERN, AgeRecord, IdentityError, age_at_origin
from bil.features.box import Appearance
from bil.models.availability_minutes import Member, RosterEvent, RosterSnapshot, roster_at
from bil.models.skill_age_panel import panel_days
from bil.models.tracking_shrinkage_score import _verify

REPO_ROOT = Path(__file__).resolve().parents[1]


def _appearance(
    game_id: str, player_id: int, game_date: str, *, minutes: int = 24, fga: int = 8, fgm: int = 4
) -> Appearance:
    return Appearance.from_record(
        {
            "game_id": game_id,
            "player_id": player_id,
            "team_id": 1610612738,
            "opp_team_id": 1610612747,
            "game_date": game_date,
            "min": minutes,
            "fgm": fgm,
            "fga": fga,
            "fg3m": 1,
            "fg3a": 3,
        }
    )


def test_no_model_or_feature_module_imports_epm_agreement() -> None:
    """ADR-0001 / #171: published EPM must never enter training, features, or selection."""
    diagnostic_modules = {
        "epm_agreement.py",
        "epm_external_diagnostics.py",
        "epm_v2_external_diagnostic.py",
    }
    epm_names = ("epm_agreement", "epm_external_diagnostics", "epm_v2_external_diagnostic")
    offenders: list[str] = []
    for path in sorted((REPO_ROOT / "src" / "bil").rglob("*.py")):
        if path.name in diagnostic_modules:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if any(name in alias.name for name in epm_names):
                        offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if any(name in mod for name in epm_names) or any(
                    alias.name in epm_names for alias in node.names
                ):
                    offenders.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}")
    assert offenders == []


def test_skill_age_panel_future_append_and_fail_closed_ages() -> None:
    """#244: appending future games leaves earlier origins identical; bad ages fail closed."""
    prior = [_appearance("002200001", 10, "2021-01-10"), _appearance("002200002", 20, "2021-01-11")]
    day1 = _appearance("002210001", 10, "2021-10-19")
    day2 = _appearance("002210002", 20, "2021-10-21")
    future = _appearance("002210099", 99, "2021-11-20", minutes=48, fga=50, fgm=50)

    ages = {
        10: AgeRecord(
            10,
            "verified",
            date(1998, 5, 1),
            datetime(2021, 10, 1, tzinfo=EASTERN),
            (2020,),
            ("a" * 64,),
        ),
        20: AgeRecord(
            20,
            "conflict",
            None,
            datetime(2021, 10, 1, tzinfo=EASTERN),
            (2020,),
            ("b" * 64,),
        ),
    }
    base_logs = {2018: [], 2019: [], 2020: prior, 2021: [day1, day2]}
    extended_logs = {2018: [], 2019: [], 2020: prior, 2021: [day1, day2, future]}

    base_days = list(panel_days(2021, base_logs, ages))
    ext_days = list(panel_days(2021, extended_logs, ages))

    assert len(base_days) == 2
    assert len(ext_days) == 3
    for before, after in zip(base_days, ext_days[:2], strict=True):
        assert before.day == after.day
        assert before.players == after.players == (10, 20)
        assert before.appearances == after.appearances
        assert before.first_observed_in_current_season == after.first_observed_in_current_season
        assert before.status == after.status == ("verified", "conflict")
        assert np.isnan(before.age[1]) and np.isnan(after.age[1])
        assert before.age[0] == pytest.approx(after.age[0])
        np.testing.assert_array_equal(before.totals, after.totals)
        np.testing.assert_array_equal(before.latest, after.latest)


def test_skill_age_panel_rejects_prior_season_date_at_or_after_current_opening() -> None:
    """#244: late prior-season rows at or after current-season opening must fail closed."""
    late_prior = _appearance("002200999", 10, "2021-10-19")
    opening = _appearance("002210001", 10, "2021-10-19")
    logs = {2018: [], 2019: [], 2020: [late_prior], 2021: [opening]}
    with pytest.raises(ValueError, match="prior-season opportunities must precede"):
        list(panel_days(2021, logs, {}))


def test_age_at_origin_strict_refuses_late_parent_and_naive_origin() -> None:
    """#217/#244: strict mode refuses known_at > origin and naive timestamps."""
    origin = datetime(2025, 11, 1, 0, 0, tzinfo=EASTERN)
    ages = {
        1: AgeRecord(
            1,
            "verified",
            date(2000, 1, 1),
            datetime(2025, 11, 2, 0, 0, tzinfo=EASTERN),
            (2025,),
            ("a" * 64,),
        )
    }
    with pytest.raises(IdentityError, match="not yet known"):
        age_at_origin(ages, 1, origin, strict=True)
    with pytest.raises(IdentityError, match="timezone"):
        age_at_origin(ages, 1, datetime(2025, 11, 1, 0, 0), strict=False)


def test_roster_at_ignores_future_roster_events() -> None:
    """#170/#256: events effective or available after origin cannot alter an earlier RosterAt."""
    origin = datetime(2026, 11, 15, 18, 0, tzinfo=UTC)
    snap = RosterSnapshot(
        effective_at=datetime(2026, 11, 1, 12, 0, tzinfo=UTC),
        available_at=datetime(2026, 11, 1, 12, 0, tzinfo=UTC),
        sha256="a" * 64,
        complete_teams=frozenset({"1610612738", "1610612747"}),
        members=(Member(player_id=101, team_id="1610612738", report_name="Smith, John"),),
    )
    future_trade = RosterEvent(
        player_id=101,
        destination="1610612747",
        report_name="Smith, John",
        effective_at=datetime(2026, 11, 16, 0, 0, tzinfo=UTC),
        available_at=datetime(2026, 11, 16, 0, 0, tzinfo=UTC),
        sha256="b" * 64,
    )
    late_available = RosterEvent(
        player_id=101,
        destination="1610612747",
        report_name="Smith, John",
        effective_at=datetime(2026, 11, 14, 0, 0, tzinfo=UTC),
        available_at=datetime(2026, 11, 16, 0, 0, tzinfo=UTC),
        sha256="c" * 64,
    )
    base = roster_at(snap, (), origin)
    with_future = roster_at(snap, (future_trade, late_available), origin)
    assert base.members == with_future.members
    assert base.members[101].team_id == "1610612738"


def test_tracking_shrinkage_verify_refuses_late_cutoff_and_missing_folds(tmp_path: Path) -> None:
    """#250: tracking scorer verification refuses missing folds and cutoff > opening."""
    calendar = {
        2019: (date(2019, 10, 22), date(2020, 10, 11)),
        2020: (date(2020, 12, 22), date(2021, 7, 20)),
        2021: (date(2021, 10, 19), date(2022, 6, 16)),
        2022: (date(2022, 10, 18), date(2023, 6, 12)),
    }
    with pytest.raises(ValueError, match="four registered folds"):
        _verify(tmp_path, tmp_path, {"folds": {"2019": {}}}, tmp_path, calendar)

    bad_cutoff_index = {
        "folds": {
            "2019": {"opening": "2019-10-22", "cutoff": "2019-10-23"},
            "2020": {"opening": "2020-12-22", "cutoff": "2020-10-12"},
            "2021": {"opening": "2021-10-19", "cutoff": "2021-07-21"},
            "2022": {"opening": "2022-10-18", "cutoff": "2022-06-17"},
        }
    }
    with pytest.raises(ValueError, match="cutoff differs"):
        _verify(tmp_path, tmp_path, bad_cutoff_index, tmp_path, calendar)
