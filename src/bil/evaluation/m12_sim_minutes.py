"""The anchored simulator with learned minutes and lines (#839).

Protocol: docs/research/m12-sim-minutes-protocol.md.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

from bil.evaluation import m12_anchored as an
from bil.evaluation.m12_totals import mean_difference
from bil.evaluation.sub13_baseline import DEV, STRESS
from bil.evaluation.sub13_development import digest, write
from bil.models.m12_anchored_sim import STATS, Constants


def swap(inputs: Path, lines_run: Path, output: Path) -> None:
    """#795's inputs with #837's stat means and ``trees`` minutes. Nothing else changes.

    The simulator divides minutes by the chance of playing, so it needs minutes that allow for
    absences. The ``played`` minutes behind the stat means do not.
    """
    if output.exists():
        raise FileExistsError(output)
    t = an.load(inputs)
    record = json.loads((lines_run / "results.json").read_text())
    if digest(lines_run / "lines.csv") != record["lines_sha256"]:
        raise ValueError("stat lines do not match their record")
    with (lines_run / "lines.csv").open(newline="") as stream:
        saved = list(csv.DictReader(stream))
    ids = [(int(x["game_id"]), int(x["player_id"])) for x in saved]
    if ids != list(zip(t["game_id"].tolist(), t["player_id"].tolist(), strict=True)):
        raise ValueError("stat lines are not in row order")
    with np.load(lines_run / "minutes.npz", allow_pickle=False) as columns:
        # The file starts earlier than the simulator's seasons; both run in the same order.
        trees, played = (columns[n][-len(saved) :] for n in ("trees", "played"))
    if np.abs(played - [float(x["minutes"]) for x in saved]).max() > 1e-3:
        raise ValueError("the minutes and the stat lines are not in the same order")
    t["minutes"] = trees
    t["lines"] = np.array([[float(x[f"{s}_mean"]) for s in STATS] for x in saved])
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output, **dict[str, Any](t))


def paired(a: Sequence[Mapping[str, Any]], b: Sequence[Mapping[str, Any]], t: an.Table, week: Any) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """CRPS of a minus b on the same players and games."""
    x, y = (np.array([c for g in r for c in g["combos"]]) for r in (a, b))
    if not np.array_equal(x[:, 0], y[:, 0]):
        raise ValueError("the versions scored different players")
    weeks = t["week"][x[:, 0].astype(np.int64)]
    out = {n: mean_difference(x[:, 1 + 6 * i] - y[:, 1 + 6 * i], weeks) for i, n in enumerate(an.COMBOS)}  # noqa: E501  # fmt: skip
    p, q = (np.array([g["score"] for g in r]) for r in (a, b))
    for i, n in enumerate(("total", "margin")):
        out[n] = mean_difference(p[:, 4 + i] - q[:, 4 + i], week)
    return out


def switch(choose: Mapping[str, Any], later: Mapping[str, Any]) -> bool:
    kept = all(p["checks"]["learned"][c] for p in (choose, later) for c, ok in p["checks"]["current"].items() if ok)  # noqa: E501  # fmt: skip
    return bool(kept and choose["paired"]["pra"]["ci95"][1] < 0)


def compare(args: argparse.Namespace) -> dict[str, Any]:
    versions = {
        "current": (args.inputs, args.constants),
        "learned": (args.new_inputs, args.new_constants),
    }
    out: dict[str, Any] = {
        "issue": 839,
        "tier": "retrospective_exposed",
        "prospective_claim": False,
    }
    for label, seasons in (("choose", DEV), ("later", STRESS)):
        runs: dict[str, Any] = {}
        part: dict[str, Any] = {"checks": {}, "summary": {}}
        for name, (inputs, constants) in versions.items():
            record = json.loads(constants.read_text())
            if record["inputs_sha256"] != digest(inputs):
                raise ValueError(f"{name}: constants were fitted on other inputs")
            k = Constants.load(record["constants"]["anchored"])
            t = an.load(inputs)
            games = an.games_of(t, seasons)
            r = an.real(t, games)
            rate = an.speed(games, k)
            with ProcessPoolExecutor(an.WORKERS, initializer=an._start, initargs=(inputs, seasons)) as pool:  # noqa: E501  # fmt: skip
                runs[name] = an.play(pool, np.arange(len(games)), k, an.DRAWS, full=True)
            s = an.summary(t, games, r, runs[name], np.ones(len(games), dtype=bool))
            part["summary"][name], part["checks"][name] = s, an.checks(s, rate)
            if (label, name) == ("later", "current"):
                was = json.loads(args.old.read_text())["arms"]["anchored"]["all"]
                if abs(s["combined"]["pra"]["crps"] - was["combined"]["pra"]["crps"]) > 1e-9 or abs(s["win"]["log_loss"] - was["win"]["log_loss"]) > 1e-9:  # noqa: E501  # fmt: skip
                    raise ValueError("the current simulator does not reproduce #795")
        part["paired"] = paired(runs["learned"], runs["current"], t, r.week)
        out[label] = part
        print(label, json.dumps({"checks": part["checks"], "paired": part["paired"]}), flush=True)
    out["switch"] = switch(out["choose"], out["later"])
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="step", required=True)
    s = sub.add_parser("swap")
    for flag in ("inputs", "lines-run", "output"):
        s.add_argument(f"--{flag}", type=Path, required=True)
    c = sub.add_parser("compare")
    for flag in ("inputs", "constants", "new-inputs", "new-constants", "old", "output"):
        c.add_argument(f"--{flag}", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.step == "swap":
        swap(args.inputs, args.lines_run, args.output)
        return 0
    result = compare(args)
    write(args.output, result)
    print("switch", result["switch"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
