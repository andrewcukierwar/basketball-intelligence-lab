"""ARC+ v2 (#813): lineup ridge around expected box value, with its worth fitted inside.

ARC's own form:

* **Expected box value (EBV)** prices every action in points against the league: shot
  selection, shot making, offensive rebounds and ball security, and the same four on defence.
  Prices come from an earlier season. No regression on plus-minus is involved.
* **One solve** finds how much a point of EBV is worth on the court for each side, and each
  player's lineup residual around that.

The variants weigh the eight channels separately, keep only blocks from defensive shot making
(the rest is mostly opponents' luck), and tune ARC's own memory lengths and penalties.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np

from bil.models.plus2.data import (
    FIRST_LABEL_SEASON,
    LAST_SEASON,
    FloatArray,
    Players,
    Possessions,
    calendar_origins,
)
from bil.models.plus2.epm import rookie_line
from bil.models.plus2.solver import (
    DecayedTotals,
    Normal,
    TableRatings,
    apply,
    lineup_sum,
    next_error,
    ridge,
)

EBV_DIR = "processed/arc_loki/action_ev"
EBV_MANIFEST_SHA256 = "51bded8596e98ffd6474b1e7edf0438facd51db0925594380d081585faff6090"
CHANNELS = ("o_shot_selection", "o_shot_conversion", "o_poss_generation", "o_poss_retention",
            "d_shot_selection", "d_shot_conversion", "d_poss_generation", "d_poss_retention")  # fmt: skip
SHOT_MAKING = CHANNELS.index("d_shot_conversion")
TUNE_SEASONS = (2018, 2019, 2020)
TUNE_DAYS = 7
SERVE_SEASONS = tuple(range(2021, LAST_SEASON + 1))
YEAR = 365.0
CHANNEL_PENALTY = 1e6  # holds each channel's worth near its side's, about 0.1 seasons of rows
MIN_EXPOSURE = 25.0
LABEL_PENALTY = 2000.0
WORKERS = 3


@dataclass(frozen=True)
class Settings:
    """ARC's frozen selections are the defaults."""

    box_years: float = 1.5
    lineup_years: float = 1.5
    pad: float = 4000.0
    offense: float = 2000.0
    defense: float = 8000.0
    channels: bool = False  # separate worth for each channel
    blocks_only: bool = False  # defensive shot making counts blocks, not opponents' accuracy
    rookies: bool = True  # new players start from a pre-NBA line, not zero


REPLICA = Settings(rookies=False)
TUNING: dict[str, tuple[float, ...]] = {
    "box_years": (0.75, 1.5, 3.0, 6.0),
    "pad": (500.0, 1000.0, 2000.0, 4000.0, 8000.0),
    "lineup_years": (0.75, 1.5, 3.0, 6.0),
    "offense": (1000.0, 2000.0, 4000.0, 8000.0, 16000.0),
    "defense": (1000.0, 2000.0, 4000.0, 8000.0, 16000.0),
}


def _start(season: int) -> int:
    return date(season, 10, 14).toordinal() if season != 2020 else date(2020, 11, 1).toordinal()


def worth_solve(
    gram: FloatArray, moment: FloatArray, people: int, value: FloatArray, penalty: FloatArray,
    worth_penalty: FloatArray, context_penalty: float = 1.0,
) -> tuple[FloatArray, FloatArray, FloatArray]:  # fmt: skip
    """Lineup residuals, context and the worth of each column of ``value``, jointly.

    A rating is ``value @ worth + residual``. ``value`` is people x columns; the first columns
    may be free (zero penalty) and later ones shrunk toward zero.
    """
    active = np.flatnonzero(np.diag(gram)[:people] >= MIN_EXPOSURE)
    keep = np.r_[active, np.arange(people, len(moment))]
    side = gram[:, :people] @ value
    k, q = keep.size, value.shape[1]
    system = np.empty((k + q, k + q))
    system[:k, :k] = gram[np.ix_(keep, keep)]
    system[:k, k:] = side[keep]
    system[k:, :k] = side[keep].T
    system[k:, k:] = value.T @ side[:people] + np.diag(worth_penalty)
    system[np.arange(k), np.arange(k)] += np.r_[
        penalty[active], np.full(k - active.size, context_penalty)
    ]
    solution = np.linalg.solve(system, np.r_[moment[keep], value.T @ moment[:people]])
    worth = solution[k:]
    theta = value @ worth
    theta[active] += solution[: active.size]
    return theta, solution[active.size : k], worth


class Pipeline:
    def __init__(self, poss: Possessions, players: Players) -> None:
        self.poss, self.players = poss, players
        self.n, self.size = poss.players.size, players.ids.size
        self.player, self.day, self.values = self._ebv(players)
        seasons = np.unique(poss.season)
        level = (poss.season[:, None] == seasons[None]).astype(float)
        self.extra = np.column_stack([np.ones(poss.y.size), poss.context, poss.playoff, level])
        self.first_season = np.full(self.size, 9999)
        np.minimum.at(self.first_season, players.box.player, players.box.season)
        self.labels = self._labels()
        served = (*TUNE_SEASONS, *SERVE_SEASONS)
        self.entries = {s: self._entry(s) for s in served}

    def _ebv(self, players: Players) -> tuple[Any, Any, FloatArray]:
        """Player-game channel totals and possessions, priced with an earlier season."""
        import duckdb

        root = players.root / EBV_DIR
        manifest = (root / "manifest.json").read_bytes()
        if hashlib.sha256(manifest).hexdigest() != EBV_MANIFEST_SHA256:
            raise ValueError("the box-value manifest changed")
        artifacts = json.loads(manifest)["artifacts"]

        def pinned(name: str) -> str:
            path: Path = root / name
            if hashlib.sha256(path.read_bytes()).hexdigest() != artifacts[name]:
                raise ValueError(f"{name} differs from its manifest")
            return str(path)

        rows: list[Any] = []
        for name in artifacts:
            if not name.startswith("player_game_ebv_asof/"):
                continue
            part = duckdb.execute(
                f"SELECT e.player_id, e.game_date, e.season, e.pricing_season, {', '.join(CHANNELS)}, "  # noqa: E501, S608
                "e.o_poss, e.d_poss, coalesce(s.blk, 0) FROM read_parquet(?) e "
                "LEFT JOIN read_parquet(?) s USING (game_id, player_id)",
                [pinned(name), pinned(name.replace("ebv_asof", "subskills"))],
            ).fetchall()
            prices = json.loads(Path(pinned(f"pricing/{part[0][3]}.json")).read_text())
            # a block is worth what the shooter loses; most blocks come at the rim or in the paint
            block = np.mean(
                [prices["p_make"][z] * (2.0 - prices["v_miss"][z]) for z in ("rim", "paint")]
            )
            rows += [(*r[:-1], r[-1] * block) for r in part]
        players.hashes["arc_action_ev_manifest"] = EBV_MANIFEST_SHA256
        kept = [r for r in rows if int(r[0]) in players.index]
        if any(r[3] >= r[2] for r in kept):
            raise ValueError("a box value uses prices from its own season")
        kept.sort(key=lambda r: (r[1], int(r[0])))
        return (
            np.array([players.index[int(r[0])] for r in kept], dtype=np.int64),
            np.array([r[1].toordinal() for r in kept], dtype=np.int64),
            np.array([[float(v) for v in r[4:]] for r in kept]),
        )

    def _labels(self) -> dict[int, tuple[FloatArray, FloatArray]]:
        """Season -> RAPM of that season alone, for the new-player line and cold value."""
        out = {}
        for season in range(FIRST_LABEL_SEASON, LAST_SEASON):
            one = Normal(
                self.poss, self.poss.y, np.ones(self.poss.y.size), self.extra, None,
                first_day=_start(season),
            )  # fmt: skip
            one.advance(_start(season + 1))
            theta, _, _ = one.solve(
                np.zeros(2 * self.n), np.full(2 * self.n, LABEL_PENALTY),
                np.full(self.extra.shape[1], 1.0),
            )  # fmt: skip
            seen = one.exposure.reshape(2, self.n).T
            label = theta.reshape(2, self.n).T
            out[season] = label - np.sum(label * seen, axis=0) / seen.sum(axis=0), seen.min(axis=1)
        return out

    def _entry(self, season: int) -> tuple[FloatArray, tuple[float, float]]:
        """New players' line for ``season`` and the level of low-minute players before it."""
        of = self.players.of_panel
        x, y, w = [], [], []
        for t in (t for t in self.labels if t < season):
            label, seen = self.labels[t]
            keep = (self.first_season[of] == t) & (seen >= 100.0)
            x.append(rookie_line(self.players, t)[of[keep]])
            y.append(label[keep])
            w.append(seen[keep])
        target, weight = np.concatenate(y), np.concatenate(w)
        line = rookie_line(self.players, season)
        entry = np.column_stack(
            [apply(ridge(np.concatenate(x), target[:, k], weight, 20.0), line) for k in (0, 1)]
        )
        label, seen = self.labels[season - 1]
        low = (seen > 50) & (seen < 1500)
        cold = label[low].T @ seen[low] / seen[low].sum()
        return entry, (float(cold[0]), float(cold[1]))

    def columns(self, total: FloatArray, s: Settings) -> FloatArray:
        """Player-side x worth columns: each side's box value, then its channels."""
        n, of = self.n, self.players.of_panel
        if s.blocks_only:
            total = total.copy()
            total[:, SHOT_MAKING] = total[:, 10]
        rate = np.empty((self.size, 8))
        for side in (0, 1):
            poss = total[:, 8 + side]
            part = slice(4 * side, 4 * side + 4)
            rate[:, part] = 100.0 * total[:, part] / (poss + s.pad)[:, None]
            rate[:, part] -= poss @ rate[:, part] / max(poss.sum(), 1.0)
        rate = rate[of]
        out = np.zeros((2 * n, 10 if s.channels else 2))
        out[:n, 0], out[n:, 1] = rate[:, :4].sum(axis=1), rate[:, 4:].sum(axis=1)
        if s.channels:
            out[:n, 2:6], out[n:, 6:] = rate[:, :4], rate[:, 4:]
        return out

    def run(
        self, s: Settings, days: Sequence[tuple[int, int]]
    ) -> dict[int, tuple[FloatArray, FloatArray, FloatArray, FloatArray]]:
        """Origin -> (offence and defence, context, worth, evidence share of new players)."""
        n, of = self.n, self.players.of_panel
        state = DecayedTotals(
            self.player, self.day, self.values, np.full(11, YEAR * s.box_years), self.size
        )
        normal = Normal(
            self.poss, self.poss.y, np.ones(self.poss.y.size), self.extra, YEAR * s.lineup_years
        )
        penalty = np.repeat([s.offense, s.defense], n)
        worth_penalty = np.r_[0.0, 0.0, np.full(8 if s.channels else 0, CHANNEL_PENALTY)]
        out = {}
        for season, day in days:
            normal.advance(day)
            total = state.advance(day)
            columns = self.columns(total, s)
            moment = normal.moment
            fixed = np.zeros(2 * n)
            if s.rookies:  # a new player's line fades as his own possessions arrive
                seen = np.minimum(total[of, 8], total[of, 9])
                new = self.first_season[of] >= season - 1
                fade = np.where(new, 500.0 / (500.0 + seen), 0.0)
                fixed = (self.entries[season][0][of] * fade[:, None]).T.ravel()
                moment = moment - normal.gram[:, : 2 * n] @ fixed
            theta, context, worth = worth_solve(
                normal.gram, moment, 2 * n, columns, penalty, worth_penalty
            )
            out[day] = (theta + fixed).reshape(2, n), context, worth, normal.exposure
        return out

    def error(self, s: Settings, days: Sequence[tuple[int, int]]) -> float:
        """Error on actual points over the seven days after each origin."""
        found, total, count = self.run(s, days), 0.0, 0
        for season in TUNE_SEASONS:
            blocks = []
            for day in (d for t, d in days if t == season):
                lo, hi = self.poss.rows(day, day + TUNE_DAYS)
                theta, context, _, _ = found[day]
                value = lineup_sum(self.poss, lo, hi, theta[0], theta[1])
                blocks.append((lo, hi, self.extra[lo:hi] @ context + value))
            part = next_error(self.poss, self.poss.y, season, blocks)
            total, count = total + part[0], count + part[1]
        return total / count

    def tune(
        self, begin: Settings, days: Sequence[tuple[int, int]], rounds: int = 2
    ) -> tuple[Settings, dict[str, float]]:
        """One setting at a time, box memory first."""
        best, score = begin, self.error(begin, days)
        log = {"begin": score}
        for _ in range(rounds):
            start = best
            for name, grid in TUNING.items():
                options = [replace(best, **{name: v}) for v in grid]  # type: ignore[arg-type]
                with ThreadPoolExecutor(WORKERS) as pool:
                    errors = list(pool.map(lambda o: self.error(o, days), options))
                log.update({f"{name}={v:g}": e for v, e in zip(grid, errors, strict=True)})
                at = int(np.argmin(errors))
                if errors[at] < score:
                    best, score = options[at], errors[at]
            if best == start:
                break
        log["best"] = score
        return best, log


def build(poss: Possessions, players: Players) -> tuple[dict[str, TableRatings], dict[str, Any]]:
    pipe = Pipeline(poss, players)
    tuning = calendar_origins(poss, TUNE_SEASONS, TUNE_DAYS)
    daily = [(s, d) for s in SERVE_SEASONS for d in np.unique(poss.day[poss.season == s]).tolist()]
    base = Settings()
    calibrated, log = pipe.tune(base, tuning)
    full, full_log = pipe.tune(replace(calibrated, channels=True, blocks_only=True), tuning, 1)
    arms = {
        "native_replica": REPLICA,
        "data_refresh": base,
        "channels": replace(base, channels=True),
        "no_shot_luck": replace(base, blocks_only=True),
        "calibrated": calibrated,
        "full": full,
    }
    with ThreadPoolExecutor(WORKERS) as pool:
        fits = dict(zip(arms, pool.map(lambda a: pipe.run(a, daily), arms.values()), strict=True))
    box, of = players.box, players.of_panel
    ratings, worth, spread = {}, {}, {}
    for name, fit in fits.items():
        table, cold, sds = {}, {}, []
        for season, day in daily:
            entry, low = pipe.entries[season]
            value = np.tile(low, (players.ids.size, 1))
            if arms[name].rookies:
                new = pipe.first_season >= season
                value[new] = entry[new]
            theta, _, _, exposure = fit[day]
            value[of] = theta.T
            listed = np.zeros(players.ids.size, dtype=bool)
            listed[box.player[(box.season >= season - 1) & (box.day < day)]] = True
            if arms[name].rookies:
                drafted = [players.index[p] for p, (y, _) in players.draft.items() if y == season]
                listed[drafted] = True
            table[day] = players.ids[listed], value[listed, 0], value[listed, 1]
            cold[day] = low
            # approximate: each player's own evidence, ignoring overlap with his lineups
            penalty = np.array([[arms[name].offense], [arms[name].defense]])
            sd = np.sqrt((13_900.0 / (penalty + exposure.reshape(2, -1))).sum(axis=0))
            sds.append(float(sd[listed[of]].mean()))
        ratings[name] = TableRatings(f"arc_native_{name}", table, cold)
        spread[name] = float(np.mean(sds))
        worth[name] = {
            str(s): fit[max(d for t, d in daily if t == s)][2].round(3).tolist()
            for s in SERVE_SEASONS
        }
    audit = {
        "tuned": {k: a.__dict__ for k, a in arms.items()},
        "tuning_error": {"calibrated": log, "full": full_log},
        "worth_of_box_value": worth,
        "mean_approximate_sd": spread,
        "input_hashes": players.hashes,
    }
    return ratings, audit
