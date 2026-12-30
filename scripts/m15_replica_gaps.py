"""Where the replica's game forecasts of 2026-27 part from EPM's (#1047). Diagnosis only (ADR-0148).

    python scripts/m15_replica_gaps.py {layers,games} UPSTREAM FIDELITY TONIGHT FORECASTS EXPORTS

``layers`` compares versions of the game layer: which of tonight's changes count, beside the RAPM or
through it, with which pull, and whether the rating should weigh more in some games. ``games`` asks what
the games with the largest gaps have in common. Weights that make a forecast are fitted on our margins of
2021-24; fits to EPM's forecasts are named as such and used nowhere. Margins of 2024-26 stay unread, no
market column is read, and only aggregates are printed.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import duckdb
import m15_replica_games27 as games
import m15_replica_tonight as tonight
import numpy as np
import pandas as pd

SEASONS = (*games.FITTED, *games.SEALED, games.NOW)
EARLY = pd.Timestamp("2026-11-17")  # the first four weeks
LARGE = 3.0  # points between the two forecasts
BANDS = {"below 3%": (-1.0, 0.03), "3-60%": (0.03, 0.6), "60-90%": (0.6, 0.9), "90-97%": (0.9, 0.97), "above 97%": (0.97, 2.0)}  # fmt: skip


def fitted(x: np.ndarray, y: np.ndarray, on: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Weights on the games ``on`` and their standard errors."""
    a, b = x[on], y[on]
    w = np.linalg.lstsq(a, b, rcond=None)[0]
    left = b - a @ w
    return w, np.sqrt((left @ left) / (len(b) - a.shape[1]) * np.diag(np.linalg.inv(a.T @ a)))


def persistent(gap: np.ndarray, home: np.ndarray, away: np.ndarray) -> float:
    """Spread of the teams' own mean gaps beyond what chance gives; a home gap counts against the visitors."""
    t = pd.DataFrame({"team": np.r_[home, away], "gap": np.r_[gap, -gap]}).groupby("team").gap.agg(["mean", "var", "size"])  # fmt: skip
    return float(np.sqrt(max(0.0, t["mean"].var() - (t["var"] / t["size"]).mean())))


def repeated(gap: np.ndarray, home: np.ndarray, away: np.ndarray, day: np.ndarray, draws: int = 500) -> float:  # fmt: skip
    """How the teams' mean gaps on half of the days, drawn at random, correlate with those on the others."""
    rng, days = np.random.default_rng(1047), np.unique(day)
    said = []
    for _ in range(draws):
        on = np.isin(day, rng.permutation(days)[: len(days) // 2])
        a, b = (
            pd.Series(np.r_[gap[q], -gap[q]]).groupby(np.r_[home[q], away[q]]).mean()
            for q in (on, ~on)
        )
        said.append(a.corr(b))
    return float(np.mean(said))


def summed(t: pd.DataFrame, value: np.ndarray) -> pd.Series:
    """A value of every player by his minutes, home less away."""
    side = np.where(t.home.astype(bool), 1, -1) * t.m / 48
    return pd.Series(np.nan_to_num(value) * side, index=t.index).groupby(t.game).sum()


def parts(t: pd.DataFrame, folder: Path, fidelity: Path) -> tuple[dict[tuple[str, float], pd.Series], pd.DataFrame]:  # fmt: skip
    """Sums over players of each source's change, by (source and side, pull); pull 0 is beside the RAPM."""
    r = np.load(fidelity / "rows.npz")
    held = [dict(np.load(folder / f"through-{s}.npz")) for s in SEASONS]
    row = np.concatenate([z["row"] for z in held])
    value, rating = (np.concatenate([z[k] for z in held]) for k in ("value", "rating"))
    with np.load(folder / "shifts.npz") as z:
        plain = z["value"][np.searchsorted(z["row"], row)]
        if not np.array_equal(z["row"][np.searchsorted(z["row"], row)], row):
            raise ValueError("the two files hold other rows")
    key = pd.DataFrame({"day": r["day"][row], "player_id": r["player"][row], "spot": np.arange(len(row))})  # fmt: skip
    at = t.merge(key, on=["day", "player_id"], how="left", validate="many_to_one").spot.to_numpy()
    there, spot = np.isfinite(at), np.nan_to_num(at).astype(int)
    own = there & t.own.to_numpy()  # a change belongs to one game of a day
    for k, side in enumerate(("offense", "defense")):
        x, y, m = (v[own] for v in (plain[spot, 0, k], value[spot, list(held[0]["pulls"]).index(1), 0, k], t.m.to_numpy()))  # fmt: skip
        print(f"what the RAPM keeps of the opponent's change, {side}: {(m * x * y).sum() / (m * x * x).sum():.2f} (slope, by minutes)")  # fmt: skip
    out, rated = {}, {}
    for j, pull in enumerate((0.0, *held[0]["pulls"])):
        v = plain if j == 0 else value[:, j - 1]
        for i, name in enumerate(tonight.SOURCES):
            for k, side in enumerate("od"):
                out[f"{name} {side}", float(pull)] = summed(t, np.where(own, v[spot, i, k], 0))
        if j:
            for k, side in enumerate("od"):
                level = pd.Series(np.where(there, rating[spot, j - 1, k], np.nan), index=t.index)
                level = level.fillna(level.groupby(t.game).transform("quantile", q=0.2))
                rated[f"{side} {pull:g}"] = summed(t, level.to_numpy())
    return out, pd.DataFrame(rated)


def layers(t: pd.DataFrame, g: pd.DataFrame, upstream: Path, folder: Path, fidelity: Path) -> None:
    made, rated = parts(t, folder, fidelity)
    pulls = sorted({k[1] for k in made if k[1]})
    y, epm = g.y.to_numpy(float), g.EPM.to_numpy(float)
    old = np.asarray(g.season.isin(games.FITTED) & g.y.notna())
    said = {
        n: np.asarray(q & g.EPM.notna())
        for n, q in {"26-27": g.season == games.NOW, "first four": (g.season == games.NOW) & (g.gd < EARLY),
                     "later": (g.season == games.NOW) & (g.gd >= EARLY), "25-26": g.season == 2026, "24-25": g.season == 2025}.items()
    }  # fmt: skip
    ground = g[["court", "rest"]].to_numpy(float)

    def of(source: str, pull: float) -> np.ndarray:
        return sum(made[f"{source} {s}", pull].reindex(g.index).to_numpy() for s in "od")  # type: ignore[return-value]

    rating = {p: rated[[f"o {p:g}", f"d {p:g}"]].reindex(g.index).to_numpy() for p in pulls}
    one = rating[1.0].sum(1)
    first, *others = tonight.SOURCES
    through = one + of(first, 1.0)
    versions = {
        "no layer": one[:, None],
        "half the opponent beside the RAPM": (one + 0.5 * of(first, 0.0))[:, None],
        "the whole opponent beside it": (one + of(first, 0.0))[:, None],
        "the opponent through the RAPM": through[:, None],
        **{f"the same with {p:g} of the pull": (rating[p].sum(1) + of(first, p))[:, None] for p in pulls if p != 1},
        "half the opponent and teammates beside it": (one + 0.5 * of(first, 0.0) + 0.5 * of("teammates", 0.0))[:, None],
        "opponent and teammates through it": (through + of("teammates", 1.0))[:, None],
        "all three through it": (through + sum(of(o, 1.0) for o in others))[:, None],
        "the opponent through it, offense and defense apart": rating[1.0] + np.column_stack([made[f"{first} {s}", 1.0].reindex(g.index) for s in "od"]),
    }  # fmt: skip
    counts = duckdb.sql(f"""SELECT game_id::BIGINT game, team_id, season_end season, game_date::TIMESTAMP gd, sum(coalesce(fga, 0) + 0.44 * coalesce(fta, 0) + coalesce(tov, 0)) pace
        FROM '{upstream}/logs_2027.parquet' WHERE season_end >= 2021 GROUP BY ALL ORDER BY gd, game""").df()  # fmt: skip
    counts["usual"] = counts.groupby("team_id").pace.transform(lambda v: v.shift().ewm(halflife=20).mean())  # fmt: skip
    # The league's pace on the days before
    counts["level"] = counts.gd.map(counts.groupby("gd").pace.mean().shift().ewm(halflife=20).mean())  # fmt: skip
    counts["played"] = counts.groupby(["season", "team_id"]).cumcount()
    by = counts.groupby("game").agg(usual=("usual", "sum"), level=("level", "sum"), played=("played", "min")).reindex(g.index)  # fmt: skip
    unsure = (t.cond_min * t.p_play * (1 - t.p_play)).groupby(t.game).sum().reindex(g.index)
    moderators = {
        "faster teams": (by.usual / by.level - 1) / 0.05,
        "start of the season": np.exp(-by.played / 8),
        "uncertain minutes": (unsure - unsure.mean()) / unsure.std(),
        "size of the mismatch": pd.Series(np.abs(through), index=g.index) / 10,
        "home side stronger": pd.Series(np.sign(through), index=g.index),
    }
    values = {k: v - v.mean() for k, v in moderators.items()}
    versions |= {f"rating weighs otherwise: {k}": np.column_stack([through, through * v.fillna(0)]) for k, v in values.items()}  # fmt: skip
    rows = []
    for name, x in versions.items():
        x = np.column_stack([x, ground])
        w, _ = fitted(x, y, old)
        p = x @ w
        row: dict[str, object] = {"version": name} | {
            n: (p - epm)[q].std(ddof=1) for n, q in said.items()
        }
        q = said["first four"]
        row["early spread"] = p[q].std() / epm[q].std()
        q = said["26-27"]
        row["rmse"] = np.sqrt(((y - p)[q] ** 2).mean())
        loss = 0.0
        for s in games.FITTED:  # each fitted season from the other two
            now = old & (g.season == s).to_numpy()
            loss += ((y - x @ fitted(x, y, old & ~now)[0])[now] ** 2).sum()
        row["own 2021-24"] = np.sqrt(loss / old.sum())
        rows.append(row)
    print(pd.DataFrame(rows).round(3).to_string(index=False))
    targets = {"our margins 2021-24": (y, old), "EPM 2024-25": (epm, said["24-25"]), "EPM 2025-26": (epm, said["25-26"]), "EPM 2026-27": (epm, said["26-27"])}  # fmt: skip
    free = {
        "rating, opponent, teammates, venue and rest (all through)": (np.column_stack([one, *(of(s, 1.0) for s in tonight.SOURCES)]), 4),
        "offense, defense": (versions["the opponent through it, offense and defense apart"], 2),
        **{f"change of the weight: {k}": (np.column_stack([through * v.fillna(0), through]), 1) for k, v in values.items()},
    }  # fmt: skip
    for name, (x, n) in free.items():
        for target, (z, on) in targets.items():
            w, se = fitted(np.column_stack([x, ground]), z, on)
            print(
                f"{name}; {target}:", ", ".join(f"{a:.3f}±{b:.3f}" for a, b in zip(w[:n], se[:n], strict=True))
            )  # fmt: skip


def largest(t: pd.DataFrame, c: pd.DataFrame, g: pd.DataFrame, exports: Path, fidelity: Path) -> None:  # fmt: skip
    """What brings the games furthest from EPM closer, whether teams repeat, and who was doubtful."""
    old = np.asarray(g.season.isin(games.FITTED) & g.y.notna())
    x = np.column_stack([g.o + g.d + g.tonight, g.court, g.rest]).astype(float)
    w, _ = fitted(x, g.y.to_numpy(float), old)
    z = g[(g.season == games.NOW) & g.EPM.notna()]
    t = t[t.game.isin(z.index)].copy()
    files = {pd.Timestamp(f.stem[-10:]): pd.read_csv(f, usecols=["nba_id", "oepm", "depm"]).dropna() for f in exports.glob("live-version/*.csv")}  # fmt: skip
    full = pd.DatetimeIndex(sorted(k for k, v in files.items() if len(v) >= games.FULL))
    t["file"] = full[np.maximum(np.searchsorted(full, t.gd, side="right") - 1, 0)]
    e = pd.concat([files[k].assign(file=k) for k in full]).rename(columns={"nba_id": "player_id"})
    t = t.merge(e, on=["file", "player_id"], how="left", validate="many_to_one")
    for ours, k in (("o", "oepm"), ("d", "depm")):
        t[ours] = t[ours].fillna(t.groupby("game")[ours].transform("quantile", q=0.2))
        t[k] = t[k].fillna(t[ours] - (t[ours] - t[k]).mean())
    with np.load(fidelity / "rows.npz") as r:
        on = (r["season"] == games.NOW) & (r["base"] >= 0)
        real = pd.DataFrame({"game": r["game"][on], "player_id": r["player"][on], "real": r["m"][on]}).drop_duplicates(["game", "player_id"])  # fmt: skip
    t = t.merge(real, on=["game", "player_id"], how="left")
    team = np.unique(t.game * 2 + t.home.astype(bool), return_inverse=True)[1]
    usual = t.ahead.fillna(t.cond_min).fillna(5)

    def forecast(v: pd.DataFrame) -> pd.Series:
        q = games.games(v, c).set_index("game")
        return w[0] * (q.o + q.d + q.tonight) + w[1] * q.court + w[2] * q.rest

    ours = forecast(t)
    gap = z.EPM.reindex(ours.index) - ours
    early = z.gd.reindex(ours.index) < EARLY
    far = gap.abs() > LARGE
    print(f"games {len(gap)}, more than {LARGE:g} points apart {int(far.sum())}, their share of the squared gap {(gap[far] ** 2).sum() / (gap**2).sum():.2f}")  # fmt: skip
    print("of these by month", z.gd.reindex(ours.index)[far].dt.month.value_counts().to_dict())

    def size(v: pd.Series) -> str:
        return f"{np.sqrt((v**2).mean()):.2f}"

    swaps = {
        "as it is": t,
        "EPM's offense": t.assign(o=t.oepm),
        "EPM's defense": t.assign(d=t.depm),
        "EPM's ratings": t.assign(o=t.oepm, d=t.depm),
        "no opponent": t.assign(tonight=0.0),
        "the opponent twice": t.assign(tonight=2 * t.tonight),
        "who really played, usual minutes": t.assign(m=games.filled(((t.real > 0) * usual + 1e-9).to_numpy(), team)),
        "everyone listed plays": t.assign(m=games.filled(((t.p_play > 0.02) * usual + 1e-9).to_numpy(), team)),
    }  # fmt: skip
    for name, v in swaps.items():
        left = z.EPM.reindex(ours.index) - forecast(v)
        print(f"gap (root mean square), {name}: far {size(left[far])}, others {size(left[~far])}")
    side = t.groupby(["game", "home"]).team_id.first().unstack().reindex(ours.index)
    home, away = side[True].to_numpy(), side[False].to_numpy()
    rated = z.EPM.reindex(ours.index) - forecast(swaps["EPM's ratings"])
    day = z.gd.reindex(ours.index).to_numpy()
    print("teams' mean gaps on half of the days against the other half, r:", {k: round(repeated(v.to_numpy(), home, away, day), 2) for k, v in {"replica": gap, "with EPM's ratings": rated}.items()})  # fmt: skip
    print(f"spread of the teams' own mean gaps beyond chance: {persistent(gap.to_numpy(), home, away):.2f}; with EPM's ratings {persistent(rated.to_numpy(), home, away):.2f}")  # fmt: skip
    # What one player's place in the game is worth, against a weak player of the same game
    value = t.o + t.d
    level = value.groupby(t.game).transform("quantile", q=0.35)
    swing = w[0] * np.where(t.home.astype(bool), 1, -1) * (value - level) * t.cond_min / 48
    news = ((t.real.fillna(0) > 0) - t.p_play) * swing
    y = z.y.reindex(ours.index)
    total = pd.Series(0.0, index=ours.index)
    for name, (low, high) in BANDS.items():
        on = (t.p_play >= low) & (t.p_play < high) & (t.cond_min > 8)
        n = news.where(on, 0).groupby(t.game).sum().reindex(ours.index)
        total += n
        line = [
            f"listed at {name}: said {t.p_play[on].mean():.2f}, played {(t.real[on].fillna(0) > 0).mean():.2f}"
        ]
        for when, q in {"early": early, "later": ~early}.items():
            if (n[q] ** 2).sum() > 0:
                b, se = fitted(
                    np.column_stack([n, np.ones(len(n))]), rated.to_numpy(), q.to_numpy()
                )
                line.append(f"EPM follows what happened, {when}: {b[0]:.2f}±{se[0]:.2f}")
        print("; ".join(line))
    print("rmse:", {k: float(np.sqrt(((y - v) ** 2).mean()).round(3)) for k, v in {"replica": ours, "replica knowing who plays": ours + total, "EPM": z.EPM.reindex(ours.index), "EPM knowing who plays": z.EPM.reindex(ours.index) + total}.items()})  # fmt: skip
    print("distance to EPM:", size(gap), "knowing who plays:", size(gap - total))


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--repo-root", type=Path, default=games.ROOT)
    parser.add_argument("mode", choices=("layers", "games"))
    for name in ("upstream", "fidelity", "tonight", "forecasts", "exports"):
        parser.add_argument(name, type=Path)
    a = parser.parse_args()
    t = games.table(a.upstream, a.fidelity, games.kept(a.tonight, a.fidelity, SEASONS), SEASONS)
    c = games.about(a.upstream, a.repo_root)
    g = games.games(t, c).set_index("game")
    said = pd.read_csv(a.forecasts, usecols=["game_id", "epm_pred_home_margin_exact"]).set_index("game_id")  # fmt: skip
    g["EPM"] = said.epm_pred_home_margin_exact.reindex(g.index)
    if a.mode == "layers":
        layers(t.reset_index(drop=True), g, a.upstream, a.tonight, a.fidelity)
    else:
        largest(t, c, g, a.exports, a.fidelity)


if __name__ == "__main__":
    main()
