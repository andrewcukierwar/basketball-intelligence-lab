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


def test_decomposition_splits_differing_and_final_two_minute_rows() -> None:
    """#463: the full-prediction delta is split into rows whose foul flags differ and identical
    rows, and identical rows into final_two_minutes and the rest; the parts add up."""
    diff = np.array([-4.0, -2.0, 10.0, 6.0, 1.0, -1.0])
    differ = np.array([True, True, False, False, False, False])
    late = np.array([True, False, True, True, False, False])
    out = study.decompose(diff, differ, late)
    assert out["total_sum"] == 10.0
    assert out["differing_rows"] == {"rows": 2, "sum": -6.0, "mean": -3.0, "share_of_total": -0.6}
    assert out["identical_rows"]["sum"] == 16.0 and out["identical_rows"]["share_of_total"] == 1.6
    assert out["identical_final_two_minutes"]["rows"] == 2
    assert out["identical_final_two_minutes"]["sum"] == 16.0
    assert out["identical_other"]["sum"] == 0.0
    parts = ("differing_rows", "identical_final_two_minutes", "identical_other")
    assert sum(out[k]["sum"] for k in parts) == out["total_sum"]


def test_lineup_only_summary_scores_without_the_context_head() -> None:
    """A context-head shift that only moves controls @ gamma changes the full-prediction delta
    but not the lineup-only one (#463)."""
    rng = np.random.default_rng(1)
    n = 4000
    y = rng.normal(0, 10, n)
    lineup = rng.normal(0, 3, n)
    ctx_a, ctx_b = np.zeros(n), np.where(np.arange(n) % 5 == 0, 2.0, 0.0)
    full = (y - (lineup + ctx_b)) ** 2 - (y - (lineup + ctx_a)) ** 2
    lineup_only = (y - lineup) ** 2 - (y - lineup) ** 2
    day = np.repeat(np.arange(200), 20)
    season = np.where(day < 100, 2021, 2022)
    assert study.paired_summary(full, day, season)["delta"] > 0
    out = study.paired_summary(lineup_only, day, season)
    assert out["delta"] == 0.0 and out["ci95_date"] == [0.0, 0.0]
    assert set(out["per_season"]) == {"2021", "2022"}
    assert study.rms(np.array([3.0, -4.0])) == np.sqrt(12.5)
