"""The steps of a night's build, each run as its own process (#865).

``python -m bil.live.steps STEP --config FILE --folder F [--day D] [--now T]``. A step reads the
files earlier steps left in the folder, writes its own and leaves a receipt with their hashes. Any
problem raises, so the driver stops before an export.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.data import live_reports, live_slate, sdv_live, season_audit, season_evidence
from bil.data import season_extension as extension
from bil.data.pilot_sources import sha256_file
from bil.evaluation import bil_xrapm_pure_run as weekly
from bil.evaluation import m12_line_minutes as lm
from bil.evaluation import m12_lines as ml
from bil.evaluation import m12_live_season as live
from bil.evaluation import m12_pure_families as pure
from bil.evaluation.sub13_development import write
from bil.live import export, heads, joint, outlook, replay, whatif
from bil.live import season as playing
from bil.models import m12_live_ratings
from bil.models.m12_anchored_sim import Constants
from bil.site import inplay

ROOT = Path(__file__).resolve().parents[3]
NO_GAMES, NOT_READY = 3, 4  # exit codes
PROP_DRAWS = 5000  # per game, for chances of player stats together
MOVEMENT_AGE = timedelta(hours=36)  # the page is captured twice a day
MODELS = ("joint_context", "joint", "v10")


@dataclass(frozen=True)
class Config:
    """Where everything is. Written once per install; docs/refresh.md lists the fields."""

    main: Path  # the reviewed data store
    panel: Path  # reviewed possession panels up to 2025-26
    ratings: Path  # the reviewed #684 run
    sealed: Mapping[str, Path]  # each candidate's sealed forecasts, checked in every pass
    line_picks: Path  # #792's choice of mean and shape per stat
    sim_constants: Path  # #839's constants
    movements: Path  # captures of the league's transactions page
    reports: Path  # the #55 injury report store
    output: Path
    model: str  # #864's choice
    shadows: tuple[str, ...]
    totals: str  # ``full`` or ``scorers``, #864's choice
    witness: bool  # send each export's hash to an outside timestamp service

    @classmethod
    def load(cls, path: Path) -> Config:
        raw = json.loads(path.read_text())
        if raw.keys() != cls.__dataclass_fields__.keys():
            raise ValueError(f"the config needs exactly {sorted(cls.__dataclass_fields__)}")
        if raw["sealed"].keys() != set(live.SEALED):
            raise ValueError(f"sealed needs exactly {sorted(live.SEALED)}")
        plain = ("sealed", "model", "shadows", "totals", "witness")
        found: dict[str, Any] = {k: raw[k] for k in plain}
        found |= {k: Path(v).expanduser() for k, v in raw.items() if k not in plain}
        found["sealed"] = {k: Path(v).expanduser() for k, v in raw["sealed"].items()}
        found["shadows"] = tuple(raw["shadows"])
        if not {found["model"], *found["shadows"]} <= set(MODELS) or found["totals"] not in (
            "full", "scorers",
        ):  # fmt: skip
            raise ValueError("unknown model or totals choice")
        if not isinstance(found["witness"], bool):
            raise ValueError("witness is true or false")
        return cls(**found)


# --- season data ----------------------------------------------------------------


def copy(source: Path, target: Path) -> None:
    """A clone on APFS, so it takes almost no space. Links stay links."""
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = "-Rc" if sys.platform == "darwin" else "-RP"
    subprocess.run(["/bin/cp", flags, str(source), str(target)], check=True)


def newest_movement(store: Path, now: datetime, inputs: Path) -> tuple[Path, datetime]:
    """The last good capture of the transactions page made by ``now``, copied to ``inputs``."""
    for folder in sorted((store / "captures/pregame").iterdir(), reverse=True):
        manifest = folder / "manifest.json"
        if not manifest.is_file():
            continue
        for entry in json.loads(manifest.read_text())["entries"]:
            if entry["key"] == "nba_player_movement" and entry["ok"]:
                seen = datetime.fromisoformat(entry["observed_utc"])
                path = store / entry["object_relpath"]
                if seen <= now and sha256_file(path) == entry["sha256"]:
                    copy(manifest, inputs / manifest.relative_to(store))
                    copy(path, inputs / entry["object_relpath"])
                    return inputs / entry["object_relpath"], seen
    raise ValueError("no usable capture of the transactions page")


def check_movement(seen: datetime, now: datetime, allowed: bool) -> None:
    if now - seen > MOVEMENT_AGE and not allowed:
        raise ValueError(f"the transactions page was last captured {seen.isoformat()}")


def keep_reports(store: Path, inputs: Path, day: date, now: datetime) -> Path:
    """Copies of every injury report this run may use, laid out as in the store."""
    inputs.mkdir(parents=True)
    for folder in live_reports.captures(store, day, now):
        copy(folder, inputs / folder.relative_to(store))
    return inputs


def missing_games(capture: Path, through: date) -> dict[str, list[str]]:
    """Finished regular-season games that a source does not have yet."""
    with duckdb.connect() as db:
        for name in ("schedule", "team_logs", "player_logs", "pbp"):
            db.read_parquet(str(capture / f"{name}.parquet")).create_view(name)
        db.execute(
            "CREATE TEMP TABLE due AS SELECT game_id, home_pts, away_pts FROM schedule "
            "WHERE game_id LIKE '002%' AND game_date::DATE <= ?", [through],
        )  # fmt: skip
        tests = {
            "schedule": "SELECT game_id FROM due WHERE home_pts IS NULL OR away_pts IS NULL",
            "team_logs": "SELECT game_id FROM due LEFT JOIN team_logs t USING (game_id) "
            "GROUP BY 1 HAVING count(t.team_id) <> 2",
            "player_logs": "SELECT game_id FROM due LEFT JOIN player_logs p USING (game_id) "
            "GROUP BY 1 HAVING count(p.player_id) < 10",
            "pbp": "SELECT game_id FROM due WHERE game_id NOT IN (SELECT game_id FROM pbp)",
        }
        if not db.sql("SELECT count(*) FROM due").fetchall()[0][0]:
            raise ValueError("the schedule has no finished games")
        found = {k: sorted(g for (g,) in db.sql(q).fetchall()) for k, q in tests.items()}
    return {k: v for k, v in found.items() if v}


def revisions(new: Path, old: Path) -> dict[str, dict[str, int]]:
    """How the source changed games that the last good night already had.

    ``lost`` rows are gone; ``changed`` rows have another value, such as a corrected stat.
    """
    record = json.loads((old / "extension.json").read_text())
    slate = [g["game_id"] for g in record.get("slate", {}).get("games", [])]
    out = {}
    with duckdb.connect() as db:
        for name in ("team_logs", "player_logs", "possession_context"):
            key = season_audit.TABLES[name][1]
            for view, folder in (("a", new), ("b", old)):
                file = season_audit._read(season_audit.path(folder / "data", name))
                db.execute(f"CREATE OR REPLACE TEMP TABLE {view} AS SELECT * FROM {file}")
            db.execute("DELETE FROM b WHERE game_id IN (SELECT unnest(?))", [slate])
            db.execute("DELETE FROM a WHERE game_id NOT IN (SELECT game_id FROM b)")
            lost = db.sql(f"SELECT count(*) FROM b ANTI JOIN a USING ({key})").fetchall()[0][0]
            moved = db.sql(season_audit._moved(db, key)).fetchall()[0][0]
            out[name] = {"lost": int(lost), "changed": int(moved - lost)}
    return out


class NotReady(ValueError):
    """The source has not caught up with yesterday's games yet."""


def season(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """Yesterday's data, checked, then today's games and the newest injury reports."""
    day, folder, capture = a.day, a.folder / "season", a.folder / "capture"
    if a.capture is None:
        sdv_live.capture(capture)
    else:
        copy(a.capture, capture)
    through = day - timedelta(days=1)
    if not live_slate.scheduled(capture, day):
        raise live_slate.NoGames(f"no regular-season games on {day}")
    missing = missing_games(capture, through)
    unexpected = {k: [g for g in v if g not in a.allow_missing] for k, v in missing.items()}
    if any(unexpected.values()):
        raise NotReady(f"source not complete through {through}: {unexpected}")
    commit = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    movement = newest_movement(c.movements, a.now, a.folder / "inputs/movements")
    check_movement(movement[1], a.now, a.accept_stale_movements)
    tables = a.folder / "evidence"
    if a.capture is None:
        before = a.previous.parent / "evidence" if a.previous else None
        evidence = season_evidence.tonight(tables, before)
    else:  # a night made again: the evidence it had, and no download
        evidence = season_evidence.replayed(tables, a.capture.parent)
    extension.build(
        c.main, folder, capture, movement, c.panel, through, commit, ROOT,
        tables if evidence["from"] else None,
    )  # fmt: skip
    audit = season_audit.run(folder, [])
    problems = [
        f for f in audit["failures"] if f != "no earlier extension with ratings was compared"
    ]  # noqa: E501
    if problems:
        raise ValueError(f"the season data failed its checks: {problems}")
    changed = revisions(folder, a.previous) if a.previous else None
    if changed and any(v["lost"] for v in changed.values()) and not a.accept_lost_rows:
        raise ValueError(f"the source dropped rows the last build had: {changed}")
    slate = live_slate.add(folder, c.main, capture, day, ROOT)
    kept = keep_reports(c.reports, a.folder / "inputs/reports", day, a.now)
    reports = live_reports.update(folder, capture, kept, day, a.now)
    return {
        "through": through.isoformat(), "games": len(slate["games"]), "missing": missing,
        "movement": {"path": str(movement[0]), "observed": movement[1].isoformat(),
                     "stale_accepted": a.accept_stale_movements},
        "possession_coverage": audit["possession_coverage"], "revisions": changed,
        "matchup_nights_not_yet_published":
            audit["tables"]["matchups"]["nights_not_yet_published"],
        "evidence": evidence,
        "reports": reports, "capture_sha256": sha256_file(capture / "capture.json"),
    }  # fmt: skip


def ratings(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    folder = a.folder / "season"
    extension.register(folder)
    panel = live_slate.rating_panel(folder, a.day)
    config = c.ratings / "dev/m12-v2-config.json"
    return m12_live_ratings.build(folder / "data", panel, c.ratings, config, folder / "684")


def sealed_manifest(run: Path) -> dict[str, Any]:
    """The manifest of a finished run's export, if it is still the one ``done.json`` names."""
    sealed = json.loads((run / "done.json").read_text())["export"]
    path = Path(sealed["folder"]) / "manifest.json"
    if sha256_file(path) != sealed["manifest_sha256"]:
        raise ValueError(f"the export of {run.name} changed after it was made")
    manifest: dict[str, Any] = json.loads(path.read_text())
    return manifest


def verified(night: Path) -> dict[str, str]:
    """Hashes of a finished night's receipts, after checking that this code made them.

    ``done.json`` names the sealed export, its manifest names the receipts, and those name the
    files a refresh reads, down to the download.
    """
    if not (night / "done.json").exists():
        raise ValueError(f"{night.name} did not finish")
    listed = sealed_manifest(night)["steps"]
    tree, found = weekly.source_tree(), {}
    for step in ("season", "ratings", "prepare", "impact"):
        path = night / f"steps/{step}.json"
        if sha256_file(path) != listed[step]:
            raise ValueError(f"the {step} receipt of {night.name} changed after it was made")
        record = json.loads(path.read_text())
        if record["source_tree"] != tree:
            raise ValueError(f"other code made {night.name}: run nightly again")
        for name, digest in record["files"].items():
            if sha256_file(night / name) != digest:
                raise ValueError(f"{name} of {night.name} changed after it was made")
        found[step] = listed[step]
        if step == "season":
            capture = night / "capture"
            if sha256_file(capture / "capture.json") != record["checks"]["capture_sha256"]:
                raise ValueError(f"the download of {night.name} changed after it was made")
            sdv_live.load_capture(capture)  # checks every file
    return found


def reports(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """A copy of the night's season folder with the newest injury reports."""
    folder, receipts = a.folder / "season", verified(a.nightly)
    night = json.loads((a.nightly / "steps/season.json").read_text())["checks"]
    page = night["movement"]  # it can grow too old between the night and now
    check_movement(datetime.fromisoformat(page["observed"]), a.now, page["stale_accepted"])
    copy(a.nightly / "season", folder)
    kept = keep_reports(c.reports, a.folder / "inputs/reports", a.day, a.now)
    made = live_reports.update(folder, a.nightly / "capture", kept, a.day, a.now)
    return {**made, "nightly_steps": receipts}


# --- forecasts ---------------------------------------------------------------------


def enter(a: argparse.Namespace) -> Path:
    folder: Path = a.folder / "season"
    live.enter(
        folder, sha256_file(folder / "extension.json"), sha256_file(folder / "684/ratings.csv")
    )
    return folder


def stage(name: str) -> Any:
    """One of #864's stages, unchanged, with its check against the sealed forecasts."""

    def run(c: Config, a: argparse.Namespace) -> dict[str, Any]:
        paths = {f"sealed_{k}": v for k, v in c.sealed.items()}
        made = live.run_stage(
            argparse.Namespace(stage=name, season=a.folder / "season", output=a.folder, **paths)
        )
        checks: dict[str, Any] = made["checks"]
        return checks

    return run


def saved_filter(night: Path) -> Any:
    """Last night's filter state, if this same code wrote it and it is intact. Else start over."""
    receipt, state = night / "steps/prepare.json", night / "filter.pkl"
    if not receipt.exists() or not state.exists():
        return None
    record = json.loads(receipt.read_text())
    if record["source_tree"] != weekly.source_tree():
        return None
    return live.load(state) if record["files"].get(state.name) == sha256_file(state) else None


def prepare(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    folder = enter(a)
    shared = live.load(a.folder / "shared.pkl")
    data = live.isolate(folder / "data", a.folder / "isolated")
    saved = saved_filter(a.previous.parent) if a.previous else None
    made, kept, after = joint.prepare(
        shared, data, folder / "684/ratings.csv", folder / extension.PANEL_CACHE,
        a.folder / "ratings.parquet", saved,
    )  # fmt: skip
    live.save(a.folder / "prepared.pkl", made)
    live.save(a.folder / "filter.pkl", kept)
    return {
        "continued_after": date.fromordinal(after).isoformat() if after else None,
        "days": len(made.snapshots),
        "last_day": date.fromordinal(max(made.snapshots)).isoformat(),
    }  # noqa: E501


def joint_games(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    enter(a)
    made = joint.refresh(
        live.load((a.nightly or a.folder) / "prepared.pkl"), live.load(a.folder / "shared.pkl")
    )
    live.forecasts(a.folder / "joint.json", made)
    return {"gap": {k: live.gap(f, c.sealed["joint"], k) for k, f in made.items()}}


def shared(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """#864's stage, and what each report status would do to the day's minutes (#798)."""
    found: dict[str, Any] = {}
    with whatif.recorded(a.day, found):
        checks: dict[str, Any] = stage("shared")(c, a)
    live.save(a.folder / "asked.pkl", found)
    return checks


def what_if(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """What the site needs to redo the day's forecasts with other injuries."""
    enter(a)
    if c.model != "joint_context":
        raise ValueError("the what-if tool only knows JALEN's own model")
    if c.totals != "full":
        raise ValueError("the what-if tool only knows the ``full`` totals")
    night = a.nightly or a.folder
    found = {k: live.load(a.folder / f"{k}.pkl") for k in ("shared", "kept", "asked")}
    names, _ = export._names(night / "capture")
    made = whatif.build(
        a.day, found["shared"], live.load(night / "prepared.pkl"), found["kept"], found["asked"],
        pure.load_suite(a.folder / "suite.pkl").weeks, a.folder / "season/data", names,
        json.loads((a.folder / "joint.json").read_text())[c.model],
        json.loads((a.folder / "totals.json").read_text())[c.totals],
    )  # fmt: skip
    write(a.folder / "whatif.json", made)
    return {"games": len(made["games"])}


def rest_of_season(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """Every regular player's expected minutes, games and rates from today on (#799)."""
    made = outlook.build(enter(a), a.folder / "capture", c.sealed["darko"], a.day)
    write(a.folder / "outlook.json", {"day": a.day.isoformat(), "players": made})
    return {"players": len(made)}


def play_out(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """The rest of the season, played 10,000 times (#801)."""
    folder = enter(a)
    snap = live.load(a.folder / "prepared.pkl").snapshots[a.day.toordinal()]
    made, roster = playing.build(folder, a.folder / "capture", c.sealed["darko"], snap, a.day)
    write(a.folder / "playout.json", made)
    write(a.folder / "roster.json", roster)
    return {"games_left": made["games_left"], "draws": made["draws"]}


def played(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    enter(a)
    shared, kept = live.load(a.folder / "shared.pkl"), live.load(a.folder / "kept.pkl")
    found = heads.played_minutes(shared, kept["reports"], kept["index"])
    live.save(a.folder / "played.pkl", found)
    return {"rows": len(found)}


def downstream(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """Totals, lines and simulation for the day, on the chosen model's margins."""
    folder = enter(a)
    out = a.folder
    shared = live.load(out / "shared.pkl")
    saved = json.loads((out / ("v10.json" if c.model == "v10" else "joint.json")).read_text())
    margins = {int(k): v[0] for k, v in saved[c.model].items()}
    totals = json.loads((out / "totals.json").read_text())[c.totals]
    env = heads.environment(
        shared, pure.load_suite(out / "suite.pkl").weeks, folder / "data", margins,
        {int(k): v for k, v in totals.items()},
    )  # fmt: skip
    rows: dict[str, Any] = ml.load_rows(out / "rows.npz")
    given = env.for_lines()
    rows["environment"] = np.array([given.get(int(i), [np.nan] * 4) for i in rows["game_id"]])
    minutes = lm.columns(rows, live.load(out / "learned.pkl")["projected"]["trees"], live.load(out / "played.pkl"))  # noqa: E501  # fmt: skip
    at = np.flatnonzero(rows["day"] == a.day.toordinal())
    picks = json.loads(c.line_picks.read_text())["stats"]
    found = heads.lines({**rows, "minutes": minutes["played"]}, picks, at)
    means = np.column_stack([f["mean"] for f in found])
    more = heads.usage({**rows, "minutes": minutes["played"]}, picks, at, found)
    write(out / "usage.json", {"players": [
        {"game_id": f"{int(rows['game_id'][i]):010d}", "player_id": int(rows["player_id"][i]),
         **{k: float(v[j]) for k, v in more.items()}}
        for j, i in enumerate(at)
    ]})  # fmt: skip
    skills = heads.day_skills(
        folder / "data", folder / extension.PANEL_CACHE, c.sealed["darko"], a.day, extension.YEAR,
        [int(p) for p in rows["player_id"][at]],
    )  # fmt: skip
    places = [i for i, g in enumerate(env.games) if g.day == a.day]
    anchors = {
        env.games[i].game_id: ((env.total[i] + env.margin[i]) / 2,
                               (env.total[i] - env.margin[i]) / 2, env.pace[i])
        for i in places
    }  # fmt: skip
    if (
        set(anchors) != {int(g) for g in rows["game_id"][at]}
        or not np.isfinite(np.array(list(anchors.values()))).all()
    ):
        raise ValueError("a game of the day has no totals or no player rows")
    games = heads.simulator_inputs(rows, at, minutes["trees"], means, skills, anchors)
    constants = Constants.load(json.loads(c.sim_constants.read_text())["constants"]["anchored"])
    live.save(out / "day.pkl", {
        "games": [
            {"id": g.game_id, "home": g.home_team, "away": g.away_team, "neutral": bool(g.neutral)}
            for g in (env.games[i] for i in places)  # never the stand-in result
        ],
        "pace": env.pace[places],
        "total": env.total[places], "margin": env.margin[places],
        "quantiles": {k: s.quantiles[places] for k, s in env.spreads.items()},
        "blowout": env.spreads["margin"].tail[places],
        "rows": {k: rows[k][at] for k in ("game_id", "team", "home", "player_id", "uncertain")},
        "minutes": {k: minutes[k][at] for k in ("trees", "played")},
        "lines": found,
        "draws": {g.game_id: heads.simulate(g, constants) for g in games},
        "inputs": games,
    })  # fmt: skip
    return {"games": len(places), "players": int(at.size)}


def props(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """Every draw of a longer simulation, for chances of player stats together (#800)."""
    enter(a)
    day = live.load(a.folder / "day.pkl")
    constants = Constants.load(json.loads(c.sim_constants.read_text())["constants"]["anchored"])
    rows, found = day["rows"], {}
    for g in day["inputs"]:
        d = heads.simulate(g, constants, PROP_DRAWS)
        order = [rows["player_id"][(rows["game_id"] == g.game_id) & (rows["home"] == home)]
                 for home in (True, False)]  # fmt: skip
        if [len(p) for p in order] != [x.shape[1] for x in d.active]:
            raise ValueError("the simulator has other players than the stat lines")
        found[f"{g.game_id:010d}"] = {
            "players": [int(p) for p in np.concatenate(order)], "draws": PROP_DRAWS,
            "data": heads.packed(d, g.game_id),
        }  # fmt: skip
    live.save(a.folder / "props.pkl", found)
    return {"games": len(found), "draws": PROP_DRAWS}


def replays(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    """This season's finished games, forecast again after every play (#803)."""
    folder = a.folder
    margins = json.loads((folder / ("v10.json" if c.model == "v10" else "joint.json")).read_text())
    made = replay.build(
        folder / "capture", margins[c.model],
        json.loads((folder / "totals.json").read_text())[c.totals], inplay.load(),
    )  # fmt: skip
    write(folder / "inplay.json", made)
    return {"games": len(made["games"]), "skipped": len(made["skipped"])}


def publish(c: Config, a: argparse.Namespace) -> dict[str, Any]:
    return export.publish(c, a.folder, a.nightly or a.folder, a.day, a.now, weekly.source_tree())


#: every step, with the files it leaves for later ones
STEPS: dict[str, tuple[Any, tuple[str, ...]]] = {
    "season": (season, ("season/extension.json",)),
    "ratings": (ratings, ("season/684/ratings.csv",)),
    "reports": (reports, ("season/extension.json",)),
    "shared": (shared, (*live.WRITES["shared"], "asked.pkl")),
    "v10": (stage("v10"), live.WRITES["v10"]),
    "minutes": (stage("minutes"), live.WRITES["minutes"]),
    "totals": (stage("totals"), live.WRITES["totals"]),
    "prepare": (
        prepare,
        ("prepared.pkl", "ratings.parquet", "parts.parquet", "debuts.parquet", "filter.pkl"),
    ),
    "joint": (joint_games, ("joint.json",)),
    "played": (played, ("played.pkl",)),
    "downstream": (downstream, ("day.pkl", "usage.json")),
    "whatif": (what_if, ("whatif.json",)),
    "props": (props, ("props.pkl",)),
    "outlook": (rest_of_season, ("outlook.json",)),
    "playout": (play_out, ("playout.json", "roster.json")),
    "replays": (replays, ("inplay.json",)),
    "export": (publish, ()),
}


def main(
    argv: Sequence[str] | None = None, known: Mapping[str, tuple[Any, tuple[str, ...]]] = STEPS
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=known)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--folder", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    parser.add_argument("--now", type=datetime.fromisoformat, required=True)
    parser.add_argument("--nightly", type=Path, help="the night's folder, for a refresh")
    parser.add_argument("--previous", type=Path, help="the last good night's season folder")
    parser.add_argument("--capture", type=Path, help="use this capture; download nothing")
    parser.add_argument("--allow-missing", nargs="*", default=[], metavar="GAME")
    parser.add_argument("--accept-lost-rows", action="store_true")
    parser.add_argument("--accept-stale-movements", action="store_true")
    a = parser.parse_args(argv)
    if a.now.tzinfo is None:
        parser.error("--now needs a time zone")
    run, files = known[a.step]
    try:
        checks = run(Config.load(a.config), a)
    except live_slate.NoGames as reason:
        print(reason)
        return NO_GAMES
    except NotReady as reason:
        shutil.rmtree(a.folder / "capture")  # the next try downloads its own
        print(reason)
        return NOT_READY
    receipts = a.folder / "steps"
    receipts.mkdir(exist_ok=True)
    write(receipts / f"{a.step}.json", {
        "step": a.step, "source_tree": weekly.source_tree(), "checks": checks,
        "files": {f: sha256_file(a.folder / f) for f in files},
    })  # fmt: skip
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
