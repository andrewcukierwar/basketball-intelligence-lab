"""The wide part of the EPM replica's prior: every count we hold, at three memories (#1047).

No single one of these inputs matters much, and picking among them does no better on players left out
than keeping all under one penalty. ``m15_epm_daily.py`` calls this module; it has no command line.
Counts read here come from the same files as ``m15_epm_daily_inputs.py``.
"""

from __future__ import annotations

from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import duckdb
import m15_epm_daily_inputs as inputs
import numpy as np

from bil.models import epm_daily as ed

# Half-life in possessions and padding in possessions
MEMORIES = ((250, 250), (800, 500), (4000, 1000), (20000, 2000))
CHUNK = 15
SIGN = {"trk": "trk_touches", "hus": "hus_contested_shots"}
FEEDS = {
    "box rim_defended",
    "box second_assists",
    "box touches",
}  # box rows that come from tracking

Counts = dict[str, tuple[np.ndarray, np.ndarray]]


def camel(name: str) -> str:
    """A tracking column's name in the league's files."""
    first, *rest = name.removeprefix("trk_").split("_")
    return first + "".join(w.capitalize() for w in rest)


def recorded(v: np.ndarray, sign: np.ndarray, game: np.ndarray, season: np.ndarray) -> np.ndarray:
    """Rows whose game has the sign of its feed, in seasons that counted this at all."""
    _, of = np.unique(game, return_inverse=True)
    out: np.ndarray = (np.bincount(of, sign)[of] > 0) & (np.bincount(season, v)[season] > 0)
    return out


def one_unit(v: np.ndarray, of: np.ndarray, season: np.ndarray, usual: np.ndarray) -> np.ndarray:
    """A feed's count at the same league rate in every season: feeds change what they count."""
    rate = np.bincount(season, v) / np.maximum(np.bincount(season, of), 1e-9)
    level = v[usual].sum() / max(of[usual].sum(), 1e-9)
    if level == 0:
        level = rate.max()
    out: np.ndarray = v * np.where(rate > 0, level / np.maximum(rate, 1e-12), 1.0)[season]
    return out


def own_counts(data: Any) -> Counts:
    """What a player did, per possession or per chance: play-by-play, tracking, hustle, box score."""
    t, off, dfn = data.t, data.t.off, data.t.dfn
    c: Counts = {}
    a = np.load(data.out / "plays.npy")
    at = inputs.rows_of(a[:, 0].astype(np.int64) * inputs.GAME + a[:, 1].astype(np.int64), t.id)
    q = np.where((at >= 0)[:, None], a[at, 2:], 0)
    games = np.unique(a[:, 0]).astype(np.int64)
    played = np.where(np.isin(t.r["game"], games), off, 0)
    w = {k: q[:, i] for i, k in enumerate(inputs.PLAYS)}
    c |= {f"plays {k}": (v, played) for k, v in w.items()}
    for z in inputs.ZONES:
        c[f"plays {z} pct"] = (w[f"{z}_made"], w[f"{z}_tries"])
        c[f"plays {z} assisted share"] = (w[f"{z}_assisted"], w[f"{z}_made"])
    path = data.src["hustle"]
    names = [n for n, kind, *_ in duckdb.sql(f"DESCRIBE SELECT * FROM '{path}'").fetchall() if kind == "DOUBLE"]  # fmt: skip
    h = duckdb.sql(f"SELECT game_id::BIGINT * {inputs.GAME} + person_id k, {', '.join(names)} FROM '{path}'").fetchnumpy()  # fmt: skip
    names = [k for k in names if "speed" not in k]
    at = inputs.rows_of(np.asarray(h["k"]), t.id)
    v = {k: np.nan_to_num(np.where(at >= 0, np.ma.filled(h[k].astype(float), 0)[at], 0)) for k in names}  # fmt: skip
    # This season's tracking comes from its own files
    tracked = [k for k in names if k.startswith("trk_")]
    key, late = inputs.tracking(Path(data.src["late_tracking"]), [camel(k) for k in tracked])
    at = inputs.rows_of(key, t.id)
    for j, k in enumerate(tracked):
        v[k] = np.where(at >= 0, late[at, j], v[k])
    for k in names:
        # A game was recorded if anybody touched the ball, or contested a shot
        held = recorded(v[k], v[SIGN[k[:3]]], t.r["game"], t.r["season"])
        c[k] = (np.where(held, v[k], 0), np.where(held, (off + dfn) / 2, 0))
    for k in t.r:
        if k.startswith("n_") and f"d_{k[2:]}" in t.r:
            c[f"box {k[2:]}"] = (t.n(k), np.where(np.isfinite(t.r[k]), t.n(f"d_{k[2:]}"), 0))
    for k in FEEDS & set(c) | set(names):
        c[k] = (one_unit(*c[k], t.r["season"], data.before), c[k][1])
    c["minutes a game"] = (t.r["m"], np.ones(len(off)))
    c["pace"] = (off, t.r["m"])
    c["home"] = (t.r["home"] * off, off)
    c["playoffs"] = (t.r["playoffs"] * off, off)
    return c


def lineups(job: tuple[str, Path, int, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """A season's company by player and day: profiles of opponents and teammates, and results."""
    panels, out, y, usual = job
    width = len(usual)
    key = np.load(out / "profile-keys.npy")
    profile = np.load(out / "profiles.npy", mmap_mode="r")
    with np.load(Path(panels) / f"{y - 1}.npz") as z:
        idx, share, result = z["idx"], z["base"], z["Y"]
        day = (z["day"] - inputs.EPOCH).astype(np.int64)[idx]
        seats = np.concatenate([z["off"], z["defn"]], 1).astype(np.int64) * 100_000 + day[:, None]
    u, at = np.unique(seats, return_inverse=True)
    at = at.reshape(len(seats), 10)
    r = np.minimum(np.searchsorted(key, u), len(key) - 1)
    v = np.where((key[r] == u)[:, None], profile[r], usual)
    n, results = len(u), result.shape[1]
    x = np.zeros((n, 4 * width + 2 * results + 2))
    for side in (0, 1):
        mine, other = at[:, 5 * side : 5 * side + 5], at[:, 5 - 5 * side : 10 - 5 * side]
        ours, theirs = v[mine].sum(1), v[other].sum(1)
        for j in range(5):
            me = mine[:, j]
            for k in range(width):
                x[:, 2 * side * width + k] += np.bincount(me, share * theirs[:, k] / 5, n)
                x[:, (2 * side + 1) * width + k] += np.bincount(me, share * (ours[:, k] - v[me, k]) / 4, n)  # fmt: skip
            for k in range(results):
                x[:, 4 * width + side * results + k] += np.bincount(me, share * result[idx, k], n)
            x[:, side - 2] += np.bincount(me, share, n)
    return u, x.astype(np.float32)


def company_counts(data: Any, profile: np.ndarray, names: list[str], workers: int) -> Counts:
    """Who a player played with, against, guarded and was guarded by, with the results on court.

    A row of ``profile`` is a player as known before that game."""
    np.save(data.out / "profile-keys.npy", data.g.key)
    np.save(data.out / "profiles.npy", profile)
    width, usual = len(names), profile[data.before].mean(0)
    jobs = [(data.src["panels"], data.out, y, usual) for y in range(2012, inputs.LAST + 1)]
    with ProcessPoolExecutor(workers) as pool:
        parts = list(pool.map(lineups, jobs))
    at = inputs.rows_of(np.concatenate([p[0] for p in parts]), data.g.key)
    x = np.where((at >= 0)[:, None], np.vstack([p[1] for p in parts])[at], 0)
    del parts
    c: Counts = {}
    for i, group in enumerate(("opponents on offense", "teammates on offense",
                               "opponents on defense", "teammates on defense")):  # fmt: skip
        for k, name in enumerate(names):
            c[f"{group}: {name}"] = (x[:, i * width + k], x[:, i // 2 - 2])
    results = (x.shape[1] - 4 * width - 2) // 2
    for side in (0, 1):
        for k in range(results):
            c[f"result {k} on {'defense' if side else 'offense'}"] = (x[:, 4 * width + side * results + k], x[:, side - 2])  # fmt: skip
    p = np.load(data.out / "pairs.npz")
    n, held = len(data.g.key), p["possessions"]
    for group, me, he in (("guards", p["d"], p["o"]), ("guarded by", p["o"], p["d"])):
        total = np.bincount(me, held, n)
        for k, name in enumerate(names):
            c[f"{group}: {name}"] = (np.bincount(me, held * profile[he, k], n), total)
        most = np.bincount(me, held**2, n) / np.maximum(total, 1)
        c[f"{group}: concentration"] = (most, total)
    return c


def save(data: Any, group: str, counts: Counts) -> None:
    """Running sums, the league's rate of the year before by day, and what a possession holds."""
    names, dfn = list(counts), data.t.dfn[data.before]
    span = np.arange(int(data.days[-1]) + 30)
    rates, per = [], []
    for b in range(0, len(names), CHUNK):
        x = np.column_stack([v for k in names[b : b + CHUNK] for v in counts[k]]).astype(float)
        rates.append(data.league_rates(x, span))
        of = x[data.before, 1::2]
        per += [v.sum() / max(dfn[v > 0].sum(), 1e-9) if v.any() else 1.0 for v in of.T]
        for half, _ in MEMORIES:
            data.write(f"wide-{group}-{b // CHUNK}-{half}", x, half)
    np.savez(data.out / f"wide-{group}.npz", names=names, rate=np.hstack(rates).astype(np.float32), per=np.array(per))  # fmt: skip
    data.__dict__.pop("_wide", None)


def read(data: Any, group: str, at: np.ndarray, day: int) -> np.ndarray:
    """Every count's padded rate less the league's, before a date."""
    kept = data.__dict__.setdefault("_wide", {})
    if group not in kept:
        with np.load(data.out / f"wide-{group}.npz") as z:
            kept[group] = (z["rate"], z["per"])
    rate, per = kept[group][0][day], kept[group][1]
    out = []
    for half, pad in MEMORIES:
        parts = range(0, len(per), CHUNK)
        s = np.hstack([ed.taken(data.sums(f"wide-{group}-{b // CHUNK}-{half}"), at) for b in parts])
        out.append(ed.padded(s[:, ::2], s[:, 1::2], rate, pad * per))
    return np.hstack(out)


def curves(z: np.ndarray, seen: np.ndarray, traits: Iterable[np.ndarray]) -> dict[str, np.ndarray]:
    """Standardized skills bent: squares, products, cubes, both tails, and how new a player is."""
    z = z.clip(-4, 4)
    i, j = np.triu_indices(z.shape[1])
    new = [k / (seen + k) for k in (500, 2000, 10000)]
    fresh = z * np.exp(-seen / 3000)[:, None]
    bent = [z, np.maximum(z - 1, 0), np.maximum(-1 - z, 0), fresh, *traits, *new]
    return {"curves": np.column_stack(bent), "products": np.column_stack([z[:, i] * z[:, j], z**3])}
