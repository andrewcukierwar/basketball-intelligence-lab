"""#456 foul-wide development study helpers: date-clustered interval and decision rule."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "xpm_foul_wide_dev.py"
spec = importlib.util.spec_from_file_location("xpm_foul_wide_dev", SCRIPT)
assert spec is not None and spec.loader is not None
study = importlib.util.module_from_spec(spec)
sys.modules["xpm_foul_wide_dev"] = study
spec.loader.exec_module(study)


def test_verdict_follows_the_pre_declared_rule() -> None:
    assert study.verdict(-0.3, -0.1).startswith("adopt")
    assert study.verdict(0.1, 0.3) == "keep foul_state"
    assert study.verdict(-0.1, 0.1).startswith("inconclusive")


def test_date_cluster_interval_brackets_the_pooled_mean_and_is_seeded() -> None:
    rng = np.random.default_rng(0)
    day = np.repeat(np.arange(200), 50)
    diff = rng.normal(-0.5, 1.0, day.size) + np.repeat(rng.normal(0, 0.2, 200), 50)
    lo, hi = study.date_cluster_ci(diff, day)
    assert lo < diff.mean() < hi < 0
    assert (lo, hi) == study.date_cluster_ci(diff, day)


def test_the_two_arms_differ_only_in_the_foul_column() -> None:
    from bil.models.xpm import rapm

    xpm, wide = rapm.ARMS["xpm"], rapm.ARMS["foul-wide"]
    assert xpm.target == wide.target and xpm.weight is None and wide.weight is None
    changed = [(a, b) for a, b in zip(xpm.controls, wide.controls, strict=True) if a != b]
    assert changed == [("foul_state", "foul_state_wide")]
