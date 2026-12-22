"""Audit one season extension (#861): shape, completeness, clocks and stability.

Every check compares the live season with 2025-26, the last reviewed season, or with a second
extension that stops on an earlier day. The second comparison is the leakage test: a row that
describes a past game may never change because a later game was played.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import numpy as np

from bil.data import season_extension as ext

YEAR, LABEL = ext.YEAR, ext.LABEL
# table -> (path for a season, the columns that name a row)
_F, _S = ext.FEATURES, ext.SPLITS
TABLES: dict[str, tuple[str, str]] = {
    "team_logs": ("{raw}/team_game_logs.parquet", "game_id, team_id"),
    "player_logs": ("{raw}/player_game_logs.parquet", "game_id, player_id"),
    "matchups": (ext.MATCHUPS + "/{year}.parquet", "game_id, player_id"),
    "shots": (_F + "/{label}/shot.parquet", "game_id, stream_revision, seq"),
    "player_game": (_F + "/{label}/player_game.parquet", ""),
    "possession_context": (_F + "/{label}/possession_context.parquet", ""),
    "possession_segment": (_S + "/{label}/possession_segment.parquet", ""),
    "stint_ledger": (_S + "/{label}/stint_ledger.parquet", ""),
    "player_bio": (ext.SDV + "/player_bio_{end}.parquet", ""),
    "injury_report": ("raw/sdv-injury-reports-748/injury_report_{end}.parquet", ""),
    "current_impact": ("raw/sdv-current-impact-756/nba_current_impact_{end}.parquet", ""),
}
RAW = {YEAR: ext.SNAPSHOT, YEAR - 1: "raw/2025-26/issue-133-r3-v1"}
SUMMED = {
    "matchups": "game_id, player_id",
    "player_game": "game_id, stream_revision, team_id, player_id",
}
NULL_JUMP = 0.02  # report a column whose empty share moved by more than this


def path(data: Path, table: str, year: int = YEAR) -> Path:
    label = f"{year}-{(year + 1) % 100:02d}"
    return data / TABLES[table][0].format(raw=RAW[year], year=year, end=year + 1, label=label)


def _read(file: Path) -> str:
    return "read_parquet('" + str(file).replace("'", "''") + "')"


def _shape(db: duckdb.DuckDBPyConnection, file: Path) -> tuple[dict[str, str], dict[str, float]]:
    """Column types and the empty share of every column; a NaN or infinity counts as an error."""
    source = _read(file)
    types = {r[0]: str(r[1]) for r in db.sql(f"DESCRIBE SELECT * FROM {source}").fetchall()}
    shares = ", ".join(f'avg(("{c}" IS NULL)::INT)' for c in types)
    values = db.sql(f"SELECT {shares} FROM {source}").fetchall()[0]
    floats = [c for c, t in types.items() if t in ("DOUBLE", "FLOAT")]
    if floats:
        bad = " + ".join(f'count(*) FILTER (WHERE NOT isfinite("{c}"))' for c in floats)
        if db.sql(f"SELECT {bad} FROM {source}").fetchall()[0][0]:
            raise ext.ExtensionError(f"{file.name} holds a NaN or infinite value")
    return types, {c: float(v) for c, v in zip(types, values, strict=True)}


def tables(data: Path, through: date) -> dict[str, Any]:
    """Each new table against its 2025-26 counterpart."""
    out: dict[str, Any] = {}
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        for name, (_, key) in TABLES.items():
            new, old = path(data, name), path(data, name, YEAR - 1)
            types, empty = _shape(db, new)
            old_types, old_empty = _shape(db, old)
            rows = db.sql(f"SELECT count(*) FROM {_read(new)}").fetchall()[0][0]
            entry: dict[str, Any] = {
                "rows": rows,
                "columns_added": sorted(types.keys() - old_types.keys()),
                "columns_missing": sorted(old_types.keys() - types.keys()),
                "types_changed": sorted(
                    c for c in types.keys() & old_types.keys() if types[c] != old_types[c]
                ),
                "empty_share_moved": {
                    c: [round(old_empty[c], 4), round(empty[c], 4)]
                    for c in types.keys() & old_empty.keys()
                    if abs(empty[c] - old_empty[c]) > NULL_JUMP
                },
            }
            if key:
                repeated = db.sql(
                    f"SELECT count(*) - count(DISTINCT ({key})) FROM {_read(new)}"
                ).fetchall()[0][0]
                if repeated:
                    raise ext.ExtensionError(f"{name}: {repeated} repeated rows")
            day = next((c for c in ("game_date", "observed_date") if c in types), None)
            if day and name != "injury_report":
                last = db.sql(f'SELECT max("{day}"::DATE) FROM {_read(new)}').fetchall()[0][0]
                if last > through:
                    raise ext.ExtensionError(f"{name} holds a row after {through}")
                entry["last_day"] = last.isoformat()
            out[name] = entry
    return out


def games(data: Path, year: int = YEAR) -> list[SimpleNamespace]:
    """Regular-season games in the shape the report loader reads.

    It only asks which two teams played, and neutral-site games have no home side in the logs.
    """
    with duckdb.connect() as db:
        rows = db.sql(
            "SELECT game_id, game_date::DATE, min(team_id::VARCHAR), max(team_id::VARCHAR) "
            f"FROM {_read(path(data, 'team_logs', year))} "
            "WHERE game_id LIKE '002%' GROUP BY 1, 2 ORDER BY 2, 1"
        ).fetchall()
    return [
        SimpleNamespace(game_id=int(g), season=year, day=d, home_team=h, away_team=a)
        for g, d, h, a in rows
    ]


def reports(data: Path, year: int = YEAR) -> dict[str, Any]:
    """How often a team's official injury report was public 30 minutes before the tip, and how
    old it was then. ``report_datetime`` is the time printed on the NBA's own report."""
    from bil.models.sub13_v6 import load_sdv_reports_t30

    played = games(data, year)
    found, _, _ = load_sdv_reports_t30(data, played, lead_minutes=30)  # type: ignore[arg-type]
    teams: Counter[str] = Counter()
    age, unmatched = [], 0
    for game in played:
        report = found.get(game.game_id)
        if report is None:
            teams["no_report"] += 2
            continue
        if report.published is None or report.published > report.origin:
            raise ext.ExtensionError(f"game {game.game_id} uses a report from after the cutoff")
        age.append((report.origin - report.published).total_seconds() / 60)
        for block in report._blocks:
            teams[block.reason] += 1
            unmatched += block.unmatched
    total = 2 * len(played)
    return {
        "games": len(played),
        "games_with_a_report": len(found),
        "team_sides": dict(sorted(teams.items())),
        "fallback_rate": round(1 - teams["reported"] / total, 4),
        "listed_players_without_an_id": unmatched,
        "report_age_minutes": {
            f"p{q}": round(float(np.percentile(age, q)), 1) for q in (0, 50, 90, 99, 100)
        },
    }


def panel(out: Path) -> dict[str, Any]:
    """The possession panel's clocks and values, next to 2025-26."""
    result = {}
    for label in ("2025-26", LABEL):
        with np.load(out / ext.PANEL_CACHE / f"{label}.npz", allow_pickle=False) as held:
            regular = held["regular"]
            codes, days = held["game_code"][regular], held["known_ord"][regular]
            per_game: dict[int, set[int]] = {}
            for code, day in {*zip(codes.tolist(), days.tolist(), strict=True)}:
                per_game.setdefault(code, set()).add(day)
            if any(len(d) != 1 for d in per_game.values()):
                raise ext.ExtensionError(f"{label}: one game has two dates")
            for name in ("y_pp100", "y_luck_pp100", "context", "seg_share"):
                if not np.isfinite(held[name]).all():
                    raise ext.ExtensionError(f"{label}: {name} is not finite")
            result[label] = {
                "games": len(per_game),
                "first_day": date.fromordinal(int(days.min())).isoformat(),
                "last_day": date.fromordinal(int(days.max())).isoformat(),
                "possessions_per_game": round(int(regular.sum()) / len(per_game), 1),
                "points_per_100": round(float(held["y_pp100"][regular].mean()), 2),
                "luck_adjusted_per_100": round(float(held["y_luck_pp100"][regular].mean()), 2),
                "stable_share": round(float(held["stable"][regular].mean()), 4),
                "neutral_unknown": int(held["neutral_unknown"][regular].sum()),
            }
    return result


def accepted_by_team(data: Path) -> dict[str, Any]:
    """Whether the games without possession data fall mostly on a few teams or weeks."""
    pilot = data / ext.PILOT
    with duckdb.connect() as db:
        rows = db.sql(
            "SELECT team_id, game_date::DATE, game_id IN "
            f"(SELECT game_id FROM {_read(pilot / 'possession.parquet')}) "
            f"FROM {_read(path(data, 'team_logs'))}"
        ).fetchall()
    kept: dict[str, list[bool]] = {}
    months: dict[str, list[bool]] = {}
    for team, day, ok in rows:
        kept.setdefault(str(team), []).append(ok)
        months.setdefault(day.strftime("%Y-%m"), []).append(ok)
    share = sorted(sum(v) / len(v) for v in kept.values())
    return {
        "accepted_share": round(sum(map(sum, kept.values())) / len(rows), 4),
        "lowest_team_share": round(share[0], 4),
        "highest_team_share": round(share[-1], 4),
        "by_month": {m: round(sum(v) / len(v), 4) for m, v in sorted(months.items())},
    }


def later_games_change_nothing(full: Path, earlier: Path) -> dict[str, Any]:
    """Rows for games both extensions hold must be identical in every derived table.

    Summed tables get a relative tolerance of 1e-9, because parallel sums differ in the last bits.
    The frozen parser learns printed names from the season's own play-by-play, so a few early
    games become readable only after a substitute's name has appeared elsewhere. They are listed.
    The luck column trains on earlier readable games, so it is compared up to the first of those.
    """
    cut = date.fromisoformat(json.loads((earlier / "extension.json").read_text())["through"])
    out: dict[str, Any] = {"cut": cut.isoformat()}
    names = (
        "team_logs", "player_logs", "matchups", "shots", "player_game", "possession_context",
        "possession_segment", "stint_ledger",
    )  # fmt: skip
    derived = names[3:]
    blocks = []
    for root in (full, earlier):
        with np.load(root / ext.PANEL_CACHE / f"{LABEL}.npz", allow_pickle=False) as data:
            blocks.append({k: data[k] for k in data.files})
    new_panel, old_panel = blocks
    past = new_panel["known_ord"] <= cut.toordinal()
    late = sorted(set(new_panel["game_id"][past]) - set(old_panel["game_id"]))
    lost = sorted(set(old_panel["game_id"]) - set(new_panel["game_id"]))
    out["games_readable_only_later"] = [str(g) for g in late]
    out["games_no_longer_readable"] = [str(g) for g in lost]
    with duckdb.connect() as db:
        db.execute("SET threads = 2")
        held = _read(path(earlier / "data", "team_logs"))
        for name in names:
            new, old = (_read(path(root / "data", name)) for root in (full, earlier))
            skip = ", ".join(f"'{g}'" for g in late)
            db.execute(
                f"CREATE OR REPLACE TEMP TABLE a AS SELECT * FROM {new} "
                f"WHERE game_id IN (SELECT game_id FROM {held})"
                + (f" AND game_id NOT IN ({skip})" if skip and name in derived else "")
            )
            db.execute(f"CREATE OR REPLACE TEMP TABLE b AS SELECT * FROM {old}")
            rows = db.sql("SELECT count(*) FROM b").fetchall()[0][0]
            if name in SUMMED:
                kinds = db.sql("DESCRIBE b").fetchall()
                moved = " OR ".join(
                    f'(a."{c}" IS NULL) <> (b."{c}" IS NULL) '
                    + (
                        f'OR abs(a."{c}" - b."{c}") > 1e-9 * greatest(1, abs(b."{c}"))'
                        if t == "DOUBLE"
                        else f'OR a."{c}" <> b."{c}"'
                    )
                    for c, t, *_ in kinds
                )
                test = f"FROM a FULL JOIN b USING ({SUMMED[name]}) WHERE {moved}"
                differ = db.sql(f"SELECT count(*) {test}").fetchall()[0][0]
            else:
                differ = db.sql(
                    "SELECT (SELECT count(*) FROM (FROM a EXCEPT ALL FROM b)) "
                    "+ (SELECT count(*) FROM (FROM b EXCEPT ALL FROM a))"
                ).fetchall()[0][0]
            out[name] = {"rows": rows, "rows_that_differ": differ}
    keep = np.isin(new_panel["game_id"], np.unique(old_panel["game_id"]))
    checked = ["known_ord", "y_pp100", "context", "stable", "offense_team", "seg_offense"]
    segments = keep[new_panel["seg_possession"]]
    first_late = min(new_panel["known_ord"][np.isin(new_panel["game_id"], late)], default=np.inf)
    comparable = old_panel["known_ord"] <= first_late
    luck = np.array_equal(
        new_panel["y_luck_pp100"][keep][comparable], old_panel["y_luck_pp100"][comparable]
    )
    out["panel"] = {
        "luck_rows_checked": int(comparable.sum()),
        "rows": int(keep.sum()),
        "columns_checked": checked,
        "columns_that_differ": ([] if luck else ["y_luck_pp100"])
        + [
            k
            for k in checked
            if not np.array_equal(
                new_panel[k][segments if k.startswith("seg_") else keep], old_panel[k]
            )
        ],
    }
    return out


def failures(record: Mapping[str, Any]) -> list[str]:
    """Findings that stop the dataset from being used, as opposed to ones worth reporting."""
    found = []
    for name, entry in record["tables"].items():
        if entry["columns_missing"] or entry["types_changed"]:
            found.append(f"{name}: columns differ from 2025-26")
    for test in record["later_games_change_nothing"]:
        if test["games_no_longer_readable"]:
            found.append("a later game made an earlier one unreadable")
        for name, entry in test.items():
            if isinstance(entry, Mapping) and (
                entry.get("rows_that_differ") or entry.get("columns_that_differ")
            ):
                found.append(f"{name}: a later game changed an earlier row")
    if any(record["possession_checks"].values()):
        found.append("possession accounting")
    if record["context"]["released_differences"]:
        found.append("schedule context differs from the release")
    return found


def run(out: Path, earlier: Sequence[Path] = ()) -> dict[str, Any]:
    record = ext.register(out)
    data = out / "data"
    summary = record["summary"]
    result: dict[str, Any] = {
        "through": record["through"],
        "tables": tables(data, date.fromisoformat(record["through"])),
        "possession_checks": summary["possessions"]["checks"],
        "possession_quarantine": summary["possessions"]["quarantine_reasons"],
        "possession_coverage": accepted_by_team(data),
        "context": summary["context"],
        "roster_events": summary["roster_events"],
        "ages": summary["ages"],
        "panel": panel(out),
        "injury_reports_t30": {"2025-26": reports(data, YEAR - 1), LABEL: reports(data)},
    }
    result["later_games_change_nothing"] = [later_games_change_nothing(out, e) for e in earlier]
    result["failures"] = failures(result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("extension", type=Path)
    parser.add_argument(
        "--earlier",
        type=Path,
        nargs="*",
        default=[],
        help="an extension that stops on an earlier day",
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.extension, args.earlier)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print("failures:", result["failures"] or "none")
    return bool(result["failures"])


if __name__ == "__main__":
    raise SystemExit(main())
