"""Forecast a game again once its starting fives are announced (#915).

``python -m bil.live.tipoff --config FILE --lineups FOLDER`` reads ``FOLDER/<day>.json``, puts the
announced fives on the newest finished pass and writes
``OUTPUT/tipoff/<day>/<game>-<time>-<digest>.json``.
It asks no web site for anything. Whoever saves the lineups writes::

    {"observed_utc": "...", "source": "...",
     "games": {"0022600423": {"1610612737": [five player ids], "1610612765": [...]}}}

These files stand beside the T−30 forecasts and never replace them, so the track record keeps its
one clock. A game gets one only before its tip, with exactly five starters on both teams, from a
file observed in the last ``FRESH``. Anything else leaves the T−30 forecast as the last word and is
listed as skipped. See docs/research/m14-tipoff.md.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np

from bil.data.pilot_sources import sha256_file
from bil.evaluation import m12_live_season as live
from bil.live import joint, prune
from bil.live.steps import Config
from bil.models.starting_fives import Fives

ET = ZoneInfo("America/New_York")
FRESH = timedelta(minutes=20)  # an older file may miss a late change
OPEN = timedelta(minutes=60)  # lineups before this are guesses
PANELS = "season/panel-cache-v2"
SINCE = "2017-18"  # the odds start here, as in the sealed test of this rule
Five = Mapping[str, tuple[int, ...]]  # team id to its starters


class TipoffError(ValueError):
    """The lineup file or the pass cannot be used at all."""


@contextmanager
def alone(lineups: Path) -> Iterator[None]:
    """Neither this command nor the collector runs while another of them does."""
    lineups.mkdir(parents=True, exist_ok=True)
    with (lineups / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise TipoffError("another tip-off command is still running") from error
        yield


@dataclass(frozen=True)
class Lineups:
    observed: datetime
    source: str
    games: Mapping[str, Any]
    sha256: str
    inactive: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def read(cls, path: Path) -> Lineups:
        try:
            raw = path.read_bytes()
            sent = json.loads(raw)
            observed = datetime.fromisoformat(sent["observed_utc"])
            if not isinstance(sent["games"], dict):
                raise TypeError("games is not an object")
            raw_inactive = {} if sent.get("inactive") is None else sent["inactive"]
            if not isinstance(raw_inactive, dict):
                raise TypeError("inactive is not an object")
            made = cls(
                observed,
                str(sent["source"]),
                sent["games"],
                hashlib.sha256(raw).hexdigest(),
                raw_inactive,
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise TipoffError(f"cannot read the lineups: {error}") from error
        if observed.tzinfo is None:
            raise TipoffError("observed_utc has no time zone")
        return made


def fives(sent: Any, home: str, away: str) -> Five | None:
    """Both teams' starters, or None unless each has exactly five different players."""
    if not isinstance(sent, dict) or sent.keys() != {home, away}:
        return None
    if not all(isinstance(v, list) and len(v) == 5 for v in sent.values()):
        return None
    if not all(type(p) is int and p > 0 for v in sent.values() for p in v):  # bool is no id
        return None
    found = {t: tuple(v) for t, v in sent.items()}
    return found if len({p for v in found.values() for p in v}) == 10 else None


def inactives(sent: Any, home: str, away: str, both: Five) -> Five | None:
    """Both teams' official inactive players, or None if malformed or conflicting with ``both``."""
    if sent is None:
        return {home: (), away: ()}
    if not isinstance(sent, dict) or not set(sent).issubset({home, away}):
        return None
    starters = {p for v in both.values() for p in v}
    found: dict[str, tuple[int, ...]] = {}
    seen: set[int] = set()
    for team in (home, away):
        ids = sent.get(team, [])
        if not isinstance(ids, list) or not all(type(p) is int and p > 0 for p in ids):
            return None
        unique = set(ids)
        if unique & starters or unique & seen:
            return None
        seen.update(unique)
        found[team] = tuple(sorted(unique))
    return found


def usable(slate: Sequence[Mapping[str, Any]], lineups: Lineups, now: datetime) -> tuple[dict[str, Five], dict[str, str]]:  # noqa: E501  # fmt: skip
    """The games to forecast now, and why the others are not."""
    if not timedelta(0) <= now - lineups.observed <= FRESH:
        raise TipoffError(f"the lineups were observed at {lineups.observed.isoformat()}")
    take, skip = {}, {}
    for g in slate:
        tip = datetime.fromisoformat(g["tip"])
        both = fives(lineups.games.get(g["game_id"]), g["home"], g["away"])
        if now >= tip:
            skip[g["game_id"]] = "it has started"
        elif tip - now > OPEN:
            skip[g["game_id"]] = "it is too early"
        elif both is None:
            skip[g["game_id"]] = "no five starters for both teams"
        else:
            take[g["game_id"]] = both
    return take, skip


# --- What earlier games say about players left off the five ------------------------------------------


def started(z: Mapping[str, Any], before: int) -> list[tuple[int, int, str, set[int], set[int]]]:
    """(day, game, team, first five, everyone seen) of each regular game before ``before``."""
    day, game = z["known_ord"].astype(np.int64), z["game_code"].astype(np.int64)
    use = z["regular"].astype(bool) & (day < before)
    segment = z["seg_possession"].astype(np.int64)
    rows = np.flatnonzero(use[segment])
    rows = rows[np.lexsort((rows, z["possession_seq"][segment[rows]], game[segment[rows]]))]
    out: dict[tuple[int, str], tuple[int, set[int], set[int]]] = {}
    sides = [
        (z[t].astype(str), z[p].astype(np.int64))
        for t, p in (("offense_team", "seg_offense"), ("defense_team", "seg_defense"))
    ]
    for i in rows.tolist():
        k = int(segment[i])
        for team, ids in sides:
            on = set(ids[i].tolist()) - {0}
            held = out.setdefault((int(game[k]), str(team[k])), (int(day[k]), on, set()))
            held[2].update(on)
    found = [(d, g, t, first, seen) for (g, t), (d, first, seen) in out.items()]
    return sorted(found, key=lambda r: r[:3])


def taught(
    panels: Sequence[Path], minutes: Mapping[tuple[int, str], Mapping[int, float]], day: date
) -> Fives:
    """The odds that a regular starter left off the five still plays, from games before ``day``."""
    state = Fives()
    for path in panels:
        with np.load(path, allow_pickle=False) as z:
            games = started({k: z[k] for k in _PANEL}, day.toordinal())
        # Learn with what was known that morning: each day's games only after the whole day.
        for at in sorted({r[0] for r in games}):
            for _, game, team, first, seen in (r for r in games if r[0] == at):
                if len(first) == 5:
                    state.learn(team, minutes.get((game, team), {}), first, seen)
    return state


_PANEL = (
    "known_ord game_code regular possession_seq offense_team defense_team "
    "seg_possession seg_offense seg_defense"
).split()


# --- Forecasts ----------------------------------------------------------------------------------------


def forecast(
    prepared: joint.Prepared,
    shared: Any,
    state: Fives,
    take: Mapping[str, Five],
    model: str,
    inactive: Mapping[str, Five] | None = None,
) -> dict[str, dict[str, Any]]:
    """The model's forecast before and after the fives (and optional inactive lists)."""
    changed = {
        (int(game), team): state.minutes(
            team,
            shared.minutes[int(game), team],
            five,
            (inactive or {}).get(game, {}).get(team),
        )
        for game, both in take.items()
        for team, five in both.items()
    }
    old = joint.refresh(prepared, shared)[model]
    new = joint.refresh(prepared, replace(shared, minutes={**shared.minutes, **changed}))[model]
    return {
        game: {
            "t30": {"margin": old[int(game)].margin, "probability": old[int(game)].probability},
            "tipoff": {"margin": new[int(game)].margin, "probability": new[int(game)].probability},
            "minutes": {
                t: {str(p): round(v, 3) for p, v in sorted(changed[int(game), t].items())}
                for t in both
            },
        }
        for game, both in take.items()
    }


def keep(
    folder: Path, game: str, made: datetime, row: Mapping[str, Any], late: Callable[[], str | None]
) -> tuple[Path | None, str | None]:
    """Write one receipt, whole or not at all, unless it repeats the game's newest or is ``late``.

    Fives or inactive lists that change and change back are written each time, so the newest
    receipt always stands.
    """
    said = json.dumps(
        [row["model"], row["pass"], row["fives"], row.get("inactive") or {}], sort_keys=True
    )
    digest = hashlib.sha256(said.encode()).hexdigest()[:12]
    earlier = sorted(folder.glob(f"{game}-*.json"))
    if earlier and earlier[-1].stem.endswith(digest):
        return None, None
    path = folder / f"{game}-{made.astimezone(UTC):%Y%m%dT%H%M%S%fZ}-{digest}.json"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tipoff-", dir=folder) as name:
        staged = Path(name) / path.name
        staged.write_text(json.dumps(row, indent=1, sort_keys=True, allow_nan=False) + "\n")
        if reason := late():
            return None, reason
        os.link(staged, path)  # unlike a rename, it never replaces a file
    return path, None


def newest_pass(root: Path, day: date) -> tuple[Path, Path]:
    """The newest finished pass of the day and the night whose ratings it uses."""
    from bil.live.run import clock, finished

    nights = [p for p in finished(root, day, "nightly") if not prune.pruned(p)]
    if not nights:
        raise TipoffError(f"no finished nightly build for {day}")
    last = max([*nights, *finished(root, day, "refresh")], key=clock)
    night = json.loads((last / "run.json").read_text())["nightly"]
    return last, Path(night) if night else last


def todays(last: Path) -> list[dict[str, Any]]:
    """The pass's games."""
    try:
        if json.loads((last / "done.json").read_text()).get("no_games"):
            return []
        games = json.loads((last / "season/extension.json").read_text())["slate"]["games"]
    except (OSError, ValueError, KeyError) as error:
        raise TipoffError(f"the games of {last.name} cannot be read: {error}") from error
    return list(games)


def run(c: Config, lineups: Path, now: datetime, clock: Any = None) -> dict[str, Any]:
    """One look. ``clock`` gives the time again as each receipt is published."""
    tell = clock or (lambda: datetime.now(UTC))
    if c.model == "v10":
        raise TipoffError("v10 has no quick refresh")
    day = now.astimezone(ET).date()
    last, night = newest_pass(c.output, day)
    slate = todays(last)
    sent = Lineups.read(lineups / f"{day.isoformat()}.json")
    take, skip = usable(slate, sent, now)
    by_id = {g["game_id"]: g for g in slate}
    ruled_out: dict[str, Five] = {}
    for game in list(take):
        g = by_id[game]
        parsed = inactives(sent.inactive.get(game), g["home"], g["away"], take[game])
        if parsed is None:
            del take[game]
            skip[game] = "malformed inactive list"
        else:
            ruled_out[game] = parsed
    made: list[str] = []
    if not take:
        return {"written": made, "skipped": skip}
    shared = live.load(last / "shared.pkl")
    panels = [p for p in sorted((last / PANELS).glob("*.npz")) if p.stem >= SINCE]
    state = taught(panels, shared.minutes, day)
    rows = forecast(live.load(night / "prepared.pkl"), shared, state, take, c.model, ruled_out)
    digest = sha256_file(last / "shared.pkl")
    tips = {g["game_id"]: datetime.fromisoformat(g["tip"]) for g in slate}
    for game, row in rows.items():

        def late(tip: datetime = tips[game]) -> str | None:
            at = tell()
            if at >= tip:
                return "it started before the forecast was ready"
            old = at - sent.observed > FRESH
            return "the lineups grew old before the forecast was ready" if old else None

        done = tell()
        if reason := late():
            skip[game] = reason
            continue
        path, reason = keep(c.output / "tipoff" / day.isoformat(), game, done, {
            "game_id": game, "model": c.model, "tip_utc": tips[game].isoformat(),
            "made_utc": done.isoformat(), "pass": last.name,
            "pass_shared_sha256": digest,
            "lineups": {"observed_utc": sent.observed.isoformat(), "source": sent.source,
                        "sha256": sent.sha256},
            "fives": {t: sorted(v) for t, v in take[game].items()},
            "inactive": {t: list(v) for t, v in ruled_out[game].items()},
            "odds_left_off": round(state.odds, 4), **row,
        }, late)  # fmt: skip
        if reason:
            skip[game] = reason
        if path:
            made.append(path.name)
    return {"written": made, "skipped": skip}


def main(argv: Collection[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--lineups", type=Path, required=True, help="folder of <day>.json files")
    a = parser.parse_args(None if argv is None else list(argv))
    try:
        with alone(a.lineups):
            found = run(Config.load(a.config), a.lineups, datetime.now(UTC))
    except TipoffError as reason:
        print(json.dumps({"written": [], "reason": str(reason)}))
        return 1
    print(json.dumps(found))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
