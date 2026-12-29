"""Seal APEX before each group of tips, without anyone at the keyboard (#1004, #1008).

    python -m bil.models.apex_upstream.live CONFIG

A timer starts this every five minutes. One run does whatever is due and stops:

1. **Once a morning**, when the live runner has published the day's first pass: this season's hustle
   and shot files, the coaches, and a whole bundle. The ratings take 24 minutes of that.
2. **When a game is 45 minutes from tip**: the minutes, features and forecasts again, from the newest
   injury reports and the newest JALEN pass, around the morning's ratings. That takes about three
   minutes. Only the games that are due are sealed, so every group of tips has its own receipt, and
   three more runs follow while a wave can still end inside the window of ``apex_admission``, which
   closes 25 minutes before tip.
3. **When starting fives are out**: the forecast at T−0. It is made again when the fives, the scratches
   or the JALEN forecast it is blended with have changed. It uses the wave that was made for that game.

Signed receipts go to ``staging`` and from there into ``store``, which never replaces a file. Every run
first publishes what an earlier one left in ``staging``. A game that could not be sealed in time stays
missing. No earlier forecast is put in its place. Whatever went wrong is written once to standard
error, which the ops watchdog reads, and kept in the day's ``problems.json``.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import pickle
import shutil
import sys
import traceback
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, fields
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd  # type: ignore[import-untyped]

from bil.evaluation import apex_admission as admission
from bil.live.tipoff import FRESH, Lineups
from bil.models.apex.config import AUTHORIZED_LIVE_SEASON_END as SEASON
from bil.models.apex.runner import (
    REQUIRED_SEAL_NUMERIC_FIELDS as NEEDED,
)
from bil.models.apex.runner import (
    RunnerPaths,
    load_day_player_lookup,
    read_live_slate,
    rescore_live_lineups_file,
    run_full_replay,
    seal_daily_slate,
)
from bil.models.apex.tipoff import fit_fives_prior_from_panels
from bil.models.starting_fives import LAST, Fives

from . import coaches, sources
from .config import BuildConfig
from .daily import build, games_known

START = timedelta(minutes=45)
STOP = timedelta(minutes=29)  # a wave takes over three minutes, and the rule needs 25 at its end
WAIT = timedelta(minutes=35)  # until here a wave waits for a pass that is being made
RUNNING = timedelta(minutes=15)  # an unfinished pass that is older than this has failed
EARLY = timedelta(hours=2)  # a day without a bundle this long before the first tip is a problem
BASE = timedelta(minutes=45)  # a whole bundle, with some room
KEEP_DAYS = 3
TOTALS = admission.TOTALS


@dataclass(frozen=True)
class Config:
    root: Path  # the checkout that holds the data
    live: Path  # the output of the live runner
    lineups: Path
    snapshots: Path
    panels: Path
    coaches: Path
    newcomers: Path
    schedule: Path  # a pinned denominator
    out: Path
    sign: bool = True

    @classmethod
    def read(cls, path: Path) -> Config:
        said: dict[str, Any] = json.loads(path.read_text())
        paths: dict[str, Any] = {
            f.name: Path(said.pop(f.name)).expanduser() for f in fields(cls) if f.name != "sign"
        }
        return cls(**paths, **said)


def say(text: str) -> None:
    print(f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ} {text}", flush=True)


# What a day's bundle gives the sealers ----------------------------------------------------------


def train_fives(paths: RunnerPaths, day: date) -> Fives:
    """The minutes of announced starters, learnt from games before ``day``."""
    with duckdb.connect() as db:
        rows = db.execute(
            """SELECT game_id::BIGINT, team_id::BIGINT, player_id::BIGINT, min_t30
            FROM read_parquet(?)
            WHERE game_date::DATE < ? AND game_id LIKE '002%' AND min_t30 > 0""",
            [str(paths.artifacts_dir / paths.minutes_filename), day],
        ).fetchall()
    projected: dict[tuple[int, int], dict[int, float]] = {}
    for game, team, player, minutes in rows:
        projected.setdefault((game, team), {})[player] = float(minutes)
    fives = fit_fives_prior_from_panels(paths.artifacts_dir / "panels", projected, before_day=day)
    # The wave is pickled for T-0, and the class makes new players' histories with a lambda.
    fives.history.default_factory = partial(deque, maxlen=LAST)
    return fives


def slate_rows(
    forecasts: pd.DataFrame, tips: Mapping[str, str], day: str, totals: Mapping[str, float]
) -> list[dict[str, Any]]:
    """The day's forecasts as ``seal_daily_slate`` takes them."""

    def number(row: Any, name: str) -> float | None:
        value = getattr(row, name, None)
        return None if value is None or math.isnan(value) else float(value)

    out = []
    for r in forecasts[forecasts.game_date.dt.strftime("%Y-%m-%d") == day].itertuples(index=False):
        game = str(r.game_id_str)
        if game not in tips:
            raise ValueError(f"Game {game} on {day} has no tip_utc in extension.json")
        row: dict[str, Any] = {
            "game_id": game,
            "tip_utc": tips[game],
            "home_team_id": int(r.home_team_id),
            "away_team_id": int(r.away_team_id),
            "h2_margin": float(r.h2_margin),
            "h2_win_prob": float(r.h2_win_prob),
            "h2_total": float(r.h2_total),
            "apex_total": float(r.apex_total),
            "jalen_v1_margin": number(r, "v1_margin"),
            "jalen_v1_prob": number(r, "v1_prob"),
            "apex_ens_v1_margin": number(r, "apex_ens_v1_margin"),
            "apex_ens_v1_prob": number(r, "apex_ens_v1_prob"),
        }
        if totals.get(game) is not None and math.isfinite(totals[game]):
            row[TOTALS] = float(totals[game])
        out.append(row)
    return out


def jalen_t0(folder: Path) -> dict[str, tuple[float, float]]:
    """JALEN's newest forecast for each game after its lineups were announced."""
    out: dict[str, tuple[float, float]] = {}
    seen: dict[str, str] = {}
    for path in sorted(folder.glob("*.json")):
        said = json.loads(path.read_text())
        game, now = str(said["game_id"]).zfill(10), said.get("tipoff") or {}
        chance = now.get("probability", now.get("prob"))
        made = str(said.get("made_utc", ""))
        if "margin" in now and chance is not None and made >= seen.get(game, ""):
            seen[game] = made
            out[game] = float(now["margin"]), float(chance)
    return out


# One day ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pass:
    """One finished pass of the live runner."""

    folder: Path
    started: datetime

    @property
    def totals(self) -> dict[str, float]:
        path = self.folder / "totals.json"
        said = json.loads(path.read_text()).get("full", {}) if path.is_file() else {}
        return {str(k).zfill(10): v for k, v in said.items()}


def newest_pass(live: Path, day: date) -> Pass | None:
    found = []
    for folder in (live / "runs" / str(day)).glob("*-*Z"):
        needed = ("done.json", "joint.json", "shared.pkl", "season/extension.json")
        if all((folder / n).is_file() for n in needed):
            stamp = datetime.strptime(folder.name.rpartition("-")[2], "%Y%m%dT%H%M%SZ")
            found.append(Pass(folder, stamp.replace(tzinfo=UTC)))
    return max(found, key=lambda p: p.started, default=None)


def pass_is_running(live: Path, day: date, at: datetime) -> bool:
    """Whether the live runner is still making a pass that started a short time ago."""
    for folder in (live / "runs" / str(day)).glob("*-*Z"):
        stamp = datetime.strptime(folder.name.rpartition("-")[2], "%Y%m%dT%H%M%SZ")
        young = timedelta(0) <= at - stamp.replace(tzinfo=UTC) <= RUNNING
        if young and not (folder / "done.json").is_file():
            return True
    return False


class Day:
    def __init__(self, cfg: Config, day: date) -> None:
        self.cfg, self.day = cfg, day
        self.home = cfg.out / "days" / str(day)
        self.staging = {k: cfg.out / "staging" / k for k in ("t30", "t0")}

    def problem(self, text: str) -> None:
        """Say it once a day where the ops watchdog looks."""
        self.home.mkdir(parents=True, exist_ok=True)
        path = self.home / "problems.json"
        said = json.loads(path.read_text()) if path.is_file() else {}
        if text not in said:
            now = f"{datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ}"
            path.write_text(json.dumps(said | {text: now}, indent=1) + "\n")
            print(f"{now} {self.day}: {text}", file=sys.stderr, flush=True)

    def sealed(self) -> set[str]:
        """Games whose signed slate is in staging."""
        out: set[str] = set()
        for path in (self.staging["t30"] / str(self.day)).glob("t30-slate-*.json"):
            if path.with_suffix(".tsr").is_file() or not self.cfg.sign:
                out |= {g["game_id"] for g in json.loads(path.read_text())["games"]}
        return out

    def build_config(self, now: Pass, out: Path, games: Path | None) -> BuildConfig:
        return BuildConfig(
            root=self.cfg.root,
            refresh=now.folder,
            out=out,
            snapshots=self.cfg.snapshots,
            panels=self.cfg.panels,
            ft_dir=None,
            day=self.day,
            standins=frozenset(read_live_slate(now.folder)[0]),
            games=games,
            newcomers=self.cfg.newcomers,
        )

    # 1. The morning

    def bases(self) -> list[Path]:
        return sorted(p for p in self.home.glob("base-*") if (p / "upstream.json").is_file())

    def base(self) -> Path | None:
        return max(self.bases(), default=None)

    def games(self) -> Path | None:
        """The newest hustle and shot files, of today or of an earlier day."""
        found = [p.parent for p in self.cfg.out.glob("days/*/games-*/manifest.json")]
        return max(found, default=None)

    def morning(self, now: Pass) -> Path:
        stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
        self.home.mkdir(parents=True, exist_ok=True)
        try:
            sources.games(self.cfg.root, self.cfg.out / "clone", self.home / f"games-{stamp}")
        except Exception as error:  # the newest earlier files are better than no forecast
            self.problem(f"no new hustle and shot files, using {self.games()}: {error!r}")
        try:
            coaches.capture(self.cfg.coaches)
        except Exception as error:
            self.problem(f"no new coach release, using the captured ones: {error!r}")
        out = self.home / f"base-{stamp}"
        build(self.build_config(now, out, self.games()), self.cfg.coaches, offline=True)
        say(f"built {out}")
        return out

    # 2. T−30

    def wave(self, now: Pass, base: Path, due: set[str]) -> None:
        stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
        room = self.home / f"wave-{stamp}"
        bundle = self.build_config(now, room / "bundle", self.games())
        paths = RunnerPaths(
            repo_root=self.cfg.root,
            artifacts_dir=bundle.out,
            out_dir=room / "run",
            live_refresh_dir=now.folder,
            shot_clock=bundle.shots,
        )
        try:
            build(bundle, self.cfg.coaches, offline=True, base=base)
            self.seal(now, stamp, due, bundle, paths)
        finally:  # over half a gigabyte, and all of it can be made again
            for folder in (bundle.out, paths.out_dir):
                shutil.rmtree(folder, ignore_errors=True)

    def seal(
        self, now: Pass, stamp: str, due: set[str], bundle: BuildConfig, paths: RunnerPaths
    ) -> None:
        room, day = paths.out_dir.parent, str(self.day)
        forecasts, states, frames, _ = run_full_replay(
            paths,
            max_season_end=SEASON,
            allow_authorized_2027=True,
            frame_dates={day},
            max_game_date=day,
        )
        shutil.copyfile(bundle.out / "upstream.json", room / "upstream.json")
        with duckdb.connect() as db:
            db.execute(
                f"""COPY (SELECT * FROM read_parquet(?) WHERE game_date::DATE=?)
                TO '{room / "minutes.parquet"}' (FORMAT parquet)""",
                [str(bundle.out / paths.minutes_filename), self.day],
            )
        rows = slate_rows(forecasts, read_live_slate(now.folder)[1], day, now.totals)
        # One game without a JALEN forecast must not hold up the others that tip with it.
        whole = {r["game_id"] for r in rows if all(r[k] is not None for k in NEEDED)}
        for game in sorted(due - whole):
            self.problem(f"{game} has no whole forecast in {now.folder.name}")
        if not due & whole:
            raise ValueError(f"no due game has a whole forecast: {sorted(due)}")
        path, meta = seal_daily_slate(
            day_str=day,
            slate_rows=rows,
            out_dir=self.staging["t30"],
            game_ids=due & whole,
            max_lead_minutes=60.0,
            sign_rfc3161=self.cfg.sign,
        )
        say(f"sealed {meta['sealed_game_ids']} from {now.folder.name}, skipped {meta['skipped']}")
        if self.cfg.sign:
            signed = datetime.fromisoformat(meta["signed_at_utc"])
            for game in json.loads(path.read_text())["games"]:
                if datetime.fromisoformat(game["tip_utc"]) - signed < admission.T30_LEAD[0]:
                    self.problem(f"{game['game_id']} was signed too late to count")
        try:
            ready = {
                "games": sorted(meta["sealed_game_ids"]),
                "state": states[SEASON],
                "frames": frames,
                "fives": train_fives(paths, self.day),
                "lookup": load_day_player_lookup(paths, SEASON, day),
            }
            part = room / "tipoff.part"
            part.write_bytes(pickle.dumps(ready))
            part.replace(room / "tipoff.pkl")
        finally:  # neither may cost the other: a sealed game gets no second wave
            self.publish()

    def publish(self) -> None:
        """Copy signed receipts that ``store`` lacks into it. It never replaces a file."""
        for kind, staging in self.staging.items():
            folder, store = (p / str(self.day) for p in (staging, self.cfg.out / "store" / kind))
            left = {p.name for p in folder.glob("*.tsr") if not (store / p.name).is_file()}
            if not left:
                continue
            every = admission.pinned_schedule(self.cfg.schedule)
            for stem, what in admission.keep(folder, store, kind, every).items():
                if what not in ("kept", "already kept"):
                    self.problem(f"{stem}: {what}")

    # 3. T−0

    def waves(self) -> dict[str, tuple[str, dict[str, Any]]]:
        """For each sealed game, the newest wave that was made for it."""
        out: dict[str, tuple[str, dict[str, Any]]] = {}
        for path in sorted(self.home.glob("wave-*/tipoff.pkl")):
            ready = pickle.loads(path.read_bytes())  # our own file, written above
            out |= {game: (path.parent.name, ready) for game in ready["games"]}
        return out

    def tipoff(self, at: datetime) -> None:
        file = self.cfg.lineups / f"{self.day}.json"
        if not file.is_file():
            return
        sent = Lineups.read(file)
        if not timedelta(0) <= at - sent.observed <= FRESH:
            return
        jalen = jalen_t0(self.cfg.live / "tipoff" / str(self.day))
        log = self.home / "tipoff-done.json"
        done = json.loads(log.read_text()) if log.is_file() else {}
        by_wave: dict[str, tuple[dict[str, Any], dict[str, str]]] = {}
        for game, (wave, ready) in self.waves().items():
            known = [wave, sent.games.get(game), sent.inactive.get(game), jalen.get(game)]
            mark = hashlib.sha256(json.dumps(known, sort_keys=True).encode()).hexdigest()[:16]
            new = done.get(game, {}).get("mark") != mark
            if game in sent.games and ready["frames"][game].tip_utc > at and new:
                by_wave.setdefault(wave, (ready, {}))[1][game] = mark
        for wave, (ready, marks) in by_wave.items():
            made, skipped = rescore_live_lineups_file(
                lineups_path=file,
                frames={g: ready["frames"][g] for g in marks},
                state=ready["state"],
                fives_model=ready["fives"],
                out_dir=self.staging["t0"] / str(self.day),
                player_lookup=ready["lookup"],
                jalen_t0_by_game=jalen or None,
                sign_rfc3161=self.cfg.sign,
            )
            for game, why in skipped.items():
                if why.startswith("invalid"):
                    self.problem(f"{game} at T-0: {why}")
            if made:
                done |= {r.game_id: {"mark": marks[r.game_id], "wave": wave} for r in made}
                log.write_text(json.dumps(done, indent=1) + "\n")
                say(f"sealed at T-0 {[r.game_id for r in made]} from {wave}")
        self.publish()

    def look_back(self, at: datetime) -> None:
        """Name every scheduled game that has passed its time without a receipt."""
        games = admission.pinned_schedule(self.cfg.schedule, {self.day}).values()
        sealed = self.sealed()
        log = self.home / "tipoff-done.json"
        late = json.loads(log.read_text()) if log.is_file() else {}
        for g in games:
            if g.tip <= at and g.game_id in sealed and g.game_id not in late:
                self.problem(f"{g.game_id} has no T-0 receipt")
            if g.tip - at < admission.T30_LEAD[0] and g.game_id not in sealed:
                self.problem(f"{g.game_id} has no T-30 receipt")
        if games and min(g.tip for g in games) - at < EARLY and self.base() is None:
            self.problem("there is no bundle two hours before the first tip")


# One run ----------------------------------------------------------------------------------------


def due_games(tips: Mapping[str, str], sealed: set[str], at: datetime, running: bool) -> set[str]:
    """Games to seal now. With a pass in the making, a wave waits for it while there is time."""
    lead = {g: datetime.fromisoformat(t) - at for g, t in tips.items() if g not in sealed}
    due = {g for g, left in lead.items() if STOP <= left <= START}
    if running and all(lead[g] > WAIT for g in due):
        return set()
    return due


def tick(cfg: Config, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
    at = clock()
    today = Day(cfg, at.astimezone(coaches.ET).date())
    try:
        today.publish()
    except Exception as error:  # it is tried again every five minutes and must not stop a wave
        today.problem(f"receipts wait in staging: {error!r}")
    try:
        now = newest_pass(cfg.live, today.day)
        if now is not None:
            forecast(cfg, today, now, clock)
    finally:
        try:
            today.tipoff(clock())
        finally:
            today.look_back(clock())


def forecast(cfg: Config, today: Day, now: Pass, clock: Callable[[], datetime]) -> None:
    """The morning's bundle and the wave that is due, if any."""
    at = clock()
    _, tips = read_live_slate(now.folder)
    lead = {g: datetime.fromisoformat(t) - at for g, t in tips.items()}
    sealed = today.sealed()
    if not any(left >= STOP for g, left in lead.items() if g not in sealed):
        return
    base = today.base()
    if base is None:
        base = today.morning(now)
    elif games_known(now.folder) != json.loads((base / "upstream.json").read_text())["games_known"]:
        # A result came late. Rate it too, unless a wave or a tip is due before that would be done.
        calm = all(left < timedelta(0) or left > START + BASE for left in lead.values())
        if calm and len(today.bases()) < 3:
            say("completed games have changed since the morning")
            base = today.morning(now)
        else:
            today.problem("a result came in after the ratings were made")
    running = pass_is_running(cfg.live, today.day, clock())
    if due := due_games(tips, sealed, clock(), running):
        today.wave(newest_pass(cfg.live, today.day) or now, base, due)


def tidy(cfg: Config, day: date) -> None:
    """Drop bundles and source files of days that are over. Receipts and small records stay."""
    for folder in (cfg.out / "days").glob("20*"):
        if date.fromisoformat(folder.name) < day - timedelta(days=KEEP_DAYS):
            for old in (*folder.glob("base-*"), *folder.glob("games-*")):
                shutil.rmtree(old)
            for old in folder.glob("wave-*/tipoff.pkl"):
                old.unlink()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("config", type=Path)
    cfg = Config.read(parser.parse_args(argv).config)
    cfg.out.mkdir(parents=True, exist_ok=True)
    with (cfg.out / "lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0  # another run is at work
        status = {"started": datetime.now(UTC).isoformat(), "error": None}
        try:
            tick(cfg)
            tidy(cfg, datetime.now(coaches.ET).date())
        except Exception as error:
            traceback.print_exc()
            status["error"] = f"{type(error).__name__}: {error}"[:500]
        status["finished"] = datetime.now(UTC).isoformat()
        (cfg.out / "status.json").write_text(json.dumps(status, indent=1) + "\n")
    return int(status["error"] is not None)


if __name__ == "__main__":
    sys.exit(main())
