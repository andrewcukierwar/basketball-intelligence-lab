"""October 12, 2026 rookie priors from historical first-season boxes.

Event-time reconstruction, not an archive-vintage replay: later local snapshots
supply only historical facts (including birth dates and physical measurements).
"""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

STATS = "min fgm fga fg3m fg3a ftm fta oreb dreb ast tov stl blk pf pts pfd".split()
COLLEGE = "fgm fga tpm tpa ftm fta orb drb ast tov stl blk pf rima".split()
BODY = ["height_wo_shoes", "weight", "wingspan", "standing_reach"]


def _features(root: Path, year: pd.Series, index: pd.DataFrame) -> pd.DataFrame:
    """One row per NBA ID; year is the START year of the player's debut season."""

    def read(path, columns):
        return pd.read_parquet(root / f"{path}.parquet", columns=["player_id", *columns])

    def latest(frame, date, offset=0):
        eligible = frame[date] <= frame.player_id.map(year) + offset
        return (
            frame[eligible]
            .sort_values(date)
            .drop_duplicates("player_id", keep="last")
            .set_index("player_id")
            .reindex(year.index)
        )

    new = "m15-newcomers-2027-v1"
    picks = ["draft_year", "overall_pick"]
    draft = latest(
        pd.concat(
            [
                read("nba-enrich-v2/draft_history", picks),
                read("m15-draft-2026-v1/draft_supplement", picks),
            ]
        ),
        "draft_year",
    )
    combine = latest(
        pd.concat(
            [
                read(path, ["season_end", *BODY])
                for path in ["nba-enrich-v2/draft_combine", f"{new}/combine"]
            ]
        ),
        "season_end",
        1,
    )
    listed = read(f"{new}/players", ["height_in"]).set_index("player_id")
    height = index.height_in.combine_first(listed.height_in)
    birth = read("player-age-v2-2026-11-29/player_age", ["birth_date"]).set_index("player_id")
    feb = pd.to_datetime((year + 1).astype(str) + "-02-01")
    age = (feb - pd.to_datetime(birth.birth_date.reindex(year.index))).dt.days / 365.2425

    # NCAA season ends in the spring BEFORE the NBA season starts. Avoid tiny samples.
    college = pd.concat(
        [
            read(f"{folder}/ncaa_player_season", ["ncaa_season_end", "o_poss", *COLLEGE])
            for folder in ["pre-nba-674/v4", "college-links-939-v1"]
        ]
    )
    nc = latest(college[college.o_poss >= 400], "ncaa_season_end")
    rates = nc[COLLEGE].div(nc.o_poss, axis=0) * 100
    pick = draft.overall_pick.clip(1, 61)
    x = combine[BODY].rename(columns={"height_wo_shoes": "height_in"})
    x["height_in"] = x.height_in.fillna(height.reindex(year.index))
    x["age"] = age
    x["year"] = year
    x["draft"] = np.log(61 / pick.fillna(61))
    x["first"] = pick.eq(1).astype(float)
    x["college"] = nc.o_poss.notna().astype(float)
    return x.join(rates.add_prefix("nc_")).loc[
        pick.notna() | x.height_in.notna() | nc.o_poss.notna()
    ]


def project(data: Path, boxes: pd.DataFrame, ids: np.ndarray) -> pd.DataFrame:
    """Return per-100 pseudo-boxes for requested newcomers with prospect data.

    Pass regular-season boxes (no preseason/exhibitions), keyed by season start.
    """
    root = data / "processed"
    columns = [*STATS, "poss", "age", "height_in"]
    empty = pd.DataFrame(
        columns=columns, index=pd.Index([], name="player_id", dtype=int), dtype=float
    )
    prior = boxes.loc[boxes.year.between(2003, 2025) & (boxes.poss > 0)].astype({"player_id": int})
    debut = prior.groupby("player_id").year.min()
    targets = (
        pd.Index(ids, name="player_id", dtype=int).unique().difference(debut.index, sort=False)
    )
    if targets.empty:
        return empty
    # Require a confirmed debut (not a returning veteran or left-censored 2003 row).
    index = pd.read_parquet(
        root / "nba-enrich-v2/player_index.parquet", columns=["player_id", "from_year", "height_in"]
    ).set_index("player_id")
    train = debut[(debut >= 2011) & debut.eq(index.from_year.reindex(debut.index))]
    rookie = prior[prior.year.eq(prior.player_id.map(train))]
    totals = rookie.groupby("player_id")[[*STATS, "poss"]].sum()
    totals = totals.loc[totals.poss >= 300]
    years = pd.concat([train.loc[totals.index], pd.Series(2026, index=targets)])
    features = _features(root, years, index)
    targets = targets.intersection(features.index, sort=False)
    fit = totals.index.intersection(features.index)
    if fit.empty or targets.empty:
        return empty
    # Imputation and scaling must not depend on which other prospects were requested.
    medians = features.loc[fit].median().fillna({"age": 22.0, "height_in": 78.0})
    x = features.fillna(medians).fillna(0.0)
    z = ((x - x.loc[fit].mean()) / x.loc[fit].std(ddof=0).replace(0, 1)).clip(-4, 4)
    y = totals.loc[fit, STATS].div(totals.loc[fit, "poss"], axis=0) * 100
    model = Ridge(alpha=120).fit(z.loc[fit], y, sample_weight=totals.loc[fit, "poss"] / 1000)
    out = pd.DataFrame(model.predict(z.loc[targets]), index=targets, columns=STATS).clip(lower=0)
    # Respect the shooting identities even for extrapolated prospects.
    out["fg3a"] = out.fg3a.clip(upper=out.fga)
    out["fg3m"] = out.fg3m.clip(upper=out.fg3a)
    out["fgm"] = out.fgm.clip(out.fg3m, out.fga - out.fg3a + out.fg3m)
    out["ftm"] = out.ftm.clip(upper=out.fta)
    out["pts"] = 2 * out.fgm + out.fg3m + out.ftm
    out["poss"] = 100.0
    return out.join(x[["age", "height_in"]])
