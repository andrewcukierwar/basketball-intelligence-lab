"""Play out the rest of an NBA season many times: games, play-in, bracket and draft lottery (#801).

A team's strength is its players' ratings weighted by the minutes they are expected to play. Three
things make one simulated season differ from another: which players miss which weeks, how far the
team's true level is from the estimate (a start error and a weekly drift), and the luck of each
game. ``bil.evaluation.m13_season`` fits ``Settings`` on past seasons and scores the result.

**Original** composition of the project's own ratings, minutes and availability; **Experimental**.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.special import ndtr  # type: ignore[import-untyped]

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

#: conference (0 East, 1 West) and division of each team id's last two digits, 37 to 66
EAST = {"Atlantic": (38, 51, 52, 55, 61), "Central": (39, 41, 49, 54, 65), "Southeast": (37, 48, 53, 64, 66)}  # noqa: E501  # fmt: skip
WEST = {"Northwest": (43, 50, 57, 60, 62), "Pacific": (44, 46, 47, 56, 58), "Southwest": (40, 42, 45, 59, 63)}  # noqa: E501  # fmt: skip
FIRST_TEAM = 1610612737
TEAMS = tuple(range(FIRST_TEAM, FIRST_TEAM + 30))
DIVISIONS = {**EAST, **WEST}
DIVISION = np.array(
    [next(i for i, d in enumerate(DIVISIONS.values()) if t % 100 in d) for t in TEAMS]
)
CONFERENCE = DIVISION // 3
SERIES_HOME = np.array([1, 1, 0, 0, 1, 0, 1], dtype=bool)  # games the better seed hosts
ROUNDS = 4
PLAYOFF_WEEKS = 2 * ROUNDS + 1  # the play-in week, then two weeks a round
TEAM_MINUTES, MOST = 240.0, 44.0
STRETCH = 1.12  # regulars' minutes grow by at most this when others are out
SPARE = -1.5  # rating per 100 of whoever fills the rest
#: balls in the 2027 to 2029 lotteries: three worst records, the other teams outside the play-in,
#: ninth and tenth seeds, losers of the games between the seventh and eighth seeds
BALLS = (2, 3, 2, 1)
FLOOR = 12  # the three worst cannot pick later than this


@dataclass(frozen=True)
class Settings:
    """Fitted by ``bil.evaluation.m13_season``."""

    scale: float  # points of margin per point of strength
    home: float
    tired: float  # points lost on the second night in a row
    game: float  # standard deviation of one game's margin
    start: float  # of a team's level around the estimate
    drift: float  # of its change from one week to the next
    streaky: float  # Beta size of a player's long-run share of games around its forecast
    lasting: float  # how much of this week's state, in or out, carries over to the next week
    power: float = 2.0  # playoff minutes are regular minutes to this power (#793)
    team: float = 0.0  # points per point of the rating's own team term
    record: float = 0.0  # points per point of a team's average margin so far
    late: float = 1.0  # what a point of strength is worth in the playoffs
    late_home: float = 3.0  # and the home edge there

    @classmethod
    def of(cls, d: dict[str, Any]) -> Settings:
        return cls(**{f.name: float(d[f.name]) for f in fields(cls)})

    def saved(self) -> dict[str, float]:
        return asdict(self)


@dataclass(frozen=True)
class Season:
    """One season on one morning. Teams are places in ``TEAMS``."""

    # players: team place, rating per 100, minutes when playing, share of games, out right now
    team: IntArray
    rating: FloatArray
    minutes: FloatArray
    share: FloatArray
    out_now: BoolArray
    extra: FloatArray  # each team's points beyond its players, already scaled
    # games already played: home place, away place, home won
    done: IntArray
    # games left: week from now, home place, away place; and the known edge besides strength
    left: IntArray
    edge: FloatArray
    play_in: bool = True

    @property
    def weeks(self) -> int:
        return int(np.max(self.left[:, 0])) + 1 if len(self.left) else 0


def share_out(minutes: FloatArray, power: float) -> FloatArray:
    """The last axis to a team's 240 minutes, nobody above the cap. Zero stays zero."""
    weight = np.where(minutes > 0, np.maximum(minutes, 1e-9) ** power, 0.0)
    out = np.zeros_like(weight)
    capped = np.zeros(weight.shape, dtype=bool)
    for _ in range(6):
        free = np.where(capped, 0.0, weight)
        room = TEAM_MINUTES - MOST * capped.sum(-1, keepdims=True)
        out = np.where(capped, MOST, free * room / np.maximum(free.sum(-1, keepdims=True), 1e-9))
        over = out > MOST + 1e-9
        if not over.any():
            break
        capped |= over
    return np.minimum(out, MOST)


def absences(s: Season, k: Settings, draws: int, rng: np.random.Generator) -> BoolArray:
    """Who can play: draws x players x weeks, playoffs included.

    Every player is in or out for a week at a time. Next week keeps this week's
    state, except that a share ``1 - lasting`` of the time it is drawn anew. So a long
    absence can last into the playoffs. The chance of a new draw being "in" is set so that the
    expected share of the regular season is the forecast one, given who is out today. Close to the
    season's end that can be out of reach: with one week left, today's state decides about half.
    """
    n, first = len(s.team), max(s.weeks, 1)
    weeks = s.weeks + PLAYOFF_WEEKS
    p = np.clip(s.share, 0.02, 0.98)
    share = rng.beta(p * k.streaky, (1 - p) * k.streaky, (draws, n))
    here = np.broadcast_to(~s.out_now, (draws, n)).copy()
    # Today's state fades as ``lasting ** w``; this is its average weight over the season.
    kept = float(np.mean(k.lasting ** np.arange(1, first + 1)))
    fresh = np.clip((share - ~s.out_now * kept) / (1 - kept), 0.0, 1.0)
    out = np.empty((draws, n, weeks), dtype=bool)
    for w in range(weeks):
        renewed = rng.random((draws, n)) >= k.lasting
        here = np.where(renewed, rng.random((draws, n)) < fresh, here)
        out[:, :, w] = here
    return out


def strengths(s: Season, k: Settings, here: BoolArray) -> FloatArray:
    """Points above average from the players who can play: draws x teams x weeks."""
    draws, _, weeks = here.shape
    out = np.zeros((draws, len(TEAMS), weeks))
    for t in range(len(TEAMS)):
        at = np.flatnonzero(s.team == t)
        if not at.size:
            continue
        m = s.minutes[at][None, :, None] * here[:, at]
        w = s.weeks
        total = m[..., :w].sum(1, keepdims=True)
        regular = m[..., :w] * np.minimum(TEAM_MINUTES / np.maximum(total, 1e-9), STRETCH)
        late = share_out(np.moveaxis(m[..., w:], 1, 2), k.power)
        played = np.concatenate([regular, np.moveaxis(late, 2, 1)], axis=2)
        spare = TEAM_MINUTES - played.sum(1)
        out[:, t] = (np.einsum("dpw,p->dw", played, s.rating[at]) + spare * SPARE) / 48
    out = k.scale * out + s.extra[None, :, None]
    out[:, :, s.weeks :] *= k.late
    return out


def levels(k: Settings, draws: int, weeks: int, rng: np.random.Generator) -> FloatArray:
    """How far each team is from its estimate, week by week."""
    steps = rng.normal(0.0, k.drift, (draws, len(TEAMS), weeks))
    steps[:, :, 0] = rng.normal(0.0, k.start, (draws, len(TEAMS)))
    return np.asarray(np.cumsum(steps, axis=2))


@dataclass(frozen=True)
class Outcome:
    """Every simulated season. Seeds run from 1 to 15; ``reached`` counts playoff rounds won,
    from -1 (missed the playoffs) to 4 (champion)."""

    wins: IntArray  # draws x teams
    seed: IntArray
    reached: IntArray
    pick: IntArray  # place in the draft of a team's own pick, 0 if outside the lottery
    games: IntArray  # draws x players: regular-season games still to play


def seeds(wins: IntArray, beat: IntArray, rng: np.random.Generator) -> IntArray:
    """Places 1 to 15 in each conference. ``beat`` is draws x winner x loser, in games.

    Ties are broken by record among the tied teams, then leading the division, then conference
    record, then a coin. The league's order also has division record and opponents' records.
    """
    draws, n = wins.shape
    same = CONFERENCE[:, None] == CONFERENCE[None, :]
    tied = (wins[:, :, None] == wins[:, None, :]) & same & ~np.eye(n, dtype=bool)
    won = (beat * tied).sum(2)
    met = won + (np.moveaxis(beat, 1, 2) * tied).sum(2)
    among = np.where(met > 0, won / np.maximum(met, 1), 0.5)
    best = np.zeros((draws, n), dtype=bool)
    for d in range(6):
        at = np.flatnonzero(DIVISION == d)
        best[:, at] = wins[:, at] == wins[:, at].max(1, keepdims=True)
    inside = (beat * same).sum(2)
    played = inside + (np.moveaxis(beat, 1, 2) * same).sum(2)
    conference = inside / np.maximum(played, 1)
    score = wins + 0.4 * among + 1e-2 * best + 5e-3 * conference + 1e-6 * rng.random((draws, n))
    out = np.zeros((draws, n), dtype=np.int64)
    for c in (0, 1):
        at = np.flatnonzero(CONFERENCE == c)
        out[:, at] = np.argsort(np.argsort(-score[:, at], axis=1), axis=1) + 1
    return out


def _wins(
    level: FloatArray, a: IntArray, b: IntArray, week: int, k: Settings, host: NDArray[Any],
    rng: np.random.Generator,
) -> BoolArray:  # fmt: skip
    """Whether ``a`` beats ``b`` in one playoff game, in every draw. ``host`` is 1 if ``a`` hosts, -1 if ``b``."""
    d = np.arange(len(a))
    edge = level[d, a, week] - level[d, b, week] + k.late_home * host
    return np.asarray(rng.random(len(a)) < ndtr(edge / k.game))


def playoffs(
    level: FloatArray, seed: IntArray, wins: IntArray, first: int, k: Settings,
    rng: np.random.Generator, play_in: bool = True,
) -> tuple[IntArray, IntArray]:  # fmt: skip
    """Rounds won by each team, and which team lost the game between the seventh and eighth
    seeds of each conference. ``first`` is the play-in week."""
    draws = len(seed)
    rows = np.arange(draws)
    reached = np.full(seed.shape, -1, dtype=np.int64)
    lost = np.zeros((draws, 2), dtype=np.int64)
    alive: list[IntArray] = []
    for c in (0, 1):
        at = np.flatnonzero(CONFERENCE == c)
        order = at[np.argsort(seed[:, at], axis=1)]  # best seed first
        seven, eight = order[:, 6], order[:, 7]
        if play_in:
            one = np.ones(draws)
            top = _wins(level, seven, eight, first, k, one, rng)
            up, down = np.where(top, seven, eight), np.where(top, eight, seven)
            nine = _wins(level, order[:, 8], order[:, 9], first, k, one, rng)
            low = np.where(nine, order[:, 8], order[:, 9])
            last = np.where(_wins(level, down, low, first, k, one, rng), down, low)
            lost[:, c] = down
            seven, eight = up, last
            seed = seed.copy()  # home court goes by the seed the play-in gave
            seed[rows, seven], seed[rows, eight] = 7, 8
        field_ = np.column_stack([order[:, :6], seven, eight])
        reached[rows[:, None], field_] = 0
        alive.append(field_[:, [0, 7, 3, 4, 2, 5, 1, 6]])  # neighbours meet
    bracket = np.concatenate(alive, axis=1)
    for r in range(ROUNDS):
        winners = []
        for j in range(0, bracket.shape[1], 2):
            a, b = bracket[:, j], bracket[:, j + 1]
            if r < ROUNDS - 1:
                first_home = seed[rows, a] < seed[rows, b]
            else:  # the Finals go by record; a tie goes to a coin
                gap = wins[rows, a] - wins[rows, b]
                first_home = (gap > 0) | ((gap == 0) & (rng.random(draws) < 0.5))
            better, other = np.where(first_home, a, b), np.where(first_home, b, a)
            got = np.zeros(draws, dtype=np.int64)
            week = first + 1 + 2 * r
            for g, home in enumerate(SERIES_HOME):  # all seven count the same as stopping at four
                got += _wins(level, better, other, week + g // 4, k,
                             np.full(draws, 1.0 if home else -1.0), rng)  # fmt: skip
            winner = np.where(got >= 4, better, other)
            reached[rows, winner] = r + 1
            winners.append(winner)
        bracket = np.column_stack(winners)
    return reached, lost


def lottery(seed: IntArray, wins: IntArray, lost: IntArray, rng: np.random.Generator) -> IntArray:
    """Each team's place in the draft under the rules for 2027 to 2029; 0 outside the lottery.

    Sixteen teams share 37 balls and every place is drawn. A loser of the game between seventh
    and eighth keeps its ball even if it reaches the playoffs through the second game.
    """
    draws, n = seed.shape
    rows = np.arange(draws)[:, None]
    balls = np.zeros((draws, n))
    balls[seed > 10] = BALLS[1]
    # the three worst records of the league, ties by coin
    worst = np.argsort(wins + rng.random((draws, n)) * 0.5 + 100 * (seed <= 10), axis=1)[:, :3]
    balls[rows, worst] = BALLS[0]
    balls[(seed == 9) | (seed == 10)] = BALLS[2]
    balls[rows, lost] = BALLS[3]
    with np.errstate(divide="ignore"):
        wait = rng.exponential(1.0, (draws, n)) / balls  # smallest first draws without replacement
    drawn = np.argsort(np.argsort(wait, axis=1), axis=1) + 1
    # The three worst take their drawn place or the floor, and no two of them the same one.
    safe = np.take_along_axis(worst, np.argsort(drawn[rows, worst], axis=1), axis=1)
    place = drawn[rows, safe]
    for i in (2, 1, 0):
        place[:, i] = np.minimum(place[:, i], FLOOR if i == 2 else place[:, i + 1] - 1)
    # Everyone else keeps the drawn order in the places that are left.
    taken = np.zeros((draws, n + 1), dtype=bool)
    taken[rows, place] = True
    free = np.argsort(taken[:, 1:], axis=1, kind="stable") + 1
    drawn[rows, safe] = 99
    pick = np.take_along_axis(free, np.argsort(np.argsort(drawn, axis=1), axis=1), axis=1)
    pick[rows, safe] = place
    return np.where(balls > 0, pick, 0)


BATCH = 1000


def _batch(s: Season, k: Settings, draws: int, rng: np.random.Generator) -> Outcome:
    here = absences(s, k, draws, rng)
    level = strengths(s, k, here) + levels(k, draws, s.weeks + PLAYOFF_WEEKS, rng)
    beat = np.zeros((draws, len(TEAMS), len(TEAMS)), dtype=np.int64)
    for home, away, won in s.done:
        beat[:, home if won else away, away if won else home] += 1
    for (week, home, away), edge in zip(s.left, s.edge, strict=True):
        chance = ndtr((level[:, home, week] - level[:, away, week] + edge) / k.game)
        first = rng.random(draws) < chance
        beat[:, home, away] += first
        beat[:, away, home] += ~first
    wins = beat.sum(2)
    place = seeds(wins, beat, rng)
    reached, lost = playoffs(level, place, wins, s.weeks, k, rng, s.play_in)
    pick = lottery(place, wins, lost, rng) if s.play_in else np.zeros_like(place)
    due = np.zeros((len(TEAMS), s.weeks), dtype=np.int64)
    for side in (1, 2):
        np.add.at(due, (s.left[:, side], s.left[:, 0]), 1)
    games = np.einsum("dpw,pw->dp", here[:, :, : s.weeks].astype(np.int64), due[s.team])
    return Outcome(wins, place, reached, pick, games)


def simulate(s: Season, k: Settings, draws: int, seed: int) -> Outcome:
    """``draws`` seasons, the same ones every time for the same input."""
    if draws < BATCH or draws % BATCH:
        raise ValueError(f"the number of draws must be a multiple of {BATCH}")
    made = [
        _batch(s, k, BATCH, np.random.default_rng((801, seed, i))) for i in range(draws // BATCH)
    ]
    return Outcome(*(np.concatenate([getattr(m, f.name) for m in made]) for f in fields(Outcome)))


def fill(home: IntArray, away: IntArray, length: int, rng: np.random.Generator) -> IntArray:
    """Pairs for games that exist but have no teams yet, such as before the Cup's knockout round.

    Everyone is filled up to ``length`` games against random others who also miss some.
    """
    missing = length - np.bincount(np.concatenate([home, away]), minlength=len(TEAMS))
    if int(np.min(missing)) < 0 or int(missing.sum()) % 2 or int(np.max(missing)) > 2:
        raise ValueError("the schedule is not a season with a few games still open")
    for _ in range(1000):
        slots = rng.permutation(np.repeat(np.arange(len(TEAMS)), missing)).reshape(-1, 2)
        if (slots[:, 0] != slots[:, 1]).all():
            return np.asarray(slots, dtype=np.int64)
    raise ValueError("the open games cannot be paired")
