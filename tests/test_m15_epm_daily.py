import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import m15_epm_daily as run
import m15_epm_daily_inputs as inputs


def day(text: str) -> int:
    return (pd.Timestamp(text) - pd.Timestamp("1990-01-01")).days


def test_a_date_without_games_repeats_the_last_one_with_some(tmp_path: Path) -> None:
    listed = [day(d) for d in ("2025-04-13", "2025-04-14", "2025-04-15", "2025-04-17")]
    pd.DataFrame({"nba_id": 1, "day": listed}).to_parquet(tmp_path / "exports.parquet")
    data = SimpleNamespace(out=tmp_path, days=np.array([day("2025-04-13"), day("2025-04-19")]))
    # April 15 and 16 are play-in days, whose games are not in our data
    want = [day(d) for d in ("2025-04-13", "2025-04-13", "2025-04-15", "2025-04-16")]
    assert run.load_exports(data).run.tolist() == want  # type: ignore[arg-type]


def test_counts_take_the_box_scores_unit_season_by_season() -> None:
    season = np.array([2025, 2025, 2026, 2026, 2027])
    got = inputs.to_box(np.array([2.0, 4, 1, 1, 0]), np.array([1.0, 2, 2, np.nan, 3]), season)
    np.testing.assert_allclose(got, [1, 2, 1, 1, 0])


def test_the_first_round_reads_no_rating() -> None:
    for side in (run.OFFENSE, run.DEFENSE):
        first = run.names(side, 0)
        assert not {c.split("@")[0] for c in first} & set(run.RATED)
        assert run.names(side, 1) == list(side)


def test_this_season_teaches_nothing() -> None:
    assert inputs.LAST not in run.TAUGHT


def test_a_season_starts_on_opening_night() -> None:
    data = SimpleNamespace(opening=pd.Series({2026: 100, 2027: 400}))
    got = run.Data.season_of(data, np.array([100, 399, 400]))  # type: ignore[arg-type]
    assert got.tolist() == [2026, 2026, 2027]
    assert run.opening(data, 400) == 1.0  # type: ignore[arg-type]
    assert run.opening(data, 425) == 0.5  # type: ignore[arg-type]
