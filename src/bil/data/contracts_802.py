"""NBA salaries for the trade and contract page, from one pinned GitHub file (#802, ADR-0113).

``gabriel1200/site_Data`` keeps ``nba_salaries.csv``, which its owner collects from Spotrac. The
repository has no license. The maintainer admitted this file on 2026-12-23 for private,
noncommercial use, without redistribution. No model reads it.

    python -m bil.data.contracts_802 LIVE_OUTPUT     # writes LIVE_OUTPUT/salaries.json
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import sys
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from bil.data.espn_box_crosswalk import NBA_TEAM_IDS
from bil.data.maintainer_capture import github_fetch

COMMIT = "e29cd96e92b172b3126286df01881ab9f6a35b4f"
URL = f"https://raw.githubusercontent.com/gabriel1200/site_Data/{COMMIT}/nba_salaries.csv"
SHA256 = "e1421ea083c2049fff400bdf3bdad167ff95c8bee8c77fee54f643518dc0fea9"
SIZE = 58_782
AS_OF = "2026-11-18"  # when the file last changed
SOURCE = "Spotrac, through the public GitHub repository gabriel1200/site_Data"
SEASON = 2026
#: players whom the file lists without an NBA ID
IDS = {"Khalifa Diop": 1631215, "Bogoljub Marković": 1642881, "Mohamed Bamba": 1628964}


class SalaryError(ValueError):
    pass


def read(body: bytes) -> dict[str, Any]:
    """Each player's contract, and money that belongs to a team whatever happens to its players.

    Millions of dollars a season, this season first. Rows without a position are money still owed
    to someone who was waived.
    """
    years = [f"{y}-{(y + 1) % 100:02d}" for y in range(SEASON, SEASON + 6)]
    players: dict[str, dict[str, Any]] = {}
    fixed: dict[str, float] = defaultdict(float)
    for row in csv.DictReader(io.StringIO(body.decode("utf-8"))):
        name, team = row["Player"], row["Team"]
        pay = [float(row[y] or 0) / 1e6 for y in years]
        if team not in NBA_TEAM_IDS or any(not 0 <= v < 100 for v in pay):
            raise SalaryError(f"bad team or salary: {name}")
        while pay and pay[-1] == 0:
            pay.pop()
        who = row["nba_id"] or IDS.get(name)
        if row["Pos"] in ("", "0", "0.0") or "WAIVED" in name or not who:
            fixed[team] += pay[0] if pay else 0
            continue
        if str(who) in players:
            raise SalaryError(f"two contracts: {name}")
        if any(v == 0 for v in pay):
            raise SalaryError(f"a season without pay inside a contract: {name}")
        players[str(int(who))] = {"team": team, "pay": [round(v, 3) for v in pay]}
    return {
        "season": SEASON, "source": SOURCE, "as_of": AS_OF, "url": URL, "sha256": SHA256,
        "players": players, "fixed": {t: round(v, 3) for t, v in sorted(fixed.items())},
    }  # fmt: skip


def capture(output: Path, fetch: Callable[..., bytes] = github_fetch) -> dict[str, Any]:
    """Download the pinned file and write the salaries into the runner's output folder."""
    body = fetch(URL, user_agent="python-urllib")
    if len(body) != SIZE or hashlib.sha256(body).hexdigest() != SHA256:
        raise SalaryError("the salary file is not the pinned one")
    made = read(body)
    half = output / "salaries.new"
    half.write_text(json.dumps(made, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(half, output / "salaries.json")
    return made


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="the nightly runner's output folder")
    made = capture(parser.parse_args(argv).output)
    print(f"{len(made['players'])} contracts as of {AS_OF}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
