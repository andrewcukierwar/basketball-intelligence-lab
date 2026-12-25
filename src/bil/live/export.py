"""Versioned files for the dashboards (#797, #798): JSON and Parquet, sealed by a manifest (#865).

Each publish is a new folder that is never changed afterwards. ``latest.json`` points at the
newest. docs/live-exports.md describes every field. All values are forecasts or ratings from
before the games, except ``impact`` and ``game_credit``, whose values all start with ``postgame_``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pyarrow as pa  # type: ignore[import-untyped]
import pyarrow.parquet as pq  # type: ignore[import-untyped]

from bil.data.pilot_sources import sha256_file
from bil.evaluation import m12_anchored as anchored
from bil.evaluation import m12_lines as ml
from bil.evaluation import m12_totals as tot
from bil.evaluation.sub13_development import private_output, write

SCHEMA = "1.1"
LEAD = timedelta(minutes=30)
REPORT_AGE = timedelta(hours=2)  # the store adds a report every hour from 9:05 to 22:05
LABEL = "Experimental"
CENTRAL = (0.10, 0.25, 0.50, 0.75, 0.90)
LIMITS = {"margin": (-45.0, 45.0), "total": (170.0, 290.0), "pace": (80.0, 120.0)}
Rows = list[dict[str, Any]]


class ExportError(ValueError):
    pass


def _number(value: Any, digits: int = 4) -> float:
    found = round(float(value), digits)
    if not np.isfinite(found):
        raise ExportError("a value is not a finite number")
    return found


def _ranges(name: str, values: Sequence[float], levels: Sequence[float]) -> dict[str, float]:
    return {
        f"{name}_p{round(q * 100):02d}": _number(v) for q, v in zip(levels, values, strict=True)
    }  # noqa: E501


def _sample(name: str, draws: Any) -> dict[str, float]:
    return {f"{name}_mean": _number(np.mean(draws)),
            **_ranges(name, np.quantile(draws, CENTRAL, method="inverted_cdf"), CENTRAL)}  # fmt: skip


def games(
    day: Mapping[str, Any], slate: Mapping[str, Any], names: Mapping[str, str],
    made: Mapping[str, Mapping[str, Sequence[float]]], chosen: str, reports: Mapping[int, Any],
    now: datetime,
) -> Rows:  # fmt: skip
    """One row per game. Margins are home minus away; probabilities are for the home team."""
    listed = {int(g["game_id"]): g for g in slate["games"]}
    if {g["id"] for g in day["games"]} != set(listed):
        raise ExportError("the forecasts do not cover exactly the day's games")
    out = []
    for i, g in enumerate(day["games"]):
        tip = datetime.fromisoformat(listed[g["id"]]["tip"])
        report = reports.get(g["id"])
        sent = {
            t: bool(report and report.team_statuses(t) is not None) for t in (g["home"], g["away"])
        }  # noqa: E501
        published = report.published if report and any(sent.values()) else None
        known = min(now, tip - LEAD)
        margin, chance = made[chosen][str(g["id"])]
        row = {
            "game_id": f"{g['id']:010d}", "date": slate["day"], "tip_utc": tip.isoformat(),
            "home_team_id": int(g["home"]), "home": names[g["home"]],
            "away_team_id": int(g["away"]), "away": names[g["away"]], "neutral": g["neutral"],
            "model": chosen, "margin": _number(margin), "home_win_probability": _number(chance, 5),
            "total": _number(day["total"][i]),
            "home_points": _number((day["total"][i] + margin) / 2),
            "away_points": _number((day["total"][i] - margin) / 2),
            "pace": _number(day["pace"][i]), "blowout_probability": _number(day["blowout"][i], 5),
            "home_report_in": sent[g["home"]], "away_report_in": sent[g["away"]],
            "report_published_utc": published.astimezone(UTC).isoformat() if published else None,
            "report_cutoff_utc": (tip - LEAD).isoformat(),
            "cutoff_passed": now >= tip - LEAD,
            "reports_current": bool(
                published and all(sent.values()) and known - published <= REPORT_AGE
            ),
        }  # fmt: skip
        for name in ("margin", "total", "home", "away"):
            label = f"{name}_points" if name in ("home", "away") else name
            row |= _ranges(label, day["quantiles"][name][i], tot.QUANTILES)
        for name, forecast in made.items():
            if name != chosen:
                other = forecast[str(g["id"])]
                row |= {f"shadow_{name}_margin": _number(other[0]),
                        f"shadow_{name}_home_win_probability": _number(other[1], 5)}  # fmt: skip
        if not 0 < row["home_win_probability"] < 1 or any(
            not low <= row[k] <= high for k, (low, high) in LIMITS.items()
        ):
            raise ExportError(f"game {row['game_id']} has an impossible forecast")
        out.append(row)
    return out


def players(day: Mapping[str, Any], names: Mapping[int, str], reports: Mapping[int, Any]) -> Rows:
    """One row per projected player: minutes and eight stats, given that the player appears."""
    out = []
    rows = day["rows"]
    seen: dict[tuple[int, bool], int] = {}
    for i, person in enumerate(rows["player_id"].tolist()):
        game, home, team = int(rows["game_id"][i]), bool(rows["home"][i]), str(rows["team"][i])
        place = seen.get((game, home), 0)  # the simulator keeps each side's row order
        seen[game, home] = place + 1
        report = reports.get(game)
        listed = (report.team_statuses(team) if report else None) or {}
        row = {
            "game_id": f"{game:010d}", "team_id": int(team), "player_id": person,
            "player": names.get(person), "report_status": listed.get(person),
            "minutes": _number(day["minutes"]["trees"][i]),
            "minutes_if_active": _number(day["minutes"]["played"][i]),
            "active_probability": _number(day["draws"][game].active[0 if home else 1][:, place].mean()),  # noqa: E501
        }  # fmt: skip
        for stat, found in zip(ml.STATS, day["lines"], strict=True):
            row[f"{stat}_mean"] = _number(found["mean"][i])
            row |= _ranges(stat, found["quantiles"][i], ml.QUANTILES)
        out.append(row)
    return out


def availability(
    day: Mapping[str, Any], names: Mapping[int, str], reports: Mapping[int, Any]
) -> Rows:  # noqa: E501
    """Every player the official reports list for the day's games."""
    return [
        {"game_id": f"{g['id']:010d}", "team_id": int(team), "player_id": int(person),
         "player": names.get(int(person)), "status": status}
        for g in day["games"] if reports.get(g["id"])
        for team in (g["home"], g["away"])
        for person, status in sorted((reports[g["id"]].team_statuses(team) or {}).items())
    ]  # fmt: skip


def simulation(day: Mapping[str, Any]) -> tuple[Rows, Rows]:
    """Joint draws, summarised: one row per game, and one per player and combined stat."""
    whole, combined = [], []
    for g in day["games"]:
        d = day["draws"][g["id"]]
        points = d.points.astype(np.float64)
        key = f"{g['id']:010d}"
        whole.append({
            "game_id": key, "draws": len(points),
            "home_win_probability": _number((points[:, 0] > points[:, 1]).mean()),
            "overtime_probability": _number((d.overtimes > 0).mean()),
            "home_away_correlation": _number(np.corrcoef(points.T)[0, 1]),
            **_sample("total", points.sum(1)), **_sample("margin", points[:, 0] - points[:, 1]),
        })  # fmt: skip
        for side, home in ((0, True), (1, False)):
            rows = day["rows"]
            at = np.flatnonzero((rows["game_id"] == g["id"]) & (rows["home"] == home))
            for j, person in enumerate(rows["player_id"][at].tolist()):
                lines = d.players[side][d.active[side][:, j], j]
                if len(lines) < 50:
                    continue  # too few appearances to describe
                for name, columns in anchored.COMBOS.items():
                    combined.append({
                        "game_id": key, "team_id": int(g["home"] if home else g["away"]),
                        "player_id": person, "stat": name,
                        **_sample("sum", lines[:, columns].sum(1)),
                    })  # fmt: skip
    return whole, combined


def ratings(path: Path, capture: Path, day: date) -> Rows:
    """Every rostered player, with a rating before the day's games if BIL-Joint has one."""
    with duckdb.connect() as db:
        cursor = db.execute(
            "SELECT p.*, offense, defense, net, offense_sd, defense_sd, net_sd FROM ("
            "SELECT player_id, any_value(player), CASE WHEN count(DISTINCT team_id) = 1 "
            "THEN any_value(team_id) END FROM read_parquet(?) GROUP BY 1) p LEFT JOIN "
            "(SELECT * FROM read_parquet(?) WHERE before_games_on = ?) r USING (player_id) "
            "ORDER BY 1",
            [str(capture / "rosters.parquet"), str(path), day],
        )
        fields = ("offense", "defense", "net", "offense_sd", "defense_sd", "net_sd")
        return [
            {"before_games_on": day.isoformat(), "player_id": int(i), "player": n,
             "team_id": None if t is None else int(t), "rated": values[0] is not None,
             **{k: None if v is None else _number(v) for k, v in zip(fields, values, strict=True)}}
            for i, n, t, *values in cursor.fetchall()
        ]  # fmt: skip


def game_credit(path: Path, names: Mapping[int, str]) -> Rows:
    """#794's points and win probability added, for each player in each finished game."""
    values = [f"postgame_{w}_{n}" for w in ("wpa", "points") for n in ("total", "offence", "defence")]  # noqa: E501  # fmt: skip
    rows = pq.read_table(path).to_pylist()  # without a row it lacks some columns
    rows.sort(key=lambda r: (r["game_id"], r["player_id"]))
    return [
        {"game_id": r["game_id"], "player_id": int(r["player_id"]),
         "player": names.get(int(r["player_id"])),
         **{k.replace("offence", "offense").replace("defence", "defense"): _number(r[k], 5) for k in values}}
        for r in rows
    ]  # fmt: skip


def _names(capture: Path) -> tuple[dict[int, str], dict[str, str]]:
    with duckdb.connect() as db:
        people: dict[int, str] = {}
        for file, column in (("player_bio", "player_name"), ("rosters", "player")):
            people |= {
                int(i): str(n) for i, n in db.execute(
                    f"SELECT player_id, any_value({column}) FROM read_parquet(?) GROUP BY 1",
                    [str(capture / f"{file}.parquet")],
                ).fetchall()
            }  # fmt: skip
        teams = {
            str(i): str(n) for i, n in db.execute(
                "SELECT DISTINCT home_team_id, home_team_abbreviation FROM read_parquet(?) "
                "WHERE game_id LIKE '002%'", [str(capture / "schedule.parquet")],
            ).fetchall()
        }  # fmt: skip
    return people, teams


#: Fields that can be empty in every row of a table, and their type then
OPTIONAL = {
    "report_published_utc": pa.string(), "report_status": pa.string(), "player": pa.string(),
    "team_id": pa.int64(),
}  # fmt: skip


def _table(rows: Rows) -> Any:
    """A column keeps its type on a day when all its values are missing."""
    made = pa.Table.from_pylist(rows)
    for i, field in enumerate(made.schema):
        if pa.types.is_null(field.type):
            if field.name not in OPTIONAL:
                raise ExportError(f"{field.name} is empty")
            made = made.set_column(i, field.name, made[field.name].cast(OPTIONAL[field.name]))
    return made


def save(folder: Path, tables: Mapping[str, Rows]) -> dict[str, Any]:
    """Both formats of every table, with their hashes."""
    files: dict[str, Any] = {}
    for name, rows in tables.items():
        if not rows:
            raise ExportError(f"{name} is empty")
        text = json.dumps(rows, indent=1, allow_nan=False, ensure_ascii=False)
        (folder / f"{name}.json").write_text(text + "\n", encoding="utf-8")
        pq.write_table(_table(rows), folder / f"{name}.parquet")
        for kind in ("json", "parquet"):
            file = f"{name}.{kind}"
            files[file] = {"rows": len(rows), "sha256": sha256_file(folder / file)}
    return files


def verify(folder: Path) -> dict[str, Any]:
    """The manifest, after checking that every file still matches it."""
    manifest: dict[str, Any] = json.loads((folder / "manifest.json").read_text())
    found = {p.name for p in folder.iterdir() if p.suffix in (".json", ".parquet")}
    if found != {*manifest["files"], "manifest.json"}:
        raise ExportError(f"{folder} does not hold exactly the listed files")
    for name, entry in manifest["files"].items():
        if sha256_file(folder / name) != entry["sha256"]:
            raise ExportError(f"{name} changed after it was published")
    return manifest


def point(root: Path, folder: Path, digest: str) -> bool:
    """Move ``latest.json`` to ``folder`` unless it already names this export or a newer one.

    ``digest`` is the manifest's hash from when it was written, not from now.
    """
    if sha256_file(folder / "manifest.json") != digest:
        raise ExportError(f"the manifest of {folder.name} changed after it was published")
    manifest = verify(folder)
    path = root / "latest.json"
    if path.exists():
        now = json.loads(path.read_text())
        if now["as_of"] > manifest["as_of"] or now["manifest_sha256"] == digest:
            return False
    temporary = path.with_suffix(".new")
    temporary.write_text(json.dumps({
        "schema": SCHEMA, "as_of": manifest["as_of"], "day": manifest["day"],
        "folder": str(folder.relative_to(root)),
        "manifest_sha256": digest,
    }, indent=1) + "\n")  # fmt: skip
    os.replace(temporary, path)
    return True


def publish(c: Any, folder: Path, nightly: Path, day: date, now: datetime, tree: str) -> dict[str, Any]:  # noqa: E501  # fmt: skip
    """Seal the export in its own folder. The runner points ``latest.json`` at it once it is done."""
    from bil.evaluation.m12_live_season import load

    record = json.loads((folder / "season/extension.json").read_text())
    capture = nightly / "capture"
    mine = json.loads((folder / "run.json").read_text())
    earlier = folder / "steps/reports.json"  # only a refresh has it
    held, kept = load(folder / "day.pkl"), load(folder / "kept.pkl")["reports"]
    saved = {k: v for f in ("joint", "v10") for k, v in json.loads((folder / f"{f}.json").read_text()).items()}  # noqa: E501  # fmt: skip
    made = {k: saved[k] for k in (c.model, *c.shadows)}
    people, teams = _names(capture)
    whole, combined = simulation(held)
    tables = {
        "games": games(held, record["slate"], teams, made, c.model, kept, now),
        "players": players(held, people, kept),
        "simulation_games": whole, "simulation_players": combined,
        "ratings": ratings(nightly / "ratings.parquet", capture, day),
        "impact": json.loads((nightly / "impact.json").read_text())["players"],
    }  # fmt: skip
    listed = availability(held, people, kept)
    if listed:
        tables["availability"] = listed
    kind = "nightly" if folder == nightly else "refresh"
    # Exports are kept for good, so what does not change during the day is in one of them.
    credit = game_credit(nightly / "attribution.parquet", people) if folder == nightly else []
    if credit:
        tables["game_credit"] = credit
    stamp = now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = c.output / "exports" / day.isoformat() / f"{stamp}-{kind}"
    private_output(target)
    staging = target.with_name(f".{target.name}")
    staging.mkdir(parents=True)
    files = save(staging, tables)
    written = datetime.now(UTC)  # the real clock, unlike ``now``
    manifest = {
        "schema": SCHEMA, "label": LABEL, "prospective_claim": False, "market_input": False,
        "day": day.isoformat(), "kind": kind, "as_of": now.astimezone(UTC).isoformat(),
        "written_at": written.isoformat(timespec="seconds"), "clock_given": mine["clock_given"],
        "made_before_tip": {g["game_id"]: written < datetime.fromisoformat(g["tip_utc"])
                            for g in tables["games"]},
        "data_through": record["through"], "model": c.model, "shadows": list(c.shadows),
        "totals": c.totals, "source_tree": tree, "reports": record["reports"],
        "steps": {p.stem: sha256_file(p) for p in sorted((folder / "steps").glob("*.json"))},
        "config_sha256": sha256_file(folder / "config.json"), "nightly": nightly.name,
        "nightly_steps": json.loads(earlier.read_text())["checks"]["nightly_steps"]
        if earlier.exists() else None,
        "files": files,
    }  # fmt: skip
    write(staging / "manifest.json", manifest)
    os.replace(staging, target)
    verify(target)
    digest = sha256_file(target / "manifest.json")
    return {
        "folder": str(target),
        "manifest_sha256": digest,
        "rows": {k: len(v) for k, v in tables.items()},
    }
