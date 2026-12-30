from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))

import m15_replica_blend as blend  # noqa: E402


def season(monkeypatch: pytest.MonkeyPatch, skill: float) -> pd.DataFrame:
    """Games of every season; the replica sees ``skill`` of what APEX and JALEN both miss."""
    rng, parts = np.random.default_rng(2), []
    for s in blend.SEASONS:
        n = 465 if s == blend.NOW else 400
        known, missed = rng.normal(0, 6, n), rng.normal(0, 3, n)
        parts.append(pd.DataFrame({
            "season": s, "gd": pd.Timestamp(f"{s - 1}-10-20") + pd.to_timedelta(np.arange(n) // 6, unit="D"),
            "o": known, "d": skill * missed, "tonight": 0.0, "court": 1, "rest": rng.integers(-1, 2, n),
            "APEX": known + 2, "JALEN": known + 2 + rng.normal(0, 0.5, n), "y": known + missed + 2 + rng.normal(0, 12, n)}))  # fmt: skip
    g = pd.concat(parts, ignore_index=True)
    g["week"] = (g.gd - pd.Timestamp("1990-01-01")).dt.days // 7
    g["game"] = np.arange(len(g))
    monkeypatch.setattr(blend, "GAMES", {"2021-24": 1200, "2026-27": 465})
    return g


def test_a_useful_member_passes_and_an_empty_one_does_not(monkeypatch: pytest.MonkeyPatch) -> None:
    g = season(monkeypatch, 1.0)
    said = blend.scored(g, blend.forecast(g))
    assert said["result"] == "passes" and said["2026-27"][blend.THIRDS]["against the half"] < 0
    assert said["2021-24"][blend.HALF]["against the half"] == 0
    empty = season(monkeypatch, 0.0)
    assert blend.scored(empty, blend.forecast(empty))["result"] != "passes"


def test_a_forecast_knows_earlier_weeks_only(monkeypatch: pytest.MonkeyPatch) -> None:
    g = season(monkeypatch, 0.5)
    before = blend.forecast(g)
    week = g.week[g.season == 2023].iloc[200]
    changed = g.assign(y=np.where(g.week >= week, -g.y, g.y))
    after = blend.forecast(changed)
    early = (g.week <= week).to_numpy()
    pd.testing.assert_frame_equal(before[early], after[early])
    assert not np.allclose(before[~early].replica, after[~early].replica)


def test_the_distance_gives_the_size_of_the_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    g = season(monkeypatch, 0.5)
    said = blend.seen(g, blend.forecast(g))["2021-24"]["replica"]
    assert said["half of the 95% interval"] == pytest.approx(1.96 * said["distance"] / np.sqrt(1200))  # fmt: skip


def test_missing_forecasts_stop_the_test(monkeypatch: pytest.MonkeyPatch) -> None:
    g = season(monkeypatch, 0.5)
    g.loc[g.season == 2023, "JALEN"] = np.where(np.arange(400) == 3, np.nan, g.JALEN[g.season == 2023])  # fmt: skip
    with pytest.raises(ValueError, match="1199 games"):
        blend.windows(g, blend.forecast(g))
