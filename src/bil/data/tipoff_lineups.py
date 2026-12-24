"""Save announced starting fives for ``bil.live.tipoff`` (#915). The maintainer runs this, not agents.

``python -m bil.data.tipoff_lineups --config FILE --lineups FOLDER`` asks cdn.nba.com for the box
score of each of today's games that starts within the hour (ADR-0051: a polite, user-run
collector) and writes ``FOLDER/<day>.json`` with the fives it found. Every answer in time is also
kept unchanged under ``FOLDER/objects``. Each look replaces the last one, so a five that was
withdrawn, or a game that gave no answer, is not carried over.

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
from bil.live.tipoff import ET, TipoffError, alone, fives, newest_pass, todays

SOURCE = "cdn.nba.com liveData boxscore"
AHEAD = timedelta(minutes=60)


def starters(payload: bytes, game_id: str) -> dict[str, list[int]] | None:
    """Both fives of a game that has not started, or None."""
    try:
        game = json.loads(payload)["game"]
        if game["gameId"] != game_id or type(game["gameStatus"]) is not int:
            return None
        if game["gameStatus"] != 1:
            return None
        home, away = (
            (str(side["teamId"]), [p["personId"] for p in side["players"] if p["starter"] == "1"])
            for side in (game["homeTeam"], game["awayTeam"])
        )
    except (ValueError, KeyError, TypeError):
        return None
    found = dict([home, away])
    return found if fives(found, home[0], away[0]) else None


def collect(
    slate: Sequence[Mapping[str, Any]],
    day: date,
    folder: Path,
    client: PoliteClient,
    clock: Callable[[], datetime],
) -> dict[str, str]:
    """What happened to each game near its tip. Replaces the day's file if it asked for any."""
    began = clock()  # the file is as old as its first answer
    tips: dict[str, datetime] = {}
    games: dict[str, dict[str, list[int]]] = {}
    said: dict[str, str] = {}
    for g in slate:
        game, tip = str(g["game_id"]), datetime.fromisoformat(g["tip"])
        if not timedelta(0) < tip - clock() <= AHEAD or not GAME_ID_RE.match(game):
            continue
        tips[game] = tip
        try:
            answer = client.get(CDN_BOX_TEMPLATE.format(game_id=game))
        except (URLError, OSError) as error:  # not posted yet, or no network
            said[game] = f"no answer: {error}"
            continue
        if clock() >= tip:
            said[game] = "it started before the answer came"
            continue
        write_immutable_object(folder, answer.body)
        five = starters(answer.body, game)
        said[game] = "both fives" if five else "no fives yet"
        if five:
            games[game] = five
    while any(clock() < tip for tip in tips.values()):
        folder.mkdir(parents=True, exist_ok=True)
        games = {g: five for g, five in games.items() if clock() < tips[g]}
        row = {"observed_utc": began.isoformat(), "source": SOURCE, "games": games}
        with tempfile.TemporaryDirectory(prefix=".lineups-", dir=folder) as name:
            made = Path(name) / "day.json"
            made.write_text(json.dumps(row, indent=1, sort_keys=True) + "\n")
            if all(clock() < tips[g] for g in games):  # else a game began meanwhile: leave it out
                os.replace(made, folder / f"{day.isoformat()}.json")
                break
    return said


def main(argv: Sequence[str] | None = None) -> int:
    from bil.live.steps import Config

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--lineups", type=Path, required=True)
    a = parser.parse_args(argv)
    day = datetime.now(ET).date()
    try:
        with alone(a.lineups):
            slate = todays(newest_pass(Config.load(a.config).output, day)[0])
            said = collect(slate, day, a.lineups, PoliteClient(), lambda: datetime.now(UTC))
    except TipoffError as reason:
        print(json.dumps({"reason": str(reason)}))
        return 1
    print(json.dumps(said))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
