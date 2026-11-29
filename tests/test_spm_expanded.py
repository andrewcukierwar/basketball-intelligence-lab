from pathlib import Path

import pytest

from bil.models import spm_expanded


def test_unregistered_fit_refuses_before_opening_inputs(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unsupported"):
        spm_expanded.build(tmp_path, tmp_path / "fit", 2024, "sha")
    with pytest.raises(ValueError, match="unsupported"):
        spm_expanded.build(tmp_path, tmp_path / "fit", 2022, "sha", mode="skills")
