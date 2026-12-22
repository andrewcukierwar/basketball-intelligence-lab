"""Joint game and player simulator anchored to the calibrated heads (#795).

Whole-game event counts are drawn for many draws at once, then shared among players, so every
draw balances exactly. Design and tests: docs/research/m12-anchored-sim-protocol.md.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

STATS = ("pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pf")
PTS, REB, AST, FG3M, STL, BLK, TOV, PF = range(8)
TRIP, EXTRA = 0.44, 0.12  # box-score possession rule: 2 x .44 trip shots + .12 and-ones = 1
FOULS = 6
MIN_ACTIVE = 8
MAX_ROUNDS = 40
QUARTERS = 4
REGULAR = (20.0, 26.0)  # minutes over which a player becomes a regular
KNOTS = np.array([0.0, 3.0, 6.0, 10.0, 15.0, 20.0, 26.0, 32.0, 38.0])
TEAM_COUNTS = ("tov", "trips", "fg2a", "fg2m", "fg3a", "fg3m", "ands", "ftm_first",
               "ftm_last", "ftm_and", "oreb", "dreb_against", "dead")  # fmt: skip


class AccountingError(RuntimeError):
    """A draw broke an identity. Draws are never repaired or dropped."""


@dataclass(frozen=True)
class Constants:
    """Fitted on development seasons only."""

    pace_sd: float = 0.045
    pace_drag: float = 0.4  # a game 1% faster than expected shoots this many % worse
    revert: float = 0.15  # share of an unexpected lead given back in the next quarter
    whistle_sd: float = 0.1
    late_tie: float = 0.15
    level: float = 1.0
    play: FloatArray = field(default_factory=lambda: np.interp(KNOTS, [0, 26], [0.3, 1.0]))
    play_uncertain: FloatArray = field(default_factory=lambda: np.interp(KNOTS, [0, 32], [0.1, 1.0]))  # noqa: E501  # fmt: skip
    play_margin: FloatArray = field(default_factory=lambda: np.zeros(KNOTS.size))
    minutes_sd: FloatArray = field(default_factory=lambda: np.full(KNOTS.size, 6.0))
    minutes_margin: FloatArray = field(default_factory=lambda: np.zeros(KNOTS.size))
    rotation_sd: float = 2.0  # minutes a tight or loose rotation moves every regular
    form: FloatArray = field(default_factory=lambda: np.full(len(STATS), 0.05))

    def record(self) -> dict[str, Any]:
        return {k: v.tolist() if isinstance(v, np.ndarray) else v for k, v in vars(self).items()}

    @classmethod
    def load(cls, saved: Mapping[str, Any]) -> Constants:
        values: dict[str, Any] = {k: np.array(v) if isinstance(v, list) else float(v) for k, v in saved.items()}  # noqa: E501  # fmt: skip
        return cls(**values)

    def without_script(self) -> Constants:
        flat = np.zeros(KNOTS.size)
        return replace(self, minutes_margin=flat, play_margin=flat)


@dataclass(frozen=True)
class Side:
    """One team's pregame forecasts. ``lines`` are means given that the player plays."""

    points: float
    minutes: FloatArray
    uncertain: NDArray[np.bool_]
    lines: FloatArray  # players x STATS
    fg2_pct: FloatArray
    fg3_pct: FloatArray
    ft_pct: FloatArray
    ft_share: FloatArray  # free throws made, as a share of points that are not threes
    oreb_share: FloatArray

    def __post_init__(self) -> None:
        n = self.minutes.size
        if n < 5 or self.lines.shape != (n, len(STATS)):
            raise ValueError("a side needs at least five players and one line each")
        if (self.minutes <= 0).any() or not np.isfinite(self.lines).all() or (self.lines < 0).any():
            raise ValueError("projected minutes must be positive and lines finite")


@dataclass(frozen=True)
class Draws:
    """``team[side][name]`` is per draw; ``players[side]`` is draws x players x STATS."""

    points: IntArray  # draws x (home, away)
    overtimes: IntArray
    pace: IntArray
    team: tuple[dict[str, IntArray], dict[str, IntArray]]
    active: tuple[NDArray[np.bool_], NDArray[np.bool_]]
    minutes: tuple[FloatArray, FloatArray]
    players: tuple[IntArray, IntArray]
    scoring: tuple[dict[str, IntArray], dict[str, IntArray]]  # draws x players per made basket type


@dataclass
class _Budget:
    """Expected regulation counts and player weights that reproduce the anchors."""

    chance: FloatArray
    base: FloatArray
    weights: dict[str, FloatArray]
    rates: dict[str, float]
    expected: dict[str, float]


def _budget(side: Side, pace: float, k: Constants) -> _Budget:
    m, mu = side.minutes, side.lines
    chance = np.where(
        side.uncertain, np.interp(m, KNOTS, k.play_uncertain), np.interp(m, KNOTS, k.play)
    ).clip(0.02, 1.0)
    base = np.minimum(m / chance, 44.0)
    three = mu[:, FG3M]
    rest = np.maximum(mu[:, PTS] - 3 * three, 0.05)
    free = rest * side.ft_share
    two = (rest - free) / 2
    scale = k.level * side.points / float(chance @ (3 * three + rest))
    w = {
        "fg3m": scale * three, "fg2m": scale * two, "ftm": scale * free,
        "ast": scale * mu[:, AST], "stl": mu[:, STL], "blk": mu[:, BLK], "tov": mu[:, TOV],
        "pf": mu[:, PF], "oreb": mu[:, REB] * side.oreb_share,
        "dreb": mu[:, REB] * (1 - side.oreb_share),
    }  # fmt: skip
    for shot, pct in (("fg3m", side.fg3_pct), ("fg2m", side.fg2_pct), ("ftm", side.ft_pct)):
        w[f"{shot}_miss"] = w[shot] * (1 / np.clip(pct, 0.1, 0.98) - 1)
    e = {name: float(chance @ v) for name, v in w.items()}
    fta = e["ftm"] + e["ftm_miss"]
    trips = TRIP * fta
    shots = pace - e["tov"] - trips + e["oreb"]
    if shots <= 0:
        raise ValueError("the anchors leave no shots")
    a3, a2 = e["fg3m"] + e["fg3m_miss"], e["fg2m"] + e["fg2m_miss"]
    mix = a3 / (a3 + a2)
    ft = e["ftm"] / fta
    made = e["fg3m"] + e["fg2m"]
    e["chances"] = shots - made + (trips + EXTRA * fta) * (1 - ft)
    e["trips"], e["ands"], e["fgm"] = trips, EXTRA * fta, made
    e["miss2"] = max(shots * (1 - mix) - e["fg2m"], 1.0)
    rates = {
        "tov": e["tov"] / pace, "trip": trips / (pace - e["tov"]), "mix": mix, "ft": ft,
        "p2": e["fg2m"] / (shots * (1 - mix)), "p3": e["fg3m"] / (shots * mix),
        "and1": EXTRA * fta / made, "oreb": e["oreb"] / e["chances"],
        "assist": min(e["ast"] / made, 0.95),
    }  # fmt: skip
    bonus = EXTRA * fta * ft * (w["fg2m"] + w["fg3m"]) / made
    w["trip"] = np.maximum(w["ftm"] - bonus, 0.02 * w["ftm"])
    w["passer"] = _passers(chance * w["ast"], chance * (w["fg2m"] + w["fg3m"])) / chance
    return _Budget(chance, base, w, rates, e)


def _passers(assists: FloatArray, makes: FloatArray) -> FloatArray:
    """Weights that give each player his expected assists although he cannot assist himself."""
    want = np.maximum(assists / assists.sum(), 1e-9)
    weight = want.copy()
    for _ in range(50):
        from_scorer = makes / (weight.sum() - weight)
        given = weight * (from_scorer.sum() - from_scorer)
        weight *= want / (given / given.sum())
        weight = np.minimum(weight / weight.sum(), 0.9)
    return np.asarray(weight)


def _whole(rng: np.random.Generator, value: FloatArray) -> IntArray:
    """Round up or down at random so that the mean is kept."""
    low = np.floor(value)
    return np.asarray(low + (rng.random(value.shape) < value - low), dtype=np.int64)


def _possessions(rng: np.random.Generator, n: IntArray, p: Mapping[str, FloatArray]) -> dict[str, IntArray]:  # noqa: E501  # fmt: skip
    """Play ``n`` possessions per draw. An offensive rebound becomes another shot."""
    out = {name: np.zeros(n.size, dtype=np.int64) for name in TEAM_COUNTS}
    out["tov"] = rng.binomial(n, p["tov"])
    out["trips"] = rng.binomial(n - out["tov"], p["trip"])
    out["ftm_first"] = rng.binomial(out["trips"], p["ft"])
    out["ftm_last"] = rng.binomial(out["trips"], p["ft"])
    given_no_oreb = np.minimum(p["dreb"] / (1 - p["oreb"]), 1.0)

    def rebound(misses: IntArray) -> IntArray:
        own = rng.binomial(misses, p["oreb"])
        other = rng.binomial(misses - own, given_no_oreb)
        out["oreb"] += own
        out["dreb_against"] += other
        out["dead"] += misses - own - other
        return own

    shots = n - out["tov"] - out["trips"] + rebound(out["trips"] - out["ftm_last"])
    for _ in range(MAX_ROUNDS):
        if not shots.any():
            return out
        a3 = rng.binomial(shots, p["mix"])
        m3, m2 = rng.binomial(a3, p["p3"]), rng.binomial(shots - a3, p["p2"])
        ands = rng.binomial(m2 + m3, p["and1"])
        good = rng.binomial(ands, p["ft"])
        for name, v in (("fg3a", a3), ("fg2a", shots - a3), ("fg3m", m3), ("fg2m", m2),
                        ("ands", ands), ("ftm_and", good)):  # fmt: skip
            out[name] += v
        shots = rebound(shots - m2 - m3 + ands - good)
    raise AccountingError("a possession did not end")


def _points(t: Mapping[str, IntArray]) -> IntArray:
    return np.asarray(2 * t["fg2m"] + 3 * t["fg3m"] + t["ftm_first"] + t["ftm_last"] + t["ftm_and"])


def _capped(p: Mapping[str, FloatArray], lift: FloatArray | float = 1.0) -> dict[str, FloatArray]:
    return {**p, "p2": np.minimum(p["p2"] * lift, 0.95), "p3": np.minimum(p["p3"] * lift, 0.95)}


def _regulation(rng: np.random.Generator, n: IntArray, p: Sequence[Mapping[str, FloatArray]], edge: float, revert: float, budgets: Sequence[_Budget]) -> tuple[dict[str, IntArray], dict[str, IntArray]]:  # noqa: E501  # fmt: skip
    """Four quarters. Part of any lead beyond the expected one is given back in the next.

    Without this, independent possessions make margins far wider than real ones.
    """
    teams = tuple({name: np.zeros(n.size, dtype=np.int64) for name in TEAM_COUNTS} for _ in p)
    shot = [(3 * b.expected["fg3m"] + 2 * b.expected["fg2m"]) / QUARTERS for b in budgets]
    for q in range(QUARTERS):
        lead = _points(teams[0]) - _points(teams[1]) - edge * q / QUARTERS
        part = (n * (q + 1)) // QUARTERS - (n * q) // QUARTERS
        for i, sign in enumerate((-1.0, 1.0)):
            lift = np.maximum(1.0 + sign * revert * lead / (2 * shot[i]), 0.3)
            for name, v in _possessions(rng, part, _capped(p[i], lift)).items():
                teams[i][name] += v
    return teams[0], teams[1]


def _late_ties(rng: np.random.Generator, teams: tuple[dict[str, IntArray], ...], chance: float) -> None:  # noqa: E501  # fmt: skip
    """Sometimes turn a team's miss into the tying make when it trails by one to three."""
    gap = _points(teams[0]) - _points(teams[1])
    late = rng.random(gap.size) < chance
    for t, behind in ((teams[1], gap), (teams[0], -gap)):
        free = late & (behind == 1) & (t["trips"] > t["ftm_first"])
        t["ftm_first"] += free  # the first of two shots leaves no rebound
        for size, kind in ((2, "fg2"), (3, "fg3")):
            live = t["dreb_against"] > 0
            hit = late & (behind == size) & (t[f"{kind}a"] > t[f"{kind}m"]) & live
            t[f"{kind}m"] += hit
            t["dreb_against"] -= hit


def _share(rng: np.random.Generator, n: IntArray, weight: FloatArray) -> IntArray:
    """Split each draw's count among players in proportion to ``weight``."""
    total = weight.sum(-1, keepdims=True)
    if ((total[..., 0] <= 0) & (n > 0)).any():
        raise AccountingError("a count has nobody to go to")
    return np.asarray(rng.multinomial(n, weight / np.maximum(total, 1e-300)), dtype=np.int64)


def _among(rng: np.random.Generator, good: IntArray, bad: IntArray, drawn: IntArray) -> IntArray:
    """How many of ``drawn`` items, taken without replacement, are good."""
    return np.asarray(rng.hypergeometric(good, bad, drawn), dtype=np.int64)


def _pick(rng: np.random.Generator, items: IntArray, count: IntArray) -> IntArray:
    """Choose ``count`` of each draw's items without replacement; ``items`` is per player."""
    out = np.zeros_like(items)
    left, need = items.sum(1), count.copy()
    for i in range(items.shape[1]):
        out[:, i] = _among(rng, items[:, i], left - items[:, i], need)
        left -= items[:, i]
        need -= out[:, i]
    return out


def _rotation(rng: np.random.Generator, b: _Budget, side: Side, k: Constants, margin: FloatArray, overtimes: IntArray) -> tuple[NDArray[np.bool_], FloatArray]:  # noqa: E501  # fmt: skip
    """Who plays and for how long. Minutes fill the game exactly and nobody exceeds it."""
    size, n = margin.size, side.minutes.size
    swing = (margin - margin.mean())[:, None]
    u = rng.random((size, n))
    active = u < b.chance + np.interp(side.minutes, KNOTS, k.play_margin) * swing
    need = min(MIN_ACTIVE, n)
    short = active.sum(1) < need
    if short.any():  # too few: add the likeliest of those left out
        order = np.argsort(np.where(active[short], -1.0, u[short] / b.chance), axis=1)
        fill = active[short]
        np.put_along_axis(fill, order[:, :need], True, axis=1)
        active[short] = fill
    spread = np.interp(b.base, KNOTS, k.minutes_sd)
    x = b.base + spread * rng.standard_normal((size, n)) + np.interp(b.base, KNOTS, k.minutes_margin) * swing  # noqa: E501  # fmt: skip
    cap = (48.0 + 5.0 * overtimes)[:, None]
    x += k.rotation_sd * rng.standard_normal((size, 1)) * np.interp(b.base, REGULAR, [0.0, 1.0])
    x = np.where(active, np.clip(x, 1.0, cap), 0.0)
    for _ in range(2):
        x = np.minimum(x * (5 * cap) / x.sum(1, keepdims=True), cap)
    gap = 5 * cap - x.sum(1, keepdims=True)
    room = np.where(active, np.where(gap > 0, cap - x, x), 0.0)
    x += gap * room / np.maximum(room.sum(1, keepdims=True), 1e-9)
    return active, np.asarray(x)


def _players(rng: np.random.Generator, b: _Budget, minutes: FloatArray, t: Mapping[str, IntArray], k: Constants) -> tuple[IntArray, dict[str, IntArray]]:  # noqa: E501  # fmt: skip
    size, n = minutes.shape
    form = np.stack(
        [np.ones((size, n)) if v < 1e-6 else rng.gamma(1 / v, v, (size, n)) for v in k.form]
    )
    pace = minutes / b.base

    def split(count: IntArray, name: str, *forms: int) -> IntArray:
        weight = b.weights[name] * pace
        for f in forms:
            weight = weight * form[f]
        return _share(rng, count, weight + 1e-9 * (minutes > 0))

    fg2, fg3 = split(t["fg2m"], "fg2m", PTS), split(t["fg3m"], "fg3m", PTS, FG3M)
    # One player takes both shots of a trip, and an and-one goes to whoever made the basket.
    both = _among(rng, t["ftm_first"], t["trips"] - t["ftm_first"], t["ftm_last"])
    one = t["ftm_first"] + t["ftm_last"] - 2 * both
    fouled = b.weights["trip"] * pace * form[PTS] + 1e-9 * (minutes > 0)
    two_made, one_made = _share(rng, both, fouled), _share(rng, one, fouled)
    ands = _pick(rng, fg2 + fg3, t["ands"])
    bonus = _pick(rng, ands, t["ftm_and"])
    free = 2 * two_made + one_made + bonus
    out = np.zeros((size, n, len(STATS)), dtype=np.int64)
    out[..., PTS], out[..., FG3M] = 2 * fg2 + 3 * fg3 + free, fg3
    out[..., REB] = split(t["oreb"], "oreb", REB) + split(t["dreb"], "dreb", REB)
    for name, i in (("stl", STL), ("blk", BLK), ("tov", TOV), ("pf", PF)):
        out[..., i] = split(t[name], name, i)
    # Each assisted make goes to a teammate of the scorer, never to the scorer.
    helped = rng.binomial(fg2 + fg3, b.rates["assist"])
    passer = (b.weights["passer"] * pace * form[AST] + 1e-12 * (minutes > 0))[:, None, :]
    out[..., AST] = _share(rng, helped, passer * (1.0 - np.eye(n))).sum(1)
    t_ast = helped.sum(1)
    if (out[..., AST].sum(1) != t_ast).any():
        raise AccountingError("assists do not match assisted makes")
    fouls = out[..., PF]
    for _ in range(MAX_ROUNDS):  # nobody has more than six; the rest go to teammates
        over = np.maximum(fouls - FOULS, 0)
        if not over.any():
            return out, {"fg2": fg2, "fg3": fg3, "two": two_made, "one": one_made, "ands": ands, "bonus": bonus}  # noqa: E501  # fmt: skip
        fouls -= over
        fouls += _share(rng, over.sum(1), np.where(fouls < FOULS, minutes, 0.0))
    raise AccountingError("too many fouls for the players available")


def verify(d: Draws) -> None:
    """Every identity, on every draw."""
    size = d.points.shape[0]
    if (d.points[:, 0] == d.points[:, 1]).any():
        raise AccountingError("a game ended tied")
    length = 48.0 + 5.0 * d.overtimes
    for s in (0, 1):
        t, other, p, m = d.team[s], d.team[1 - s], d.players[s], d.minutes[s]
        fga, f = t["fg2a"] + t["fg3a"], d.scoring[s]
        fgm = t["fg2m"] + t["fg3m"]
        misses = fga - fgm + (t["trips"] - t["ftm_last"]) + (t["ands"] - t["ftm_and"])
        checks = {
            "points": _points(t) == d.points[:, s],
            "possessions": d.pace == t["tov"] + t["trips"] + fga - t["oreb"],
            "rebounds": misses == t["oreb"] + t["dreb_against"] + t["dead"],
            "defensive rebounds": t["dreb"] == other["dreb_against"],
            "makes": (t["fg2m"] <= t["fg2a"]) & (t["fg3m"] <= t["fg3a"]),
            "steals": t["stl"] <= other["tov"],
            "blocks": t["blk"] <= other["fg2a"] - other["fg2m"],
            "fouls": t["pf"] >= other["trips"] + other["ands"],
            "assists": p[..., AST].sum(1) <= fgm,
            "minutes": np.abs(m.sum(1) - 5 * length) < 1e-6,
            "longest": m.max(1) <= length + 1e-9,
            "six fouls": p[..., PF].max(1) <= FOULS,
            "bench": ~((p.sum(2) > 0) & ~d.active[s]).any(1) & ~((m > 0) & ~d.active[s]).any(1),
            "player scoring": (p[..., PTS] == 2 * f["fg2"] + 3 * f["fg3"] + 2 * f["two"] + f["one"] + f["bonus"]).all(1),  # noqa: E501
            "and-ones": ((f["ands"] <= f["fg2"] + f["fg3"]) & (f["bonus"] <= f["ands"])).all(1)
            & (f["ands"].sum(1) == t["ands"]) & (f["bonus"].sum(1) == t["ftm_and"]),
            "trips": (f["two"].sum(1) + f["one"].sum(1) <= t["trips"])
            & (2 * f["two"].sum(1) + f["one"].sum(1) == t["ftm_first"] + t["ftm_last"]),
            "player points": p[..., PTS].sum(1) == d.points[:, s],
            "player rebounds": p[..., REB].sum(1) == t["oreb"] + t["dreb"],
            **{f"player {n}": p[..., i].sum(1) == t[n]
               for n, i in (("fg3m", FG3M), ("stl", STL), ("blk", BLK), ("tov", TOV), ("pf", PF))},
        }  # fmt: skip
        for name, ok in checks.items():
            if not np.all(ok) or np.size(ok) != size:
                raise AccountingError(f"{name} do not balance")


def simulate(home: Side, away: Side, pace: float, k: Constants, draws: int, seed: Any) -> Draws:
    """Draw one game ``draws`` times. ``pace`` is possessions per 48 minutes."""
    rng = np.random.default_rng(seed)
    sides = (home, away)
    budgets = [_budget(s, pace, k) for s in sides]

    def bump(sd: float) -> FloatArray:
        return np.maximum(1.0 + sd * rng.standard_normal(draws), 0.3)

    tempo, whistle = bump(k.pace_sd), bump(k.whistle_sd)
    shooting = np.maximum(1.0 - k.pace_drag * (tempo - 1.0), 0.3)
    p: list[dict[str, FloatArray]] = []
    for i, budget in enumerate(budgets):
        r, rival = budget.rates, budgets[1 - i]
        oreb = min(r["oreb"], 0.9)
        p.append({
            "tov": np.full(draws, r["tov"]), "trip": np.minimum(r["trip"] * whistle, 0.9),
            "mix": np.full(draws, r["mix"]), "ft": np.full(draws, r["ft"]),
            "p2": r["p2"] * shooting, "p3": r["p3"] * shooting,
            "and1": np.minimum(np.full(draws, r["and1"]), 0.9), "oreb": np.full(draws, oreb),
            "dreb": np.full(draws, min(rival.expected["dreb"] / budget.expected["chances"], 1 - oreb)),
        })  # fmt: skip
    n = _whole(rng, pace * tempo)
    teams = _regulation(rng, n, p, (home.points - away.points) * k.level, k.revert, budgets)
    _late_ties(rng, teams, k.late_tie)
    overtimes = np.zeros(draws, dtype=np.int64)
    total = n.copy()
    for _ in range(MAX_ROUNDS):
        tied = np.flatnonzero(_points(teams[0]) == _points(teams[1]))
        if not tied.size:
            break
        more = _whole(rng, pace * tempo[tied] * 5 / 48)
        for t, rates in zip(teams, p, strict=True):
            extra = _possessions(rng, more, {name: v[tied] for name, v in _capped(rates).items()})
            for name, v in extra.items():
                t[name][tied] += v
        overtimes[tied] += 1
        total[tied] += more
    else:
        raise AccountingError("a game did not end")
    points = np.column_stack([_points(t) for t in teams])
    length = 1 + 5 * overtimes / 48
    for i, t in enumerate(teams):
        other, e, eo = teams[1 - i], budgets[i].expected, budgets[1 - i].expected
        t["dreb"] = other["dreb_against"]
        t["stl"] = rng.binomial(other["tov"], min(e["stl"] / eo["tov"], 0.98))
        t["blk"] = rng.binomial(other["fg2a"] - other["fg2m"], min(e["blk"] / eo["miss2"], 0.98))
        away_from_shot = max(e["pf"] - eo["trips"] - eo["ands"], 0.0)
        t["pf"] = other["trips"] + other["ands"] + rng.poisson(away_from_shot * whistle * length)
    margin = np.abs(points[:, 0] - points[:, 1]).astype(np.float64)
    turns = [_rotation(rng, b, s, k, margin, overtimes) for b, s in zip(budgets, sides, strict=True)]  # noqa: E501  # fmt: skip
    for t, turn in zip(teams, turns, strict=True):  # no more fouls than the players can commit
        t["pf"] = np.minimum(t["pf"], FOULS * turn[0].sum(1))
    lines = [_players(rng, b, turn[1], t, k) for b, turn, t in zip(budgets, turns, teams, strict=True)]  # noqa: E501  # fmt: skip
    out = Draws(
        points, overtimes, total, teams, (turns[0][0], turns[1][0]), (turns[0][1], turns[1][1]),
        (lines[0][0], lines[1][0]), (lines[0][1], lines[1][1]),
    )  # fmt: skip
    verify(out)
    return out
