"""Research only: joint possession-level piRAPM for VORP.app's 2026-27 NBA preview.

No external ratings, source labels, projected minutes, or market information here.
The target roster is just a vector of NBA ids. See docs/research/vorp-xpm.md.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
from scipy import sparse
from scipy.linalg import solve

from bil.features.recovered import _box_logs, recovered_sources, season_sources

COUNTS = "min poss fgm fga fg3m fg3a ftm fta oreb dreb ast tov stl blk pf pts pfd".split()
DATA = Path("data")
OUT = DATA / "interim/vorp-2026"


def prepare(data: Path, out: Path) -> None:
    """Collapse repeated lineup matchups within games, preserving the normal equations."""
    out.mkdir(parents=True, exist_ok=True)
    sources = sorted(season_sources() + recovered_sources(), key=lambda s: s.year)
    if [s.year for s in sources] != list(range(2003, 2026)):
        raise ValueError("unexpected season coverage")
    boxes, groups = [], []
    # Keep nested arrays inside DuckDB: two million Python object arrays are
    # unnecessary; avoid a native shutdown crash observed on Python 3.14.
    columns = [f"{side}{i}" for side in "od" for i in range(1, 6)]
    lineup = ",".join(f"{col[0]}[{col[1]}] AS {col}" for col in columns)
    with duckdb.connect(config={"threads": 4}) as db:
        for s in sources:
            base = data / "processed" / s.label
            split = data / "processed/stint-split-history-v1/ftaware" / s.label
            box = db.execute(
                f"""SELECT game_id::BIGINT game, game_date, player_id::INT player_id,
                season-1 as year, {",".join(COUNTS)} FROM read_parquet(?)
                WHERE left(game_id,3) IN ('002','004','005')""",
                [str(_box_logs(s, data))],
            ).df()
            g = db.execute(
                f"""SELECT game, year, h, home, n, pts, {lineup} FROM (
                SELECT game_id::BIGINT game, season_start_year AS year,
                CASE WHEN neutral_site THEN 0 WHEN offense_team_id=home_team_id THEN 1 ELSE -1 END h,
                home_team_id::BIGINT home,
                if(offense_team_id=home_team_id,home_players,away_players)::INTEGER[5] AS o,
                if(offense_team_id=home_team_id,away_players,home_players)::INTEGER[5] AS d,
                sum(possession_weight_ftaware) AS n, sum(control_points) AS pts
                FROM read_parquet(?) r JOIN read_parquet(?) l USING(game_id,stream_revision,stint_seq)
                JOIN read_parquet(?) g USING (game_id)
                GROUP BY ALL) ORDER BY game, o, d""",
                [
                    str(split / "possession_segment.parquet"),
                    str(split / "stint_ledger.parquet"),
                    str(base / s.pilot_build / "game.parquet"),
                ],
            ).df()
            count, points = db.execute(
                """SELECT count(distinct (game_id,stream_revision, possession_seq)),sum(control_points) FROM read_parquet(?)""",
                [str(split / "possession_segment.parquet")],
            ).fetchone()
            if (
                not np.isclose(g.n.sum(), count, rtol=0, atol=1e-6)
                or g.pts.sum() != points
                or not box.year.eq(s.year).all()
            ):
                raise ValueError((s.label, g.n.sum(), count, g.pts.sum(), points))
            boxes.append(box)
            groups.append(g)
    b = pd.concat(boxes).sort_values(["player_id", "game_date", "game"]).reset_index(drop=True)
    if b.duplicated(["player_id", "game"]).any() or b[COUNTS].isna().any().any():
        raise ValueError("incomplete boxes")
    b.to_parquet(out / "boxes.parquet")
    g = pd.concat(groups, ignore_index=True)
    ids = g[columns].to_numpy(dtype=np.int64)
    key = pd.Index(b.player_id.astype(np.int64) * 100_000_000 + b.game)
    row = key.get_indexer((ids * 100_000_000 + g.game.to_numpy()[:, None]).ravel()).reshape(
        ids.shape
    )
    good = (row >= 0).all(1)
    if not good.all() or (g.n <= 0).any() or (np.diff(np.sort(ids, axis=1), axis=1) == 0).any():
        raise ValueError("need positive exposure and ten distinct matched players")
    print("possessions", g.n.sum(), "without all ten boxes", g.n[~good].sum(), "groups", good.sum())
    np.savez(
        out / "panel.npz",
        row=row[good].astype(np.int32),
        **{k: g[k].to_numpy()[good] for k in ["year", "home", "h", "n", "pts"]},
    )


# Fixed weak starting line per 100, not estimated on future games.
START = dict(
    zip(COUNTS, [48, 100, 8, 17, 2, 6, 3.5, 4.5, 2, 6, 4.5, 3, 1.5, 1, 4.5, 21.5, 4], strict=True)
)


def rolling(b: pd.DataFrame, half: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Count history through yesterday, plus each player's final state at last appearance."""
    if (
        not b.index.equals(pd.RangeIndex(len(b)))
        or not pd.MultiIndex.from_frame(b[["player_id", "game_date"]]).is_monotonic_increasing
    ):
        raise ValueError("need player, date order")
    clock = (b.game_date - pd.Timestamp("2015-01-01")).dt.days.to_numpy()
    weight = np.exp2(clock / half)
    values = b[COUNTS].mul(weight, axis=0)
    cumulative = values.groupby(b.player_id, sort=False).cumsum()
    before = cumulative.groupby(b.player_id, sort=False).shift(fill_value=0)
    # A suspended game and another game can share the box date.
    day_start = ~b.duplicated(["player_id", "game_date"])
    before = before.iloc[np.maximum.accumulate(np.where(day_start, b.index, 0))].reset_index(
        drop=True
    )
    last = ~b.duplicated("player_id", keep="last")
    final = cumulative[last].div(weight[last], axis=0).set_axis(b.player_id[last])
    return before.div(weight, axis=0), final


def demographics(data: Path, b: pd.DataFrame) -> pd.DataFrame:
    root = data / "processed"
    players = pd.read_parquet(root / "nba-enrich-v2/player_index.parquet").set_index("player_id")
    born = pd.read_parquet(root / "player-age-v2-2026-11-29/player_age.parquet").set_index(
        "player_id"
    )
    first = b.groupby("player_id").year.min()
    info = players[["height_in", "position"]].reindex(first.index)
    dob = pd.to_datetime(born.birth_date.reindex(first.index))
    info["birth"] = (dob.dt.year + (dob.dt.dayofyear - 1) / 365.25).fillna(first - 21)
    info["height_in"] = info.height_in.fillna(79)
    info["guard"] = info.position.fillna("").str.startswith("G").astype(float)
    info["center"] = info.position.fillna("").str.startswith("C").astype(float)
    return info.drop(columns="position")


def skills(counts: pd.DataFrame, info: pd.DataFrame, pad: float) -> pd.DataFrame:
    """Only box statistics, age and position. Higher defense always means better."""
    line = counts.add(pd.Series(START) * pad / 100).mul(100 / (counts.poss + pad), axis=0)
    s = line[
        [
            "pts",
            "ast",
            "tov",
            "oreb",
            "dreb",
            "stl",
            "blk",
            "pf",
            "pfd",
            "fta",
            "fg3a",
            "fg3m",
            "fga",
        ]
    ].copy()
    s["ts"] = line.pts / (2 * (line.fga + 0.44 * line.fta)).clip(lower=0.1)
    s["age"] = info.age
    s["young"] = (27 - info.age).clip(lower=0) ** 2
    s["old"] = (info.age - 27).clip(lower=0) ** 2
    return s.join(info[["height_in", "guard", "center"]])


def features(
    data: Path, b: pd.DataFrame, half: float, pad: float
) -> tuple[pd.DataFrame, pd.DataFrame]:
    before, final = rolling(b, half)
    demo = demographics(data, b)
    now = demo.loc[b.player_id].reset_index(drop=True)
    now["age"] = b.year + 1.1 - now.birth
    demo["age"] = 2027.1 - demo.birth
    return skills(before, now, pad), skills(final, demo, pad)


def indicators(codes: np.ndarray, width: int) -> sparse.csr_matrix:
    n, k = codes.shape
    return sparse.csr_matrix(
        (np.ones(n * k), codes.ravel(), np.arange(0, n * k + 1, k)), shape=(n, width)
    )


def equations(panel: dict, b: pd.DataFrame, stats: pd.DataFrame, years: float) -> tuple:
    """All seasons jointly. Block cross-products keep the ten indicator columns sparse."""
    players, ids = np.unique(b.player_id.to_numpy(), return_inverse=True)
    rows = panel["row"]
    n = len(rows)
    season = panel["year"] - 2003
    h = panel["h"].astype(float)
    home = np.unique(panel["home"], return_inverse=True)[1]
    team = indicators(home[:, None], int(home.max()) + 1).multiply(h[:, None])
    k = len(players)
    x = sparse.hstack(
        [
            indicators(season[:, None], 23),
            team,
            indicators(ids[rows[:, :5]], k),
            -indicators(ids[rows[:, 5:]], k),
        ],
        format="csr",
    )
    w = panel["n"] * np.exp2((season - 22) / years)
    y = panel["pts"] * 100 / panel["n"]
    wx = x.multiply(w[:, None]).tocsr()
    xx = (x.T @ wx).toarray()
    xy = x.T @ (w * y)
    z = stats.to_numpy(float)
    nz = 2 * z.shape[1] + 1
    zz = np.zeros((nz, nz))
    zy = np.zeros(nz)
    xz = np.zeros((x.shape[1], nz))
    for start in range(0, n, 50000):
        part = slice(start, start + 50000)
        r = rows[part]
        design = np.column_stack((h[part], z[r[:, :5]].sum(axis=1), -z[r[:, 5:]].sum(axis=1)))
        zz += design.T @ (w[part, None] * design)
        zy += design.T @ (w[part] * y[part])
        xz += wx[part].T @ design
    return players, np.block([[xx, xz], [xz.T, zz]]), np.r_[xy, zy]


def posterior(eq: tuple, future: pd.DataFrame, penalty: float) -> pd.DataFrame:
    players, gram, rhs = eq
    k, p = len(players), future.shape[1]
    ctx = len(rhs) - 2 * k - 2 * p - 1
    # Variance components in equivalent unit possessions; only intercepts unpenalized.
    reg = np.r_[
        np.zeros(23),
        np.full(ctx - 23, 80000.0),
        np.full(2 * k, penalty),
        500.0,
        np.full(2 * p, 30000.0),
    ]
    beta = solve(gram + np.diag(reg), rhs, assume_a="pos")
    result = pd.DataFrame(index=future.index)
    for i, side in enumerate(("off", "def")):
        result[side + "_rapm"] = pd.Series(
            beta[ctx + i * k : ctx + (i + 1) * k], index=players
        ).reindex(future.index, fill_value=0)
        result[side + "_box"] = future.to_numpy() @ beta[-2 * p :].reshape(2, p)[i]
    return result


def build(
    data: Path,
    out: Path,
    rookie: pd.DataFrame | None = None,
    half: float = 1200,
    pad: float = 1300,
    years: float = 5,
) -> pd.DataFrame:
    b = pd.read_parquet(out / "boxes.parquet")
    with np.load(out / "panel.npz") as f:
        panel = dict(f)
    stats, future = features(data, b, half, pad)
    if rookie is not None:
        info = rookie.copy()
        info["guard"] = (info.height_in <= 77).astype(float)
        info["center"] = (info.height_in >= 82).astype(float)
        future = pd.concat([future, skills(info[COUNTS], info, 0)])
    if not future.index.is_unique or not np.isfinite(future).all().all():
        raise ValueError("invalid projections")
    scale = stats.std().clip(lower=1e-6)
    center = stats.mean()
    stats = ((stats - center) / scale).clip(-5, 5)
    future = ((future - center) / scale).clip(-5, 5)
    eq = equations(panel, b, stats, years)
    result = posterior(eq, future, 16000)
    # Approximate the replacement offset relative to the possession-weighted reference five.
    exposure = b[b.year == 2025].groupby("player_id").poss.sum()
    for side in ("off", "def"):
        raw = result[side + "_rapm"] + result[side + "_box"]
        result[side] = raw - np.average(raw.loc[exposure.index], weights=exposure) + 1.2
    return result
