"""APEX ratings replayed with one part changed, and split into their parts (#1031, #1032).

``python scripts/m15_rating_arms.py BUNDLE OUT ARM LAST`` replays from 1996 to season end LAST.
The builder itself is not changed: every arm swaps settings or inputs around it for one process.
Nothing after June 30 of LAST is read. OUT gets the usual rating files and ``parts.parquet``, which
splits every rating into the prior's stages and the filter's state.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from m15_future_rows import config

from bil.models import bil_joint as bj
from bil.models.apex.config import PRIOR_PENALTIES
from bil.models.apex_upstream import ratings
from bil.models.apex_upstream.minutes import pos_group

STAGES = ("box", "form", "role", "rookie", "tracking")  # in the order the builder makes them
BOX = 44
DEFENSIVE = (4, 5, 6, 7, 8)  # steals, blocks, both rebounds, fouls, after the intercept
TREND_FIRST = 29  # recent less long form of ten rates, none of them defensive
ARMS = ("base", "defence_ridge", "within_position", "slow_drift", "less_trust", "matchup")
MATCHUP = ("two_blend", "three_blend", "assignment", "forced_tov", "matchup_fouls", "no_history")
MATCHUPS = "data/processed/matchups-v2-reviewed"
EVERY_SEASON = 9999
INPUTS = ("enrich_v2", "skeleton", "rotation", "logs", "minutes_v2")


def positions(root: Path, players: np.ndarray, extra: Path | None = None) -> np.ndarray:
    """0 guard, 1 wing, 2 big, by the minutes model's own rule."""
    said: dict[int, int] = {}
    with duckdb.connect() as db:
        for path in (root / "data/processed/nba-enrich-v2/player_index.parquet", extra):
            if path:
                for p, pos, h in db.execute(
                    "SELECT player_id, position, height_in FROM read_parquet(?)", [str(path)]
                ).fetchall():
                    said[int(p)] = pos_group(pos, h)
    return np.array([said.get(int(p), 1) for p in players])


def within(x: np.ndarray, group: np.ndarray) -> np.ndarray:
    """Defensive rates against the player's position, and the position as two more columns.

    The means weigh players by experience, which is known before the day.
    """
    out = np.concatenate([x, np.zeros((len(x), 2), dtype=x.dtype)], axis=1)
    weight = 1.0 - x[:, BOX - 1]  # the last column is 1 / (1 + career possessions / 2500)
    for g in range(3):
        rows = group == g
        if weight[rows].sum() > 0:
            for c in DEFENSIVE:
                out[rows, c] -= np.average(x[rows, c], weights=weight[rows])
    out[:, BOX], out[:, BOX + 1] = group == 0, group == 2
    return out


def widened(stage: type) -> type:
    """The builder's stage, but the box stages also take the two position columns."""

    class Wide(stage):  # type: ignore[misc]
        def __init__(self, k: int, *args: Any, **kwargs: Any) -> None:
            super().__init__(BOX + 2 if k == BOX else k, *args, **kwargs)

    return Wide


def watched(stage: type, seen: list[Any]) -> type:
    """The builder's stage, remembering its last forecast."""

    class Watched(stage):  # type: ignore[misc]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.said: Any = None
            seen.append(self)

        def predict(self, x: Any) -> Any:
            self.said = super().predict(x)
            return self.said

    return Watched


def add_matchups(root: Path, enrich: Path, out: Path, last: int) -> None:
    """The enrichment with six matchup columns, from games strictly before each day (#1031).

    Last season's tracked shot defence counts as 250 attempts. Rates use this and last season,
    last season at half weight, shrunk with 500 matchup possessions to the average until then.
    """
    files = [str(root / MATCHUPS / f"{y}.parquet") for y in range(2017, last)]
    with duckdb.connect(config={"memory_limit": "3GB", "threads": 4}) as db:
        db.execute(
            """CREATE TABLE g AS SELECT player_id::BIGINT p, game_date::DATE d,
              substr(game_id, 4, 2)::INT + 2001 AS s,
              two_fga, two_fgm, three_fga, three_fgm, tov, fouls, fga_pp AS pp,
              usage_weighted AS uw, usage_pp AS up
            FROM read_parquet(?) WHERE status = 'observed'""",
            [files],
        )
        # The league's own averages, also from earlier days only.
        db.execute("""CREATE TABLE lg AS SELECT d, s,
              sum(sum(two_fgm)) OVER w / sum(sum(two_fga)) OVER w AS two,
              sum(sum(three_fgm)) OVER w / sum(sum(three_fga)) OVER w AS three,
              sum(sum(tov)) OVER w / sum(sum(pp)) OVER w AS tov,
              sum(sum(fouls)) OVER w / sum(sum(pp)) OVER w AS fouls,
              sum(sum(uw)) OVER w / sum(sum(up)) OVER w AS usage
            FROM g GROUP BY d, s WINDOW w AS (ORDER BY d)""")
        sums = ", ".join(
            f"sum({c}) AS {c}"
            for c in (
                "two_fga",
                "two_fgm",
                "three_fga",
                "three_fgm",
                "tov",
                "fouls",
                "pp",
                "uw",
                "up",
            )
        )
        db.execute(f"CREATE TABLE season AS SELECT p, s, {sums} FROM g GROUP BY ALL")
        running = sums.replace(") AS", ") OVER (PARTITION BY p, s ORDER BY d) AS")
        db.execute(f"CREATE TABLE so_far AS SELECT p, s, d, {running} FROM g")

        def both(c: str) -> str:
            return f"(coalesce(n.{c}, 0) + 0.5 * coalesce(o.{c}, 0))"

        def made(kind: str, prior: str) -> str:  # positive: fewer makes than the average allows
            now = f"coalesce(n.{kind}_fga, 0)"
            miss = f"100 * ({now} * l.{kind} - coalesce(n.{kind}_fgm, 0))"
            return f"(250 * e.{prior} + coalesce({miss}, 0)) / (250 + {now})"

        def rate(top: str, under: str, mean: str) -> str:
            return f"coalesce(({both(top)} - l.{mean} * {both(under)}) / (500 + {both(under)}), 0)"

        db.execute(
            f"""COPY (SELECT e.*, ({made("two", "two_d")})::FLOAT AS two_blend,
              ({made("three", "perim_3pt_d")})::FLOAT AS three_blend,
              ({rate("uw", "up", "usage")})::FLOAT AS assignment,
              ({rate("tov", "pp", "tov")})::FLOAT AS forced_tov,
              ({rate("fouls", "pp", "fouls")})::FLOAT AS matchup_fouls,
              (e.season_end >= 2018 AND e.two_d = 0 AND e.perim_3pt_d = 0 AND n.p IS NULL
                AND o.p IS NULL)::INT::FLOAT AS no_history
            FROM read_parquet('{enrich}') e
            ASOF LEFT JOIN so_far n ON n.p = e.player_id AND n.s = e.season_end
              AND n.d < e.game_date::DATE
            LEFT JOIN season o ON o.p = e.player_id AND o.s = e.season_end - 1
            ASOF LEFT JOIN lg l ON l.d < e.game_date::DATE
            WHERE e.season_end <= {last} ORDER BY e.game_date, e.player_id)
            TO '{out}' (FORMAT parquet)"""
        )


def swap(arm: str, cfg: Any, put: Callable[[Any, str, Any], None]) -> None:
    """Install ``arm``. ``put`` sets an attribute and restores it afterwards."""
    settings = bj.SETTINGS
    if arm == "slow_drift":
        f = settings.filter
        slow = replace(f, day_offense=f.day_offense / 4, day_defense=f.day_defense / 4)
        put(bj, "SETTINGS", replace(settings, filter=slow))
    elif arm == "less_trust":
        noise = tuple(tuple(1.5 * v for v in row) for row in settings.noise)
        put(bj, "SETTINGS", replace(settings, noise=noise))
    elif arm == "defence_ridge":
        o, d = PRIOR_PENALTIES["box44"]
        put(ratings, "PRIOR_PENALTIES", PRIOR_PENALTIES | {"box44": (o, 4 * d)})
    elif arm == "within_position":
        players = np.load(cfg.out / "players_2027.npy")
        newcomers = cfg.newcomers / "players.parquet" if cfg.newcomers else None
        group = positions(cfg.root, players, newcomers)
        stream = ratings.pure.stream_box_features

        def by_position(*args: Any) -> Iterator[tuple[int, int, np.ndarray]]:
            for season, day, x in stream(*args):
                yield season, day, within(x, group)

        put(ratings.pure, "stream_box_features", by_position)
        put(ratings, "PriorStage", widened(ratings.PriorStage))
    elif arm == "matchup":
        path = cfg.out / "enrich_v2_2027.parquet"
        source = path.resolve()
        path.unlink()
        add_matchups(cfg.root, source, path, cfg.day.year)
        put(ratings, "TRACKING_CURATED_COLS", (*ratings.TRACKING_CURATED_COLS, *MATCHUP))
    elif arm != "base":
        raise ValueError(f"unknown arm {arm}")


class EveryBirthday:
    """The builder's connection, reading all birth dates although the replay stops early.

    The age table lists some players from a later season than their first game, so the builder's own
    cut at the last season would lose the age of players such as Wembanyama.
    """

    def __init__(self, con: Any) -> None:
        self.con = con

    def execute(self, sql: str, values: Any = None) -> Any:
        if "first_season <= ?" in sql:
            values = [values[0], EVERY_SEASON]
        return self.con.execute(sql, values) if values is not None else self.con.execute(sql)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.con, name)


def replay(cfg: Any, arm: str, last: int, install: Any = swap) -> None:
    """One replay through season end ``last`` into ``cfg.out``, whose inputs are in place."""
    held: list[tuple[Any, str, Any]] = []

    def put(owner: Any, name: str, value: Any) -> None:
        held.append((owner, name, getattr(owner, name)))
        setattr(owner, name, value)

    players = np.load(cfg.out / "players_2027.npy")
    shrink = bj.SETTINGS.filter.shrink
    seen: list[Any] = []
    parts: list[pd.DataFrame] = []
    snapshot = ratings.extract_snapshot
    today: dict[str, int] = {}
    clock: Any = None

    def step(state: Any, filters: Any, year: int, day: int, *args: Any, **kwargs: Any) -> Any:
        today.update(season_end=year + 1, day=day)
        return clock(state, filters, year, day, *args, **kwargs)

    def split(state: Any, filters: Any, who: Any, p_o: Any, p_d: Any, *args: Any) -> Any:
        out = snapshot(state, filters, who, p_o, p_d, *args)
        if today["season_end"] >= 2017:
            rows = state.players
            table = {"player": players[rows], "o": out[0][rows], "d": out[1][rows]}
            left = {"o": out[0][rows].copy(), "d": out[1][rows].copy()}
            for name, stage in zip(STAGES, seen, strict=False):
                for side, said in zip("od", stage.said, strict=True):
                    v = said[rows, 0] * (shrink if name == "box" else 1.0)
                    v = v - v.mean()
                    table[f"{side}_{name}"] = v
                    left[side] -= v
            table |= {"o_state": left["o"], "d_state": left["d"]}
            parts.append(pd.DataFrame(table).astype({"player": "int64"}).assign(**today))
        return out

    cfg = replace(cfg, day=date(last, 6, 30))
    try:
        install(arm, cfg, put)
        clock = ratings.step_state_clock  # an arm may have wrapped it
        put(ratings, "PriorStage", watched(ratings.PriorStage, seen))
        put(ratings, "step_state_clock", step)
        put(ratings, "extract_snapshot", split)
        put(ratings, "MAX_S", last)
        run = ratings._replay
        put(ratings, "_replay", lambda c, con: run(c, EveryBirthday(con)))
        ratings.build_ratings(cfg)
    finally:
        for owner, name, value in reversed(held):
            setattr(owner, name, value)
    table = pd.concat(parts, ignore_index=True).drop_duplicates(["season_end", "day", "player"])
    table.to_parquet(cfg.out / "parts.parquet", index=False)


def prepare(bundle: Path, out: Path) -> Any:
    """A new folder that links the bundle's inputs and gets its own ratings."""
    out.mkdir(parents=True)
    for name in ("panels", "players_2027.npy", *(f"{n}_2027.parquet" for n in INPUTS)):
        (out / name).symlink_to((bundle / name).resolve())
    return config(bundle, out)


if __name__ == "__main__":
    bundle_, out_, arm_, last_ = sys.argv[1:]
    replay(prepare(Path(bundle_).resolve(), Path(out_).resolve()), arm_, int(last_))
