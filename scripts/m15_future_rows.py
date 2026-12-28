"""Do later games change earlier APEX inputs? Reruns the upstream builders to find out (#1001).

``features BUNDLE OUT DAY``: rebuild possessions, rosters and enrichment as of an earlier day.
``ratings BUNDLE OUT DAY``: replay all 31 seasons with every result from DAY on altered (25 min).
``minutes BUNDLE OUT DAY``: rebuild the minutes model with later boxes and reports altered (4 min).

Both compare with the finished BUNDLE and never write into it. OUT must be a new folder.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from bil.models.apex_upstream import features, minutes, ratings
from bil.models.apex_upstream.config import BuildConfig

KEYS = {
    "enrich_v2": ("season_end", "game_date", "player_id"),
    "skeleton": ("season_end", "game_date", "player_id"),
    "roster": ("season_end", "game_date", "player_id"),
    "rotation": ("game_date", "game_id", "team_id", "player_id"),
    "logs": ("game_date", "game_id", "player_id"),
    "minutes_v2": ("game_id", "team_id", "player_id"),
    "ratings_apex_daily": ("season_end", "game_date", "player_id"),
    "team_apex_daily": ("season_end", "game_date", "team_id"),
}


def config(bundle: Path, out: Path) -> BuildConfig:
    said = json.loads((bundle / "upstream.json").read_text())
    ft = next(p for p in said["source_sha256"] if p.endswith("possession_segment.parquet"))
    return BuildConfig(
        root=Path.cwd(),
        refresh=Path(said["live_refresh_dir"]),
        out=out,
        snapshots=Path(said["snapshots"]),
        panels=Path(said["historical_panels"]),
        ft_dir=Path(ft).parent,
        day=date.fromisoformat(said["day"]),
        standins=frozenset(said["standins"]),
    )


def compare(old: Path, new: Path, name: str, before: date, through: bool = True) -> dict[str, Any]:
    """Rows of ``name`` up to ``before`` that differ in any column, and rows in one file only."""
    keys, sign = KEYS[name], "<=" if through else ">"
    with duckdb.connect() as db:
        for view, folder in (("a", old), ("b", new)):
            db.execute(
                f"CREATE VIEW {view} AS SELECT * FROM '{folder / f'{name}_2027.parquet'}' "
                f"WHERE game_date::DATE {sign} DATE '{before}'"
            )
        types = dict(db.execute("SELECT column_name, column_type FROM (DESCRIBE a)").fetchall())
        columns = [c for c in types if c not in keys]
        if set(db.table("b").columns) != set(types):
            raise ValueError(f"{name}: columns differ")
        # Sums taken in another order differ in the last digit.
        gap = (
            " OR ".join(
                f'(a."{c}" IS DISTINCT FROM b."{c}"'
                + (
                    f' AND abs(a."{c}" - b."{c}") > 1e-9 * greatest(1, abs(a."{c}"))'
                    if types[c] in ("DOUBLE", "FLOAT")
                    else ""
                )
                + ")"
                for c in columns
            )
            or "false"
        )
        joined = " AND ".join(f"a.{k} = b.{k}" for k in keys)
        n, differ, only_a, only_b = db.execute(f"""
            SELECT count(*), count(*) FILTER (a.{keys[0]} IS NOT NULL AND b.{keys[0]} IS NOT NULL
                       AND ({gap})),
                count(*) FILTER (b.{keys[0]} IS NULL), count(*) FILTER (a.{keys[0]} IS NULL)
            FROM a FULL JOIN b ON {joined}""").fetchall()[0]
    return {"rows": n, "differ": differ, "only_in_bundle": only_a, "only_in_rebuild": only_b}


def rebuild_features(bundle: Path, out: Path, day: date) -> dict[str, Any]:
    """Everything up to ``day`` must be the same when the later games are not there yet."""
    out.mkdir(parents=True)
    for name in ("minutes_v2_2027.parquet", "game_context.parquet"):
        (out / name).symlink_to((bundle / name).resolve())
    features.build_features(replace(config(bundle, out), day=day))
    found: dict[str, Any] = {
        name: compare(bundle, out, name, day)
        for name in ("logs", "skeleton", "roster", "rotation", "enrich_v2")
    }
    with np.load(bundle / "panels/2026.npz") as a, np.load(out / "panels/2026.npz") as b:
        n, m = len(b["day"]), len(b["idx"])
        same = all(
            np.array_equal(a[k][: m if k in ("idx", "ft", "base", "off", "defn") else n], b[k])
            for k in b.files
        )
        found["possessions"] = {"rows": n, "later_rows": len(a["day"]) - n, "same": same}
    return found


def rebuild_ratings(bundle: Path, out: Path, day: date) -> dict[str, Any]:
    """Alter results from ``day`` on. Ratings up to that day are made before its games."""
    out.mkdir(parents=True)
    (out / "panels").mkdir()
    for file in bundle.glob("*.parquet"):
        if not file.name.startswith(("ratings_", "team_", "gold_", "enrich_")):
            (out / file.name).symlink_to(file.resolve())
    (out / "players_2027.npy").symlink_to((bundle / "players_2027.npy").resolve())
    first = day.toordinal()
    for y in range(1996, 2027):
        source, target = bundle / f"panels/{y}.npz", out / f"panels/{y}.npz"
        with np.load(source) as panel:
            if panel["day"].max() < first:
                target.symlink_to(source.resolve())
                continue
            held = {k: panel[k] for k in panel.files}
        held["Y"] = np.where((held["day"] >= first)[:, None], 1.5 * held["Y"], held["Y"])
        np.savez(target, **held)
    with duckdb.connect() as db:
        file = bundle / "enrich_v2_2027.parquet"
        altered = ", ".join(
            f"if(game_date::DATE > DATE '{day}', {c} * 1.5 + 0.1, {c})::FLOAT {c}"
            for c in db.read_parquet(str(file)).columns
            if c not in KEYS["enrich_v2"]
        )
        db.execute(
            f"COPY (SELECT season_end, game_date, player_id, {altered} FROM '{file}') "
            f"TO '{out / file.name}' (FORMAT parquet)"
        )
    original = ratings._load_box_logs

    def later_boxes_altered(*args: Any, **kwargs: Any) -> Any:
        logs = original(*args, **kwargs)
        logs.values[logs.day >= first] *= 1.5
        return logs

    ratings._load_box_logs = later_boxes_altered  # type: ignore[assignment]
    try:
        ratings.build_ratings(config(bundle, out))
    finally:
        ratings._load_box_logs = original
    names = ("ratings_apex_daily", "team_apex_daily")
    return {f"{n}:through": compare(bundle, out, n, day) for n in names} | {
        f"{n}:after": compare(bundle, out, n, day, through=False) for n in names
    }


def alter_minutes_inputs(data: dict[str, pd.DataFrame], day: date) -> dict[str, pd.DataFrame]:
    """From ``day`` on: turn each team's minutes round and swap starters and bench.

    Injury reports change only after ``day``, because that day's own reports are pregame inputs.
    """
    when = data["games"].set_index("game_id").game_date
    first = pd.Timestamp(day)
    box, app, inj = data["box"].copy(), data["app"].copy(), data["inj"]
    late = box.game_id.map(when) >= first
    sides = box[late].groupby(["game_id", "team_id"]).minutes
    order = sides.rank(method="first").astype(int)
    held = dict(zip(zip(box.game_id[late], box.team_id[late], order, strict=True),
                    box.minutes[late], strict=True))  # fmt: skip
    turned = sides.transform("size") + 1 - order
    box.loc[late, "minutes"] = [
        held[k] for k in zip(box.game_id[late], box.team_id[late], turned, strict=True)
    ]
    late = app.game_id.map(when) >= first
    app.loc[late, "started"] = ~app.loc[late, "started"].astype(bool)
    return data | {"box": box, "app": app, "inj": inj[~(inj.game_id.map(when) > first)]}


def minutes_panel(cfg: BuildConfig, day: date | None) -> pd.DataFrame:
    data = minutes.load_all_inputs(cfg)
    if day:
        data = alter_minutes_inputs(data, day)
    return minutes.build_feature_panel(data, minutes.load_shared_minutes_2027(cfg), cfg.standins)


def same_rows(a: pd.DataFrame, b: pd.DataFrame, columns: list[str]) -> dict[str, int]:
    """Exact comparison of ``columns``, row by row."""
    keys = list(KEYS["minutes_v2"])
    both = a[keys + columns].merge(b[keys + columns], on=keys, how="outer", indicator=True)
    here = both[both._merge == "both"]
    differ = np.zeros(len(here), dtype=bool)
    for c in columns:
        x, y = here[f"{c}_x"], here[f"{c}_y"]
        differ |= ((x != y) & ~(x.isna() & y.isna())).to_numpy()
    return {
        "rows": len(here),
        "differ": int(differ.sum()),
        "only_in_bundle": int((both._merge == "left_only").sum()),
        "only_in_rebuild": int((both._merge == "right_only").sum()),
    }


def rebuild_minutes(bundle: Path, out: Path, day: date) -> dict[str, Any]:
    """The inputs and forecasts of every game up to ``day`` must not move."""
    out.mkdir(parents=True)
    (out / "game_context.parquet").symlink_to((bundle / "game_context.parquet").resolve())
    cfg = config(bundle, out)
    with ProcessPoolExecutor(2) as pool:
        plain, altered = pool.map(minutes_panel, (cfg, cfg), (None, day))
    scored = minutes.run_walk_forward(altered)
    scored[scored.season_end >= 2017].to_parquet(out / "minutes_v2_2027.parquet", index=False)
    saved = pd.read_parquet(bundle / "minutes_v2_2027.parquet")
    forecasts = ["p_play", "cond_min", "p_start", "min_t30"]
    found = {}
    for name, a, b, columns in (
        ("inputs", plain, altered, minutes.FEATURES),
        ("forecasts", saved, scored[scored.season_end >= 2017], forecasts),
    ):
        for part, keep in (("through", True), ("after", False)):
            x, y = (f[(pd.to_datetime(f.game_date) <= pd.Timestamp(day)) == keep] for f in (a, b))
            found[f"{name}:{part}"] = same_rows(x, y, columns)
    return found


if __name__ == "__main__":
    mode, bundle_, out_, day_ = sys.argv[1:]
    run = {"features": rebuild_features, "ratings": rebuild_ratings, "minutes": rebuild_minutes}[
        mode
    ]
    result = run(Path(bundle_).resolve(), Path(out_).resolve(), date.fromisoformat(day_))
    print("RESULT " + json.dumps({"mode": mode, "day": day_, **result}))
