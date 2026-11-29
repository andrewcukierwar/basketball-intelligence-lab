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
