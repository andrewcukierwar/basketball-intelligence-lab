"""Which signed pre-tip receipts may count for each scheduled game (#1004, #1008, #1013, #932).

The report is read-only. Nothing here signs, repairs or enrolls. Every scheduled game is reported, with a
reason when it has no usable receipt, so a missed run cannot vanish from a denominator.

Three kinds of evidence are read:

- ``t30``: APEX slates of ``seal_daily_slate`` (``t30-slate-<digest>.json``, many games each)
- ``t0``: APEX receipts of ``write_tipoff_receipt`` (``<game>-t0-<digest>.json``)
- ``jalen_t0``: receipts of ``bil.live.tipoff`` signed by ``tipoff_job`` (``<game>-<time>-<digest>``)

A receipt is *verified* when its three files exist, its name and clocks agree with its contents, its
tip is the pinned schedule's, and a pinned authority signed those exact bytes before tip. The
request (``.tsq``) must be there, but it is no evidence and is not read.

``RULE`` picks one receipt when a game has several. The registered protocol does not say which one
counts. The maintainer adopted this rule on December 29, 2026 (ADR-0147). It uses clocks only, never
a forecast's value:

- T−30: the last receipt signed 25 to 60 minutes before tip. The slate can hold games with different
  tips, so the window is checked for each game.
- T−0: the last receipt signed before tip, as docs/research/m14-tipoff.md already says for JALEN.
- At both clocks the forecast was made at most 60 minutes before tip.
- Two receipts with the same clocks are ambiguous, and neither counts.

``python -m bil.evaluation.apex_admission KIND FOLDER --schedule PIN_DIR --day YYYY-MM-DD ...``

The pinned writers publish three files with three renames, so an interruption can leave a partial
set and a repeated run can replace a finished one (#1013). ``keep`` leaves them as they are. Point a
writer at a staging folder, then ``keep`` links each verified set into a store that never replaces a
file. Only a set that is verified there, before the tips it covers, is kept. The sealing
job ``bil.models.apex_upstream.live`` does this.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

from bil.evaluation import rfc3161_receipts
from bil.live.tipoff import FRESH, inactives
from bil.live.tipoff import fives as five_starters
from bil.models.apex.config import APEX_VERSION
from bil.models.apex.runner import REQUIRED_SEAL_NUMERIC_FIELDS

RULE = "m15-proposed-v1"
T30_LEAD = (timedelta(minutes=25), timedelta(minutes=60))
TOTALS = "m12_totals_full"
OPEN = timedelta(minutes=60)  # a forecast made before this knew too little to be either clock's
KINDS = ("t30", "t0", "jalen_t0")
SIDECARS = (".json", ".tsq", ".tsr")
Verify = Callable[[Path, Path], tuple[datetime, str]]


@dataclass(frozen=True)
class Game:
    """One scheduled game of the pinned denominator."""

    game_id: str
    day: date  # Eastern
    tip: datetime
    home: str
    away: str


@dataclass(frozen=True)
class Candidate:
    """What one receipt says about one game."""

    game_id: str
    receipt: str
    status: str  # "verified", or why not
    made: datetime | None = None
    signed: datetime | None = None
    lead_minutes: float | None = None  # from the signature to tip
    forecast: Mapping[str, float] | None = None


@dataclass(frozen=True)
class Admission:
    """The one receipt that counts for a game, or why there is none."""

    game_id: str
    day: date
    tip: datetime
    status: str  # "admitted" or a reason
    receipt: str | None
    lead_minutes: float | None
    verified: int
    candidates: int
    forecast: Mapping[str, float] | None


def pinned_schedule(pin: Path, days: Collection[date] | None = None) -> dict[str, Game]:
    """Regular-season games of a pinned denominator whose bytes match ``pin.json``."""
    file = pin / "schedule.parquet"
    said = json.loads((pin / "pin.json").read_text())["files"]["schedule.parquet"]
    if hashlib.sha256(file.read_bytes()).hexdigest() != said:
        raise ValueError(f"{file} differs from its pin")
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT game_id, game_date, epoch(start_time), home_team_id, away_team_id "
            "FROM read_parquet(?) WHERE game_id LIKE '002%' ORDER BY game_id",
            [str(file)],
        ).fetchall()
    games = {
        str(g): Game(str(g), d, datetime.fromtimestamp(t, UTC), str(h), str(a))
        for g, d, t, h, a in rows
        if days is None or d in days
    }
    if len(games) != sum(days is None or r[1] in days for r in rows):
        raise ValueError(f"{file} lists a game twice")
    return games


def _instant(value: Any) -> datetime:
    at = datetime.fromisoformat(str(value))
    if at.utcoffset() is None:
        raise ValueError("timezone required")
    return at


def _numbers(row: Mapping[str, Any], names: Sequence[str]) -> dict[str, float]:
    out = {name: float(row[name]) for name in names}
    if not all(math.isfinite(v) for v in out.values()):
        raise ValueError("a forecast is not finite")
    return out


def _t30(doc: Mapping[str, Any], digest: str) -> tuple[str, datetime, list[dict[str, Any]]]:
    if doc["version"] != APEX_VERSION or doc["clock"] != "T-30_pregame":
        raise ValueError("wrong clock or version")
    rows = [
        {
            "game": str(r["game_id"]),
            "tip": _instant(r["tip_utc"]),
            "home": str(r["home_team_id"]),
            "away": str(r["away_team_id"]),
            # The registered totals control is there only when the live runner made it.
            "forecast": _numbers(
                r,
                (*REQUIRED_SEAL_NUMERIC_FIELDS, *((TOTALS,) if r.get(TOTALS) is not None else ())),
            ),
        }
        for r in doc["games"]
    ]
    return f"t30-slate-{digest[:12]}", _instant(doc["sealed_at_utc"]), rows


def _lineup(sent: Mapping[str, Any]) -> tuple[str, str]:
    """The two teams of a T−0 receipt, whose lineups must pass the live command's own checks."""
    if not isinstance(sent["fives"], dict) or len(sent["fives"]) != 2:
        raise ValueError("no two teams")
    home, away = sorted(sent["fives"])
    both = five_starters(sent["fives"], home, away)
    if both is None or inactives(sent.get("inactive"), home, away, both) is None:
        raise ValueError("the lineups are not usable")
    return home, away


def _t0(doc: Mapping[str, Any], digest: str) -> tuple[str, datetime, list[dict[str, Any]]]:
    if doc["version"] != APEX_VERSION or doc["clock"] != "T-0_confirmed_lineups":
        raise ValueError("wrong clock or version")
    made, seen = _instant(doc["made_utc"]), _instant(doc["observed_utc"])
    if not timedelta(0) <= made - seen <= FRESH:
        raise ValueError("stale lineups")
    home, away = _lineup(doc["lineups"])
    numbers = _numbers(doc["t0"], ("h2_margin", "h2_win_prob", "h2_total"))
    for name in ("ens_v1_margin", "ens_v1_prob"):  # absent without a paired JALEN receipt
        if doc["t0"].get(name) is not None:
            numbers |= _numbers(doc["t0"], (name,))
    game = str(doc["game_id"])
    row = {"game": game, "tip": _instant(doc["tip_utc"]), "home": home, "away": away}
    return f"{game}-t0-{digest[:12]}", made, [{**row, "forecast": numbers}]


def _jalen_t0(doc: Mapping[str, Any], digest: str) -> tuple[str, datetime, list[dict[str, Any]]]:
    del digest  # its name carries a digest of the inputs, not of the file
    if doc["model"] != "joint_context":
        raise ValueError("another model")
    made, seen = _instant(doc["made_utc"]), _instant(doc["lineups"]["observed_utc"])
    if not timedelta(0) <= made - seen <= FRESH:
        raise ValueError("stale lineups")
    home, away = _lineup(doc)
    inputs = [doc["model"], doc["pass"], doc["fives"]]
    if "inactive" in doc:  # since #987 the digest covers the inactive players too
        inputs.append(doc["inactive"] or {})
    said = json.dumps(inputs, sort_keys=True)
    mark = hashlib.sha256(said.encode()).hexdigest()[:12]
    numbers = _numbers(doc["tipoff"], ("margin", "probability"))
    numbers |= {f"t30_{k}": v for k, v in _numbers(doc["t30"], ("margin", "probability")).items()}
    game = str(doc["game_id"])
    row = {"game": game, "tip": _instant(doc["tip_utc"]), "home": home, "away": away}
    name = f"{game}-{made.astimezone(UTC):%Y%m%dT%H%M%S%fZ}-{mark}"
    return name, made, [{**row, "forecast": numbers}]


_READ = {"t30": _t30, "t0": _t0, "jalen_t0": _jalen_t0}


def _named(stem: str, kind: str) -> str:
    """The game a damaged receipt was meant for, if its name says so."""
    found = re.match(r"\d{10}", stem)
    return found.group() if found and kind != "t30" else ""


def read(
    folder: Path,
    kind: str,
    schedule: Mapping[str, Game],
    verify: Verify = rfc3161_receipts.verify_receipt,
) -> list[Candidate]:
    """Every receipt in ``folder``, one row for each game it covers. Orphan files are rows too."""
    if folder.exists() and not folder.is_dir():
        raise NotADirectoryError(folder)
    out: list[Candidate] = []
    for stem in sorted({p.stem for p in folder.glob("*") if p.suffix in SIDECARS}):
        named = _named(stem, kind)
        files = [folder / (stem + s) for s in SIDECARS]
        if any(p.is_symlink() or not p.is_file() or not p.stat().st_size for p in files):
            out.append(Candidate(named, stem, "incomplete"))
            continue
        try:
            raw = files[0].read_bytes()
            name, made, rows = _READ[kind](json.loads(raw), hashlib.sha256(raw).hexdigest())
            if name != stem:
                raise ValueError("the name differs from the contents")
            if len({r["game"] for r in rows}) != len(rows):
                raise ValueError("a game is listed twice")
            signed, _ = verify(files[2], files[0])
            if files[0].read_bytes() != raw:
                raise ValueError("changed while it was read")
        except (KeyError, TypeError, ValueError, AttributeError, OSError, OverflowError,
                subprocess.SubprocessError) as error:  # fmt: skip
            out.append(Candidate(named, stem, f"invalid: {type(error).__name__}: {error}"[:200]))
            continue
        for row in rows:
            game = schedule.get(row["game"])
            if game is None:
                status = "not on the schedule"
            elif row["tip"] != game.tip:
                status = "another tip than the schedule"
            elif {row["home"], row["away"]} != {game.home, game.away} or (
                kind == "t30" and row["home"] != game.home
            ):
                status = "other teams than the schedule"
            elif made >= game.tip or signed >= game.tip:
                status = "not before tip"
            elif signed < made.replace(microsecond=0):  # some authorities sign whole seconds
                status = "signed before it was made"
            else:
                status = "verified"
            lead = (row["tip"] - signed).total_seconds() / 60
            out.append(Candidate(row["game"], stem, status, made, signed, lead, row["forecast"]))
    return out


def _in_window(c: Candidate, game: Game, kind: str) -> bool:
    assert c.signed is not None and c.made is not None
    lead = game.tip - c.signed
    return game.tip - c.made <= OPEN and (kind != "t30" or T30_LEAD[0] <= lead <= T30_LEAD[1])


def admit(
    candidates: Sequence[Candidate], schedule: Mapping[str, Game], kind: str
) -> list[Admission]:
    """One row for each scheduled game, by ``RULE``."""
    out = []
    for game in sorted(schedule.values(), key=lambda g: (g.tip, g.game_id)):
        mine = [c for c in candidates if c.game_id == game.game_id]
        good = [c for c in mine if c.status == "verified" and c.signed is not None]
        usable = [c for c in good if _in_window(c, game, kind)]
        last = max(((c.signed, c.made) for c in usable), default=None)
        # A name holds a digest of the forecast, so it must not break a tie.
        ties = [c for c in usable if (c.signed, c.made) == last]
        best = ties[0] if len(ties) == 1 else None
        if best is not None:
            status = "admitted"
        elif ties:
            status = "several receipts with the same clocks"
        elif good:
            status = "verified, but outside its window"
        elif mine:
            status = "; ".join(sorted({c.status for c in mine}))
        elif any(not c.game_id for c in candidates):
            status = "no receipt, but a damaged slate may have covered it"
        else:
            status = "no receipt"
        out.append(
            Admission(
                game.game_id, game.day, game.tip, status,
                best.receipt if best else None, best.lead_minutes if best else None,
                len(good), len(mine), best.forecast if best else None,
            )
        )  # fmt: skip
    return out


def keep(
    staging: Path,
    store: Path,
    kind: str,
    schedule: Mapping[str, Game],
    verify: Verify = rfc3161_receipts.verify_receipt,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, str]:
    """Link verified sets of ``staging`` into ``store``, which only ever gains files.

    The signature goes last, so a set without it is unfinished and the next run completes it. When
    a set is already whole, its first signature stands, even if ``staging`` was signed again. A slate
    is kept when any of its games is verified; ``read`` still judges each game.
    """
    said: dict[str, str] = {}
    by_receipt: dict[str, list[Candidate]] = {}
    for c in read(staging, kind, schedule, verify):
        by_receipt.setdefault(c.receipt, []).append(c)
    whole: set[str] = set()
    if any((store / f"{stem}.tsr").exists() for stem in by_receipt):  # each check runs openssl
        there = read(store, kind, schedule, verify)
        whole = {c.receipt for c in there if c.status == "verified"}
    for stem, covered in sorted(by_receipt.items()):
        good = [c for c in covered if c.status == "verified"]
        if not good:
            said[stem] = "not kept: " + "; ".join(sorted({c.status for c in covered}))
            continue
        if (store / f"{stem}.tsr").exists():
            said[stem] = "already kept" if stem in whole else "damaged in the store"
            continue
        first = min(schedule[c.game_id].tip for c in good)
        store.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".keep-", dir=store) as name:
            stage = Path(name)
            for suffix in SIDECARS:  # copies, so that a later write to staging cannot reach them
                shutil.copyfile(staging / (stem + suffix), stage / (stem + suffix))
                _sync(stage / (stem + suffix))
            # Check what is about to be published: staging may have changed since it was read.
            again = read(stage, kind, schedule, verify)
            if {(c.game_id, c.status) for c in again} != {(c.game_id, c.status) for c in covered}:
                said[stem] = "not kept: it changed while it was read"
                continue
            try:
                for suffix in SIDECARS:
                    if clock() >= first:
                        raise TimeoutError("a game it covers has begun")
                    _link(stage / (stem + suffix), store / (stem + suffix))
                _sync(store)
            except (FileExistsError, TimeoutError) as error:
                said[stem] = f"not kept: {error}"
                continue
        said[stem] = "kept"
    return said


def _sync(path: Path) -> None:
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _link(source: Path, target: Path) -> None:
    """Publish one file whole, or accept the same bytes. Never replaces."""
    try:
        os.link(source, target)
    except FileExistsError:
        # A run that stopped before the signature may have left an older request (``.tsq``). It is
        # not evidence by itself, and the signature is checked against the forecast's own bytes.
        if target.suffix != ".tsq" and target.read_bytes() != source.read_bytes():
            raise FileExistsError(f"{target.name} is there with other contents") from None


def summary(rows: Sequence[Admission], candidates: Sequence[Candidate]) -> dict[str, Any]:
    """Coverage by day, with every game that has no admitted receipt."""
    days: dict[str, dict[str, Any]] = {}
    for r in rows:
        day = days.setdefault(str(r.day), {"scheduled": 0, "admitted": 0, "missing": {}})
        day["scheduled"] += 1
        if r.status == "admitted":
            day["admitted"] += 1
        else:
            day["missing"][r.game_id] = r.status
    leads = sorted(r.lead_minutes for r in rows if r.lead_minutes is not None)
    known = {r.game_id for r in rows}
    return {
        "rule": RULE,
        "rule_adopted": True,
        "scheduled": len(rows),
        "admitted": len(leads),
        "coverage": len(leads) / len(rows) if rows else None,
        "lead_minutes": [round(v, 2) for v in (leads[0], leads[len(leads) // 2], leads[-1])]
        if leads
        else None,
        "games_with_several_verified": sum(r.verified > 1 for r in rows),
        "unusable_receipts": {
            f"{c.receipt}/{c.game_id}": c.status for c in candidates if c.status != "verified"
        },
        "verified_for_other_games": sorted(
            {c.game_id for c in candidates if c.status == "verified" and c.game_id not in known}
        ),
        "days": days,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("folder", type=Path, help="the folder that holds one folder for each day")
    parser.add_argument("--schedule", type=Path, required=True, help="a pinned denominator folder")
    parser.add_argument("--day", type=date.fromisoformat, nargs="+", required=True)
    parser.add_argument(
        "--keep-in",
        type=Path,
        metavar="STORE",
        help="first keep verified sets here, then report it",
    )
    parser.add_argument("--rows", action="store_true", help="print each game, without forecasts")
    a = parser.parse_args(argv)
    if not a.folder.is_dir():
        parser.error(f"{a.folder} is not a folder")
    days = sorted(set(a.day))
    every = pinned_schedule(a.schedule)
    schedule = {k: g for k, g in every.items() if g.day in days}
    folder = a.folder
    kept: dict[str, str] = {}
    if a.keep_in is not None:
        if a.keep_in.resolve() == a.folder.resolve():
            parser.error("the store must be another folder")
        for day in days:
            kept |= keep(a.folder / str(day), a.keep_in / str(day), a.kind, every)
        folder = a.keep_in
    found = [c for day in days for c in read(folder / str(day), a.kind, every)]
    rows = admit(found, schedule, a.kind)
    said = summary(rows, found)
    said["days_without_games"] = [
        str(d) for d in days if d not in {g.day for g in schedule.values()}
    ]
    said["missing_folders"] = [str(d) for d in days if not (folder / str(d)).is_dir()]
    if a.keep_in is not None:
        said["kept"] = kept
    if a.rows:
        said["rows"] = [{k: v for k, v in asdict(r).items() if k != "forecast"} for r in rows]
    print(json.dumps(said, indent=1, sort_keys=True, default=str))
    return int(said["admitted"] != said["scheduled"])


if __name__ == "__main__":
    raise SystemExit(main())
