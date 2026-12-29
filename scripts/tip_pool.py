"""#1029: online shrinkage of differences from the common round-eight baseline."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd  # type: ignore[import-untyped]

# Frozen generation inputs. Neither the evaluator nor market data is needed here.
FILES = {
    "round8-schedule.csv": "7ded4658b3c8e4de9bbf6c662695a0df47b0ad4db89ea0e9b4e020433c92b738",
    "round9.csv": "4f81b0d5c2562e9852cdbb3fb98eff90d52aa42ff1fbf9d19dc535b7ae5fc998",
    "round10.csv": "0e9fd24e1c1a02d8f055fcefe63a5b44bb6d7e78ff9828a143e119cb7685d194",
    "round11.csv": "e44bddc5071a774aa8a7cdccdc3573e1894b0fd4c2d2c335bead393adf9e77e6",
    "round12.csv": "692fb6acf765267f2ab246521849c9c9ea355de388c98ce4771b076aa86021e3",
    "round13-calendar.csv": "94256bc164c4018218193580c970a2ed13ad6b460a68ae038669866eb0d853bd",
    "round14.csv": "4cc1eab77a3a70e63af4aff494bac6531c68ba337840d90f7cb97a0aa15cdd25",
    "round15.csv": "2cd8dbc146404afcac0279c80d17a530423e5ac18338d1545b3bbe7c8d53f84c",
}


def combine(
    days: np.ndarray, x: np.ndarray, residual: np.ndarray, sd: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Posterior mean before today's slate. Decay data precision, not the fixed prior."""
    if (np.diff(days) < 0).any() or not np.isfinite(x).all() or not np.isfinite(residual).all():
        raise ValueError("invalid order or data")
    prior = np.diag((13 / sd) ** 2)
    gram = np.zeros_like(prior)
    rhs = np.zeros(len(sd))
    out = np.zeros(len(days))
    cuts = np.r_[0, np.flatnonzero(np.diff(days)) + 1, len(days)]
    last = days[0]
    for start, stop in zip(cuts, cuts[1:]):
        decay = 2 ** ((last - days[start]) / (4 * 365.25))
        gram *= decay
        rhs *= decay
        last = days[start]
        z = x[start:stop]
        out[start:stop] = z @ np.linalg.solve(prior + gram, rhs)
        gram += z.T @ z
        rhs += z.T @ residual[start:stop]
    return out, np.linalg.solve(prior + gram, rhs)


def replay(folder: Path, end: int) -> pd.DataFrame:
    parts = []
    for name, lock in FILES.items():
        path = folder / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != lock:
            raise ValueError("unrecognized ledger: " + name)
        data = pd.read_csv(path, dtype={"game_id": str}, parse_dates=["day"])
        parts.append(data[data.year <= end].copy())
    base = parts[0]
    keys = ["game_id", "day", "year", "margin"]
    if base.game_id.duplicated().any() or base.day.isna().any():
        raise ValueError("invalid baseline")
    base["anchor"] = base.candidate
    for name, p in zip(FILES, parts):
        if not p[keys].equals(base[keys]):
            raise ValueError("misaligned rows: " + name)
        if name != "round13-calendar.csv" and not p.anchor.equals(base.anchor):
            raise ValueError("different baseline")
    x = np.column_stack([(p.candidate - base.anchor).to_numpy() for p in parts[1:]])
    days = base.day.to_numpy(dtype="datetime64[D]").astype(int)
    # R13 is a standalone model rather than a small correction, so shrink it harder.
    sd = np.array([0.5, 0.5, 0.5, 0.5, 0.15, 0.5, 0.5])
    delta, weights = combine(days, x, (base.margin - base.anchor).to_numpy(), sd)
    print("weights after last date (not used for forecasts)", weights)
    base["candidate"] += delta
    return base


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--end", type=int, choices=[2024, 2026], default=2026)
    args = parser.parse_args()
    replay(args.folder, args.end).to_csv(args.output, index=False, float_format="%.9f", mode="x")
