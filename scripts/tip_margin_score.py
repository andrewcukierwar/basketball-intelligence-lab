"""Score frozen #1029 margins against #671 selected closes. Evaluation only."""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

LEDGER = "7f2052d127e534be846b0e2bab3a2474e9ff9a1c04f88e37f4d40966a1baac22"
STATE = "f20465ca50a1eec3e7e3879a82bdc5b8e7fa223c6861d2c099e04bbf2c9e96b1"
ROTATION = "19eebcc8a8e557bd9ec41e65f930b66f5b435051fa3774c2a5493ad78e874522"
WARMUP = "1e9e8fd1e4c64d862ddd437400e101215b3a70ddd3128380bc8c385ba5184c45"
SPLIT = "ebf54c26b836da5517c206af17f02975270080b6ab1e3166c2cdfe944d439efc"
STAKES = "24444448c6a538703247f6cafd3e7b868f8158e8fab3747efd76d10d307bd0ce"
ASSIGN = "d2d9eeaeca492362c6ce97a792d000a047f21804ca0a1e3b7b921d77c179ee73"
SPATIAL = "7ded4658b3c8e4de9bbf6c662695a0df47b0ad4db89ea0e9b4e020433c92b738"
NETWORK = "4f81b0d5c2562e9852cdbb3fb98eff90d52aa42ff1fbf9d19dc535b7ae5fc998"
STAGGER = "0e9fd24e1c1a02d8f055fcefe63a5b44bb6d7e78ff9828a143e119cb7685d194"
EXIT = "e44bddc5071a774aa8a7cdccdc3573e1894b0fd4c2d2c335bead393adf9e77e6"
CRASH = "692fb6acf765267f2ab246521849c9c9ea355de388c98ce4771b076aa86021e3"
ANALOG = "94256bc164c4018218193580c970a2ed13ad6b460a68ae038669866eb0d853bd"
TRANSFER = "4cc1eab77a3a70e63af4aff494bac6531c68ba337840d90f7cb97a0aa15cdd25"
CLOCK = "2cd8dbc146404afcac0279c80d17a530423e5ac18338d1545b3bbe7c8d53f84c"
POOL = "527c5677145d4ab1b41b5e20f19121e64cc7e686ac5f206bd3d68ca54de993c9"
DELAY = "ccfdf56ca8c28b54cb90cda3198bd94e6c6f8d81fbda75edd46999093310b1be"
TROUBLE = "f2c50fdbbbad7eb2056121bf9136b84b452fb6c297d357903bdbc1e4b540f10e"
CREDIT = "c442544a679584c4443f4e86206bee9c5cb34f2d8198031c73ae9ea2b898d1aa"
RETURN = "007fcf67749cc8609ecaaba8d97182d527ce0112eb57e47ef93dfc5c39fa90fe"
COACH = "11e2c1cf10d28b6bd1062e70fb895febbd4c4540c1b91646006932c32c9ccff9"
LINKS = "624c0eca7ae36d6c33a2bd8e60cbb1024acdf4cce705d91e5f0e57d2c030ec6f"
TAKEAWAY = "e7cd490b4456ea6b4189ef13a230a1663641a7483d9af20de71d780daf05d48a"
ACCOUNTING = "2f7b7a8d884ff725f371031bbfe43d1f69b47ed866832fe91764d601aeda6d24"
CARRYOVER = "dec56a83572fc388e5171d3a331dd818d62346e1fe80756a310d5fe94bfafbf4"
PERSISTENCE = "fafe5edc1f0ebb27cd10d658d707af984d1b67aa9b6a70c18dac6747159d7464"
LINES = "322bfd8c37090024a49de1aaf0093e94724795f133e14a33ad5e7d0bfb4467e7"


def compare(games: pd.DataFrame) -> dict[str, float]:
    state = "anchor" in games
    arms = ["close", "candidate"] + (
        ["anchor", "rotation" if "rotation" in games else "physical"]
        if state
        else ["prior", "reference", "team"]
    )
    if state and "physical" not in games and "rotation" not in games:
        arms = ["close", "candidate", "anchor"]
    squared = games[arms].sub(games.margin, axis=0).pow(2)
    if not len(games) or not np.isfinite(squared).all().all():
        raise ValueError("empty or invalid pairs")
    rms = np.sqrt(squared.mean())
    gain = float(rms["close"] - rms["candidate"])
    # Whole Monday weeks, identical draws for the two arms, weighted by games.
    weeks = squared[["close", "candidate"]].groupby(games.day.dt.to_period("W-SUN"))
    weights = np.random.default_rng(1029).multinomial(
        len(weeks), np.full(len(weeks), 1 / len(weeks)), size=10000
    )
    draws = np.sqrt(weights @ weeks.sum().to_numpy() / (weights @ weeks.size().to_numpy())[:, None])
    lo, hi = np.quantile(draws[:, 0] - draws[:, 1], [0.025, 0.975])
    result = {
        "n": len(games),
        **rms.to_dict(),
        "gain": gain,
        "lo": float(lo),
        "hi": float(hi),
        "passed": gain > 0.5,
    }
    if not state:
        revised = games.delta.abs() > 1e-8
        # Upper bound for any edit confined to these same games. No refit.
        result["ceiling"] = float(
            rms["close"] - np.sqrt(squared.candidate.mask(revised, 0.0).mean())
        )
        result["revised"] = int(revised.sum())
    return result


def score(ledger: Path, lines: Path) -> None:
    digest = hashlib.sha256(ledger.read_bytes()).hexdigest()
    names = {
        LEDGER: "1 / late report",
        STATE: "2 / state",
        ROTATION: "3 / regular history",
        WARMUP: "4 / preseason",
        SPLIT: "5 / split box priors",
        STAKES: "6 / pre-archive stakes",
        ASSIGN: "7 / defensive assignments",
        SPATIAL: "8 / defensive shooting residuals",
        NETWORK: "9 / opponent graph",
        STAGGER: "10 / creator staggering",
        EXIT: "11 / exit timing",
        CRASH: "12 / boards and counters",
        ANALOG: "13 / rotation analogues",
        TRANSFER: "14 / roster transfer",
        CLOCK: "15 / travel clocks",
        POOL: "16 / prior-date pooling",
        DELAY: "17 / delayed first attempts",
        TROUBLE: "18 / opponent foul pressure",
        CREDIT: "19 / shared rating credit",
        RETURN: "20 / return spells",
        COACH: "21 / coaching matchups",
        LINKS: "22 / directed assist losses",
        TAKEAWAY: "23 / live turnovers",
        ACCOUNTING: "24 / integrated scoring accounts",
        CARRYOVER: "25 / playoff carryover",
        PERSISTENCE: "26 / learned persistence",
    }
    if digest not in names:
        raise ValueError("not the locked #1029 forecasts")
    print("Locked round:", names[digest])
    games = pd.read_csv(ledger, dtype={"game_id": str}, parse_dates=["day"])
    if hashlib.sha256(lines.read_bytes()).hexdigest() != LINES:
        raise ValueError("wrong historical prices")
    with duckdb.connect() as db:
        prices = db.execute(
            """SELECT game_id, left(season,4)::int+1 AS year,-value AS close
            FROM read_parquet(?) WHERE segment='regular' AND market='spread' AND phase='close' """,
            [str(lines)],
        ).df()
    all_rows = games.merge(
        prices, on=["year", "game_id"], how="outer", validate="1:1", indicator=True
    )
    missing = all_rows[all_rows._merge == "left_only"]
    paired = all_rows[all_rows._merge == "both"]
    if len(paired) != 14437 or len(missing) != 2 or len(all_rows) != 14439:
        raise ValueError("unexpected matched coverage")
    print("Unpriced games:", missing.game_id.to_list())
    results = {str(y): compare(g) for y, g in paired.groupby("year")}
    print(
        "All 12 seasons > 0.5:", len(results) == 12 and all(r["passed"] for r in results.values())
    )
    results["pooled"] = compare(paired)
    print(pd.DataFrame.from_dict(results, orient="index").to_string(float_format="%.5f".__mod__))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    parser.add_argument("lines", type=Path)
    score(**vars(parser.parse_args()))
