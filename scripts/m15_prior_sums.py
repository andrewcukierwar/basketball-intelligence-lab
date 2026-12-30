"""Weekly sums from which any jointly fitted APEX prior can be learned and scored (#1032).

``python scripts/m15_prior_sums.py BUNDLE OUT LAST`` runs the builder's own feature code once, without
its filter, and keeps for each week
- ``D'GD`` and ``D'm``: D holds game state, teams and every player input on offence and defence, G
  and m are the week's possession sums, with inputs from before each day;
- one file with G and m by player, and each player's inputs before his first game of the week.
Nothing after June 30 of LAST is read.
"""

from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from m15_rating_arms import MATCHUP, positions, prepare, swap

from bil.models import role_982 as r982
from bil.models.apex.config import TRACKING_CURATED_COLS
from bil.models.apex_upstream import ratings

WIDTHS = {"box": 44, "form": 11, "role": r982.WIDTH - r982.BASE, "rookie": 14, "tracking": 20}
# Defensive box rates that may mean something else for a guard or a big.
CROSSED = {"stl": 4, "blk": 5, "oreb": 6, "dreb": 7, "pf": 8, "stops_rim": None}
FIRST = 2004  # season end; the builder's box stage starts here


def names() -> dict[str, tuple[int, int]]:
    """Column ranges of each block of player inputs."""
    out, at = {}, 0
    blocks = {**WIDTHS, "position": 2, "crossed": 2 * len(CROSSED)}
    blocks["tracking"] = len(TRACKING_CURATED_COLS)
    order = ("box", "form", "role", "rookie", "tracking", "matchup", "position", "crossed")
    blocks["matchup"] = len(MATCHUP)
    for k in order:
        out[k] = (at, at + blocks[k])
        at += blocks[k]
    return out


class Quiet:
    """Stands in for the filters, which these sums do not need."""

    def __init__(self, *_: Any) -> None: ...

    def enter_and_trade(self, *_: Any) -> None: ...

    def absorb(self, *_: Any) -> None: ...


def main(bundle: Path, out: Path, last: int) -> None:
    cfg = replace(prepare(bundle, out), day=date(last, 6, 30))
    swap("matchup", cfg, setattr)
    players = np.load(out / "players_2027.npy")
    group = positions(cfg.root, players)
    dummies = np.stack([group == 0, group == 2], 1).astype(float)
    rim = TRACKING_CURATED_COLS.index("rim_d")
    said: list[Any] = []
    weeks: dict[tuple[int, int, bool], list[Any]] = {}
    open_week: dict[tuple[int, int, bool], list[Any]] = {}
    (out / "weeks").mkdir()

    def close(key: tuple[int, int, bool], days: list[Any]) -> None:
        """One week's sums over the union of its players."""
        who = np.unique(np.concatenate([d[0] for d in days]))
        f, m = ratings.FIXED, len(who)
        gram, moment = np.zeros((f + 2 * m,) * 2), np.zeros((f + 2 * m, 3))
        inputs = np.zeros((m, days[0][3].shape[1]), dtype=np.float32)
        for ids, g, mom, x in reversed(days):  # the first day is written last and stays
            at = np.searchsorted(who, ids)
            cols = np.r_[np.arange(f), f + at, f + m + at]
            gram[np.ix_(cols, cols)] += g
            moment[cols] += mom
            inputs[at] = x
        np.savez(out / "weeks" / f"{key[1]}-{int(key[2])}.npz", who=who, x=inputs, moment=moment,
                 gram=gram.astype(np.float32))  # fmt: skip

    empty = SimpleNamespace(players=np.zeros(0, dtype=np.int64))

    class Stage(ratings.PriorStage):  # type: ignore[misc, valid-type]
        """Remembers its inputs. It learns nothing, which saves most of the time."""

        def __init__(self, k: int, *args: Any, **kwargs: Any) -> None:
            super().__init__(k, *args, **kwargs)
            self.x: Any = None
            said.append(self)

        def predict(self, x: Any) -> Any:
            self.x = x
            nothing = np.zeros((len(x), self.n_tgt))
            return nothing, nothing.copy()

        def learn(self, *_: Any, **__: Any) -> None: ...

        def end_season(self) -> None: ...

    def absorb(_state: Any, block: Any, *_: Any) -> None:
        season = block.season + 1
        if season < FIRST:
            return
        who = block.players
        parts = [
            stage.x[who] if stage.x is not None else np.zeros((len(who), width))
            for stage, width in zip(said, WIDTHS.values(), strict=False)
        ]
        box, tracking = parts[0], parts[4]
        rates = [tracking[:, rim] if c is None else box[:, c] for c in CROSSED.values()]
        crossed = [r * dummies[who, g] for r in rates for g in (0, 1)]
        x = np.column_stack([*parts, dummies[who], *crossed])
        f, m, k = ratings.FIXED, len(who), x.shape[1]
        design = np.zeros((f + 2 * m, f + 2 * k))
        design[:f, :f] = np.eye(f)
        design[f : f + m, f : f + k] = x
        design[f + m :, f + k :] = x
        key = (season, block.week - (block.week - 1) % 7, bool(block.regular))
        for old in [k for k in open_week if k != key]:
            close(old, open_week.pop(old))
        open_week.setdefault(key, []).append((who, block.gram, block.moment, x))
        held = weeks.setdefault(key, [0.0, 0.0])
        held[0] = held[0] + design.T @ (block.gram @ design)
        held[1] = held[1] + design.T @ block.moment

    def snapshot(_state: Any, _filters: Any, who: Any, *_: Any) -> Any:
        z, four, team = np.zeros(who.size), np.zeros((who.size, 4)), np.zeros(ratings.TEAMS)
        return z, z, z, z, z, four, four, team, team

    ratings.PriorStage = Stage  # type: ignore[misc]
    ratings.ScalarKalman = Quiet  # type: ignore[misc, assignment]
    ratings.extract_snapshot = snapshot
    ratings.step_state_clock = lambda s, f, y, d, *_, **__: (s, y, d, "")  # type: ignore[assignment]
    ratings.MAX_S = last
    ratings.bj._enter = lambda state, *_: empty  # type: ignore[assignment]
    ratings.bj._absorb = absorb  # type: ignore[assignment]
    ratings.build_ratings(cfg)
    for old, days in open_week.items():
        close(old, days)
    keys = sorted(weeks)
    np.save(out / "gram.npy", np.stack([weeks[k][0] for k in keys]))
    np.save(out / "moment.npy", np.stack([weeks[k][1] for k in keys]))
    (out / "weeks.json").write_text(json.dumps({"weeks": keys, "blocks": names()}))
    print("weeks", len(keys), "inputs", names())


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), int(sys.argv[3]))
