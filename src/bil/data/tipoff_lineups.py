"""Save announced starting fives for ``bil.live.tipoff`` (#915). The maintainer runs this, not agents.

``python -m bil.data.tipoff_lineups --config FILE --lineups FOLDER`` asks cdn.nba.com for the box
score of each of today's games that starts within the hour (ADR-0051: a polite, user-run
collector) and writes ``FOLDER/<day>.json`` with the fives it found. Every answer is also kept
unchanged under ``FOLDER/objects``. A game whose fives are not posted yet is left out.

That this file marks starters before tip is **Inferred** from its layout after games. The first
runs have to confirm it, and how early they appear.
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.error import URLError

from bil.data.local_capture import (
    CDN_BOX_TEMPLATE,
    GAME_ID_RE,
    PoliteClient,
    write_immutable_object,
)

SOURCE = "cdn.nba.com liveData boxscore"
AHEAD = timedelta(minutes=60)


def starters(payload: bytes, game_id: str) -> dict[str, list[int]] | None:
    """Both fives of a game that has not started, or None."""
    try:
        game = json.loads(payload)["game"]
        if str(game["gameId"]) != game_id or int(game["gameStatus"]) != 1:
            return None
        found = {
            str(int(side["teamId"])): [
                int(p["personId"]) for p in side["players"] if str(p.get("starter")) == "1"
            ]
            for side in (game["homeTeam"], game["awayTeam"])
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    return found if len(found) == 2 and all(len(v) == 5 for v in found.values()) else None


def collect(
    slate: Sequence[Mapping[str, Any]],
    day: date,
    folder: Path,
    client: PoliteClient,
    clock: Callable[[], datetime],
) -> dict[str, str]:
    """What happened to each game near its tip. Writes the day's file only if it found a five."""
    began = clock()  # the file is as old as its first answer
    games: dict[str, dict[str, list[int]]] = {}
    said: dict[str, str] = {}
    for g in slate:
        game, tip = str(g["game_id"]), datetime.fromisoformat(g["tip"])
        if not timedelta(0) < tip - clock() <= AHEAD or not GAME_ID_RE.match(game):
            continue
        try:
            answer = client.get(CDN_BOX_TEMPLATE.format(game_id=game))
        except (URLError, OSError) as error:  # not posted yet, or no network
            said[game] = f"no answer: {error}"
            continue
        write_immutable_object(folder, answer.body)
        five = starters(answer.body, game)
        said[game] = "both fives" if five else "no fives yet"
        if five:
            games[game] = five
    if games:
        folder.mkdir(parents=True, exist_ok=True)
        row = {"observed_utc": began.isoformat(), "source": SOURCE, "games": games}
        with tempfile.TemporaryDirectory(prefix=".lineups-", dir=folder) as name:
            made = Path(name) / "day.json"
            made.write_text(json.dumps(row, indent=1, sort_keys=True) + "\n")
            os.replace(made, folder / f"{day.isoformat()}.json")
    return said


def main(argv: Sequence[str] | None = None) -> int:
    from bil.live.steps import Config
    from bil.live.tipoff import ET, TipoffError, newest_pass

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--lineups", type=Path, required=True)
    a = parser.parse_args(argv)
    day = datetime.now(ET).date()
    try:
        last, _ = newest_pass(Config.load(a.config).output, day)
    except TipoffError as reason:
        print(json.dumps({"reason": str(reason)}))
        return 1
    slate = json.loads((last / "season/extension.json").read_text())["slate"]["games"]
    print(json.dumps(collect(slate, day, a.lineups, PoliteClient(), lambda: datetime.now(UTC))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
