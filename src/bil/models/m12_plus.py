"""Shared "Plus" methodology layer for the ten M12 replica descendants (#769-#778).

A Plus rating starts from one replica's own as-of offence and defence rating and keeps it
as the prior mean. It may (1) transform that prior with earlier-only information and
(2) update it with possessions played before the current game week. The replica stays the
family's identity; nothing here replaces it with BIL xRAPM. All clocks are day-strict:
data dated day ``t`` or later never enters a rating served on day ``t``.

Positive offence and positive defence are both good. Ratings are points per 100.
"""

from __future__ import annotations

import bisect
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m11_inputs import load_rows
from bil.evaluation.m11_ratings import RatingAdapter, RatingSnapshot, checked_snapshot
from bil.models import m12_direct_margin_v2 as v2
from bil.models.sub13_v9 import causal_hw_for_season, load_causal_player_bio

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]

SEASONS = (2021, 2022, 2023, 2024, 2025)
FIRST_DATA_SEASON = 2020
XPM = "processed/xpm-possessions-v3"
TRACKING = "processed/boxscore-tracking-672/mirror-v2/player_game.parquet"
AGES = "processed/player-age-v2-2026-11-29/player_age.parquet"

# Prespecified constants (protocol addendum). None is tuned on a score.
CONTEXT_PENALTY = 1.0
# Possessions. Residual SD is about 119 points per 100, so this is a prior SD near 0.94.
UPDATE_PENALTY = 16000.0
ROLE_MINUTES = 8.0
ROLE_MIN_GAMES = 5
REPLACEMENT_PER_SIDE = -1.0
REPLACEMENT_MINUTES = 250.0
PREVIOUS_SEASON_WEIGHT = 0.5
FEATURE_PENALTY = 50.0
FEATURE_MIN_MINUTES = 500.0

BOX = ("pts", "oreb", "dreb", "ast", "stl", "blk", "tov", "fg3a", "fta", "fga")
TRACK = (
    "hus_contested_shots",
    "hus_deflections",
    "hus_charges_drawn",
    "hus_screen_assists",
    "hus_box_outs",
    "trk_touches",
    "trk_passes",
    "trk_defended_at_rim_field_goals_attempted",
    "trk_rebound_chances_total",
)


@dataclass(frozen=True)
class Spec:
    """One prespecified variant. The default is the unchanged replica."""

    update: bool = False
    lam_o: float = UPDATE_PENALTY
    lam_d: float = UPDATE_PENALTY
    luck: bool = False
    half_life_days: float | None = None  # adds the previous season, day-decayed
    team_lam: float | None = None
    adaptive: float = 1.0  # penalty multiplier for movers and changed roles
    scale: bool = False  # walk-forward scale of the prior
    opening_weight: float = 0.0  # blend with the season-opening rating
    aging: float = 0.0  # points per 100 for under-23 and 33-plus players
    reset: float = 0.0  # shrink movers and changed roles toward replacement
    replacement: bool = False
    features: str | None = None  # "box", "box_nl" or "track" residual correction


@dataclass(frozen=True)
class Possessions:
    day: IntArray
    season: IntArray
    offense: IntArray  # player column index, n x 5
    defense: IntArray
    offense_team: IntArray
    defense_team: IntArray
    y: FloatArray
    y_luck: FloatArray
    context: FloatArray
    players: IntArray  # column -> player_id
    teams: int


def load_possessions(data: Path) -> Possessions:
    """2020-21 to 2025-26 possessions joined to the strict as-of luck targets."""
    import duckdb

    seasons = list(range(FIRST_DATA_SEASON, SEASONS[-1] + 1))
    with TemporaryDirectory() as temp:
        rows = load_rows(data / "processed", seasons, Path(temp))
    files = [str(data / XPM / f"{y}-{(y + 1) % 100:02d}.parquet") for y in seasons]
    with duckdb.connect() as db:
        table = db.execute(
            "SELECT game_id, possession_seq, y_raw, y_w50, offense_team_id, defense_team_id "
            "FROM read_parquet(?, union_by_name=true)",
            [files],
        ).fetchnumpy()
    number = {g: i for i, g in enumerate(rows.game_ids)}
    keys = np.array(
        [
            number.get(str(g), -1) * 1000 + int(s)
            for g, s in zip(table["game_id"], table["possession_seq"], strict=True)
        ],
        dtype=np.int64,
    )
    mine = rows.game * 1000 + rows.possession_seq
    order = np.argsort(keys)
    at = order[np.minimum(np.searchsorted(keys[order], mine), keys.size - 1)]
    found = keys[at] == mine
    if found.mean() < 0.999:
        raise ValueError(f"luck targets cover only {found.mean():.4f} of possessions")
    # The luck adjustment as a change in points per 100; unmatched rows stay unadjusted.
    delta = np.where(found, table["y_w50"][at] - table["y_raw"][at], 0.0).astype(np.float64)
    # The xPM targets are in points per possession; ``rows`` rates are per 100.
    if np.abs(table["y_raw"]).max() > 10:
        raise ValueError("luck targets are not in points per possession")
    offense_team = np.where(found, table["offense_team_id"][at].astype(np.int64), 0)
    defense_team = np.where(found, table["defense_team_id"][at].astype(np.int64), 0)
    teams, team_index = np.unique(np.r_[offense_team, defense_team], return_inverse=True)
    players, index = np.unique(np.r_[rows.offense, rows.defense], return_inverse=True)
    index = index.reshape(-1, rows.offense.shape[1])
    n = rows.y.size
    order = np.argsort(rows.day, kind="stable")
    return Possessions(
        rows.day[order],
        rows.season[order],
        index[:n][order],
        index[n:][order],
        team_index[:n][order],
        team_index[n:][order],
        rows.y[order],
        (rows.y + 100.0 * delta)[order],
        rows.context[order],
        players.astype(np.int64),
        teams.size,
    )


class History:
    """Day-strict player box, role, age, size and tracking state."""

    def __init__(self, data: Path) -> None:
        import duckdb

        _, logs, _ = v2.load_extended_games_and_logs(data, list(range(2012, SEASONS[-1] + 1)))
        # player -> season -> (days, cumulative [games, minutes, box...], team per game)
        self.box: dict[int, dict[int, tuple[list[int], FloatArray, list[str]]]] = {}
        gathered: dict[tuple[int, int], list[tuple[int, list[float], str]]] = {}
        for season, lines in logs.items():
            for line in lines:
                if line.minutes_ms <= 0 or not line.game_id.startswith(("002", "004")):
                    continue
                values = [1.0, line.minutes_ms / 60000.0]
                values += [float(getattr(line, name) or 0) for name in BOX]
                gathered.setdefault((int(line.player_id), season), []).append(
                    (line.game_date.toordinal(), values, line.team_id)
                )
        for (player, season), games in gathered.items():
            games.sort(key=lambda g: g[0])
            self.box.setdefault(player, {})[season] = (
                [g[0] for g in games],
                np.cumsum(np.array([g[1] for g in games]), axis=0),
                [g[2] for g in games],
            )
        self.track: dict[int, dict[int, tuple[list[int], FloatArray]]] = {}
        columns = ", ".join(f"coalesce({c}, 0)" for c in TRACK)
        with duckdb.connect() as db:
            db.read_parquet(str(data / TRACKING)).create_view("t")
            rows = db.execute(
                f"SELECT person_id, game_date, coalesce(trk_seconds, hus_seconds, 0), {columns} "  # noqa: S608
                "FROM t WHERE substr(game_id, 1, 3) IN ('002', '004') ORDER BY game_date"
            ).fetchall()
            births = db.execute(
                "SELECT player_id, birth_date FROM read_parquet(?) WHERE birth_date IS NOT NULL",
                [str(data / AGES)],
            ).fetchall()
        tracked: dict[tuple[int, int], list[tuple[int, list[float]]]] = {}
        for player, played, seconds, *values in rows:
            day = played if isinstance(played, date) else date.fromisoformat(str(played)[:10])
            season = day.year if day.month >= 9 else day.year - 1
            tracked.setdefault((int(player), season), []).append(
                (day.toordinal(), [seconds / 60.0, *map(float, values)])
            )
        for (player, season), played_games in tracked.items():
            self.track.setdefault(player, {})[season] = (
                [g[0] for g in played_games],
                np.cumsum(np.array([g[1] for g in played_games]), axis=0),
            )
        self.birth = {int(p): b.toordinal() for p, b in births}
        bio = load_causal_player_bio(data, SEASONS[-1])
        self.size = {s: causal_hw_for_season(bio, s) for s in SEASONS}

    def _totals(
        self, table: Mapping[int, Any], player: int, season: int, day: int
    ) -> tuple[FloatArray | None, FloatArray | None]:
        """(current season before ``day``, previous season complete) cumulative rows."""
        seasons = table.get(player, {})
        current = previous = None
        if season in seasons:
            days, total = seasons[season][0], seasons[season][1]
            k = bisect.bisect_left(days, day)
            current = total[k - 1] if k else None
        if season - 1 in seasons:
            previous = seasons[season - 1][1][-1]
        return current, previous

    def age(self, player: int, day: int) -> float | None:
        born = self.birth.get(player)
        return None if born is None else (day - born) / 365.25

    def career_minutes(self, player: int, season: int, day: int) -> float:
        total = 0.0
        for year, (days, cumulative, _) in self.box.get(player, {}).items():
            k = len(days) if year < season else bisect.bisect_left(days, day)
            if year <= season and k:
                total += float(cumulative[k - 1, 1])
        return total

    def changed(self, player: int, season: int, day: int) -> bool:
        """New team, or minutes per game moved by ``ROLE_MINUTES``, against last season."""
        seasons = self.box.get(player, {})
        if season not in seasons or season - 1 not in seasons:
            return False
        days, cumulative, teams = seasons[season]
        k = bisect.bisect_left(days, day)
        if not k:
            return False
        previous = seasons[season - 1]
        if teams[k - 1] != previous[2][-1]:
            return True
        if k < ROLE_MIN_GAMES:
            return False
        now = cumulative[k - 1, 1] / cumulative[k - 1, 0]
        before = previous[1][-1, 1] / previous[1][-1, 0]
        return bool(abs(now - before) >= ROLE_MINUTES)

    def features(self, player: int, season: int, day: int, kind: str) -> FloatArray | None:
        """Per-36 rates from this season to date plus half of the previous season."""
        current, previous = self._totals(self.box, player, season, day)
        if current is None and previous is None:
            return None
        total = _blend(current, previous)
        games, minutes = float(total[0]), float(total[1])
        rates = total[2:] * 36.0 / max(minutes, 1.0)
        age = self.age(player, day)
        heights, weights = self.size[season]
        height, weight = heights.get(player, 79.0), weights.get(player, 215.0)
        base: FloatArray = np.r_[
            rates,
            minutes / games,
            (26.0 if age is None else age) - 26.0,
            height - 79.0,
            weight - 215.0,
        ]
        # Shrink tiny samples toward the zero feature vector.
        base = np.asarray(base * (minutes / (minutes + 200.0)), dtype=np.float64)
        if kind == "box_nl":
            tall = (height - 79.0) / 3.0
            parts = [base, base[: len(BOX)] * tall, base[-4:] ** 2, base[len(BOX)] * base[:4]]
        elif kind == "track":
            now, before = self._totals(self.track, player, season, day)
            if now is None and before is None:
                parts = [base, np.zeros(len(TRACK) + 1)]
            else:
                row = _blend(now, before)
                seen = float(row[0])
                tracked = row[1:] * 36.0 / max(seen, 1.0) * (seen / (seen + 200.0))
                parts = [base, tracked, np.ones(1)]
        else:
            parts = [base]
        return np.asarray(np.concatenate(parts), dtype=np.float64)


def _blend(current: FloatArray | None, previous: FloatArray | None) -> FloatArray:
    """This season's totals plus half of the previous season's; at least one is present."""
    if current is None:
        if previous is None:
            raise ValueError("no history to blend")
        return np.asarray(PREVIOUS_SEASON_WEIGHT * previous, dtype=np.float64)
    if previous is None:
        return current
    return np.asarray(current + PREVIOUS_SEASON_WEIGHT * previous, dtype=np.float64)


@dataclass
class _Week:
    """One prior-centred update: player deltas learned from possessions before ``day``."""

    day: int
    delta: dict[int, tuple[float, float]]


class PlusRatings:
    """``RatingAdapter`` for one family variant."""

    def __init__(
        self,
        model_id: str,
        replica: RatingAdapter,
        spec: Spec,
        possessions: Possessions,
        history: History,
        game_days: Sequence[tuple[int, date]],
    ) -> None:
        self.model_id = model_id
        self.config_hash = hashlib.sha256(
            json.dumps(
                {"replica": replica.config_hash, "spec": asdict(spec)}, sort_keys=True
            ).encode()
        ).hexdigest()
        self.replica = replica
        self.spec = spec
        self.possessions = possessions
        self.history = history
        self.days: dict[int, list[date]] = {}
        for season, day in sorted(set(game_days)):
            self.days.setdefault(season, []).append(day)
        self.column = {int(p): i for i, p in enumerate(possessions.players)}
        self._cache: dict[tuple[int, date], RatingSnapshot] = {}
        self._opening: dict[int, dict[int, tuple[float, float]]] = {}
        self._coefficients: dict[int, tuple[FloatArray, FloatArray] | None] = {}
        self._scale: dict[int, float] = {}
        self.weeks: dict[int, list[_Week]] = {}
        self._season_end: dict[int, dict[int, tuple[float, float]]] = {}

    # --- prior ------------------------------------------------------------------------

    def _raw(self, season: int, day: date) -> tuple[dict[int, tuple[float, float]], Any]:
        snap = checked_snapshot(self.replica, season, day)
        pairs = zip(snap.o_impact.tolist(), snap.d_impact.tolist(), strict=True)
        return dict(zip(snap.player_id.tolist(), pairs, strict=True)), snap

    def prior(
        self, season: int, day: date, extra: Sequence[int] = ()
    ) -> tuple[dict[int, tuple[float, float]], Any]:
        """The transformed replica rating; unseen players get the replica cold value."""
        ratings, snap = self._raw(season, day)
        for player in extra:
            ratings.setdefault(player, snap.cold)
        spec, history, ordinal = self.spec, self.history, day.toordinal()
        if spec.scale:
            factor = self._scale.get(season, 1.0)
            ratings = {p: (o * factor, d * factor) for p, (o, d) in ratings.items()}
        if spec.opening_weight:
            if day < self.days[season][0]:
                raise ValueError("opening blend requested before the season's first game day")
            if season not in self._opening:
                self._opening[season] = self._raw(season, self.days[season][0])[0]
            start, w = self._opening[season], spec.opening_weight
            ratings = {
                p: (o, d) if p not in start else (
                    (1 - w) * o + w * start[p][0], (1 - w) * d + w * start[p][1])
                for p, (o, d) in ratings.items()
            }  # fmt: skip
        coefficients = self._coefficients.get(season) if spec.features else None
        if not (spec.aging or spec.reset or spec.replacement or coefficients):
            return ratings, snap
        out: dict[int, tuple[float, float]] = {}
        for player, (o, d) in ratings.items():
            if spec.aging:
                age = history.age(player, ordinal)
                if age is not None:
                    step = spec.aging if age < 23 else -spec.aging if age >= 33 else 0.0
                    o, d = o + step / 2, d + step / 2
            if spec.reset and history.changed(player, season, ordinal):
                o += spec.reset * (REPLACEMENT_PER_SIDE - o)
                d += spec.reset * (REPLACEMENT_PER_SIDE - d)
            if spec.replacement:
                minutes = history.career_minutes(player, season, ordinal)
                w = minutes / (minutes + REPLACEMENT_MINUTES)
                o = w * o + (1 - w) * REPLACEMENT_PER_SIDE
                d = w * d + (1 - w) * REPLACEMENT_PER_SIDE
            if coefficients is not None:
                x = history.features(player, season, ordinal, spec.features or "box")
                if x is not None:
                    o += float(x @ coefficients[0])
                    d += float(x @ coefficients[1])
            out[player] = (o, d)
        return out, snap

    # --- fitting ----------------------------------------------------------------------

    def fit(self) -> None:
        """Walk the seasons in order so every learned quantity uses earlier data only."""
        samples: list[tuple[FloatArray, float, float, float]] = []
        for season in SEASONS:
            if season not in self.days:
                continue
            if self.spec.features:
                self._coefficients[season] = self._fit_features(samples)
            if self.spec.scale:
                self._scale[season] = self._fit_scale(season)
            if self.spec.update:
                self.weeks[season] = self._fit_weeks(season)
            if self.spec.features:
                samples += self._feature_samples(season)

    def _update(
        self, season: int, day: date, *, lam_o: float, lam_d: float
    ) -> dict[int, tuple[float, float]]:
        """Posterior minus prior from possessions strictly before ``day``."""
        data, spec, ordinal = self.possessions, self.spec, day.toordinal()
        first = data.season >= (season - 1 if spec.half_life_days else season)
        train = np.flatnonzero(first & (data.season <= season) & (data.day < ordinal))
        if train.size < 1000:
            return {}
        columns = np.unique(np.r_[data.offense[train], data.defense[train]])
        ids = data.players[columns].tolist()
        prior, _ = self.prior(season, day, extra=ids)
        n_players = columns.size
        local = np.full(data.players.size, -1, dtype=np.int64)
        local[columns] = np.arange(n_players)
        theta = np.array([prior[p][0] for p in ids] + [prior[p][1] for p in ids])
        weight = np.ones(train.size)
        if spec.half_life_days:
            weight = 0.5 ** ((ordinal - data.day[train]) / spec.half_life_days)
        n_teams = data.teams if spec.team_lam else 0
        context = data.context[train]
        nuisance = 1 + context.shape[1]
        width = 2 * n_players + 2 * n_teams + nuisance
        columns_of = [local[data.offense[train]], local[data.defense[train]] + n_players]
        values_of = [np.ones_like(columns_of[0], float), -np.ones_like(columns_of[1], float)]
        if n_teams:
            base = 2 * n_players
            columns_of += [base + data.offense_team[train][:, None],
                           base + n_teams + data.defense_team[train][:, None]]  # fmt: skip
            values_of += [np.ones((train.size, 1)), -np.ones((train.size, 1))]
        sparse_columns = np.concatenate(columns_of, axis=1)
        sparse_values = np.concatenate(values_of, axis=1)
        dense = np.column_stack([np.ones(train.size), context])
        gram, moment = _normal_equations(
            sparse_columns, sparse_values, dense, width - nuisance, weight,
            (data.y_luck if spec.luck else data.y)[train],
        )  # fmt: skip
        center = np.zeros(width)
        center[: 2 * n_players] = theta
        penalty = np.full(width, CONTEXT_PENALTY)
        penalty[:n_players] = lam_o
        penalty[n_players : 2 * n_players] = lam_d
        if n_teams:
            penalty[2 * n_players : 2 * n_players + 2 * n_teams] = spec.team_lam
        if spec.adaptive != 1.0:
            moved = np.array([self.history.changed(p, season, ordinal) for p in ids])
            penalty[: 2 * n_players][np.r_[moved, moved]] *= spec.adaptive
        penalty[width - nuisance] = 1e-6  # intercept
        residual = moment - gram @ center
        gram[np.diag_indices(width)] += penalty
        step = np.linalg.solve(gram, residual + 0.0)
        return {p: (float(step[i]), float(step[n_players + i])) for i, p in enumerate(ids)}

    def _fit_weeks(self, season: int) -> list[_Week]:
        weeks: list[_Week] = []
        seen: set[tuple[int, int]] = set()
        for day in self.days[season]:
            iso = day.isocalendar()[:2]
            if iso in seen:
                continue
            seen.add(iso)
            delta = self._update(season, day, lam_o=self.spec.lam_o, lam_d=self.spec.lam_d)
            weeks.append(_Week(day.toordinal(), delta))
        return weeks

    def _feature_samples(self, season: int) -> list[tuple[FloatArray, float, float, float]]:
        """Season-end update of the replica rating, as a training label for later seasons."""
        day = self.days[season][-1]
        plain = PlusRatings(
            self.model_id,
            self.replica,
            Spec(update=True),
            self.possessions,
            self.history,
            [(season, d) for d in self.days[season]],
        )
        delta = plain._update(season, day, lam_o=UPDATE_PENALTY / 2, lam_d=UPDATE_PENALTY / 2)
        out = []
        for player, (o, d) in delta.items():
            current, _ = self.history._totals(self.history.box, player, season, day.toordinal())
            if current is None or current[1] < FEATURE_MIN_MINUTES:
                continue
            x = self.history.features(player, season, day.toordinal(), self.spec.features or "box")
            if x is not None:
                out.append((x, o, d, float(current[1])))
        return out

    def _fit_features(
        self, samples: Sequence[tuple[FloatArray, float, float, float]]
    ) -> tuple[FloatArray, FloatArray] | None:
        """Ridge of earlier seasons' rating updates on features; none before 2022-23."""
        if not samples:
            return None
        x = np.array([s[0] for s in samples])
        weight = np.array([s[3] for s in samples])
        weight = weight / weight.mean()
        scale = np.sqrt(np.average(x**2, axis=0, weights=weight))
        scale[scale == 0] = 1.0
        z = x / scale
        gram = z.T @ (z * weight[:, None]) + FEATURE_PENALTY * np.eye(z.shape[1])
        o, d = (
            np.linalg.solve(gram, z.T @ (weight * np.array([s[k] for s in samples]))) / scale
            for k in (1, 2)
        )
        return o, d

    def _fit_scale(self, season: int) -> float:
        """Slope of possession points on the replica signal in earlier scored seasons."""
        data = self.possessions
        signal: list[FloatArray] = []
        target: list[FloatArray] = []
        for earlier in (s for s in SEASONS if s < season and s in self.days):
            for day in self.days[earlier]:
                rows = np.flatnonzero(data.day == day.toordinal())
                if not rows.size:
                    continue
                ratings, snap = self._raw(earlier, day)
                offense = [ratings.get(p, snap.cold)[0] for p in
                           data.players[data.offense[rows]].ravel().tolist()]  # fmt: skip
                defense = [ratings.get(p, snap.cold)[1] for p in
                           data.players[data.defense[rows]].ravel().tolist()]  # fmt: skip
                signal.append(
                    np.reshape(offense, (-1, 5)).sum(1) - np.reshape(defense, (-1, 5)).sum(1)
                )
                target.append(data.y[rows])
        if not signal:
            return 1.0
        x, y = np.concatenate(signal), np.concatenate(target)
        x = x - x.mean()
        return float(np.clip(x @ (y - y.mean()) / (x @ x), 0.25, 2.0))

    # --- serving ----------------------------------------------------------------------

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        key = season, day
        if key not in self._cache:
            ratings, snap = self.prior(season, day)
            weeks = self.weeks.get(season, [])
            position = bisect.bisect_right([w.day for w in weeks], day.toordinal()) - 1
            if position >= 0:
                for player, (o, d) in weeks[position].delta.items():
                    base = ratings.get(player, snap.cold)
                    ratings[player] = (base[0] + o, base[1] + d)
            ids = np.array(sorted(ratings), dtype=np.int64)
            values = np.array([ratings[p] for p in ids.tolist()], dtype=np.float64)
            self._cache[key] = RatingSnapshot(
                self.model_id,
                self.config_hash,
                day,
                season,
                ids,
                values[:, 0],
                values[:, 1],
                cold=snap.cold,
                game_cold=snap.game_cold,
            )
        return self._cache[key]


def _normal_equations(
    columns: IntArray,
    values: FloatArray,
    dense: FloatArray,
    sparse_width: int,
    weight: FloatArray,
    y: FloatArray,
) -> tuple[FloatArray, FloatArray]:
    """X'WX and X'Wy for a design of a few signed indicators plus a small dense block."""
    from scipy import sparse  # type: ignore[import-untyped]

    n, k = columns.shape
    rows = np.repeat(np.arange(n), k)
    indicators = sparse.csr_matrix(
        (values.ravel(), (rows, columns.ravel())), shape=(n, sparse_width)
    )
    design = sparse.hstack([indicators, sparse.csr_matrix(dense)], format="csr")
    weighted = sparse.diags(weight) @ design
    gram = np.asarray((design.T @ weighted).toarray(), dtype=np.float64)
    return gram, np.asarray(design.T @ (weight * y), dtype=np.float64)
