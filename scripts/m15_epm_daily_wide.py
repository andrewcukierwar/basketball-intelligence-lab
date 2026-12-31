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
MEMORIES = ((800, 500), (4000, 1000), (20000, 2000))
CHUNK = 15

Counts = dict[str, tuple[np.ndarray, np.ndarray]]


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
    at = inputs.rows_of(np.asarray(h["k"]), t.id)
    _, of = np.unique(t.r["game"], return_inverse=True)
    for k in names:
        if "speed" in k:
            continue
        v = np.where(at >= 0, np.ma.filled(h[k].astype(float), np.nan)[at], np.nan)
        v = np.nan_to_num(v)
        # A game in which nobody has any was not recorded
        there = np.bincount(of, v)[of] > 0
        c[k] = (np.where(there, v, 0), np.where(there, (off + dfn) / 2, 0))
    for k in t.r:
        if k.startswith("n_") and f"d_{k[2:]}" in t.r:
            c[f"box {k[2:]}"] = (t.n(k), np.where(np.isfinite(t.r[k]), t.n(f"d_{k[2:]}"), 0))
    c["minutes a game"] = (t.r["m"], np.ones(len(off)))
    c["pace"] = (off, t.r["m"])
    c["home"] = (t.r["home"] * off, off)
    c["playoffs"] = (t.r["playoffs"] * off, off)
    return c


def lineups(job: tuple[str, Path, int, int]) -> tuple[np.ndarray, np.ndarray]:
    """A season's company by player and day: profiles of opponents and teammates, and results."""
    panels, out, y, width = job
    key = np.load(out / "profile-keys.npy")
    profile = np.load(out / "profiles.npy", mmap_mode="r")
    with np.load(Path(panels) / f"{y - 1}.npz") as z:
        idx, share, result = z["idx"], z["base"], z["Y"]
        day = (z["day"] - inputs.EPOCH).astype(np.int64)[idx]
        seats = np.concatenate([z["off"], z["defn"]], 1).astype(np.int64) * 100_000 + day[:, None]
    u, at = np.unique(seats, return_inverse=True)
    at = at.reshape(len(seats), 10)
    r = np.minimum(np.searchsorted(key, u), len(key) - 1)
    v = np.where((key[r] == u)[:, None], profile[r], np.asarray(profile[::50]).mean(0))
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
    width = len(names)
    jobs = [(data.src["panels"], data.out, y, width) for y in range(2012, inputs.LAST + 1)]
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
        out.append(ed.padded(s[:, ::2], s[:, 1::2], rate, pad * per) - rate)
    return np.hstack(out)


def curves(z: np.ndarray, seen: np.ndarray, traits: Iterable[np.ndarray]) -> dict[str, np.ndarray]:
    """Standardized skills bent: squares, products, cubes, both tails, and how new a player is."""
    z = z.clip(-4, 4)
    i, j = np.triu_indices(z.shape[1])
    new = [k / (seen + k) for k in (500, 2000, 10000)]
    fresh = z * np.exp(-seen / 3000)[:, None]
    bent = [z, np.maximum(z - 1, 0), np.maximum(-1 - z, 0), fresh, *traits, *new]
    return {"curves": np.column_stack(bent), "products": np.column_stack([z[:, i] * z[:, j], z**3])}
