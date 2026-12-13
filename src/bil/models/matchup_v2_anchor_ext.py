"""Extend the frozen #249 box anchor to the 2023-24/2024-25 holdout (issue #630).

Successor to ``tracking_shrinkage_run.fit_tracking_trial``: folds 2019-2022 run
through the original reference-checked fit and reproduce the #249 archive
byte-identically; folds 2023-2024 run the identical training/snapshot/held-out
procedure with successor loaders for the seasons the frozen pins stop short of
(box snapshots ``issue-52-v1``, refresh tracking files, canonical rows via
``SEASON_PINS``, and #28-style target labels at origins closing 2023/2024).
The frozen #249 archive and ``defensive_tracking.py`` v1 are untouched.
"""

from __future__ import annotations

import csv
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.data.pilot_sources import sha256_file, write_json
from bil.features.box import Appearance
from bil.models.rapm.baseline import _peak_memory_mib
from bil.models.rapm.final_history_forecast import KEYS, _forecast_keys
from bil.models.rapm.multiseason import (
    REPO_ROOT,
    Rows,
    SeasonLoad,
    assemble,
    fit_context,
    load_season,
)
from bil.models.rapm.targets import (
    ARTIFACT_LABEL,
    PRIMARY_KERNEL,
    SEASON_ONLY_KERNEL,
    TARGET_PINS,
    Kernel,
    OriginData,
    eligible_mask,
    fit_season,
    label_digest,
    labels,
    origin_data,
    select_penalties,
    team_codes,
)
from bil.models.spm import (
    CANDIDATES,
    DEFENSE,
    Candidate,
    FloatArray,
    completed_history,
    fit_candidate,
    fit_prior,
)
from bil.models.spm_build import (
    Labels,
    checked_file,
    checked_logs,
    load_labels,
    target_inputs,
    verify_row_dates,
)
from bil.models.tracking_shrinkage import HALF_LIVES, PSEUDO_EXPOSURE
from bil.models.tracking_shrinkage_fit import (
    TRACKING_MANIFEST,
    fit_tracking_models,
    tracking_reference,
)
from bil.models.tracking_shrinkage_run import REGULAR, _held_out, _snapshot, _training
from bil.models.tracking_spm import (
    EVALUATED,
    SEASONS,
    TRACK,
    TrackingGame,
    checked_tracking,
    link_tracking,
    model_record,
    number,
    predict_court,
    spm_reference,
)

ANCHOR_V3_DIRNAME = "issue-249-shrinkage-v3-holdout"
PREREGISTRATION = "docs/research/m12-486-holdout-preregistration.md"
EXTENDED_SEASONS: tuple[int, ...] = (2018, 2019, 2020, 2021, 2022, 2023, 2024)
EXTENSION_FOLDS: tuple[int, ...] = (2019, 2020, 2021, 2022, 2023, 2024)
# New box-snapshot pins (snapshot.json SHA-256 under data/raw/<label>/issue-52-v1/).
LOG_PINS_EXT: dict[int, tuple[str, str]] = {
    2023: ("issue-52-v1", "acf17139f5494cb38550530d345d167c8f58dc8e0cfc30966d0f63868cc9a57e"),
    2024: ("issue-52-v1", "e34398e754233203759f1e6ab8866dc6b61a11afcc3166b6ac9c099feca8b9bd"),
}
# New tracking pins (SportsDataverse refresh files; digests match the
# matchups-v2-remediation manifest ``source_sha256`` for those seasons).
TRACKING_PINS_EXT: dict[int, tuple[str, str, int]] = {
    2023: (
        "game_matchups_2024.parquet",
        "e83b1d20d92c46d72e4c7fa84b0901ff69f835863a8fbdab09c19f81850bfbe9",
        4853736,
    ),
    2024: (
        "game_matchups_2025.parquet",
        "a3b4c3c198f188652cd0974c446a7cca1751bf4a26369b5666c37bbf4909dd85",
        4937641,
    ),
}
TRACKING_REFRESH_DIR = Path("defensive-tracking-refresh-2026-11-29")


def origin_cutoff(calendar: Mapping[int, tuple[date, date]], closes_season: int) -> date:
    """The #28 origin rule: the day after the closing season's last calendar date."""
    return calendar[closes_season][1] + timedelta(days=1)


def origin_key(calendar: Mapping[int, tuple[date, date]], closes_season: int) -> str:
    return f"contiguous@{origin_cutoff(calendar, closes_season).isoformat()}"


def extension_calendar(
    processed: Path, frozen_calendar: Mapping[int, tuple[date, date]] | None = None
) -> dict[int, tuple[date, date]]:
    """First/last expected game date per extended season, from reconciliation files.

    This is the ``season_calendar_and_strata`` query (min/max ``game_date`` over
    ``game_reconciliation.parquet``) without the frozen #28 season gate. When the
    frozen 2018-2022 calendar is supplied it must agree exactly, which pins the
    derivation to the registered one.
    """
    from bil.models.rapm.multiseason import SEASON_PINS

    calendar: dict[int, tuple[date, date]] = {}
    for season in EXTENDED_SEASONS:
        if season in TARGET_PINS:
            pin_label, row_set = TARGET_PINS[season].label, TARGET_PINS[season].row_set
        else:
            pin_label, row_set = SEASON_PINS[season].label, SEASON_PINS[season].row_set
        path = processed / pin_label / row_set / "game_reconciliation.parquet"
        with duckdb.connect() as connection:
            span = connection.execute(
                "SELECT min(game_date), max(game_date) FROM read_parquet(?)", [str(path)]
            ).fetchone()
        if span is None or span[0] is None:
            raise ValueError(f"{path}: reconciliation span is empty")
        calendar[season] = (span[0], span[1])
    if frozen_calendar is not None:
        for season, span in frozen_calendar.items():
            if season in calendar and calendar[season] != span:
                raise ValueError(
                    f"derived calendar for {season} differs from the frozen #28 calendar"
                )
    return calendar


EXT_DATA_END = date(2025, 7, 1)  # after the 2024 season closes; mirrors targets.DATA_END


def _checked_log_snapshot_ext(
    directory: Path, season: int, digest: str
) -> tuple[list[Appearance], dict[str, Any]]:
    """``checked_log_snapshot`` with the extended data end (frozen loader caps at 2023-07-01)."""
    from bil.data.pilot_sources import ATTRIBUTION
    from bil.features.box_build import PLAYER_LOG, TEAM_LOG, load_appearances
    from bil.models.spm_build import read_json

    record = read_json(checked_file(directory / "snapshot.json", digest))
    if record["season_start_year"] != season or record["attribution"] != ATTRIBUTION:
        raise ValueError("box log snapshot season or attribution mismatch")
    assets = {asset["name"]: asset for asset in record["artifacts"]}
    for name in (PLAYER_LOG, TEAM_LOG):
        path = checked_file(directory / name, assets[name]["sha256"])
        if path.stat().st_size != assets[name]["size_bytes"]:
            raise ValueError("box log snapshot size mismatch")
    with duckdb.connect() as connection:
        rows, profile = load_appearances(connection, directory, season_start_year=season)
    if (not rows) or any(row.game_date >= EXT_DATA_END for row in rows):
        raise ValueError("box log rows fall outside the extended registered dates")
    return rows, {
        "snapshot": directory.name,
        "snapshot_sha256": digest,
        **profile,
        "assets": {name: assets[name]["sha256"] for name in (PLAYER_LOG, TEAM_LOG)},
        "games": len({row.game_id for row in rows}),
        "positive_minute_appearances": sum(row.minutes_ms > 0 for row in rows),
    }


def checked_logs_ext(raw: Path, season: int) -> tuple[list[Appearance], dict[str, Any]]:
    """Box appearances for extended seasons; frozen seasons delegate to the #249 loader."""
    if season not in LOG_PINS_EXT:
        return checked_logs(raw, season)
    from bil.models.rapm.multiseason import SEASON_PINS

    snapshot, digest = LOG_PINS_EXT[season]
    directory = raw / SEASON_PINS[season].label / snapshot
    return _checked_log_snapshot_ext(directory, season, digest)


def checked_tracking_ext(
    raw: Path, season: int, appearances: Sequence[Appearance], *, keep_unusable: bool = False
) -> tuple[list[TrackingGame], dict[str, Any]]:
    """Tracking games mirroring ``tracking_spm.checked_tracking`` for the new seasons."""
    if season not in TRACKING_PINS_EXT:
        return checked_tracking(raw, season, appearances, keep_unusable=keep_unusable)
    name, digest, size = TRACKING_PINS_EXT[season]
    if name != f"game_matchups_{season + 1}.parquet":
        raise ValueError("unexpected tracking asset name")
    path = checked_file(raw / TRACKING_REFRESH_DIR / name, digest)
    if path.stat().st_size != size:
        raise ValueError("tracking asset size mismatch")
    with duckdb.connect() as connection:
        rows = connection.execute(
            """
            select game_id, def_person_id, def_team_id,
                   sum(partial_possessions), sum(matchup_turnovers),
                   sum(matchup_field_goals_attempted), sum(matchup_field_goals_made),
                   count(*),
                   count(*) filter (
                       where partial_possessions is null or matchup_turnovers is null
                          or matchup_field_goals_attempted is null
                          or matchup_field_goals_made is null
                   )
            from read_parquet(?)
            where substr(game_id, 1, 3) in ('002', '004')
              and def_person_id is not null and def_team_id is not null
            group by all
            order by game_id, def_person_id, def_team_id
            """,
            [str(path)],
        ).fetchall()
        excluded = connection.execute(
            "select count(*) from read_parquet(?) where substr(game_id, 1, 3) not in ('002', '004')",
            [str(path)],
        ).fetchone()
        null_ids = connection.execute(
            "select count(*) from read_parquet(?) where substr(game_id, 1, 3) in ('002', '004') "
            "and (def_person_id is null or def_team_id is null)",
            [str(path)],
        ).fetchone()
    games, drops = link_tracking(
        (
            (
                str(g),
                int(p),
                int(t),
                (number(a), number(b), number(c), number(d)) if not nulls else (float("nan"),) * 4,
            )
            for g, p, t, a, b, c, d, _, nulls in rows
        ),
        appearances,
        keep_unusable=keep_unusable,
    )
    from collections import defaultdict

    box_games: dict[bool, int] = defaultdict(int)
    for row in appearances:
        if row.minutes_ms > 0 and row.game_id[:3] in ("002", "004"):
            box_games[row.game_id.startswith("004")] += 1
    linked: dict[bool, int] = defaultdict(int)
    for game in games:
        if game.failure is None:
            linked[game.playoff] += 1
    return games, {
        "file": name,
        "sha256": digest,
        "pair_rows": sum(int(row[-2]) for row in rows),
        "pair_rows_with_null_ids": int(null_ids[0]) if null_ids else 0,
        "other_game_type_rows": int(excluded[0]) if excluded else 0,
        "defender_games": len(rows),
        "dropped": drops,
        "linked_defender_games": {"regular": linked[False], "playoffs": linked[True]},
        "positive_minute_box_appearances": {
            "regular": box_games[False],
            "playoffs": box_games[True],
        },
    }


def load_ext(processed: Path, season: int, temp: Path, *, earlier: bool) -> SeasonLoad:
    """Canonical rows via ``SEASON_PINS`` (identical pins to ``TARGET_PINS`` for 2018-2022)."""
    from bil.models.rapm.multiseason import SEASON_PINS

    return load_season(
        processed,
        season,
        EXTENDED_SEASONS,
        temp,
        SEASON_PINS,
        include_stream_revision=True,
        include_game_revision=True,
        include_model_points=earlier,
    )


@dataclass(frozen=True)
class ExtTargets:
    """Extended #28-style calendar, frozen-origin records and label tables."""

    calendar: dict[int, tuple[date, date]]
    records: dict[str, dict[str, Any]]  # origin key -> record (cutoff/ridges/seasons/...)
    train_labels_2023: Labels  # origin closing 2023 (trains fold 2024)
    eval_labels: Labels  # K0 at the outer origin closing 2024 (seasons 2023/2024)
    eval_tables: dict[int, dict[str, NDArray[Any]]]
    meta: dict[str, Any]


def _tables_to_labels(
    od: OriginData, tables: dict[int, dict[str, NDArray[Any]]], fits: dict[int, Any]
) -> Labels:
    from bil.models.spm_build import Label

    out: Labels = {}
    for target, table in tables.items():
        forward = bool(np.any(od.rows.season[fits[target].index] > target))
        for i, player in enumerate(table["player_id"]):
            out[(target, int(player))] = Label(
                (float(table["offense"][i]), float(table["defense"][i])),
                (
                    float(table["offense_possessions"][i]),
                    float(table["defense_possessions"][i]),
                ),
                forward,
            )
    return out


def _build_origin_labels(
    rows: Rows,
    teams: NDArray[np.int64],
    calendar: Mapping[int, tuple[date, date]],
    closes_season: int,
    kernel: Kernel,
    targets: Sequence[int],
) -> tuple[dict[str, Any], OriginData, dict[int, dict[str, NDArray[Any]]], dict[int, Any], Labels]:
    """One extended origin: CV-selected penalties, then labels (the #28 recipe)."""
    cutoff = origin_cutoff(calendar, closes_season)
    seasons = tuple(s for s in EXTENDED_SEASONS if s <= closes_season)
    mask = eligible_mask(rows, seasons, cutoff)
    log: list[dict[str, Any]] = []
    od = origin_data(rows, teams, mask, log, label=origin_key(calendar, closes_season))
    penalties, memo = select_penalties(od, kernel)
    tables: dict[int, dict[str, NDArray[Any]]] = {}
    fits: dict[int, Any] = {}
    for target in od.seasons:
        fits[target] = fit_season(od, target, kernel, *penalties, note="label")
        tables[target] = labels(od, fits[target])
    record = {
        "kernel": kernel.name,
        "cutoff": cutoff.isoformat(),
        "closes_season": closes_season,
        "seasons": list(od.seasons),
        "offense_ridge": float(penalties[0]),
        "defense_ridge": float(penalties[1]),
        "cv_mse": memo,
        "input_digest": od.digest,
        "label_digests": {str(s): label_digest(t) for s, t in tables.items()},
        "rows": int(len(od.rows.season)),
    }
    selected = {s: tables[s] for s in targets if s in tables}
    selected_fits = {s: fits[s] for s in targets if s in fits}
    return record, od, selected, selected_fits, _tables_to_labels(od, selected, selected_fits)


def build_extended_targets(processed: Path) -> ExtTargets:
    """Extended calendar plus origins closing 2023 (primary) and closing 2024 (K0 eval).

    Penalty selection is the frozen #28 search (``select_penalties``: shared grid,
    then defense, then offense on game-grouped CV) run on the extended row set;
    no penalty is carried over or tuned on holdout correction results.
    """
    started = time.perf_counter()
    _, _, frozen, frozen_calendar, _ = target_inputs(processed)
    calendar = extension_calendar(processed, frozen_calendar)
    with TemporaryDirectory(prefix=".bil-anchor-ext-targets-") as temp:
        loads = [load_ext(processed, s, Path(temp), earlier=True) for s in EXTENDED_SEASONS]
        rows = assemble(loads)
        teams = team_codes(
            np.concatenate([np.asarray(s.data["offense_team_id"]) for s in loads]), rows.game
        )
    records: dict[str, dict[str, Any]] = {}
    for key, entry in frozen.items():
        if entry["reference"] == "contiguous":
            records[key] = {
                "kernel": str(entry["kernel"]),
                "cutoff": str(entry["cutoff"]),
                "closes_season": int(entry["closes_season"]),
                "seasons": [int(s) for s in entry["seasons"]],
                "offense_ridge": float(entry["offense_ridge"]),
                "defense_ridge": float(entry["defense_ridge"]),
                "input_digest": str(entry["input_digest"]),
                "label_digests": {str(k): str(v) for k, v in entry["label_digests"].items()},
                "rows": int(entry["rows"]),
                "source": "frozen_issue_28_v1",
            }
    rec23, _, _, _, train23 = _build_origin_labels(
        rows, teams, calendar, 2023, PRIMARY_KERNEL, EXTENDED_SEASONS
    )
    rec23["source"] = "issue_630_extension_select_penalties"
    records[origin_key(calendar, 2023)] = rec23
    rec24, _, eval_tables, _, eval_labels = _build_origin_labels(
        rows, teams, calendar, 2024, SEASON_ONLY_KERNEL, (2023, 2024)
    )
    rec24["source"] = "issue_630_extension_select_penalties"
    rec24["scenario"] = "evaluation_K0"
    records[origin_key(calendar, 2024)] = rec24
    meta = {
        "calendar": {str(s): [a.isoformat(), b.isoformat()] for s, (a, b) in calendar.items()},
        "origins": records,
        "seconds": time.perf_counter() - started,
    }
    return ExtTargets(calendar, records, train23, eval_labels, eval_tables, meta)


def _label_rows(
    labels_map: Labels, *, origin: str, scenario: str, season_field: str
) -> list[dict[str, Any]]:
    rows = []
    for (season, player), label in sorted(labels_map.items()):
        rows.append(
            {
                "reference": "contiguous",
                "origin": origin,
                "scenario": scenario,
                "version": "issue-28-v1",
                "artifact_label": ARTIFACT_LABEL,
                season_field: season,
                "player_id": player,
                "offense": label.values[0],
                "defense": label.values[1],
                "offense_possessions": label.exposure[0],
                "defense_possessions": label.exposure[1],
                "forward_support": str(label.forward),
            }
        )
    return rows


def write_ext_label_csvs(targets: ExtTargets, folder: Path) -> dict[str, str]:
    """Persist extended labels beside the v3 anchor; returns their SHA-256 pins."""
    folder.mkdir(parents=True, exist_ok=True)
    train_key = origin_key(targets.calendar, 2023)
    eval_key = origin_key(targets.calendar, 2024)
    pins: dict[str, str] = {}
    specs = (
        (
            "ext_training_labels.csv",
            _label_rows(
                targets.train_labels_2023,
                origin=train_key,
                scenario="primary",
                season_field="target_season",
            ),
        ),
        (
            "ext_evaluation_labels.csv",
            _label_rows(
                targets.eval_labels,
                origin=eval_key,
                scenario="evaluation_K0",
                season_field="evaluation_season",
            ),
        ),
    )
    for name, rows in specs:
        path = folder / name
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        pins[name] = sha256_file(path)
    return pins


def load_ext_labels(path: Path, *, evaluation: bool) -> Labels:
    """Parse an extended label CSV (the ``load_labels`` contract, extended seasons)."""
    from bil.models.spm_build import Label

    out: Labels = {}
    with path.open(newline="", encoding="utf-8") as source:
        for row in csv.DictReader(source):
            if evaluation and row["scenario"] != "evaluation_K0":
                raise ValueError("the evaluation input contains a non-K0 label")
            season = int(row["evaluation_season" if evaluation else "target_season"])
            if season not in EXTENDED_SEASONS or not row["origin"].startswith("contiguous@"):
                raise ValueError("label lineage is outside the extended #28 contract")
            player = int(row["player_id"])
            key = (season, player)
            if player <= 0 or key in out:
                raise ValueError("invalid or duplicate label identity")
            exposure = (float(row["offense_possessions"]), float(row["defense_possessions"]))
            values = (float(row["offense"]), float(row["defense"]))
            if not np.isfinite((*values, *exposure)).all() or min(exposure) <= 0:
                raise ValueError("nonfinite label or invalid exposure")
            out[key] = Label(values, exposure, row["forward_support"] == "True")
    return out


def fit_tracking_models_ext(
    box: FloatArray,
    raw: FloatArray,
    shrunk: FloatArray,
    recency: FloatArray,
    labels_arr: FloatArray,
    exposure: FloatArray,
    forward: NDArray[np.bool_],
    *,
    year: int,
    spm_dir: Path | None,
    original_dir: Path | None,
) -> tuple[dict[str, Any], NDArray[np.bool_]]:
    """#249 fits; 2019-2022 keep the #30/#38 reference checks, new folds skip them (no archives)."""
    if year in EVALUATED:
        if spm_dir is None or original_dir is None:
            raise ValueError(f"{year}: reference-checked fit needs #30/#38 directories")
        return fit_tracking_models(
            box,
            raw,
            shrunk,
            recency,
            labels_arr,
            exposure,
            forward,
            year=year,
            spm_dir=spm_dir,
            original_dir=original_dir,
        )
    if any(values.shape != (len(box), 3) for values in (raw, shrunk, recency)):
        raise ValueError("training rate arrays do not match the registered feature width")
    box_model = fit_candidate(box, labels_arr, exposure, forward, CANDIDATES["full"])
    raw_design = np.column_stack([box, raw])
    original = fit_candidate(
        raw_design, labels_arr, exposure, forward, Candidate((), DEFENSE + TRACK)
    )[1]
    common = np.isfinite(np.column_stack((raw, shrunk, recency))).all(axis=1)
    if not common.any():
        raise ValueError(f"{year} has no complete-feature tracking training support")
    models: dict[str, Any] = {
        "box": box_model,
        "reference_tracking": (box_model[0], original),
    }
    for name, values, columns in (
        ("box_matched", box, DEFENSE),
        ("unshrunk", raw_design, DEFENSE + TRACK),
        ("shrunk", np.column_stack([box, shrunk]), DEFENSE + TRACK),
        ("recency", np.column_stack([box, recency]), DEFENSE + TRACK),
    ):
        _, fitted = fit_candidate(
            values[common],
            labels_arr[common],
            exposure[common],
            forward[common],
            Candidate((), columns),
        )
        models[name] = (box_model[0], fitted)
    return models, common


def build_anchor_v3(
    data: Path,
    output: Path,
    *,
    targets: ExtTargets,
    folds: Sequence[int] = EXTENSION_FOLDS,
) -> str:
    """Build the versioned v3 anchor (folds in ``folds``); refuses to overwrite."""
    if output.exists():
        raise FileExistsError(output)
    started = time.perf_counter()
    processed, raw = data / "processed", data / "raw"
    original, anchor_manifest = tracking_reference(processed)
    spm_dir, _ = spm_reference(processed)
    _, _, frozen28, _, target_pins = target_inputs(processed)
    training28 = load_labels(processed / "rapm_targets/issue-28-v1/targets.csv", evaluation=False)
    calendar = targets.calendar
    records = targets.records
    logs: dict[int, list[Appearance]] = {}
    tracking: dict[int, list[TrackingGame]] = {}
    sources: dict[str, Any] = {}
    for year in EXTENDED_SEASONS:
        logs[year], logs_pin = checked_logs_ext(raw, year)
        tracking[year], tracking_pin = checked_tracking_ext(
            raw, year, logs[year], keep_unusable=True
        )
        if year in SEASONS and (
            logs_pin != anchor_manifest["inputs"]["box_logs"][str(year)]
            or tracking_pin["sha256"] != anchor_manifest["inputs"]["tracking"][str(year)]["sha256"]
        ):
            raise ValueError("tracking sources differ from the frozen #38 revisions")
        sources[str(year)] = {"box": logs_pin, "tracking": tracking_pin}
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".bil-anchor-v3-", dir=output.parent) as temp:
        stage = Path(temp) / "results"
        stage.mkdir(mode=0o700)
        evidence: dict[str, Any] = {}
        ext_pins = write_ext_label_csvs(targets, stage)
        write_json(stage / "ext_targets.json", targets.meta)
        for year in folds:
            earlier = year - 1
            cutoff = origin_cutoff(calendar, earlier)
            origin = f"contiguous@{cutoff.isoformat()}"
            opening = calendar[year][0]
            record = records[origin]
            train_seasons = [s for s in EXTENDED_SEASONS if s <= earlier]
            if record["seasons"] != train_seasons or int(record["closes_season"]) != earlier:
                raise ValueError(f"{year}: extended origin {origin} seasons mismatch")
            if origin in training28:
                fold_training = training28[origin]
            elif origin == origin_key(calendar, 2023):
                fold_training = targets.train_labels_2023
            else:
                raise ValueError(f"{year}: no training labels for origin {origin}")
            panel = _training(fold_training, train_seasons, logs, tracking, cutoff)
            models, common = fit_tracking_models_ext(
                panel["box"],
                panel["raw"],
                panel["shrunk"],
                panel["recent"],
                panel["labels"],
                panel["exposure"],
                panel["forward"],
                year=year,
                spm_dir=spm_dir if year in EVALUATED else None,
                original_dir=original if year in EVALUATED else None,
            )
            use_regular = common & np.isfinite(panel["regular"]).all(axis=1)
            if not use_regular.any():
                raise ValueError(f"{year} has no support for the regular-only rate sensitivity")
            regular_design = np.column_stack([panel["box"], panel["regular"]])
            n = panel["exposure"][use_regular, 1]
            regular_defense = fit_prior(
                regular_design[use_regular],
                panel["labels"][use_regular, 1],
                n / (n + 1000),
                DEFENSE + TRACK,
            )
            models[REGULAR] = (models["box"][0], regular_defense)

            previous = load_ext(processed, earlier, Path(temp), earlier=True)
            history = assemble([previous])
            if np.any(history.day >= opening.toordinal()):
                raise ValueError("team context used outcomes at or after the held-out opening")
            intercept, slopes = fit_context(history.context, history.y, np.ones(len(history)))
            prospective = load_ext(processed, year, Path(temp), earlier=False)
            if "model_points" in prospective.data:
                raise ValueError("held-out tracking forecast received outcomes")
            view = replace(
                prospective,
                data={
                    **prospective.data,
                    "model_points": np.full(len(prospective.data["game_id"]), np.nan),
                },
            )
            rows = assemble([view])
            verify_row_dates(rows, year, calendar)
            context = intercept + rows.context @ slopes
            prior_history = completed_history(logs[earlier], opening)
            players = sorted(prior_history)
            opening_priors, support = _snapshot(
                players, prior_history, tracking[earlier], opening, models
            )
            values, tracked, dated = _held_out(
                rows,
                context,
                (logs[earlier], logs[year]),
                tracking[earlier] + tracking[year],
                models,
            )
            max_anchor_gap: float | None = None
            if year in EVALUATED:
                max_anchor_gap = _anchor_gap(
                    rows,
                    context,
                    logs[earlier],
                    logs[year],
                    tracking[earlier],
                    tracking[year],
                    models,
                    original,
                    year,
                )
            name = f"contiguous-{year}"
            folder = stage / name
            folder.mkdir(mode=0o700)
            training_support = {
                field: vals
                for field, vals in panel.items()
                if field not in ("box", "labels", "forward")
            }
            np.savez_compressed(
                folder / "training.npz",
                **training_support,
                complete=common,
                regular_complete=use_regular,
            )
            np.savez_compressed(
                folder / "opening.npz",
                players=players,
                **opening_priors,
                **support,
                cold=[float(m.intercept) for m in models["box"]],
            )
            court: dict[str, Any] = _forecast_keys(
                {key: prospective.data[key] for key in KEYS}, opening
            )
            np.savez_compressed(folder / "court.npz", **court, **values, tracked=tracked)
            np.savez_compressed(folder / "dated-support.npz", **dated)
            write_json(
                folder / "fits.json",
                model_record(
                    models,
                    origin,
                    {
                        "fit_rows": int(common.sum()),
                        "available_box_labels": len(common),
                        "regular_fit_rows": int(use_regular.sum()),
                    },
                ),
            )
            fold_evidence: dict[str, Any] = {
                "cutoff": cutoff.isoformat(),
                "opening": opening.isoformat(),
                "origin": origin,
                "rows": int(len(rows)),
                "row_manifest": prospective.pin.row_manifest_sha256,
                "model_row_sha256": next(
                    a["sha256"]
                    for a in prospective.row_manifest["output_artifacts"]
                    if a["filename"] == "model_row.parquet"
                ),
                "anchor_max_abs_prediction_gap": max_anchor_gap,
                "context_slopes": slopes.tolist(),
                "inputs_sha256": {
                    file.name: sha256_file(file) for file in sorted(folder.iterdir())
                },
            }
            if year not in EVALUATED:
                fold_evidence["reference_reproduction"] = (
                    "unavailable_no_issue_38_archive_for_extended_season"
                )
            evidence[str(year)] = fold_evidence
        write_json(
            stage / "index.json",
            {
                "protocol": {
                    "path": PREREGISTRATION,
                    "sha256": sha256_file(REPO_ROOT / PREREGISTRATION),
                },
                "evidence_tier": "retrospective",
                "extended_from": "issue-249-shrinkage-v2",
                "target_pins": {**target_pins, **ext_pins},
                "tracking_reference_sha256": TRACKING_MANIFEST,
                "source_receipts": sources,
                "pseudo_exposure": PSEUDO_EXPOSURE.tolist(),
                "recency_half_life_days": HALF_LIVES.tolist(),
                "calendar": targets.meta["calendar"],
                "extended_origins": {
                    k: records[k] for k in (origin_key(calendar, 2023), origin_key(calendar, 2024))
                },
                "folds": evidence,
                "seconds": time.perf_counter() - started,
                "peak_rss_mib": _peak_memory_mib(),
            },
        )
        stage.rename(output)
    return sha256_file(output / "index.json")


def _anchor_gap(
    rows: Rows,
    context: Any,
    previous_logs: list[Appearance],
    current_logs: list[Appearance],
    previous_tracking: list[TrackingGame],
    current_tracking: list[TrackingGame],
    models: Mapping[str, Any],
    original: Path,
    year: int,
) -> float:
    original_models = {"full": models["box"], "full_tracking": models["reference_tracking"]}
    original_models["full_tracking_regular_only"] = models["box"]
    clean = (
        [g for g in previous_tracking if g.failure is None],
        [g for g in current_tracking if g.failure is None],
    )
    original_values = predict_court(
        rows, context, (previous_logs, current_logs), clean, original_models
    ).values[:, 1:3]
    name = f"contiguous-{year}"
    with np.load(original / name / "court_predictions.npz", allow_pickle=False) as ref:
        if (
            not np.array_equal(ref["game_ids"][ref["game"]], np.asarray(rows.game_ids)[rows.game])
            or not np.array_equal(ref["possession_seq"], rows.possession_seq)
            or not np.allclose(ref["points_per_100"][:, 1:3], original_values, rtol=0, atol=1e-9)
        ):
            raise ValueError(f"{year} does not reproduce the two pinned #38 prediction anchors")
        return float(np.abs(ref["points_per_100"][:, 1:3] - original_values).max())


def verify_reproduction(
    v3_index: Mapping[str, Any], v2_index: Mapping[str, Any]
) -> dict[str, bool]:
    """Per-fold byte-identity of the 2019-2022 inputs against the frozen v2 index."""
    out: dict[str, bool] = {}
    for season in (2019, 2020, 2021, 2022):
        fold3 = v3_index.get("folds", {}).get(str(season), {})
        fold2 = v2_index.get("folds", {}).get(str(season), {})
        out[str(season)] = (
            fold3.get("inputs_sha256") == fold2.get("inputs_sha256")
            and fold3.get("row_manifest") == fold2.get("row_manifest")
            and fold3.get("context_slopes") == fold2.get("context_slopes")
            and fold3.get("rows") == fold2.get("rows")
        )
    return out
