"""Private research replica of George Berry's 2026-27 VORP.app NBA forecast (#1060).

Run prepare, fit, audit in order. Only fit and audit read ratings. The roster
fields are public id, player (for negative ids) and position, never rating source.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import unicodedata
import urllib.request

import numpy as np
import pandas as pd
from vorp_joint import COUNTS, DATA, OUT, build, demographics, prepare, skills
from vorp_rookies import _features, project

URL = "https://datawrapper.dwcdn.net/6ZpCD/1/dataset.csv"
DIGEST = "421a52e3bfeabf886cfea4c02bbb0b221b82ae84c14e276c78e544475b1bdb58"
CSV = DATA / "raw/external/vorp/6ZpCD-1.csv"
ROOT = DATA / "processed"
SIDES = ["off", "def"]
COLS = [*SIDES, "total"]


def download() -> None:
    """Only the author's explicitly downloadable home-research forecast, not the site API."""
    if not CSV.exists():
        with urllib.request.urlopen(URL, timeout=30) as response:
            payload = response.read()
        if hashlib.sha256(payload).hexdigest() != DIGEST:
            raise ValueError("public preview has changed")
        CSV.parent.mkdir(parents=True, exist_ok=True)
        with CSV.open("xb") as f:
            f.write(payload)
    if hashlib.sha256(CSV.read_bytes()).hexdigest() != DIGEST:
        raise ValueError("wrong version of public preview")


def identity(roster: pd.DataFrame, draft: pd.DataFrame) -> pd.Series:
    """Resolve publisher prospect identifiers without using rating, rank or row order."""

    def key(name: str) -> str:
        return re.sub("jr$", "", re.sub("[^a-z]", "", unicodedata.normalize("NFKD", name.lower())))

    names = draft.set_index(draft.player_name.map(key)).player_id
    if not names.index.is_unique or not roster.index.is_unique:
        raise ValueError("ambiguous identities")
    ids = roster.index.to_series()
    ids = ids.where(ids > 0, roster.Player.map(key).map(names))
    if ids.isna().any() or not ids.is_unique:
        raise ValueError("missing or duplicate NBA id")
    return ids.astype(int)


def veteran_inputs(
    b: pd.DataFrame, info: pd.DataFrame, prospects: pd.DataFrame, joint: pd.DataFrame
) -> pd.DataFrame:
    # Less weight on old boxes, but no extra offseason decay for an injured player.
    w = np.exp2(-b.groupby("player_id").cumcount(ascending=False) / 260)
    t = b[COUNTS].mul(w, axis=0).groupby(b.player_id).sum()
    s = skills(t, info, 1600)
    s["logg"] = np.log1p(w.groupby(b.player_id).sum())
    s["two_pct"] = (t.fgm - t.fg3m + 52) / (t.fga - t.fg3a + 100)
    s["ft_pct"] = (t.ftm + 15) / (t.fta + 20)
    s["ftr"] = (t.fta + 25) / (t.fga + 100)
    s["astto"] = (t.ast + 50) / (t.tov + 30)
    exp = 2026 - b.groupby("player_id").year.min()
    s["logexp"] = np.log(exp)
    s["early"] = exp.clip(upper=4)
    s["load"] = t.poss / (t.poss + 200)
    s["youth"] = (24 - s.age).clip(lower=0) ** 2
    s = s.drop(columns=["fga", "pfd", "pf", "tov", "fta", "young"])
    # College and pick information fades as NBA attempts accumulate. Missing
    # NCAA lines get the historical mean, not a zero rate on every skill.
    cold = prospects.reindex(t.index)[
        ["nc_tpa", "nc_ftm", "nc_fta", "nc_drb", "nc_ast", "draft", "first"]
    ].copy()
    cold[["draft", "first"]] = cold[["draft", "first"]].fillna(0)
    cold = ((cold - cold.mean()) / cold.std().clip(lower=1e-6)).fillna(0).clip(-3, 3)
    cold = cold.mul(500 / (500 + b.groupby("player_id").poss.sum()), axis=0)
    return s.join(cold).join(joint[["off_rapm", "def_rapm"]].loc[t.index])


def inputs(roster: pd.DataFrame) -> None:
    ids = identity(roster, pd.read_parquet(ROOT / "m15-draft-2026-v1/draft_supplement.parquet"))
    b = pd.read_parquet(OUT / "boxes.parquet")
    years = b.groupby("player_id").year.min()
    new = ids[~ids.isin(years.index)].to_numpy()
    index = pd.read_parquet(ROOT / "nba-enrich-v2/player_index.parquet").set_index("player_id")
    prospects = _features(ROOT, pd.concat([years, pd.Series(2026, index=new)]), index)
    prospects = prospects.rename(columns={"year": "debut"})
    rookie = project(DATA, b[b.game // 10_000_000 == 2], new)
    rookie = rookie.loc[prospects.draft.reindex(rookie.index) > 0].copy()
    joint = build(DATA, OUT, rookie)
    demo = demographics(DATA, b)
    demo["age"] = 2027.1 - demo.birth
    for field, code in [("guard", "G"), ("center", "C")]:
        indicator = roster.Position.eq(code).astype(float).set_axis(ids.to_numpy())
        demo[field] = indicator.reindex(demo.index).fillna(demo[field])
        rookie[field] = indicator.loc[rookie.index]
    vet = veteran_inputs(b, demo, prospects, joint)
    rook = skills(rookie[COUNTS], rookie, 0).join(
        prospects.drop(columns=["age", "height_in", "debut"])
    )
    for group, features in [("veteran", vet), ("rookie", rook)]:
        match = ids[ids.isin(features.index)]
        features.loc[match].set_axis(match.index).to_parquet(OUT / f"{group}.parquet")
    # Preserve all roster keys including uncovered players; no reference ratings used.
    joint.reindex(ids, fill_value=0).set_axis(ids.index).to_parquet(OUT / "base.parquet")


def labels() -> pd.DataFrame:
    ref = pd.read_csv(CSV, index_col="Player ID", float_precision="round_trip")
    ref = ref.rename(
        columns=dict(zip(["Offensive xPM", "Defensive xPM", "Preseason xPM"], COLS, strict=True))
    )
    if not ref.index.is_unique or not (ref.off + ref["def"]).eq(ref.total).all():
        raise ValueError("inconsistent preview")
    return ref


def calibrate(x: pd.DataFrame, target: pd.DataFrame, alpha: float) -> pd.DataFrame:
    """Shared coefficients (not player corrections). Exclude every fifth source id."""
    train = x.loc[x.index % 5 != 0]
    means = train.mean().fillna(0)
    scale = train.std(ddof=0).fillna(0).clip(lower=1e-6)
    z = ((train - means) / scale).fillna(0).to_numpy()
    y = target.loc[train.index, SIDES]
    beta = np.linalg.solve(z.T @ z + alpha * np.eye(z.shape[1]), z.T @ (y - y.mean()).to_numpy())
    result = pd.DataFrame(beta, index=x.columns, columns=SIDES)
    result["mean"] = means
    result["scale"] = scale
    result.loc["intercept"] = [*y.mean().tolist(), 0, 1]
    return result


def apply(x: pd.DataFrame, weights: pd.DataFrame) -> pd.DataFrame:
    params = weights.drop(index="intercept")
    if not x.columns.equals(params.index):
        raise ValueError("feature mismatch")
    z = ((x - params["mean"]) / params.scale).fillna(0)
    return z @ params[SIDES] + weights.loc["intercept", SIDES]


def predict() -> pd.DataFrame:
    base = pd.read_parquet(OUT / "base.parquet")
    pred = pd.DataFrame(0.0, index=base.index, columns=SIDES)
    pred["route"] = "replacement"
    for group in ("veteran", "rookie"):
        x = pd.read_parquet(OUT / f"{group}.parquet")
        if not pred.loc[x.index, "route"].eq("replacement").all():
            raise ValueError("overlapping routes")
        pred.loc[x.index, SIDES] = apply(x, pd.read_parquet(OUT / f"{group}_weights.parquet"))
        pred.loc[x.index, "route"] = group
    pred["total"] = pred.off + pred["def"]
    return pred


def score(ref: pd.DataFrame, pred: pd.DataFrame) -> dict:
    if (
        not ref.index.is_unique
        or not pred.index.is_unique
        or not ref.index.sort_values().equals(pred.index.sort_values())
    ):
        raise ValueError("expected complete one-to-one coverage")
    actual = ref[COLS].to_numpy(float)
    fitted = pred.loc[ref.index, COLS].to_numpy(float)
    if not len(actual) or not np.isfinite([actual, fitted]).all():
        raise ValueError("empty or non-finite ratings")
    error = fitted - actual
    result = {"n": len(ref), "all_exact": int((error == 0).all(axis=1).sum())}
    for i, c in enumerate(COLS):
        r = None
        if np.ptp(actual[:, i]) and np.ptp(fitted[:, i]):
            r = float(np.corrcoef(actual[:, i], fitted[:, i])[0, 1])
        result[c] = {
            "r": r,
            "rmse": float(np.mean(error[:, i] ** 2) ** 0.5),
            "max": float(abs(error[:, i]).max()),
            "exact": int((error[:, i] == 0).sum()),
            "same_2dp": int((actual[:, i].round(2) == fitted[:, i].round(2)).sum()),
        }
    return result


def require_exact(report: dict, expected: int) -> None:
    # Label-trained agreement alone cannot establish independent reproduction.
    for key in ("joint", "preview"):
        if not expected or report[key]["n"] != expected or report[key]["all_exact"] != expected:
            raise SystemExit(f"NOT EXACT ({key}): see private audit.json")


def main() -> None:
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "fit", "predict", "audit"])
    action = parser.parse_args().action
    if action == "predict":
        predict().to_parquet(OUT / "predictions.parquet")
        return
    download()
    if action == "prepare":
        prepare(DATA, OUT)
        inputs(pd.read_csv(CSV, index_col="Player ID", usecols=["Player ID", "Player", "Position"]))
        return
    ref = labels()
    if action == "fit":
        for group, alpha in [("veteran", 5), ("rookie", 5)]:
            x = pd.read_parquet(OUT / f"{group}.parquet")
            calibrate(x, ref, alpha).to_parquet(OUT / f"{group}_weights.parquet")
        return
    pred = predict()
    base = pd.read_parquet(OUT / "base.parquet")
    base["total"] = base.off + base["def"]
    report = {"sha256": DIGEST, "joint": score(ref, base), "preview": score(ref, pred)}
    for name, subset in [("all", ref), *ref.groupby("Rating source")]:
        hold = subset.index % 5 == 0
        for split, r in [("held", subset[hold]), ("development", subset[~hold])]:
            report[f"{name}_{split}"] = score(r, pred.loc[r.index]) if len(r) else {"n": 0}
            if name == "all" and len(r):
                report[f"joint_{split}"] = score(r, base.loc[r.index])
    report["routes"] = pd.crosstab(ref["Rating source"], pred.route).to_dict()
    (OUT / "audit.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(json.dumps(report["preview"], indent=2))
    require_exact(report, len(ref))


if __name__ == "__main__":
    main()
