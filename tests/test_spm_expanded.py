from pathlib import Path

import pytest

from bil.models import spm_expanded


def test_unregistered_fit_refuses_before_opening_inputs(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        spm_expanded.build(tmp_path, tmp_path / "fit", 2024, "sha")
    with pytest.raises(ValueError, match="unsupported"):
        spm_expanded.build(tmp_path, tmp_path / "fit", 2022, "sha", mode="skills")


def test_older_build_does_not_open_final_origin_reliability(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class ReachedOriginAudit(RuntimeError):
        pass

    monkeypatch.setattr(spm_expanded, "verify_protocol", lambda *_: {})
    monkeypatch.setattr(spm_expanded, "parent_index", lambda *_: (tmp_path, {}))
    monkeypatch.setattr(
        spm_expanded,
        "reliability_screen",
        lambda *_: pytest.fail("opened final-origin reliability"),
    )

    def audit(*_args: object) -> None:
        raise ReachedOriginAudit

    monkeypatch.setattr(spm_expanded, "audit_origin", audit)
    with pytest.raises(ReachedOriginAudit):
        spm_expanded.build(tmp_path, tmp_path / "earlier", 2018, "test")


def test_skills_policy_removes_both_registered_player_date_rows(monkeypatch):
    from hashlib import sha256

    from bil.features.box import Appearance

    def appearance(game: str, player: str) -> Appearance:
        return Appearance.from_record(
            {
                "game_id": game,
                "player_id": player,
                "team_id": "1",
                "opp_team_id": "2",
                "game_date": "2008-01-01",
                "min": 5,
            }
        )

    rows = [appearance("0020700001", "10"), appearance("0020700002", "10")]
    digest = sha256(b"0020700001:10\n0020700002:10\n").hexdigest()
    monkeypatch.setattr(spm_expanded, "CLOCK_COLLISION_SHA", digest)
    unaffected = appearance("0020700001", "20")
    kept, audit = spm_expanded._skills_day_view([*rows, unaffected])
    assert kept == [unaffected]
    assert audit["excluded_appearances"] == 2
    with pytest.raises(ValueError, match="unregistered"):
        spm_expanded._skills_day_view([*rows, unaffected, appearance("0020700002", "20")])
