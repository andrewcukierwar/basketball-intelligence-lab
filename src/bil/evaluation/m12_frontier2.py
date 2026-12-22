"""Frontier 2.0 v2: blend the ten estimator-native Plus ratings before one game head (#814).

The first ensemble averaged margins that had each been through the game head, which shrank its
spread. Here the members' player ratings are blended first and the common head runs once, so
one fitted slope sets the scale. Weights come from possessions: a member earns weight by how
its ratings, fixed before a day, explain that day's points.

Every weight is refit weekly from games already finished. No BIL rating and no market input
enters. Development picks the blend; stress is report-only.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable, Sequence
from itertools import groupby
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_frontier as fr
from bil.evaluation import m12_player_scorecard as player
from bil.evaluation.m12_frontier_ensemble import walk_forward_choice
from bil.evaluation.m12_plus2 import ISSUES
from bil.evaluation.m12_plus_eval import select_variant
from bil.evaluation.sub13_baseline import DEV, STRESS, Forecast
from bil.evaluation.sub13_development import digest, metrics, subset, write
from bil.models.plus2.data import FloatArray, Possessions, load_possessions
from bil.models.plus2.solver import TableRatings, lineup_sum
from bil.models.rapm.multiseason import _git_head

CORE6 = ("epm", "xpm", "darko", "openrapm", "ei", "pulse")
MEMBERS = (*CORE6, "lebron", "bpm", "arc", "pipm")
#: families by what a served rating is made of
GROUPS = {
    "prior_plus_lineups": ("epm", "xpm", "darko", "openrapm", "ei", "pulse", "lebron", "arc"),
    "box_only": ("bpm",),
    "on_off": ("pipm",),
}
MODES = ("equal", "family_balanced", "constrained", "ridge", "stacking", "context")
FIRST_SEASON = DEV[0]
EARLY_GAMES = 20
MIN_ROWS = 20_000  # possessions before any weight leaves its starting point
MIN_GAMES = 100
SPREADS = (0.01, 0.03, 0.1, 0.3, 1.0)  # prior SD of a weight around its starting point
PSEUDO_GAMES = (10.0, 100.0, 1000.0)


# --- weights -----------------------------------------------------------------------------


def base_weights(members: Sequence[str], mode: str) -> FloatArray:
    if mode != "family_balanced":
        return np.full(len(members), 1.0 / len(members))
    present = [[m for m in g if m in members] for g in GROUPS.values()]
    present = [g for g in present if g]
    share = {m: 1.0 / (len(present) * len(g)) for g in present for m in g}
    return np.array([share[m] for m in members])


def spread_by_evidence(information: FloatArray, score: FloatArray) -> float:
    """The prior SD with the highest marginal likelihood.

    ``information`` is X'X / noise and ``score`` is X'(y - X w0) / noise.
    """
    best, value = SPREADS[0], float("-inf")
    for sd in SPREADS:
        scaled = np.eye(len(score)) + sd**2 * information
        fit = score @ np.linalg.solve(information + np.eye(len(score)) / sd**2, score)
        evidence = 0.5 * float(fit) - 0.5 * float(np.linalg.slogdet(scaled)[1])
        if evidence > value:
            best, value = sd, evidence
    return best


def posterior_weights(
    information: FloatArray, score: FloatArray, base: FloatArray, sd: float
) -> FloatArray:
    return np.asarray(
        base + np.linalg.solve(information + np.eye(len(base)) / sd**2, score), dtype=float
    )


def simplex_projection(v: FloatArray) -> FloatArray:
    """The closest nonnegative weights that sum to one."""
    u = np.sort(v)[::-1]
    gap = (np.cumsum(u) - 1.0) / np.arange(1, v.size + 1)
    return np.asarray(np.maximum(v - gap[np.flatnonzero(u > gap)[-1]], 0.0), dtype=float)


def constrained_weights(
    information: FloatArray, score: FloatArray, base: FloatArray, sd: float
) -> FloatArray:
    """The same posterior, maximized over nonnegative weights that sum to one."""
    curve = information + np.eye(len(base)) / sd**2
    step = 1.0 / float(np.linalg.eigvalsh(curve)[-1])
    w, look, momentum = base.copy(), base.copy(), 1.0
    for _ in range(20_000):
        new = simplex_projection(look - step * (curve @ (look - base) - score))
        after = (1.0 + np.sqrt(1.0 + 4.0 * momentum**2)) / 2.0
        look = new + (momentum - 1.0) / after * (new - w)
        if float(np.max(np.abs(new - w))) < 1e-10:
            return new
        w, momentum = new, after
    return w


def stacking_weights(density: FloatArray, pseudo: float) -> FloatArray:
    """Simplex weights with the highest mixture log score under a uniform Dirichlet prior.

    Damped Newton on sum(log(D w)) + a sum(log(w)) - (n + ka) sum(w), a = pseudo / k, whose
    maximum sums to one by itself. Raises unless it converges.
    """
    n, k = density.shape
    prior, total = pseudo / k, n + pseudo
    w = np.full(k, 1.0 / k)

    def value(v: FloatArray) -> float:
        return float(np.log(density @ v).sum() + prior * np.log(v).sum() - total * v.sum())

    now = value(w)
    for _ in range(200):
        ratio = density / (density @ w)[:, None]
        slope = ratio.sum(axis=0) + prior / w - total
        step = np.linalg.solve(ratio.T @ ratio + np.diag(prior / w**2), slope)
        gain = float(slope @ step)  # twice the improvement still available
        if gain < 1e-9:
            w = w + step  # one full step from here is accurate to rounding
            return np.asarray(w / w.sum())
        size = 1.0
        while np.min(w + size * step) <= 0 or value(w + size * step) < now + 0.1 * size * gain:
            size /= 2.0
            if size < 1e-12:
                raise ValueError("stacking weights did not converge")
        w = w + size * step
        now = value(w)
    raise ValueError("stacking weights did not converge")


# --- members -----------------------------------------------------------------------------


class Member:
    """One family's selected ratings, by day, on the panel's player axis and as an adapter."""

    def __init__(self, folder: Path, poss: Possessions, games: Sequence[Any]) -> None:
        import duckdb

        self.record = json.loads((folder / "results.json").read_text())
        if digest(folder / "predictions.json") != self.record["predictions_sha256"]:
            raise ValueError(f"{folder.name}: predictions digest mismatch")
        # the runner's order, which decides exact ties; saved files sort their keys
        names = ["replica", *(n for n in self.record["variants"] if n != "native_replica")]
        dev = {n: self.record["dev"][n] for n in names}
        self.name = select_variant(dev)
        if self.name != self.record["selected"] or self.name == "replica":
            raise ValueError(f"{folder.name}: no advanced variant under the development rule")
        path = folder / "ratings.parquet"
        self.ratings_sha256 = digest(path)
        columns = duckdb.execute(
            "SELECT day, player, o, d FROM read_parquet(?) ORDER BY day, player", [str(path)]
        ).fetchnumpy()
        day, ids = columns["day"].astype(np.int64), columns["player"].astype(np.int64)
        offense, defense = columns["o"].astype(float), columns["d"].astype(float)
        self.tables, self.cold, self.dense = {}, {}, {}
        starts = np.r_[0, np.flatnonzero(np.diff(day)) + 1, day.size]
        for a, b in zip(starts[:-1], starts[1:], strict=True):
            d = int(day[a])
            if ids[a] != 0:
                raise ValueError(f"{folder.name}: day {d} lacks its cold value")
            self.cold[d] = float(offense[a]), float(defense[a])
            known, o, x = ids[a + 1 : b], offense[a + 1 : b], defense[a + 1 : b]
            self.tables[d] = known, o, x
            at = np.clip(np.searchsorted(known, poss.players), 0, known.size - 1)
            hit = known[at] == poss.players
            self.dense[d] = (
                np.where(hit, o[at], self.cold[d][0]),
                np.where(hit, x[at], self.cold[d][1]),
            )
        self.adapter = TableRatings(f"{folder.name}_plus2", self.tables, self.cold)
        forecasts = json.loads((folder / "predictions.json").read_text())
        values = {
            n: np.array([forecasts[n][str(g.game_id)] for g in games], dtype=float) for n in names
        }
        #: margins if each development week had used the variant leading at the time
        self.walked, self.choices = walk_forward_choice(
            games, {n: v[:, 0] for n, v in values.items()}, {n: v[:, 1] for n, v in values.items()}
        )
        self.selected_margin = values[self.name][:, 0]


def possession_evidence(
    poss: Possessions, members: Sequence[Member], early_games: Sequence[int]
) -> tuple[list[int], FloatArray, FloatArray, float]:
    """Per day: Gram and moment of [members' lineup sums, 1] on points net of game context.

    The first axis is all games, then ``early_games`` alone. Context effects and the noise level come from seasons before the first one served.
    """
    context = np.column_stack([np.ones(poss.y.size), poss.context, poss.playoff])
    early = poss.season < FIRST_SEASON
    gamma = np.linalg.lstsq(context[early], poss.y[early], rcond=None)[0]
    gap = poss.y - context @ gamma
    noise = float(gap[early].var())
    days = sorted(members[0].dense)
    k = len(members) + 1
    gram, moment = np.zeros((2, len(days), k, k)), np.zeros((2, len(days), k))
    opening = np.isin(poss.game, np.array(early_games, dtype=np.int64))
    for i, day in enumerate(days):
        lo, hi = poss.rows(day, day + 1)
        x = np.column_stack(
            [*(lineup_sum(poss, lo, hi, *m.dense[day]) for m in members), np.ones(hi - lo)]
        )
        for part, rows in enumerate((np.ones(hi - lo, dtype=bool), opening[lo:hi])):
            gram[part, i], moment[part, i] = x[rows].T @ x[rows], x[rows].T @ gap[lo:hi][rows]
    return days, gram, moment, noise


# --- blends ------------------------------------------------------------------------------


class Blender:
    def __init__(
        self, shared: fr.Shared, games: Sequence[Any], poss: Possessions,
        members: dict[str, Member],
    ) -> None:  # fmt: skip
        self.shared, self.games, self.names = shared, games, tuple(members)
        self.signals = np.column_stack([
            fr.arm_signal(shared, m.adapter, m.adapter.model_id) for m in members.values()
        ])  # fmt: skip
        self.days, self.gram, self.moment, self.noise = possession_evidence(
            poss,
            list(members.values()),
            [int(g.game_id) for g in games if shared.gnum_map[g.game_id] <= EARLY_GAMES],
        )
        self.y = np.array([g.margin for g in games], dtype=float)
        self.known = np.array([g.known_ord for g in games])
        self.early = np.array([shared.gnum_map[g.game_id] <= EARLY_GAMES for g in games], float)
        self.member_forecasts = [fr.forecast(shared, s) for s in self.signals.T]
        self.margins = np.column_stack(
            [[f[g.game_id].margin for g in games] for f in self.member_forecasts]
        )
        self.weeks = [
            (np.array(list(rows)))
            for _, rows in groupby(
                range(len(games)), key=lambda i: (games[i].season, games[i].week_monday_ord)
            )
        ]

    def evidence(
        self, stop: int, at: Any, early: bool = False
    ) -> tuple[FloatArray, FloatArray, float]:
        """Information and raw score of member columns ``at`` from days before ``stop``.

        The league level is a free intercept and is projected out.
        """
        used, part = np.array(self.days) < stop, int(early)
        gram, moment = self.gram[part, used].sum(axis=0), self.moment[part, used].sum(axis=0)
        count = float(gram[-1, -1])
        if count == 0.0:
            return np.zeros((len(at), len(at))), np.zeros(len(at)), 0.0
        side = gram[at, -1]
        g = gram[np.ix_(at, at)] - np.outer(side, side) / count
        m = moment[at] - side * moment[-1] / count
        return g / self.noise, m / self.noise, count

    def weekly(self, names: Sequence[str], mode: str) -> tuple[FloatArray, FloatArray]:
        """Week x member weights, and the extra weight in a season's first weeks."""
        at = [self.names.index(n) for n in names]
        base = base_weights(names, mode)
        weights = np.tile(base, (len(self.weeks), 1))
        shifts = np.zeros_like(weights)
        logs = dict.fromkeys(PSEUDO_GAMES, 0.0)
        ready: dict[float, FloatArray] = {}
        for w, rows in enumerate(self.weeks):
            monday = min(self.games[i].day.toordinal() for i in rows)
            if mode == "stacking":
                train = self.known < monday
                if train.sum() < MIN_GAMES:
                    continue
                gaps = self.y[train, None] - self.margins[np.ix_(train, at)]
                sd = np.sqrt(np.mean(gaps**2, axis=0))
                density = np.exp(-0.5 * (gaps / sd) ** 2) / sd + 1e-300
                ready = {p: stacking_weights(density, p) for p in PSEUDO_GAMES}
                # the prior strength with the best score on weeks already forecast
                weights[w] = ready[max(PSEUDO_GAMES, key=lambda p: (logs[p], p))]
                new = self.y[rows, None] - self.margins[np.ix_(rows, at)]
                now = np.exp(-0.5 * (new / sd) ** 2) / sd + 1e-300
                for p in PSEUDO_GAMES:  # counted only for later weeks
                    logs[p] += float(np.log(now @ ready[p]).sum())
                continue
            if mode in ("equal", "family_balanced"):
                continue
            information, score, count = self.evidence(monday, at)
            if count < MIN_ROWS:
                continue
            gap = score - information @ base
            spread = spread_by_evidence(information, gap)
            if mode == "constrained":
                weights[w] = constrained_weights(information, gap, base, spread)
                continue
            weights[w] = posterior_weights(information, gap, base, spread)
            if mode == "context":
                info, raw, few = self.evidence(monday, at, early=True)
                if few >= MIN_ROWS:
                    left = raw - info @ weights[w]
                    spread = spread_by_evidence(info, left)
                    shifts[w] = posterior_weights(info, left, np.zeros(len(at)), spread)
        return weights, shifts

    def signal(self, names: Sequence[str], weights: FloatArray, shifts: FloatArray) -> FloatArray:
        at = [self.names.index(n) for n in names]
        out = np.empty(len(self.games))
        for w, rows in enumerate(self.weeks):
            x = self.signals[np.ix_(rows, at)]
            out[rows] = x @ weights[w] + self.early[rows] * (x @ shifts[w])
        return out

    def forecast(
        self, names: Sequence[str], mode: str
    ) -> tuple[Any, FloatArray, FloatArray, FloatArray]:
        weights, shifts = self.weekly(names, mode)
        signal = self.signal(names, weights, shifts)
        return fr.forecast(self.shared, signal), weights, shifts, signal


def blended_adapter(
    members: dict[str, Member], names: Sequence[str], weight_on: Callable[[int], FloatArray]
) -> TableRatings:
    """The ensemble as dated player ratings, for the player scorecard and #781."""
    tables, cold = {}, {}
    chosen = [members[n] for n in names]
    for day in sorted(chosen[0].tables):
        w = weight_on(day)
        ids = np.unique(np.concatenate([m.tables[day][0] for m in chosen]))
        total = np.zeros((2, ids.size))
        for m, v in zip(chosen, w, strict=True):
            known, *sides = m.tables[day]
            at = np.clip(np.searchsorted(known, ids), 0, known.size - 1)
            hit = known[at] == ids
            for k in (0, 1):
                total[k] += v * np.where(hit, sides[k][at], m.cold[day][k])
        tables[day] = ids, total[0], total[1]
        pair = [sum(v * m.cold[day][k] for m, v in zip(chosen, w, strict=True)) for k in (0, 1)]
        cold[day] = float(pair[0]), float(pair[1])
    return TableRatings("frontier2_v2", tables, cold)


def _refs(path: Path) -> dict[str, dict[int, Forecast]]:
    saved = json.loads(path.read_text())
    return {n: {int(k): Forecast(*v) for k, v in f.items()} for n, f in saved.items()}


def run(
    cache: Path, plus: Path, panel_dir: Path, data: Path, references: Path, first_ensemble: Path,
    output: Path, sets: Sequence[str],
) -> dict[str, Any]:  # fmt: skip
    started = time.monotonic()
    shared = fr.load_shared(cache, cache, cache, cache)
    games = shared.avail
    order = sorted(range(len(games)), key=lambda i: (games[i].day, games[i].game_id))
    if order != list(range(len(games))):
        raise ValueError("games are not in date order")
    poss = load_possessions(panel_dir)
    groups = {"core6": CORE6, "all10": MEMBERS}
    if "all10" not in sets:
        raise ValueError("Core6 is a comparison; the all-ten blends must be scored with it")
    names = groups["all10"]
    members = {n: Member(plus / n, poss, games) for n in names}
    blender = Blender(shared, games, poss, members)
    saved = _refs(references)
    refs = {"ten": saved["ten_common"], "v10": saved["v10"]}
    first = json.loads((first_ensemble / "results.json").read_text())["selected"]
    refs["frontier_v1"] = _refs(first_ensemble / "predictions.json")[first]
    dev_games = [g for g in games if g.season in DEV]
    stress_games = [g for g in games if g.season in STRESS]

    forecasts: dict[str, Any] = {}
    detail: dict[str, dict[str, Any]] = {}
    adapters: dict[str, Any] = {}
    for group in sets:
        for mode in MODES:
            fc, weights, shifts, signal = blender.forecast(groups[group], mode)
            key = f"{group}_{mode}"
            forecasts[key] = fc
            detail[key] = {
                "weights": weights, "shifts": shifts, "signal": signal, "names": groups[group]
            }  # fmt: skip
    dev = {
        k: {m: float(metrics(dev_games, subset(dev_games, f))[m])
            for m in ("margin_rmse", "win_log_loss")}
        for k, f in forecasts.items()
    }  # fmt: skip
    final = "all10"  # Core6 is only ever a comparison
    chosen = min((k for k in dev if k.startswith(final)), key=lambda k: dev[k]["margin_rmse"])
    picked = detail[chosen]
    mode = chosen.split("_", 1)[1]
    dev_mask = np.array([g.season in DEV for g in games])

    def rmse(fc: Any, rows: Sequence[Any]) -> float:
        return float(metrics(rows, subset(rows, fc))["margin_rmse"])

    leave_out = {}
    for name in picked["names"]:
        rest = tuple(n for n in picked["names"] if n != name)
        fc = blender.forecast(rest, mode)[0]
        leave_out[name] = {
            "dev": rmse(fc, dev_games) - dev[chosen]["margin_rmse"],
            "stress": rmse(fc, stress_games) - rmse(forecasts[chosen], stress_games),
        }
    mondays = [min(games[i].day.toordinal() for i in rows) for rows in blender.weeks]

    def weight_on(day: int) -> FloatArray:  # dated ratings leave out `context`'s game-level shift
        at = max(int(np.searchsorted(mondays, day, side="right")) - 1, 0)
        return np.asarray(picked["weights"][at])

    adapters["ensemble"] = blended_adapter(members, picked["names"], weight_on)
    adapters["equal"] = blended_adapter(
        members, picked["names"], lambda day: base_weights(picked["names"], "equal")
    )
    errors = blender.margins - blender.y[:, None]
    walked = np.column_stack([members[n].walked for n in picked["names"]])
    fixed = np.column_stack([members[n].selected_margin for n in picked["names"]])
    y = blender.y[dev_mask]
    head = {**{k: forecasts[k] for k in forecasts if k.startswith(final)}, **refs}
    against = ["ten", "v10", "frontier_v1"]
    record = {
        "issue": 814,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
        "members": {n: m.name for n, m in members.items()},
        "member_issues": {n: ISSUES[n] for n in members},
        "member_ratings_sha256": {n: m.ratings_sha256 for n, m in members.items()},
        "dev": dev,
        "selected": chosen,
        "weights": {
            k: {
                "final": dict(zip(d["names"], d["weights"][-1].round(4).tolist(), strict=True)),
                "early_season_shift": dict(
                    zip(d["names"], d["shifts"][-1].round(4).tolist(), strict=True)
                ),
                "weekly_sd": dict(
                    zip(d["names"], d["weights"].std(axis=0).round(4).tolist(), strict=True)
                ),
                "largest_early_season_shift": float(np.abs(d["shifts"]).max()),
                "largest_weekly_move": float(np.abs(np.diff(d["weights"], axis=0)).sum(1).max()),
                "weeks_with_a_negative_weight": float((d["weights"] < 0).any(axis=1).mean()),
            }
            for k, d in detail.items()
        },
        "leave_one_family_out_rmse_change": leave_out,
        "dev_cost_of_walk_forward_member_choice": {
            "equal_margin_blend_selected": float(np.sqrt(np.mean((fixed[dev_mask].mean(1) - y) ** 2))),
            "equal_margin_blend_walk_forward": float(
                np.sqrt(np.mean((walked[dev_mask].mean(1) - y) ** 2))
            ),
        },
        "error_correlation": {
            a: dict(zip(blender.names, r, strict=True))
            for a, r in zip(blender.names, np.corrcoef(errors.T).round(4).tolist(), strict=True)
        },
        "signal_correlation": {
            a: dict(zip(blender.names, r, strict=True))
            for a, r in zip(
                blender.names, np.corrcoef(blender.signals.T).round(4).tolist(), strict=True
            )
        },
        "stress": fr.scorecard(
            stress_games, head,
            [(chosen, b) for b in (*against, f"{final}_equal") if b != chosen],
        ),
        "dev_card": fr.scorecard(
            dev_games, head,
            [(chosen, b) for b in (*against, f"{final}_equal") if b != chosen],
        ),
        "players": player.score(player.build_panel(data), adapters, [("ensemble", "equal")]),
        "commit": _git_head(),
    }  # fmt: skip
    output.mkdir(parents=True)
    write(
        output / "predictions.json",
        {n: {str(k): [f.margin, f.probability] for k, f in subset(games, fc).items()}
         for n, fc in forecasts.items()},
    )  # fmt: skip
    np.savez(output / "signal.npz", game_id=np.array([g.game_id for g in games]),
             signal=picked["signal"], weights=picked["weights"], mondays=np.array(mondays),
             members=np.array(picked["names"]))  # fmt: skip
    from bil.evaluation.m12_plus2 import export_ratings

    export_ratings(output / "ratings.parquet", adapters["ensemble"],
                   sorted({(g.season, g.day) for g in games}))  # fmt: skip
    record["predictions_sha256"] = digest(output / "predictions.json")
    record["runtime_seconds"] = time.monotonic() - started
    write(output / "results.json", record)
    return record


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("cache", "plus", "panel", "data", "references", "first-ensemble", "output"):
        parser.add_argument(f"--{flag}", type=Path, required=True)
    parser.add_argument("--sets", nargs="+", choices=("core6", "all10"), default=["core6", "all10"])
    a = parser.parse_args(argv)
    r = run(a.cache, a.plus, a.panel, a.data, a.references, a.first_ensemble, a.output, a.sets)
    print(r["selected"], {k: round(v["margin_rmse"], 4) for k, v in r["dev"].items()})
    arms = r["stress"]["combined"]["arms"]
    print(
        {k: (round(v["margin_rmse"], 4), round(v["calibration_slope"], 3)) for k, v in arms.items()}
    )
    print(
        {
            k: (round(v["delta_rmse"], 4), v["ci95"])
            for k, v in r["stress"]["combined"]["paired"].items()
        }
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
