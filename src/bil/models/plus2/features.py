"""As-of player information for the Plus v2 priors.

Box and tracking state uses games strictly before the origin. Season aggregates (Synergy,
dribble and defender splits, NCAA, combine) are only read for completed earlier seasons,
following the protocol's clock table. Source rows were captured later than the games, so
everything here is ``retrospective_exposed``.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models import m12_direct_margin_v2 as v2
from bil.models.sub13_v4 import _verify_sha256
from bil.models.sub13_xrapm import DRAFT_SHA256

FloatArray = NDArray[np.float64]

LOG_FIRST = 2012
LAST_SEASON = 2025
AGES = "processed/player-age-v2-2026-11-29/player_age.parquet"
TRACKING = "processed/boxscore-tracking-672/mirror-v2/player_game.parquet"
SYNERGY = "processed/synergy-673/v1/synergy_player_profile.parquet"
DRIBBLE = "processed/dribble-splits-673/v3/dribble_player_season.parquet"
DEFENDER = "processed/closest-defender-673/v2/closest_defender_player_season.parquet"
MATCHUPS = "processed/matchups-v2-reviewed"
NCAA = "processed/pre-nba-674/v1/ncaa_player_season.parquet"
COMBINE = "processed/lagged-tracking-v2-1-release/combine.parquet"
DRAFT = "raw/nba-draft-2026-12-07"
UNDRAFTED_PICK = 75.0

BOX = (
    "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "pts",
    "oreb", "dreb", "ast", "tov", "stl", "blk", "pf",
)  # fmt: skip
TRACK = (
    "trk_touches",
    "trk_passes",
    "trk_secondary_assists",
    "trk_distance",
    "trk_rebound_chances_offensive",
    "trk_rebound_chances_defensive",
    "trk_contested_field_goals_attempted",
    "trk_uncontested_field_goals_attempted",
    "trk_defended_at_rim_field_goals_attempted",
    "trk_defended_at_rim_field_goals_made",
    "hus_contested_shots",
    "hus_contested_shots_3pt",
    "hus_deflections",
    "hus_charges_drawn",
    "hus_screen_assists",
    "hus_loose_balls_recovered_total",
    "hus_box_outs",
)
MATCH = (
    "switches", "help_blocks", "help_fga", "two_fga", "three_fga", "fgm", "fga",
    "assists", "potential_assists", "fouls", "tov",
)  # fmt: skip
PLAYTYPES = (
    "isolation", "prballhandler", "prrollman", "postup", "spotup",
    "handoff", "offscreen", "cut", "transition",
)  # fmt: skip
DEF_PLAYTYPES = ("isolation", "prballhandler", "postup", "spotup")


def season_of(day: date) -> int:
    return day.year if day.month >= 9 else day.year - 1


class Totals:
    """Per player and season, cumulative sums indexed by game day."""

    def __init__(self, rows: Iterable[tuple[int, int, int, Sequence[float]]]) -> None:
        gathered: dict[int, dict[int, list[tuple[int, Sequence[float]]]]] = {}
        for player, season, day, values in rows:
            gathered.setdefault(player, {}).setdefault(season, []).append((day, values))
        self.table: dict[int, dict[int, tuple[list[int], FloatArray]]] = {}
        for player, seasons in gathered.items():
            for season, games in seasons.items():
                games.sort(key=lambda g: g[0])
                self.table.setdefault(player, {})[season] = (
                    [g[0] for g in games],
                    np.cumsum(np.array([g[1] for g in games], dtype=np.float64), axis=0),
                )

    def before(self, player: int, season: int, day: int) -> FloatArray | None:
        found = self.table.get(player, {}).get(season)
        if found is None:
            return None
        k = bisect.bisect_left(found[0], day)
        return found[1][k - 1] if k else None

    def blend(self, player: int, season: int, day: int, carry: float = 0.5) -> FloatArray | None:
        """This season to date plus ``carry`` times the previous season."""
        now = self.before(player, season, day)
        last = self.before(player, season - 1, day)
        if now is None:
            return None if last is None else carry * last
        return now if last is None else now + carry * last


class Store:
    """Every as-of source, loaded once."""

    def __init__(self, data: Path) -> None:
        import duckdb

        _, logs, _ = v2.load_extended_games_and_logs(data, list(range(LOG_FIRST, LAST_SEASON + 1)))
        lines: list[tuple[int, int, int, list[float], str]] = []
        for season, rows in logs.items():
            for row in rows:
                if row.minutes_ms <= 0 or not row.game_id.startswith(("002", "004")):
                    continue
                values = [1.0, row.minutes_ms / 60000.0]
                values += [float(getattr(row, c) or 0) for c in BOX]
                lines.append(
                    (int(row.player_id), season, row.game_date.toordinal(), values, row.team_id)
                )
        lines.sort(key=lambda r: (r[2], r[0]))
        #: (player, season, day, [games, minutes, box...], team) in date order
        self.lines = lines
        self.box = Totals((p, s, d, v) for p, s, d, v, _ in lines)
        self.teams: dict[int, tuple[list[int], list[str]]] = {}
        for player, _, day, _, team in lines:
            days, teams = self.teams.setdefault(player, ([], []))
            days.append(day)
            teams.append(team)
        columns = ", ".join(f"coalesce({c}, 0)" for c in TRACK)
        with duckdb.connect() as db:
            track = db.execute(
                "SELECT person_id, game_date, coalesce(trk_seconds, hus_seconds, 0), "  # noqa: S608
                f"{columns} FROM read_parquet(?) WHERE substr(game_id, 1, 3) IN ('002', '004')",
                [str(data / TRACKING)],
            ).fetchall()
            births = db.execute(
                "SELECT player_id, birth_date FROM read_parquet(?) WHERE birth_date IS NOT NULL",
                [str(data / AGES)],
            ).fetchall()
            sums = ", ".join(f"sum(coalesce({c}_pp, 0) * partial_possessions)" for c in MATCH)
            match = db.execute(
                "SELECT player_id, game_date, sum(partial_possessions), "  # noqa: S608
                f"{sums} FROM read_parquet(?, union_by_name=true) "
                "WHERE partial_possessions > 0 GROUP BY player_id, game_id, game_date",
                [str(data / MATCHUPS / "*.parquet")],
            ).fetchall()
            self.synergy = self._seasonal(db, data / SYNERGY, "")
            self.dribble = self._splits(db, data / DRIBBLE, "dribbles")
            self.defender = self._splits(db, data / DEFENDER, "close_def")
            ncaa = db.execute(
                "SELECT player_id, ncaa_season_end, mins, o_poss, pts, orb, drb, ast, stl, blk, "
                "tov, fgm, fga, tpm, tpa, ftm, fta, rimm, rima FROM read_parquet(?) "
                "ORDER BY ncaa_season_end",
                [str(data / NCAA)],
            ).fetchall()
            combine = db.execute(
                "SELECT player_id, height_wo_shoes, wingspan, standing_reach, weight, "
                "draft_year FROM read_parquet(?)",
                [str(data / COMBINE)],
            ).fetchall()
        #: player -> (draft year, overall pick); files are pinned by sub13_xrapm
        self.draft: dict[int, tuple[int, int]] = {}
        with duckdb.connect() as db:
            for year, digest in DRAFT_SHA256.items():
                path = data / DRAFT / f"draft_{year}.parquet"
                _verify_sha256(path, digest)
                for pid, season, pick in db.execute(
                    "SELECT person_id, season, overall_pick FROM read_parquet(?) "
                    "WHERE person_id IS NOT NULL AND overall_pick IS NOT NULL",
                    [str(path)],
                ).fetchall():
                    self.draft[int(pid)] = (int(season), int(pick))
        self.track = Totals(self._dated(track))
        self.match = Totals(self._dated(match))
        self.birth = {int(p): b.toordinal() for p, b in births}
        #: player -> (ncaa_season_end, values); the last listed season wins
        self.ncaa = {int(r[0]): (int(r[1]), np.array([float(v or 0) for v in r[2:]])) for r in ncaa}
        self.combine = {
            int(r[0]): (
                int(r[5]),
                np.array([np.nan if v is None else float(v) for v in r[1:5]]),
            )
            for r in combine
        }

    @staticmethod
    def _dated(rows: Sequence[Sequence[Any]]) -> Iterable[tuple[int, int, int, list[float]]]:
        for player, played, *values in rows:
            day = played if isinstance(played, date) else date.fromisoformat(str(played)[:10])
            yield int(player), season_of(day), day.toordinal(), [float(v or 0) for v in values]

    @staticmethod
    def _seasonal(db: Any, path: Path, _: str) -> dict[tuple[int, int], Mapping[str, float]]:
        cursor = db.execute("SELECT * FROM read_parquet(?)", [str(path)])
        names = [c[0] for c in cursor.description]
        out: dict[tuple[int, int], Mapping[str, float]] = {}
        for row in cursor.fetchall():
            record = dict(zip(names, row, strict=True))
            key = int(record["player_id"]), int(record["season_end"])
            out[key] = {k: float(v or 0) for k, v in record.items()}
        return out

    @staticmethod
    def _splits(
        db: Any, path: Path, dimension: str
    ) -> dict[tuple[int, int], dict[str, FloatArray]]:
        """(player, season_end) -> range -> [fga, efg points], regular season."""
        rows = db.execute(
            "SELECT player_id, season_end, range_value, sum(fga), sum(fgm + 0.5 * fg3m) "
            "FROM read_parquet(?) WHERE dimension = ? AND lower(season_type) LIKE 'regular%' "
            "GROUP BY ALL",
            [str(path), dimension],
        ).fetchall()
        out: dict[tuple[int, int], dict[str, FloatArray]] = {}
        for player, season, name, fga, made in rows:
            out.setdefault((int(player), int(season)), {})[str(name)] = np.array(
                [float(fga or 0), float(made or 0)]
            )
        return out

    # --- per-player blocks -----------------------------------------------------------

    def age(self, player: int, day: int) -> float:
        born = self.birth.get(player)
        return 26.0 if born is None else (day - born) / 365.25

    def minutes_before(self, player: int, day: int) -> float:
        total = 0.0
        for season, (days, sums) in self.box.table.get(player, {}).items():
            k = bisect.bisect_left(days, day)
            if k and season <= LAST_SEASON:
                total += float(sums[k - 1, 1])
        return total

    def active(self, season: int, day: int) -> list[int]:
        """Players with an NBA game before ``day`` in this or the two previous seasons."""
        return sorted(
            p
            for p, seasons in self.box.table.items()
            if any(
                s in seasons and seasons[s][0][0] < day for s in (season, season - 1, season - 2)
            )
        )

    def box_rates(self, player: int, season: int, day: int) -> FloatArray:
        """Per-36 box rates and minutes per game, shrunk toward zero below 200 minutes."""
        total = self.box.blend(player, season, day)
        if total is None:
            return np.zeros(len(BOX) + 1)
        games, minutes = total[0], total[1]
        out = np.r_[total[2:] * 36.0 / max(minutes, 1.0), minutes / max(games, 1e-9)]
        return np.asarray(out * (minutes / (minutes + 200.0)))

    def bio(self, player: int, season: int, day: int) -> FloatArray:
        """Age, age squared, career minutes, draft pick, and combine size."""
        age = self.age(player, day) - 26.0
        career = self.minutes_before(player, day)
        size = self.combine.get(player)
        if size is None or size[0] > season or not np.isfinite(size[1]).all():
            measured = [0.0, 0.0, 0.0, 0.0, 1.0]
        else:
            height, wing, reach, weight = size[1]
            measured = [height - 78.0, wing - height - 4.0, reach - 103.0, weight - 215.0, 0.0]
        drafted = self.draft.get(player)
        pick = UNDRAFTED_PICK if drafted is None or drafted[0] > season else float(drafted[1])
        fade = 500.0 / (500.0 + career)
        return np.array(
            [
                age,
                age * age / 10.0,
                np.log1p(career),
                float(career < 500),
                np.log(pick),
                np.log(pick) * fade,
                *measured,
            ]
        )

    def tracking(self, player: int, season: int, day: int) -> FloatArray:
        total = self.track.blend(player, season, day)
        if total is None or total[0] <= 0:
            return np.zeros(len(TRACK) + 2)
        minutes = total[0] / 60.0
        rates = total[1:] * 36.0 / minutes * (minutes / (minutes + 200.0))
        made = total[1 + TRACK.index("trk_defended_at_rim_field_goals_made")]
        tried = total[1 + TRACK.index("trk_defended_at_rim_field_goals_attempted")]
        rim = (made + 0.63 * 50.0) / (tried + 50.0) - 0.63
        return np.asarray(np.r_[rates, rim, 1.0])

    def matchup(self, player: int, season: int, day: int) -> FloatArray:
        total = self.match.blend(player, season, day)
        if total is None or total[0] <= 0:
            return np.zeros(len(MATCH) + 2)
        poss = total[0]
        rates = 100.0 * total[1:] / poss * (poss / (poss + 500.0))
        made, tried = total[1 + MATCH.index("fgm")], total[1 + MATCH.index("fga")]
        stopper = (made + 0.47 * 100.0) / (tried + 100.0) - 0.47
        return np.asarray(np.r_[rates, stopper, 1.0])

    def playtypes(self, player: int, season: int) -> FloatArray:
        """Previous season's Synergy shares and efficiency; ``season`` is its season_end."""
        record = self.synergy.get((player, season))
        width = 2 * len(PLAYTYPES) + 2 * len(DEF_PLAYTYPES) + 1
        if record is None:
            return np.zeros(width)
        out: list[float] = []
        for side, kinds in (("off", PLAYTYPES), ("def", DEF_PLAYTYPES)):
            for kind in kinds:
                poss = record.get(f"{side}_{kind}_poss", 0.0)
                points = record.get(f"{side}_{kind}_pts", 0.0)
                ppp = (points + 0.95 * 50.0) / (poss + 50.0) - 0.95
                out += [record.get(f"{side}_{kind}_share", 0.0), ppp]
        return np.array([*out, 1.0])

    def shot_profile(self, player: int, season: int) -> FloatArray:
        """Previous season's self-creation and openness shares with their efficiency."""
        out: list[float] = []
        for table, ranges in (
            (self.dribble, ("0 Dribbles", "7+ Dribbles")),
            (self.defender, ("0-2 Feet - Very Tight", "6+ Feet - Wide Open")),
        ):
            record = table.get((player, season))
            if not record:
                out += [0.0] * (2 * len(ranges) + 1)
                continue
            total = sum(v[0] for v in record.values())
            for name in ranges:
                fga, made = record.get(name, np.zeros(2))
                out += [fga / max(total, 1.0), (made + 0.52 * 50.0) / (fga + 50.0) - 0.52]
            out.append(1.0)
        return np.array(out)

    def college(self, player: int, season: int, day: int) -> FloatArray:
        """NCAA per-100 rates, faded out as NBA minutes accumulate (cold-start only)."""
        found = self.ncaa.get(player)
        if found is None or found[0] > season:
            return np.zeros(12)
        minutes, poss, pts, orb, drb, ast, stl, blk, tov, fgm, fga, tpm, tpa, ftm, fta, *rim = (
            found[1]
        )
        fade = 500.0 / (500.0 + self.minutes_before(player, day))
        per = 100.0 / max(poss, 1.0)
        rates = [
            pts * per, orb * per, drb * per, ast * per, stl * per, blk * per, tov * per,
            (fgm + 0.5 * tpm) / max(fga, 1.0), tpa / max(fga, 1.0),
            (ftm + 7.0) / (fta + 10.0), rim[1] / max(fga, 1.0),
        ]  # fmt: skip
        return np.asarray(np.r_[np.array(rates) * fade, fade])

    def tier_f(self, player: int, season: int, day: int) -> FloatArray:
        """Every richer block: tracking, matchups, last season's splits and college."""
        return np.concatenate(
            [
                self.tracking(player, season, day),
                self.matchup(player, season, day),
                self.playtypes(player, season),
                self.shot_profile(player, season),
                self.college(player, season, day),
            ]
        )
