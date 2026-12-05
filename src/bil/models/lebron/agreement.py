"""Post-freeze agreement diagnostic against published LEBRON (#318, spec §6; v2 in #392).

Compares the reference's descriptive end-of-season ratings (v2: ``lebron-rapm-v3``), and
#316's box prior, with
BBall Index's published values captured under #322:

- **current:** the per-season `/data/` files (route (d)). Their 2026-12
  `Last-Modified` dates make them a current-version comparison only.
- **as published:** per season, the latest Internet Archive snapshot dated
  after that regular season and before the next one (April 15 to October 1),
  else the earliest later snapshot, labeled as such.
- **restatement:** as-published values against the current files.
- **components (`lebron-classic`):** published boxLEBRON against the #316
  prior, and published LA-RAPM (2020-21, 2021-22) against #317 and against
  zero-prior ridge ratings built here with the frozen zero-prior α (#383; v2's fixed α
  and variant A targets).

Only aggregate statistics are written. Agreement is not evidence of accuracy
(project plan rule 5), and nothing here feeds back into any fit, selection or
calibration. Refuses to run unless the v2 freeze record is committed. The v1 diagnostic
(``lebron-agreement-v1.json``) was produced at commit c4cdc94 from ``lebron-rapm-v2``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from scipy.stats import rankdata  # type: ignore[import-untyped]

from bil.models.lebron import rapm
from bil.models.lebron.luck import _quote
from bil.models.lebron.validation import FREEZE, RAPM_BUILD, RAPM_MANIFEST_SHA256, _committed

VERSION = "lebron-agreement-issue-392-v3"
EXTERNAL = Path("data/raw/external/bball-index")
WAYBACK = EXTERNAL / "wayback"
SEASON_PAGES = ("lebron-database", "2020-21-lebron-data", "2021-22-lebron-data")
BOX_PAGE = "lebron-box-prior"
MIN_MINUTES = 500.0
SEASON_GLOB = "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"
SIDES = ("off", "def", "total")
LEBRON = {"off": "O-LEBRON", "def": "D-LEBRON", "total": "LEBRON"}
BOX = {"off": "boxOLEBRON", "def": "boxDLEBRON", "total": "boxLEBRON"}
LA_RAPM = {"off": "LA-O-RAPM", "def": "LA-D-RAPM", "total": "LA-RAPM"}
OURS = ("classic_A", "2026_A", "classic_prior", "2026_prior")
ZERO = ("classic_zero_prior", "2026_zero_prior")
LA_RAPM_SEASONS = (2020, 2021)

Key = tuple[int, int]  # (season start year, NBA person id)


@dataclass(frozen=True)
class Published:
    """One published value set keyed by (season, player)."""

    minutes: dict[Key, float]
    values: dict[str, dict[Key, float]]  # column name -> values


def _number(text: object) -> float | None:
    try:
        value = float(str(text).replace(",", "").replace("+", "").strip())
    except ValueError:
        return None
    return value if np.isfinite(value) else None


def _season_year(text: object) -> int | None:
    head = str(text).strip()[:4]
    return int(head) if head.isdigit() else None


def _collect(records: Iterable[tuple[int, int, float, dict[str, float | None]]]) -> Published:
    """Combine rows, minutes-weighting a player who appears once per team."""
    minutes: dict[Key, float] = {}
    sums: dict[str, dict[Key, float]] = {}
    weights: dict[str, dict[Key, float]] = {}
    for season, pid, mins, values in records:
        if mins <= 0:
            continue
        key = (season, pid)
        minutes[key] = minutes.get(key, 0.0) + mins
        for name, value in values.items():
            if value is None:
                continue
            sums.setdefault(name, {})[key] = sums.get(name, {}).get(key, 0.0) + value * mins
            weights.setdefault(name, {})[key] = weights.get(name, {}).get(key, 0.0) + mins
    values_out = {
        name: {k: total / weights[name][k] for k, total in col.items()}
        for name, col in sums.items()
    }
    return Published(minutes, values_out)


def static_rows(static_dir: Path) -> tuple[Published, dict[str, int]]:
    """Current `/data/` values, plus a Basketball-Reference to NBA id map."""
    records = []
    bref: dict[str, int] = {}
    for path in sorted(static_dir.glob(SEASON_GLOB)):
        payload = json.loads(path.read_text())
        year = _season_year(payload["season"])
        for player in payload["players"]:
            pid, mins = _number(player.get("nba_id")), _number(player.get("minutes"))
            if year is None or pid is None or mins is None:
                continue
            if player.get("bref_id"):
                bref[str(player["bref_id"])] = int(pid)
            values = {
                "O-LEBRON": _number(player.get("o_lebron")),
                "D-LEBRON": _number(player.get("d_lebron")),
                "LEBRON": _number(player.get("lebron")),
            }
            records.append((year, int(pid), mins, values))
    if not records:
        raise FileNotFoundError(f"no season files under {static_dir}")
    return _collect(records), bref


class _Tables(HTMLParser):
    """Rows of each top-level and nested table, in closing order."""

    def __init__(self) -> None:
        super().__init__()
        self.done: list[list[list[str]]] = []
        self.stack: list[list[list[str]]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.stack.append([])
        elif tag == "tr" and self.stack:
            self._end_row()
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self._end_cell()
            self.cell = []

    def _end_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self.row.append(" ".join(self.cell).strip())
        self.cell = None

    def _end_row(self) -> None:
        self._end_cell()
        if self.row and self.stack:
            self.stack[-1].append(self.row)
        self.row = None

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th"):
            self._end_cell()
        elif tag == "tr":
            self._end_row()
        elif tag == "table" and self.stack:
            self._end_row()
            self.done.append(self.stack.pop())

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data.strip())


def _unique(header: list[str]) -> list[str]:
    """Header names with repeats suffixed (`x`, `x.1`, ...) so no column is lost."""
    seen: dict[str, int] = {}
    out = []
    for name in header:
        count = seen.get(name, 0)
        seen[name] = count + 1
        out.append(name if count == 0 else f"{name}.{count}")
    return out


def html_table(raw: str, required: str) -> list[dict[str, str]]:
    """The largest table whose header row contains `required`, as dicts."""
    parser = _Tables()
    parser.feed(raw)
    best: list[dict[str, str]] = []
    for rows in parser.done:
        header_at = next((i for i, r in enumerate(rows) if required in r), None)
        if header_at is None:
            continue
        header = _unique(rows[header_at])
        body = [
            dict(zip(header, r, strict=True))
            for r in rows[header_at + 1 :]
            if len(r) == len(header)
        ]
        if len(body) > len(best):
            best = body
    return best


def crosswalk(tables: Iterable[list[dict[str, str]]], bref: dict[str, int]) -> dict[str, int]:
    """Extend a Basketball-Reference to NBA id map from tables carrying both ids."""
    out = dict(bref)
    for rows in tables:
        for row in rows:
            key = row.get("bref_id", row.get("BBRID", "")).strip()
            pid = _number(row.get("NBA ID"))
            if key and pid is not None:
                out.setdefault(key, int(pid))
    return out


def snapshot_rows(
    rows: list[dict[str, str]], bref: dict[str, int], columns: Iterable[str]
) -> tuple[Published, int]:
    """Parse a snapshot table; returns values and the count of unmapped rows."""
    records = []
    unmapped = 0
    for row in rows:
        year = _season_year(row.get("Season", ""))
        mins = _number(row.get("Minutes", row.get("Mins")))
        pid_value = _number(row.get("NBA ID"))
        if pid_value is not None:
            pid: int | None = int(pid_value)
        else:
            pid = bref.get(row.get("bref_id", row.get("BBRID", "")).strip())
        if year is None or mins is None:
            continue
        if pid is None:
            unmapped += 1
            continue
        records.append((year, pid, mins, {c: _number(row.get(c)) for c in columns}))
    return _collect(records), unmapped


@dataclass(frozen=True)
class Snapshot:
    page: str
    timestamp: str
    path: Path


def snapshots(wayback: Path, pages: Iterable[str]) -> list[Snapshot]:
    found = []
    for page in pages:
        for path in sorted((wayback / page).glob("*.html")):
            found.append(Snapshot(page, path.stem, path))
    return found


def choose(season: int, dates: list[tuple[str, Snapshot]]) -> tuple[Snapshot, str] | None:
    """Latest snapshot in the off-season after `season`, else the earliest later one."""
    start, end = f"{season + 1}0415", f"{season + 1}1001"
    inside = [s for d, s in dates if start <= d[:8] < end]
    if inside:
        return max(inside, key=lambda s: s.timestamp), "off-season"
    later = [s for d, s in dates if d[:8] >= end]
    if later:
        return min(later, key=lambda s: s.timestamp), "after next season began"
    return None


def _weighted_corr(x: np.ndarray, y: np.ndarray, w: np.ndarray) -> float:
    w = w / w.sum()
    mx, my = float(w @ x), float(w @ y)
    vx, vy = float(w @ (x - mx) ** 2), float(w @ (y - my) ** 2)
    if vx <= 0 or vy <= 0:
        return float("nan")
    return float(w @ ((x - mx) * (y - my))) / float(np.sqrt(vx * vy))


def _rank(x: np.ndarray) -> np.ndarray:
    """Average ranks, so tied values (published values are rounded) share a rank."""
    return np.asarray(rankdata(x, method="average"), dtype=np.float64)


def stats(ours: np.ndarray, theirs: np.ndarray, w: np.ndarray) -> dict[str, Any]:
    diff = ours - theirs
    return {
        "n": len(ours),
        "pearson": round(float(np.corrcoef(ours, theirs)[0, 1]), 4),
        "pearson_minutes_weighted": round(_weighted_corr(ours, theirs, w), 4),
        "spearman": round(float(np.corrcoef(_rank(ours), _rank(theirs))[0, 1]), 4),
        "slope_published_on_ours": round(float(np.polyfit(ours, theirs, 1)[0]), 4),
        "mean_difference": round(float(diff.mean()), 4),
        "rms_difference": round(float(np.sqrt((diff**2).mean())), 4),
        "sd_ours": round(float(ours.std()), 4),
        "sd_published": round(float(theirs.std()), 4),
    }


def compare(
    ours: dict[Key, float], theirs: dict[Key, float], minutes: dict[Key, float]
) -> dict[str, Any] | None:
    """Pooled and per-season statistics over players with MIN_MINUTES or more."""
    keys = sorted(k for k in theirs if k in ours and minutes.get(k, 0.0) >= MIN_MINUTES)
    if len(keys) < 3:
        return None
    x = np.array([ours[k] for k in keys])
    y = np.array([theirs[k] for k in keys])
    w = np.array([minutes[k] for k in keys])
    seasons = np.array([k[0] for k in keys])
    by_season = {
        str(s): stats(x[seasons == s], y[seasons == s], w[seasons == s])
        for s in sorted(set(seasons.tolist()))
        if int((seasons == s).sum()) >= 3
    }
    return {"pooled": stats(x, y, w), "by_season": by_season}


def load_ours(build: Path) -> dict[str, dict[Key, float]]:
    digest = hashlib.sha256((build / "manifest.json").read_bytes()).hexdigest()
    if digest != RAPM_MANIFEST_SHA256:
        raise RuntimeError(f"{build} manifest {digest} is not the frozen v2 build")
    names = [f"{c}_{s}" for c in OURS for s in SIDES]
    columns = ", ".join(f'"{n}"' for n in names)
    rows = (
        duckdb.connect()
        .execute(
            f"select season_start_year, player_id, {columns} "
            f"from read_parquet({_quote(str(build / 'descriptive.parquet'))})"
        )
        .fetchall()
    )
    out: dict[str, dict[Key, float]] = {n: {} for n in names}
    for row in rows:
        key = (int(row[0]), int(row[1]))
        for name, value in zip(names, row[2:], strict=True):
            if value is not None and np.isfinite(value):
                out[name][key] = float(value)
    return out


def zero_prior_ratings(
    rows: rapm.Rows, seasons: Iterable[int], alphas: dict[str, float], half_life: float
) -> dict[str, dict[Key, float]]:
    """End-of-season zero-prior ridge ratings (variant A targets, fixed α). `classic` fits the
    season's rows and `2026` the decay window ending with the season; both are centered on
    the season's own possessions, like the descriptive ratings."""
    design = rows.design
    ids = np.asarray(design.player_ids, dtype=np.int64)
    zero = np.zeros(design.size)
    out: dict[str, dict[Key, float]] = {f"{c}_{s}": {} for c in ZERO for s in SIDES}
    for season in seasons:
        own = rapm.season_window(rows, season)
        if own.size == 0:
            continue
        counts = np.asarray(design.on_court[own].sum(axis=0), dtype=np.float64).ravel()
        w_off, w_def = counts[: design.size], counts[design.size :]
        played = (w_off + w_def) > 0
        for config, name in zip(("classic", "2026"), ZERO, strict=True):
            if config == "classic":
                index, weights = own, np.ones(own.size)
            else:
                index, weights = rapm.decay(rows, rapm._end_ordinal(rows, season), half_life)
            off_t, def_t = (f"{t}:season" for t in rapm.VARIANTS["A"])
            normal = rapm.Normal(rows, index, weights)
            fits = rapm.fit_targets(
                rows, normal, sorted({off_t, def_t}), zero, zero, float(alphas[config])
            )
            o = rapm.centered(fits[off_t].offense, w_off)
            d = rapm.centered(fits[def_t].defense, w_def)
            for i in np.flatnonzero(played):
                key = (season, int(ids[i]))
                out[f"{name}_off"][key] = float(o[i])
                out[f"{name}_def"][key] = float(d[i])
                out[f"{name}_total"][key] = float(o[i] + d[i])
    return out


def latest_static(live: Path) -> Path:
    """The newest dated live capture that holds `/data/` season files."""
    found = sorted(p for p in live.glob("*/static") if any(p.glob(SEASON_GLOB)))
    if not found:
        raise FileNotFoundError(f"no static season captures under {live}")
    return found[-1]


def _block(
    ours: dict[str, dict[Key, float]],
    published: Published,
    columns: dict[str, str],
    configs: Iterable[str],
) -> dict[str, Any]:
    return {
        config: {
            side: compare(
                ours[f"{config}_{side}"], published.values.get(col, {}), published.minutes
            )
            for side, col in columns.items()
        }
        for config in configs
    }


def run(
    build: Path,
    external: Path,
    summary: Path,
    static: Path | None = None,
    data_root: Path = Path("data"),
) -> dict[str, Any]:
    if not _committed(FREEZE):
        raise RuntimeError(f"{FREEZE} is not committed; published values stay unread")
    frozen = json.loads(FREEZE.read_text())
    ours = load_ours(build)
    our_seasons = sorted({k[0] for k in ours["classic_A_total"]})
    static_dir = static if static is not None else latest_static(external / "live")
    current, bref = static_rows(static_dir)

    # As-published end-of-season values: one snapshot per season.
    columns = [*LEBRON.values(), *BOX.values(), *LA_RAPM.values()]
    parsed: dict[str, tuple[Published, int]] = {}
    seasons_in: dict[str, set[int]] = {}
    candidates = snapshots(external / "wayback", SEASON_PAGES)
    tables = {
        s.path.as_posix(): html_table(s.path.read_text(errors="replace"), "LEBRON")
        for s in candidates
    }
    bref = crosswalk(tables.values(), bref)  # snapshots with both ids cover pre-2013 players
    for snap in candidates:
        rows = tables[snap.path.as_posix()]
        parsed[snap.path.as_posix()] = snapshot_rows(rows, bref, columns)
        seasons_in[snap.path.as_posix()] = {k[0] for k in parsed[snap.path.as_posix()][0].minutes}
    chosen: dict[int, dict[str, Any]] = {}
    records: list[tuple[int, int, float, dict[str, float | None]]] = []
    for season in our_seasons:
        dated = [(s.timestamp, s) for s in candidates if season in seasons_in[s.path.as_posix()]]
        pick = choose(season, dated)
        if pick is None:
            continue
        snap, rule = pick
        values, unmapped = parsed[snap.path.as_posix()]
        keys = [k for k in values.minutes if k[0] == season]
        chosen[season] = {
            "page": snap.page,
            "wayback_timestamp": snap.timestamp,
            "rule": rule,
            "players": len(keys),
            "has_box": any(k in values.values.get("boxLEBRON", {}) for k in keys),
            "has_la_rapm": any(k in values.values.get("LA-RAPM", {}) for k in keys),
            "unmapped_rows_in_snapshot": unmapped,
        }
        for k in keys:
            vals = {c: values.values.get(c, {}).get(k) for c in columns}
            records.append((k[0], k[1], values.minutes[k], vals))
    as_published = _collect(records)

    # Restatement: as-published against current, same players and seasons.
    restatement = {
        side: compare(as_published.values.get(col, {}), current.values[col], current.minutes)
        for side, col in LEBRON.items()
    }

    # boxLEBRON from the box-prior page (one snapshot covers 2014-15 to 2020-21).
    box_snaps = snapshots(external / "wayback", (BOX_PAGE,))
    box_page: dict[str, Any] = {}
    box_snap = next(
        (
            s
            for s in reversed(box_snaps)
            if html_table(s.path.read_text(errors="replace"), "boxLEBRON")
        ),
        None,
    )
    if box_snap is not None:
        rows = html_table(box_snap.path.read_text(errors="replace"), "boxLEBRON")
        box_values, box_unmapped = snapshot_rows(rows, bref, BOX.values())
        box_page = {
            "wayback_timestamp": box_snap.timestamp,
            "unmapped_rows": box_unmapped,
            "by_config": _block(ours, box_values, BOX, ("classic_prior", "2026_prior")),
        }

    # Zero-prior ratings for the LA-RAPM seasons, with the frozen zero-prior α.
    digests: dict[str, str] = {}
    zero = zero_prior_ratings(
        rapm.load_rows(data_root, digests).rows,
        LA_RAPM_SEASONS,
        frozen["selection"]["zero_prior_alphas"],
        float(frozen["selection"]["half_life_days"]),
    )
    ours.update(zero)

    out = {
        "version": VERSION,
        "source": "BBall Index LEBRON captures (#322): per-season /data/ files and Internet "
        "Archive snapshots; aggregate statistics only",
        "provenance": "Diagnostic only, run after the freeze record was committed. Agreement "
        "is not evidence of accuracy. Defense is positive-is-good on both sides.",
        "min_minutes": MIN_MINUTES,
        "our_seasons": our_seasons,
        "bref_crosswalk_size": len(bref),
        "current": {
            "snapshot": f"{static_dir.parent.name}/static",
            "by_config": _block(ours, current, LEBRON, OURS[:2]),
        },
        "as_published": {
            "snapshots": {str(s): v for s, v in chosen.items()},
            "by_config": _block(ours, as_published, LEBRON, OURS[:2]),
        },
        "restatement_as_published_vs_current": restatement,
        "components": {
            "box_lebron_vs_316_prior": {
                "as_published_snapshots": _block(
                    ours, as_published, BOX, ("classic_prior", "2026_prior")
                ),
                "box_prior_page": box_page,
            },
            "la_rapm_vs_317": _block(ours, as_published, LA_RAPM, OURS[:2]),
            # Like-for-like: LA-RAPM has no box prior, so compare zero-prior ridges too.
            "la_rapm_vs_zero_prior": _block(ours, as_published, LA_RAPM, ZERO),
            # Context: how published LA-RAPM relates to published LEBRON itself.
            "la_rapm_vs_published_lebron": {
                side: compare(
                    as_published.values.get(LEBRON[side], {}),
                    as_published.values.get(col, {}),
                    as_published.minutes,
                )
                for side, col in LA_RAPM.items()
            },
        },
    }
    summary.write_text(json.dumps(out, indent=1, allow_nan=False) + "\n")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rapm", type=Path, default=RAPM_BUILD)
    parser.add_argument("--external", type=Path, default=EXTERNAL)
    parser.add_argument(
        "--static", type=Path, help="a live/<date>/static capture (default: the newest)"
    )
    parser.add_argument("--data-root", type=Path, default=Path("data"))
    parser.add_argument(
        "--summary", type=Path, default=Path("docs/research/lebron-agreement-v2.json")
    )
    args = parser.parse_args()
    out = run(args.rapm, args.external, args.summary, args.static, args.data_root)

    def r(block: dict[str, Any] | None) -> object:
        return None if block is None else block["pooled"]["pearson"]

    for name in ("current", "as_published"):
        for config, sides in out[name]["by_config"].items():
            print(name, config, {s: r(v) for s, v in sides.items()})
    print("restatement", {s: r(v) for s, v in out["restatement_as_published_vs_current"].items()})
    comps = out["components"]
    for config, sides in comps["box_lebron_vs_316_prior"]["as_published_snapshots"].items():
        print("box (snapshots)", config, {s: r(v) for s, v in sides.items()})
    for config, sides in (
        comps["box_lebron_vs_316_prior"]["box_prior_page"].get("by_config", {}).items()
    ):
        print("box (page)", config, {s: r(v) for s, v in sides.items()})
    for key in ("la_rapm_vs_317", "la_rapm_vs_zero_prior"):
        for config, sides in comps[key].items():
            print(key, config, {s: r(v) for s, v in sides.items()})
    print(json.dumps(out["as_published"]["snapshots"], indent=0))


if __name__ == "__main__":
    main()
