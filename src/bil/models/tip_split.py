"""Monthly offense/defense estimates shrunk to a learned box-score prior (#1029)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from scipy.sparse import csr_matrix  # type: ignore[import-untyped]
from scipy.sparse.linalg import cg  # type: ignore[import-untyped]


class BoxHistory:
    def __init__(self, frame: pd.DataFrame):
        self.players = np.unique(frame.player_id)
        self.months = np.arange(frame.month_id.min(), frame.month_id.max() + 1)
        self.stats = np.zeros((len(self.months), len(self.players), frame.shape[1] - 2))
        self.stats[
            frame.month_id - self.months[0], np.searchsorted(self.players, frame.player_id)
        ] = frame.iloc[:, 2:].to_numpy(float)

    @classmethod
    def load(cls, build: Path, end: int) -> BoxHistory:
        with duckdb.connect(config={"threads": 2}) as db:
            return cls(
                db.execute(
                    """SELECT (year(game_date)-1970)*12+month(game_date)-1 month_id,
                player_id,sum(m) m,count(*) games,sum(pts),sum(fga),sum(fta),sum(fg3a),sum(fg3m),
                sum(ftm),sum(oreb),sum(dreb),sum(ast),sum(tov),sum(stl),sum(blk),sum(pf)
                FROM read_parquet(?) WHERE season_end BETWEEN 2001 AND ? AND NOT is_playoffs AND m>0
                GROUP BY ALL ORDER BY 1,2""",
                    [str(build / "logs_2027.parquet"), end],
                ).df()
            )

    def before(self, ids: np.ndarray, month: int) -> np.ndarray:
        """Per-36 rates vs league for 36 prior months. Shrink by 250 minutes."""
        j = month - self.months[0]
        lo = max(0, j - 36)
        if not 0 < j <= len(self.months):
            raise ValueError("missing box history")
        weights = 2.0 ** ((self.months[lo:j] - month) / 11)
        totals = np.einsum("ijk,i->jk", self.stats[lo:j], weights)
        lg = totals.sum(0)
        lg = lg / lg[0]
        idx = np.searchsorted(self.players, ids)
        if not np.isin(ids, self.players).all():
            raise ValueError("unknown panel player")
        g = totals[idx]
        mins = g[:, 0]
        mpg = (mins + 50) / (g[:, 1] + 3)
        rates = (g[:, 2:] + 250 * lg[2:]) / (mins + 250)[:, None] * 36
        centered = rates - 36 * lg[2:]
        pts, fga, fta, ta, tm, ftm, orb, drb, ast, tov, stl, blk, _ = centered.T
        role = (mpg - 22) / 10
        return np.column_stack(
            [
                np.ones(len(ids)),
                centered,
                role,
                role**2,
                stl * ast,
                blk * drb,
                ast * fga,
                ta * ast,
                orb * ta,
                ast * tov,
                (pts - 1.1 * (fga + 0.44 * fta)) * fga,
                ftm - 0.76 * fta,
                tm - 0.36 * ta,
                mins / (mins + 1200) - 0.5,
            ]
        )


Month = tuple[int, np.ndarray, np.ndarray, np.ndarray]


def monthly(build: Path, year: int) -> Iterator[Month]:
    """Accumulate fractional possession cross-products, absorbing a monthly intercept."""
    with np.load(build / f"panels/{year - 1}.npz") as panel:
        reg = panel["reg"]
        seg = panel["idx"]
        share = panel["ft"]
        ctx = panel["ctx"][reg]
        y = panel["Y"][reg, :2].astype(float) - 1.35 * ctx[:, 0, None]
        m = (panel["day"][reg] - 719163).astype("datetime64[D]").astype("datetime64[M]").astype(int)
        p, inv = np.unique(np.column_stack((panel["off"], panel["defn"])), return_inverse=True)
    n = len(p)
    ids = inv.reshape(-1, 10)
    ids[:, 5:] += n
    players = csr_matrix(
        (np.tile([1.0] * 5 + [-1.0] * 5, len(ids)), ids.ravel(), np.arange(0, ids.size + 1, 10)),
        shape=(len(ids), 2 * n),
    )
    if not np.allclose(np.bincount(seg, weights=share, minlength=len(reg)), 1):
        raise ValueError("incomplete segment weights")
    X = csr_matrix((share, (seg, np.arange(len(seg)))), shape=(len(reg), len(seg)))[reg] @ players
    w = 1 / (1 + (np.maximum(0, np.abs(ctx[:, 1]) - 18 + 10 * (ctx[:, 4] + ctx[:, 5])) / 10) ** 2)
    for i in np.unique(m):
        a = m == i
        x = X[a]
        who = np.unique(x.indices % n)
        x = x[:, np.r_[who, who + n]]
        xt = x.multiply(w[a, None]).T
        g = (xt @ x).toarray()
        v = xt @ y[a]
        j = xt @ np.ones(a.sum())
        yield i, p[who], g - np.outer(j, j) / w[a].sum(), v - np.outer(j, w[a] @ y[a]) / w[a].sum()


def fit(gram: np.ndarray, rhs: np.ndarray, prior: np.ndarray) -> np.ndarray:
    """Posterior with 4,000 possession-equivalents of shrinkage per role."""
    a = gram + 4000 * np.eye(len(gram))
    b = rhs + 4000 * prior
    result: np.ndarray = np.empty_like(b)
    for col in range(b.shape[1]):
        beta, status = cg(a, b[:, col], rtol=1e-9, maxiter=160)
        if (
            status
            or not np.isfinite(beta).all()
            or np.linalg.norm(a @ beta - b[:, col]) > 1e-7 * max(1, np.linalg.norm(b[:, col]))
        ):
            raise ValueError("player fit did not converge")
        result[:, col] = beta
    return result


def split_ratings(build: Path, end: int) -> pd.DataFrame:
    """Predict each month's known players before observing that month's possessions."""
    boxes = BoxHistory.load(build, end)
    cache: list[Month] = []
    samples: list[tuple[np.ndarray, np.ndarray]] = []
    rows = []
    for yr in range(2004, end + 1):
        for m, ids, G, v in monthly(build, yr):
            if yr >= 2015:
                people = np.unique(np.concatenate([item[1] for item in cache]))
                n = len(people)
                A = np.zeros((2 * n, 2 * n))
                R = np.zeros((2 * n, 2))
                for when, pi, H, B in cache:
                    x = np.searchsorted(people, pi)
                    ii = np.r_[x, x + n]
                    decay = 2 ** ((when - m) / 12)
                    A[np.ix_(ii, ii)] += decay * H
                    R[ii] += decay * B
                # Map lagged box profiles to possession outcomes on earlier months only.
                C = np.sum([c for c, _ in samples], axis=0)
                D = np.sum([u for _, u in samples], axis=0)
                theta = np.linalg.solve(C + np.diag(np.maximum(np.diag(C) * 0.04, 20000)), D)
                phi = boxes.before(people, m)
                attack, defense = np.split(theta, 2)
                mu = np.vstack((phi @ attack, phi @ defense))
                sol = fit(A, R, mu)
                net = sol[:n] + sol[n:]
                rows.append(
                    pd.DataFrame(
                        {"month": m, "player_id": people, "raw": net[:, 0], "luck": net[:, 1]}
                    )
                )
            profile = boxes.before(ids, m)
            q, k = profile.shape
            Z = np.zeros((2 * q, 2 * k))
            Z[:q, :k] = profile
            Z[q:, k:] = profile
            samples.append((Z.T @ G @ Z, Z.T @ v))
            cache.append((m, ids, G, v))
            cache = [item for item in cache if item[0] >= m - 35]
    return pd.concat(rows, ignore_index=True)
