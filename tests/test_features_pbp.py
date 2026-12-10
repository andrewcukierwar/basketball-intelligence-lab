import numpy as np
import pandas as pd

from bil.features.pbp import SHOT_INPUTS, score_shots


def test_xfg_scores_located_shots_and_leaves_unmapped_shots_missing():
    history = pd.DataFrame({key: [0.0, 1.0] * 120 for key in SHOT_INPUTS})
    history = history.assign(three=0, zone="Mid-Range", made=[1, 0] * 120)
    current = history.iloc[:2].assign(season_type="regular")
    current.loc[1, "distance"] = np.nan
    prediction, metrics = score_shots(history, current)
    assert 0 < prediction[0] < 1
    assert np.isnan(prediction[1])
    assert metrics["n"] == 1
    assert score_shots(history.iloc[:0], current)[1] == {"n": 0}
