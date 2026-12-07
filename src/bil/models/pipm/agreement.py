"""Post-freeze agreement diagnostic against archived published PIPM (#405, spec §6, ADR-0054).

Compares BIL's frozen descriptive PIPM ratings (``pipm-rating-v2``, season clock) with the
published PIPM tables captured in #333:

- **secondary tier:** The Pudding's ``nba-player-data`` ``input/pipm.csv`` (commit 2018-10-25),
  player-seasons to 2017-18;
- **primary tier:** the 540-row ``bball-index.com/pipm/`` table (Wayback, 2018-10), used only to
  cross-check the secondary copy's 2017-18 slice, because BIL has no 2017-18 build.

Published names are matched to NBA person IDs through the pinned SportsDataverse roster
releases (#217), restricted to the players BIL rated that season. Tiers: exact normalized name,
then the name without a generational suffix, then a unique first-initial-and-surname match whose
minutes agree within 10%. Ambiguous and unmatched rows are counted and dropped.

Only aggregate statistics are written. Agreement is not evidence of accuracy (project plan rule 5)
and nothing here feeds back into any fit, selection or calibration. Refuses to run unless the
#332 freeze record is committed and the rating build matches it, and unless every raw capture
matches its #333 receipt.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import subprocess
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from scipy.stats import rankdata  # type: ignore[import-untyped]

from bil.data.espn_box_crosswalk import normalize_name, strip_name_suffix
from bil.data.pilot_sources import sha256_file
from bil.models.pipm.validation import FREEZE, ROOT, _verify_outputs

VERSION = "pipm-agreement-issue-405-v1"
ATTRIBUTION = (
    "PIPM by Jacob Goldstein, published by BBall Index (primary tier: archived "
    "bball-index.com/pipm/); secondary-tier copy from The Pudding's nba-player-data repository"
)
ARMS = ("classic", "classic_tsos", "classic_tluck", "classic_toff_centered", "classic_box", "refit")
SIDES = {"off": "_o", "def": "_d", "total": "", "wa": "_wa"}
PUBLISHED = {"off": "O-PIPM", "def": "D-PIPM", "total": "PIPM", "wa": "Wins Added"}
STRATA = {"all": 0.0, "mp500": 500.0, "mp1000": 1000.0}
TOP_N = 20
MP_TOLERANCE = 0.10
PRIMARY_PAGE = "bball-index-pipm"
GITHUB_FILE = ("the-pudding/nba-player-data", "input/pipm.csv")
GITHUB_REPO = GITHUB_FILE[0]


@dataclass(frozen=True)
class Published:
    name: str
    season: int  # start year
    mp: float
    values: dict[str, float]


# ---------------------------------------------------------------- guards


def check_freeze(build: Path) -> str:
    """Refuse unless the #332 freeze is committed and the rating build is the frozen one."""
    relative = FREEZE.relative_to(ROOT)
    committed = subprocess.check_output(["git", "show", f"HEAD:{relative}"], cwd=ROOT)
    if committed != FREEZE.read_bytes():
        raise ValueError("The PIPM freeze record is not committed")
    frozen = json.loads(committed)["inputs_sha256"]
    if sha256_file(build / "manifest.json") != frozen["pipm_rating_manifest"]:
        raise ValueError("The rating build manifest differs from the freeze record")
    if str(_verify_outputs(build)) != frozen["pipm_rating_outputs_verified"]:
        raise ValueError("The rating build's output count differs from the freeze record")
    return sha256_file(FREEZE)


def verified_captures(raw: Path, schema: Path) -> dict[str, Path]:
    """Map each used capture to its raw file after checking it against the #333 receipt."""
    found: dict[str, Path] = {}
    for entry in json.loads(schema.read_text())["snapshots"]:
        if entry["route"] == "github" and (entry["repo"], entry["path"]) == GITHUB_FILE:
            folder = (
                raw / "github" / GITHUB_REPO.replace("/", "__") / entry["path"].replace("/", "__")
            )
            key = "secondary"
        elif entry["route"] == "wayback" and entry["page"] == PRIMARY_PAGE:
            folder = raw / "wayback" / PRIMARY_PAGE
            key = f"primary_{entry['wayback_timestamp']}"
        else:
            continue
        path = folder / entry["file"]
        if sha256_file(path) != entry["sha256"]:
            raise ValueError(f"{path} does not match its #333 receipt")
        found[key] = path
    if "secondary" not in found or not any(k.startswith("primary") for k in found):
        raise ValueError("The #333 captures are incomplete")
    return found


# ---------------------------------------------------------------- published tables


def _number(text: str) -> float:
    return float(text.replace(",", "").replace("−", "-").strip())


def parse_secondary(raw: bytes) -> list[Published]:
    rows = csv.DictReader(io.StringIO(raw.decode("utf-8")))
    return [
        Published(
            row["Player"],
            int(row["Season"][:4]),
            _number(row["MP"]),
            {side: _number(row[col]) for side, col in PUBLISHED.items()},
        )
        for row in rows
    ]


class _Table(HTMLParser):
    """Rows of the first table whose header has a PIPM column."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.depth += 1
        elif tag == "tr" and self.depth:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row.append(" ".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None
        elif tag == "table":
            self.depth -= 1

    def handle_data(self, data: str) -> None:
        if self.cell is not None and data.strip():
            self.cell.append(data.strip())


def parse_primary(raw: bytes, season: int) -> list[Published]:
    parser = _Table()
    parser.feed(raw.decode("utf-8", errors="replace"))
    header_at = next(
        (i for i, row in enumerate(parser.rows) if "PIPM" in row and "Player" in row), None
    )
    if header_at is None:
        raise ValueError("No PIPM table in the primary capture")
    header = parser.rows[header_at]
    index = {name: header.index(name) for name in ("Player", "MP", *PUBLISHED.values())}
    out = []
    skipped = 0
    for row in parser.rows[header_at + 1 :]:
        if row == header:
            continue
        if len(row) != len(header):
            skipped += 1
            continue
        out.append(
            Published(
                row[index["Player"]],
                season,
                _number(row[index["MP"]]),
                {side: _number(row[index[col]]) for side, col in PUBLISHED.items()},
            )
        )
    if skipped:
        raise ValueError(f"{skipped} primary rows do not fit the header")
    return out


def cross_check(primary: Sequence[Published], secondary: Sequence[Published]) -> dict[str, Any]:
    """Provenance consistency of the two tiers for one season, by normalized name."""
    copy = {normalize_name(p.name): p for p in secondary}
    pairs = [(p, copy[normalize_name(p.name)]) for p in primary if normalize_name(p.name) in copy]
    out: dict[str, Any] = {
        "primary_rows": len(primary),
        "secondary_rows": len(secondary),
        "matched_by_name": len(pairs),
    }
    if pairs:
        out["max_abs_diff"] = {
            col: float(max(abs(a.values[side] - b.values[side]) for a, b in pairs))
            for side, col in PUBLISHED.items()
        } | {"MP": float(max(abs(a.mp - b.mp) for a, b in pairs))}
        out["identical_rows"] = sum(a.values == b.values and a.mp == b.mp for a, b in pairs)
    return out


# ---------------------------------------------------------------- crosswalk


def roster_names(rosters: Path) -> tuple[dict[int, set[str]], list[str]]:
    """Every normalized name each NBA person ID carries in the pinned roster releases."""
    names: dict[int, set[str]] = defaultdict(set)
    files = sorted(rosters.glob("rosters_*.parquet"))
    with duckdb.connect() as db:
        for path in files:
            for player, name in db.execute(
                "SELECT player_id, player FROM read_parquet(?) WHERE player_id > 0", [str(path)]
            ).fetchall():
                if name:
                    names[int(player)].add(normalize_name(name))
    return dict(names), [sha256_file(p) for p in files]


def _initial_surname(name: str) -> str:
    tokens = strip_name_suffix(name).split()
    return f"{tokens[0][0]} {tokens[-1]}" if len(tokens) >= 2 else ""


def crosswalk(
    published: Sequence[Published],
    candidates: Mapping[int, float],
    names: Mapping[int, set[str]],
) -> tuple[dict[int, int], dict[str, int]]:
    """Map published row index -> NBA ID among one season's rated players (ID -> BIL minutes).

    Pass 1 resolves exact and suffix-stripped names. Pass 2 tries a unique first-initial and
    surname match within 10% of minutes, over IDs pass 1 left unclaimed. In either pass, a name
    with several IDs, or an ID claimed by several rows, is ambiguous and every claimant is
    dropped, so the result does not depend on row order. Published MP appears to include playoff
    minutes (Inferred), so pass 2 can miss heavy playoff players.
    """
    keys: list[dict[str, set[int]]] = [defaultdict(set) for _ in range(3)]
    for player in candidates:
        for name in names.get(player, ()):
            keys[0][name].add(player)
            keys[1][strip_name_suffix(name)].add(player)
            keys[2][_initial_surname(name)].add(player)
    matched: dict[int, int] = {}
    counts = {"exact": 0, "suffix": 0, "initial_mp": 0, "ambiguous": 0, "unmatched": 0}

    def resolve(claims: dict[int, list[tuple[int, str]]]) -> None:
        for player, rows in claims.items():
            if len(rows) == 1:
                matched[rows[0][0]] = player
                counts[rows[0][1]] += 1
            else:
                counts["ambiguous"] += len(rows)

    first: dict[int, list[tuple[int, str]]] = defaultdict(list)
    later: list[int] = []
    for i, row in enumerate(published):
        name = normalize_name(row.name)
        hits: set[int] = set()
        tier = ""
        for label, key, table in (("exact", name, 0), ("suffix", strip_name_suffix(name), 1)):
            hits = keys[table].get(key, set())
            if hits:
                tier = label
                break
        if len(hits) > 1:
            counts["ambiguous"] += 1
        elif hits:
            first[next(iter(hits))].append((i, tier))
        else:
            later.append(i)
    resolve(first)
    claimed = set(first)
    second: dict[int, list[tuple[int, str]]] = defaultdict(list)
    for i in later:
        row = published[i]
        near = {
            p
            for p in keys[2].get(_initial_surname(normalize_name(row.name)), set())
            if p not in claimed and abs(candidates[p] - row.mp) <= MP_TOLERANCE * max(row.mp, 1.0)
        }
        if len(near) > 1:
            counts["ambiguous"] += 1
        elif near:
            second[next(iter(near))].append((i, "initial_mp"))
        else:
            counts["unmatched"] += 1
    resolve(second)
    return matched, counts


# ---------------------------------------------------------------- statistics


def stats(ours: np.ndarray, theirs: np.ndarray, top: bool = True) -> dict[str, Any]:
    """Pearson, tie-aware Spearman, MAE, RMSE, signed bias (ours minus published), SD ratio and
    top-N overlap for one side."""
    keep = ~(np.isnan(ours) | np.isnan(theirs))
    ours, theirs = ours[keep], theirs[keep]
    out: dict[str, Any] = {"n": int(len(ours))}
    if len(ours) < 3:
        return out
    diff = ours - theirs
    if np.std(ours) == 0 or np.std(theirs) == 0:
        return out
    out |= {
        "pearson": float(np.corrcoef(ours, theirs)[0, 1]),
        "spearman": float(np.corrcoef(rankdata(ours), rankdata(theirs))[0, 1]),
        "mae": float(np.mean(np.abs(diff))),
        "rmse": float(np.sqrt(np.mean(diff**2))),
        "bias": float(np.mean(diff)),
        "sd_ratio": float(np.std(ours) / np.std(theirs)),
    }
    if top and len(ours) >= TOP_N:
        top_ours = set(np.argsort(-ours, kind="stable")[:TOP_N].tolist())
        top_theirs = set(np.argsort(-theirs, kind="stable")[:TOP_N].tolist())
        out[f"top{TOP_N}_overlap"] = len(top_ours & top_theirs) / TOP_N
    return out


def _round(obj: Any) -> Any:
    if isinstance(obj, float):
        return round(obj, 4)
    if isinstance(obj, dict):
        return {k: _round(v) for k, v in obj.items()}
    return obj


@dataclass
class Matched:
    season: int
    mp: float  # BIL regular-season minutes
    published_mp: float
    published: dict[str, float]
    ours: dict[str, dict[str, float]]  # arm -> side -> value


def summarize(rows: Iterable[Matched]) -> dict[str, Any]:
    rows = list(rows)
    out: dict[str, Any] = {}
    for stratum, floor in STRATA.items():
        kept = [r for r in rows if r.mp >= floor]
        block: dict[str, Any] = {"n": len(kept)}
        if kept:
            mp = np.array([r.mp for r in kept])
            pmp = np.array([r.published_mp for r in kept])
            block["minutes_check"] = stats(mp, pmp, top=False) | {
                "share_published_above_bil_by_50": round(float(np.mean(pmp - mp > 50)), 4),
                "share_bil_above_published_by_50": round(float(np.mean(mp - pmp > 50)), 4),
            }
            for arm in ARMS:
                block[arm] = {
                    side: stats(
                        np.array([r.ours[arm][side] for r in kept]),
                        np.array([r.published[side] for r in kept]),
                    )
                    for side in SIDES
                }
        out[stratum] = block
    rounded: dict[str, Any] = _round(out)
    return rounded


def _value(value: object) -> float:
    return float("nan") if value is None else float(value)  # type: ignore[arg-type]


def load_ours(build: Path, season: int) -> dict[int, tuple[float, dict[str, dict[str, float]]]]:
    path = build / f"{season}-{(season + 1) % 100:02d}.season.parquet"
    columns = ", ".join(f'"{arm}{suffix}"' for arm in ARMS for suffix in SIDES.values())
    out = {}
    with duckdb.connect() as db:
        for row in db.execute(
            f"SELECT player, mp, {columns} FROM read_parquet(?) WHERE clock = 'season'",
            [str(path)],
        ).fetchall():
            values = iter(row[2:])
            ours = {arm: {side: _value(next(values)) for side in SIDES} for arm in ARMS}
            out[int(row[0])] = (float(row[1]), ours)
    return out


def built_seasons(build: Path) -> list[int]:
    return sorted(int(p.name[:4]) for p in build.glob("*.season.parquet"))


# ---------------------------------------------------------------- run


def run(build: Path, raw: Path, schema: Path, rosters: Path) -> dict[str, Any]:
    freeze_sha = check_freeze(build)
    captures = verified_captures(raw, schema)
    secondary = parse_secondary(captures["secondary"].read_bytes())
    latest_season = max(p.season for p in secondary)
    cross = {
        key: cross_check(
            parse_primary(path.read_bytes(), latest_season),
            [p for p in secondary if p.season == latest_season],
        )
        for key, path in sorted(captures.items())
        if key.startswith("primary")
    }
    names, roster_digests = roster_names(rosters)
    seasons = [s for s in built_seasons(build) if s <= latest_season]
    per_season: dict[str, Any] = {}
    pooled: list[Matched] = []
    for season in seasons:
        ours = load_ours(build, season)
        rows = [p for p in secondary if p.season == season]
        matched, counts = crosswalk(rows, {p: mp for p, (mp, _) in ours.items()}, names)
        season_rows = [
            Matched(season, ours[pid][0], rows[i].mp, rows[i].values, ours[pid][1])
            for i, pid in matched.items()
        ]
        pooled += season_rows
        per_season[f"{season}-{(season + 1) % 100:02d}"] = {
            "published_rows": len(rows),
            "bil_rated_players": len(ours),
            "bil_total_mp": round(sum(mp for mp, _ in ours.values())),
            "published_total_mp": round(sum(p.mp for p in rows)),
            "crosswalk": counts,
            "match_rate": round(len(matched) / len(rows), 4) if rows else None,
            **summarize(season_rows),
        }
    missing = sorted(
        {p.season for p in secondary if p.season >= min(seasons, default=0)} - set(seasons)
    )
    return {
        "version": VERSION,
        "issue": 405,
        "attribution": ATTRIBUTION,
        "caveat": "Agreement is not evidence of accuracy (project plan rule 5). Nothing here "
        "feeds any fit, selection or calibration. Diagnostic only, run after the #332 freeze.",
        "freeze_sha256": freeze_sha,
        "rating_manifest_sha256": sha256_file(build / "manifest.json"),
        "capture_sha256": {k: sha256_file(v) for k, v in sorted(captures.items())},
        "roster_release_sha256": roster_digests,
        "clock": "descriptive season clock (pipm-rating-v2 *.season.parquet)",
        "bias_sign": "ours minus published",
        "arms": list(ARMS),
        "strata": {k: f"BIL regular-season MP >= {v:g}" for k, v in STRATA.items()},
        "source_cross_check": cross,
        "seasons_compared": [f"{s}-{(s + 1) % 100:02d}" for s in seasons],
        "published_seasons_without_bil_build": [f"{s}-{(s + 1) % 100:02d}" for s in missing],
        "pooled": summarize(pooled),
        "by_season": per_season,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("data/processed/pipm-rating-v2"))
    parser.add_argument("--raw", type=Path, default=Path("data/raw/external/pipm"))
    parser.add_argument(
        "--schema", type=Path, default=Path("data/interim/pipm-schema/manifest.json")
    )
    parser.add_argument(
        "--rosters",
        type=Path,
        default=Path("data/raw/player-identity-2026-11-29/sportsdataverse-rosters"),
    )
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.build, args.raw, args.schema, args.rosters)
    args.out.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    pooled = result["pooled"]["all"]
    print(f"pooled player-seasons: {pooled['n']}; written {args.out}")


if __name__ == "__main__":
    main()
