"""A design of ``m15_engine_lab.py`` in the real APEX engine: daily, three readings, all factors.

``python scripts/m15_joint_replay.py BUNDLE OUT DESIGN LAST``. The builder's five chained stages are
replaced by one ridge that learns every block together. The filter, the four factors and the
snapshots stay the builder's own. Nothing after June 30 of LAST is read.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from m15_engine_lab import DESIGNS, Design
from m15_rating_arms import MATCHUP, positions, prepare, replay, swap

from bil.models import bil_joint as bj
from bil.models import bil_xrapm_pure as pure
from bil.models.apex.config import TRACKING_CURATED_COLS
from bil.models.apex.ratings import C
from bil.models.apex_upstream import ratings

ORDER = ("box", "form", "role", "rookie", "tracking")
STARTS = {"form": 2010, "role": 2005, "rookie": 2005, "tracking": 2014}  # the builder's own


class Joint:
    """One prior over all blocks, fed by the builder's calls to its five stages."""

    def __init__(self, d: Design, group: np.ndarray) -> None:
        self.d, self.group = d, group
        self.year = 0
        self.widths = [44, 11, 51, 14, 14]
        self.extra = len(MATCHUP) if "matchup" in d.penalties else 0
        self.places = "position" in d.penalties
        ridge = [np.full((w, 2), d.penalties[k]) for k, w in zip(ORDER, self.widths, strict=True)]
        if self.extra:
            ridge.append(np.full((self.extra, 2), d.penalties["matchup"]))
        if self.places:
            ridge += [
                np.full((2, 2), d.penalties["position"]),
                np.full((12, 2), d.penalties["crossed"]),
            ]
        pen = np.concatenate(ridge)
        pen[list(d.without)] = 1e15  # leaves the column out
        self.k = len(pen)
        self.pen = np.diag(np.r_[np.full(C - 1, 10.0), pen[:, 0], pen[:, 1]])
        n = C + 2 * self.k
        self.done = [np.zeros((n - 1, n - 1)), np.zeros((n - 1, 3))]
        self.now = [np.zeros((n, n)), np.zeros((n, 3))]
        self.x: dict[str, np.ndarray] = {}
        self.active: dict[str, np.ndarray] = {}

    def last(self) -> str:
        """The stage that the builder calls last this season. It speaks for all."""
        return "tracking" if self.year >= 2014 else "rookie" if self.year >= 2005 else "box"

    def design(self, seen: dict[str, np.ndarray], group: np.ndarray | None) -> np.ndarray:
        n = len(seen["box"])
        width = dict(zip(ORDER, self.widths, strict=True)) | {"tracking": 14 + self.extra}
        parts = [
            seen[k] if self.year >= STARTS.get(k, 0) else np.zeros((n, width[k])) for k in ORDER
        ]
        if self.places:
            assert group is not None
            flags = np.stack([group == 0, group == 2], 1).astype(float)
            rates = [
                *(parts[0][:, c] for c in (4, 5, 6, 7, 8)),
                parts[4][:, TRACKING_CURATED_COLS.index("rim_d")],
            ]
            parts += [flags, *((r * flags[:, g])[:, None] for r in rates for g in (0, 1))]
        return np.column_stack(parts)

    def speak(self) -> tuple[np.ndarray, np.ndarray]:
        x = self.design(self.x, self.group)
        gram, moment = pure._without_intercept(*self.now)
        gram, moment = self.done[0] + gram, self.done[1] + moment
        w = np.zeros((2 * self.k, 3))
        if np.abs(moment).max() > 1e-12:
            w = self.d.shrink * pure._solve(gram + self.pen, moment)[C - 1 :]
        return x @ w[: self.k], x @ w[self.k :]

    def learn(self, gram: np.ndarray, moment: np.ndarray, group: np.ndarray) -> None:
        x = self.design(self.active, group)
        m, k = len(x), self.k
        design = np.zeros((C + 2 * m, C + 2 * k))
        design[:C, :C] = np.eye(C)
        design[C : C + m, C : C + k] = x
        design[C + m :, C + k :] = x
        self.now[0] += design.T @ (gram @ design)
        self.now[1] += design.T @ moment

    def end_season(self) -> None:
        for held, new in zip(self.done, pure._without_intercept(*self.now), strict=True):
            held += new
            held *= self.d.decay
        for held in self.now:
            held.fill(0.0)


def install(d: Design) -> Any:
    def put_in(_arm: str, cfg: Any, put: Any) -> None:
        if "matchup" in d.penalties:
            swap("matchup", cfg, put)
        players = np.load(cfg.out / "players_2027.npy")
        joint = Joint(d, positions(cfg.root, players))
        plain = ratings.PriorStage
        made: list[str] = []
        shrink = d.filter.shrink

        class Stage(plain):  # type: ignore[misc, valid-type]
            def __init__(self, k: int, *args: Any, n_tgt: int = 3) -> None:
                super().__init__(k, *args, n_tgt=n_tgt)
                self.name = (*ORDER, "factors")[len(made)]
                made.append(self.name)

            def predict(self, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
                if self.name == "factors":
                    return super().predict(x)
                joint.x[self.name] = x
                if self.name == joint.last():
                    o, dd = joint.speak()
                    scale = (
                        shrink if self.name == "box" else 1.0
                    )  # the builder multiplies box by it
                    return o / scale, dd / scale
                return np.zeros((len(x), 3)), np.zeros((len(x), 3))

            def learn(self, gram: Any, moment: Any, x: Any, *known: Any) -> None:
                if self.name == "factors":
                    super().learn(gram, moment, x, *known)
                    return
                joint.active[self.name] = x
                if self.name == joint.last():
                    joint.learn(gram, moment, who[0])

            def end_season(self) -> None:
                if self.name == "factors":
                    super().end_season()
                elif self.name == "box":
                    joint.end_season()

        who: list[np.ndarray] = [joint.group]
        clock, block = ratings.step_state_clock, ratings.fast_block

        def step(state: Any, filters: Any, year: int, *args: Any, **kwargs: Any) -> Any:
            joint.year = year
            return clock(state, filters, year, *args, **kwargs)

        def fast(*args: Any) -> Any:
            out = block(*args)
            who[0] = joint.group[out[0]]
            return out

        put(ratings, "PriorStage", Stage)
        put(ratings, "step_state_clock", step)
        put(ratings, "fast_block", fast)
        noise = tuple(tuple(d.noise * v for v in row) for row in bj.SETTINGS.noise)
        put(bj, "SETTINGS", replace(bj.SETTINGS, filter=d.filter, noise=noise))
        if any(d.rookie):
            raise ValueError("a wider start for rookies is not wired into the full engine yet")
        if d.teams or d.chain:
            raise ValueError("only joint designs without team columns run here")

    return put_in


if __name__ == "__main__":
    bundle_, out_, name_, last_ = sys.argv[1:]
    cfg_ = prepare(Path(bundle_).resolve(), Path(out_).resolve())
    replay(cfg_, name_, int(last_), install(DESIGNS[name_]))
