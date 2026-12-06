"""Audit the actual OpenRAPM v3 stage receipts and rating artifacts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import duckdb

from bil.data.pilot_sources import sha256_file
from bil.models.openrapm.coverage import DEFAULT_REGISTRATION, _registered_pins
from bil.models.openrapm.reference import (
    _anchors_healthy,
    _donor_healthy,
    _within_healthy,
)


def check_cache(cache: Path, *, outer: bool) -> dict[str, Any]:
    years = [
        year for year in sorted(_registered_pins(DEFAULT_REGISTRATION)) if outer or year < 2023
    ]
    shots = {}
    for year in years:
        path = cache / f"training-{year}" / "manifest.json"
        events = json.loads(path.read_text())["events"]
        attempts = events["stable_events"]["fg3"]
        missing = events["stable_field_goal_distance_missing"].get("fg3", 0)
        if attempts <= 0 or missing / attempts >= 0.005:
            raise ValueError(
                f"{year}: {missing} missing three-point distances in {attempts} attempts"
            )
        shots[str(year)] = {
            "attempts": attempts,
            "missing": missing,
            "recovered": events.get("stable_fg3_distance_recovered", 0),
            "archive_sha256_pins": events.get("shot_detail_artifacts", []),
        }
    active: dict[str, dict[str, Any]] = {}
    for kind in ("warmup", "line", "donor"):
        receipts = {}
        for path in sorted(cache.glob(f"{kind}-*.json")):
            year = int(path.stem.rsplit("-", 1)[-1])
            if not outer and year >= 2023:
                continue
            record = json.loads(path.read_text())
            if kind == "line":
                healthy = _anchors_healthy(record["anchors"]) and _within_healthy(record["within"])
            else:
                healthy = _donor_healthy(year, record, warmup=kind == "warmup")
            if not healthy:
                raise ValueError(f"Unhealthy active cache receipt {path}")
            receipts[str(year)] = {
                key: record[key] for key in ("scale", "within", "anchors") if key in record
            }
        if not receipts:
            raise ValueError(f"No healthy {kind} receipts")
        active[kind] = receipts
    rejected = {}
    for path in sorted(cache.glob("rejected-*.json")):
        if not outer and int(path.stem.rsplit("-", 1)[-1]) >= 2023:
            continue
        record = json.loads(path.read_text())
        rejected[path.stem] = {
            key: record[key] for key in ("rejected_because", "scale", "anchors") if key in record
        }
    return {"shots": shots, "active": active, "rejected": rejected}


def check_ratings(artifact: Path, cache: Path, *, outer: bool) -> dict[str, Any]:
    development = (2021, 2022)
    partitions: dict[str, Any] = {}
    clocks: list[tuple[str, tuple[int, ...]]] = [
        ("asof", (2021, 2022, 2023, 2024, 2025) if outer else development)
    ]
    if outer:
        clocks.extend(
            [
                ("terminal", (2020, 2021, 2022, 2023, 2024)),
                ("descriptive", tuple(sorted(_registered_pins(DEFAULT_REGISTRATION)))),
            ]
        )
    with duckdb.connect() as db:
        for clock, years in clocks:
            for year in years:
                folder = artifact / clock / str(year)
                table = folder / "ratings.parquet"
                receipt = json.loads((folder / "manifest.json").read_text())
                if sha256_file(table) != receipt["ratings_sha256"]:
                    raise ValueError(f"{clock}/{year}: ratings digest mismatch")
                if not _anchors_healthy(receipt["box_adj_anchors"]):
                    raise ValueError(f"{clock}/{year}: unhealthy pooled Box Adj anchors")
                for key, name in (
                    ("box_parents", "training-{}/manifest.json"),
                    ("lines", "line-{}.json"),
                    ("donors", "donor-{}.json"),
                ):
                    for parent, digest in receipt[key].items():
                        path = cache / name.format(parent)
                        if sha256_file(path) != digest:
                            raise ValueError(f"{clock}/{year}: invalid {key} receipt")
                        parent_data = json.loads(path.read_text())
                        if clock != "descriptive" and (
                            int(parent) >= year
                            or parent_data["last_played"] >= receipt["input"]["first_played"]
                        ):
                            raise ValueError(f"{clock}/{year}: nonchronological parent {parent}")
                result = db.execute(
                    """
                    SELECT count(*), count(DISTINCT (cutoff, player_id)), count(DISTINCT cutoff),
                           count(*) FILTER (WHERE fit_through>=cutoff OR carryover_fit_through>=cutoff),
                           max(max_team_credit_residual),
                           max(abs(box_adj_delta_off + box_anchor_off - box_adj_off)),
                           max(abs(box_adj_delta_def + box_anchor_def - box_adj_def)),
                           count(*) FILTER (WHERE NOT isfinite(openrapm_total) OR openrapm_total IS NULL),
                           max(abs(openrapm_total)) FILTER (WHERE possessions<20 AND
                             date_diff('day', CAST(? AS DATE), cutoff) BETWEEN 1 AND 7)
                    FROM read_parquet(?)
                """,
                    [receipt["cutoffs"][0], str(table)],
                ).fetchone()
                assert result is not None
                n, unique, days, invalid, credit, gap_o, gap_d, nonfinite, sparse = result
                if (
                    not n
                    or n != unique
                    or days != len(receipt["cutoffs"])
                    or nonfinite
                    or credit > 1e-6
                    or max(gap_o, gap_d) > 1e-10
                    or (clock != "descriptive" and invalid)
                ):
                    raise ValueError(f"{clock}/{year}: invalid rating rows {result}")
                spike_ratio = None
                if clock == "asof":
                    spread = dict(
                        db.execute(
                            """
                        SELECT date_diff('day', CAST(? AS DATE), cutoff), stddev_pop(box_total)
                        FROM read_parquet(?) WHERE source_clock <> 'prior-season-terminal'
                        AND date_diff('day', CAST(? AS DATE), cutoff) IN (2,3)
                        GROUP BY 1
                    """,
                            [receipt["cutoffs"][0], str(table), receipt["cutoffs"][0]],
                        ).fetchall()
                    )
                    if spread.get(2) is not None and spread.get(3):
                        spike_ratio = spread[2] / spread[3]
                        if spike_ratio >= 1.5:
                            raise ValueError(f"{year}: Day 2/3 box SD spike ratio {spike_ratio}")
                    if sparse is None or sparse > 5.0 + 1e-12:
                        raise ValueError(f"{year}: early low-exposure total reached {sparse}")
                    prior = artifact / "terminal" / str(year - 1)
                    prior_manifest = prior / "manifest.json"
                    if sha256_file(prior_manifest) != receipt["opening_parent"]:
                        raise ValueError(f"{year}: wrong opening parent")
                    terminal = prior / "ratings.parquet"
                    if (
                        sha256_file(terminal)
                        != json.loads(prior_manifest.read_text())["ratings_sha256"]
                    ):
                        raise ValueError(f"{year}: prior terminal digest mismatch")
                    excluded = (
                        "season, cutoff, possessions, poss_def, source_clock, carryover_fit_through"
                    )
                    check = db.execute(
                        f"""
                        WITH prior AS (
                          SELECT * EXCLUDE ({excluded}), true AS opening_metadata_valid
                          FROM read_parquet(?)
                        ), opening AS (
                          SELECT * EXCLUDE ({excluded}),
                                 (source_clock = 'prior-season-terminal' AND possessions = 0
                                  AND poss_def = 0 AND carryover_fit_through = fit_through)
                                    AS opening_metadata_valid
                          FROM read_parquet(?) WHERE cutoff = ?
                        )
                        SELECT count(*) FROM (
                          (SELECT * FROM prior EXCEPT ALL SELECT * FROM opening)
                          UNION ALL
                          (SELECT * FROM opening EXCEPT ALL SELECT * FROM prior)
                        )
                    """,
                        [str(terminal), str(table), receipt["cutoffs"][0]],
                    ).fetchone()
                    if check != (0,):
                        raise ValueError(f"{year}: opening carry differs from prior terminal")
                partitions[f"{clock}/{year}"] = {
                    "rows": n,
                    "dates": days,
                    "credit_residual": credit,
                    "anchors": receipt["box_adj_anchors"],
                    "low_exposure_maximum": sparse,
                    "box_sd_day2_to_day3": spike_ratio,
                    "ratings_sha256": receipt["ratings_sha256"],
                }
    return partitions
