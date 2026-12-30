"""Groups and comparisons of the injury-report study (#1002)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import m15_injury_minutes as im  # noqa: E402


def frame(out: str, played: str, report: str | None = None) -> pd.DataFrame:
    n = len(out)
    return pd.DataFrame({
        "season": 2022, "team_id": 1, "player_id": 7,
        "game_date": pd.date_range("2022-01-01", periods=n), "game_id": range(n),
        "is_out": [c == "x" for c in out], "actual_played": [float(c == "p") for c in played],
        "report": [c == "r" for c in report or "r" * n], "reason": None,
    })  # fmt: skip


def test_absences_and_appearances_since() -> None:
    # Out four times, plays, sits, plays, plays
    streak, since, held = im.spells(frame("xxxx....", "----p-pp"))
    assert streak.tolist() == [0, 1, 2, 3, 4, 0, 0, 0]
    assert since[4:].tolist() == [0, 1, 1, 2]
    assert held.tolist() == [False] * 3 + [True] * 5
    g = im.groups(frame("xxxx....", "----p-pp"))
    assert g[4].tolist() == [False, True] + [False] * 6
    assert g[:, 3].nonzero()[0].tolist() == [5, 6]
    assert g[:, 4].nonzero()[0].tolist() == [7]


def test_a_missing_report_ends_the_count() -> None:
    streak, _, held = im.spells(frame("xxx.x.", "------", "rrr-rr"))
    assert streak.tolist() == [0, 1, 2, 3, 0, 1]
    assert not held[4:].any()


def test_nobody_out_today_is_in_a_group() -> None:
    assert not im.groups(frame("xxxx", "----")).any()


@pytest.mark.parametrize(
    ("reason", "at"),
    [("injury/illness - knee; injury management", 5), ("left hip; maintenance", 5),
     ("return to competition reconditioning", 6), ("rest", 7), ("injury/illness - wrist; sprain", None)],
)  # fmt: skip
def test_words_in_the_reason(reason: str, at: int | None) -> None:
    d = frame(".", "p")
    d["reason"] = reason
    assert im.groups(d)[0].nonzero()[0].tolist() == ([] if at is None else [at])


def test_draws_reproduce_the_mean() -> None:
    rng = np.random.default_rng(0)
    error, cell = rng.normal(size=300), rng.integers(0, 6, 300)
    member, use, who = rng.random(300) < 0.2, rng.random(300) < 0.9, rng.integers(0, 40, 300)
    times = rng.multinomial(40, np.full(40, 1 / 40))
    made = im.contrast(error, cell, member, use, np.vstack([np.ones(40), times]), who)
    assert made[0] == pytest.approx(np.nanmean(im.excess(error, cell, member, use)))
    again = np.repeat(np.arange(300), times[who])
    v = im.excess(error[again], cell[again], member[again], use[again])
    assert made[1] == pytest.approx(np.nanmean(v))


def test_holm() -> None:
    assert im.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
