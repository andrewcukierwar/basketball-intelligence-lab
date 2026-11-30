"""Pinned, cutoff-isolated possession inputs for the final RAPM history experiment (#215)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, Literal

import duckdb
import numpy as np
from numpy.typing import NDArray

from bil.models.rapm import expanded_inputs, regular_inputs
from bil.models.rapm.multiseason import REPO_ROOT, Rows, SeasonLoad, assemble, load_season
from bil.models.spm_build import checked_file, read_json

REGISTRATION = "docs/research/final-rapm-history-inputs-v1.json"
REGISTRATION_SHA256 = "36cee3a185b5c581fe5ec7343928a035c25840b96012eca013ea7fef6063807f"
DATA_END = np.datetime64("2025-07-01", "D")
SCORED_SEASONS = (2021, 2022, 2023, 2024)
HistoryCohort = Literal["primary", "regular_19_history", "conditional_16", "incumbent"]

KEY_COLUMNS = ("game_id", "stream_revision", "game_revision", "possession_seq")
JOIN_COLUMNS = (*KEY_COLUMNS, "game_date", "season_type", "season_start_year")
TRAINING_POINTS_SQL = """
SELECT eligible.position, m.model_points
FROM eligible
LEFT JOIN (
    SELECT game_id, stream_revision, game_revision, possession_seq, game_date,
           season_type, season_start_year, model_points
    FROM read_parquet(?)
    WHERE game_date < ? AND season_start_year = ?
) m USING (
    game_id, stream_revision, game_revision, possession_seq, game_date, season_type, season_start_year
)
ORDER BY eligible.position
"""


@dataclass(frozen=True)
class OriginInputs:
    """Verified training outcomes and a separately held outcome-free block projection."""

    name: str
    cutoff: date
    season: int
    role: str
    training: tuple[SeasonLoad, ...]
    forecast: SeasonLoad

    def assemble(self) -> tuple[Rows, NDArray[np.int64]]:
        """Adapt to the shared fit design using an unreadable NaN response for forecast rows."""
        if "model_points" in self.forecast.data:
            raise ValueError("forecast projection unexpectedly contains outcomes")
        n = len(self.forecast.data["game_id"])
        projection = replace(
            self.forecast, data={**self.forecast.data, "model_points": np.full(n, np.nan)}
        )
        rows = assemble((*self.training, projection))
        return rows, np.arange(len(rows) - n, len(rows), dtype=np.int64)


class HistorySource:
    """Open only registered source builds through the season of a registered origin."""

    def __init__(self, data_root: Path, temp: Path, repo: Path = REPO_ROOT) -> None:
        self.data_root = data_root
        self.temp = temp
        self.registry = read_json(checked_file(repo / REGISTRATION, REGISTRATION_SHA256))
        self.expanded = read_json(
            checked_file(
                repo / "docs/research/expanded-rapm-cohort-v1.json",
                expanded_inputs.REGISTRATION_SHA256,
            )
        )
        self.regular = read_json(
            checked_file(
                repo / "docs/research/regular-season-sensitivity-v1.json",
                regular_inputs.REGISTRATION_SHA256,
            )
        )
        self.records = {
            record["year"]: record
            for record in (*self.expanded["seasons"], *self.regular["seasons"])
        }

    def _years(self, season: int, cohort: HistoryCohort) -> list[int]:
        if cohort == "incumbent":
            # #35 and #36 have different archived phases. In both cases W2 remains the fit cap.
            return list(range(2019 if season <= 2022 else 2021, season + 1))
        if cohort not in ("primary", "regular_19_history", "conditional_16"):
            raise ValueError(f"unregistered RAPM history cohort: {cohort}")
        cohort_key = "conditional_16" if cohort == "conditional_16" else "expanded_15"
        history = self.expanded["nested_cohorts"][cohort_key]["seasons"]
        if cohort == "regular_19_history":
            history = [*history, *self.regular["nested_cohorts"][cohort]["adds"]]
        return sorted(year for year in (*history, 2023, 2024) if year <= season)

    def _project(self, year: int, matched: bool) -> SeasonLoad:
        receipt = self.registry["seasons"][str(year)]
        if matched and year <= 2022:
            record = self.records[year]
            season = expanded_inputs._load_registered_season(
                self.data_root,
                self.temp,
                record,
                include_model_points=False,
                include_game_revision=True,
            )
            if record["year"] in regular_inputs.COHORTS["regular_19_history"]:
                season = regular_inputs._regular_only(season, record)
            if record["excluded_control_keys_sha256"] != receipt["excluded_control_keys_sha256"]:
                raise ValueError(f"{year} ownership registration differs from the #215 receipt")
        else:
            season = load_season(
                self.data_root / "processed",
                year,
                (year,),
                self.temp,
                include_stream_revision=True,
                include_game_revision=True,
                include_model_points=False,
            )
            if matched:
                base = self.data_root / "processed" / season.pin.label
                pilot = base / season.pin.pilot_build
                assets = read_json(pilot / "manifest.json")["output_artifacts"]
                digest = next(
                    item["sha256"] for item in assets if item["filename"] == "possession.parquet"
                )
                checked_file(pilot / "possession.parquet", digest)
                excluded = expanded_inputs._excluded_control_keys(
                    pilot, base / season.pin.row_set / "model_row.parquet"
                )
                season.data = expanded_inputs._exclude(
                    season.data, excluded, len(excluded), receipt["excluded_control_keys_sha256"]
                )
        if matched:
            _verify_receipt(season, receipt)
        _verify_projection(season)
        return season

    def project_origin(self, name: str, cohort: HistoryCohort = "primary") -> OriginInputs:
        """Validate the exact earlier and forecasting cohorts without reading model points."""
        if name not in self.registry["origins"]:
            raise ValueError(f"unregistered RAPM history origin: {name}")
        year, block = name.split("-", 1)
        season = int(year)
        if season not in SCORED_SEASONS:
            raise ValueError(f"season {season} is outside the registered phase")
        record = self.registry["origins"][name]
        cutoff = date.fromisoformat(record["cutoff"])
        next_block = {"R1": "R2", "R2": "R3", "R3": "R4"}.get(block)
        stop = (
            date.fromisoformat(self.registry["origins"][f"{year}-{next_block}"]["cutoff"])
            if next_block is not None
            else None
        )
        role = "playoffs" if block == "P" else "regular"
        project = tuple(
            self._project(year, cohort != "incumbent") for year in self._years(season, cohort)
        )
        forecast = _forecast(project[-1], cutoff, stop, role)
        seen_games: set[str] = set()
        training = []
        for load in project:
            games = set(np.unique(load.data["game_id"]).tolist())
            if seen_games.intersection(games):
                raise ValueError("a game overlaps registered projection seasons")
            seen_games.update(games)
            mask = _dates(load) < np.datetime64(cutoff)
            if mask.any():
                training.append(_subset(load, mask))
        if not training:
            raise ValueError("registered origin has no earlier possession rows")
        forecast_games = set(forecast.data["game_id"])
        if any(forecast_games.intersection(load.data["game_id"]) for load in training):
            raise ValueError("a scored game overlaps the training keys")
        if cohort == "primary":
            _verify_origin_support(training, cutoff, record)
        return OriginInputs(name, cutoff, season, role, tuple(training), forecast)

    def load_origin(self, name: str, cohort: HistoryCohort = "primary") -> OriginInputs:
        """Materialize strictly earlier outcomes only after the projections are valid."""
        inputs = self.project_origin(name, cohort)
        for load in inputs.training:
            model = (
                self.data_root
                / "processed"
                / load.pin.label
                / load.pin.row_set
                / "model_row.parquet"
            )
            load.data = {**load.data, "model_points": _earlier_points(model, load, inputs.cutoff)}
        return inputs


def _dates(load: SeasonLoad) -> NDArray[np.datetime64]:
    raw = load.data["game_date"]
    dates = np.asarray(raw, dtype="datetime64[D]")
    if np.any(np.ma.getmaskarray(raw)) or np.any(np.isnat(dates)) or np.any(dates >= DATA_END):
        raise ValueError(f"{load.pin.label} contains out-of-scope game dates")
    return dates


def _verify_projection(load: SeasonLoad) -> None:
    data = load.data
    if "model_points" in data:
        raise ValueError("forecast projection unexpectedly contains outcomes")
    for column in JOIN_COLUMNS:
        if np.any(np.ma.getmaskarray(data[column])):
            raise ValueError(f"{load.pin.label} contains a missing {column}")
    try:
        game = data["game_id"].astype(str)
        stream = np.asarray(data["stream_revision"], dtype=np.int64)
        official = np.asarray(data["game_revision"], dtype=np.int64)
        seq = np.asarray(data["possession_seq"], dtype=np.int64)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{load.pin.label} contains an invalid possession key") from error
    days = _dates(load)
    roles = data["season_type"]
    if (
        np.any(np.char.str_len(game) == 0)
        or np.any(stream < 1)
        or np.any(official < 1)
        or np.any(seq < 1)
        or np.any(data["season_start_year"] != load.season)
        or not np.isin(roles, ("regular", "playoffs")).all()
    ):
        raise ValueError(f"{load.pin.label} contains invalid possession identity metadata")
    order = np.lexsort((seq, game))
    left, right = order[:-1], order[1:]
    same_game = game[left] == game[right]
    if np.any(
        same_game
        & (
            (stream[left] != stream[right])
            | (official[left] != official[right])
            | (days[left] != days[right])
            | (roles[left] != roles[right])
            | (seq[left] == seq[right])
        )
    ):
        raise ValueError(f"{load.pin.label} has duplicate or mixed-revision possession keys")


def _verify_receipt(load: SeasonLoad, receipt: dict[str, Any]) -> None:
    if (
        load.pin.row_manifest_sha256 != receipt["row_manifest_sha256"]
        or load.pin.pilot_manifest_sha256 != receipt["pilot_manifest_sha256"]
    ):
        raise ValueError(f"{load.pin.label} does not match the #215 manifest pins")
    for role in ("regular", "playoffs"):
        keep = load.data["season_type"] == role
        counts = {"games": np.unique(load.data["game_id"][keep]).size, "rows": int(keep.sum())}
        if counts != receipt[role]:
            raise ValueError(f"{load.pin.label} {role} does not match the #215 footprint")


def _verify_origin_support(
    training: list[SeasonLoad], cutoff: date, receipt: dict[str, Any]
) -> None:
    age = (np.datetime64(cutoff) - np.concatenate([_dates(load) for load in training])).astype(int)
    counts = {
        "career": len(age),
        **{f"w{years}": int(np.count_nonzero(age <= 365 * years)) for years in (2, 3, 5)},
    }
    if np.any(age < 1) or any(count != receipt[name] for name, count in counts.items()):
        raise ValueError("strictly earlier training rows do not match the #215 origin footprint")


def _subset(load: SeasonLoad, mask: NDArray[np.bool_]) -> SeasonLoad:
    if mask.all():
        return replace(load)
    return replace(load, data={name: values[mask] for name, values in load.data.items()})


def _forecast(load: SeasonLoad, cutoff: date, stop: date | None, role: str) -> SeasonLoad:
    days = _dates(load)
    data_role = load.data["season_type"] == role
    if np.any(data_role & (days < np.datetime64(cutoff))) and (
        role == "playoffs" or cutoff == date(load.season, 10, 1)
    ):
        raise ValueError("the archive has forecast games before the first registered cutoff")
    keep = data_role & (days >= np.datetime64(cutoff))
    if stop is not None:
        keep = keep & (days < np.datetime64(stop))
    if not keep.any():
        raise ValueError("registered origin has no eligible forecast rows")
    return _subset(load, keep)


def _earlier_points(model: Path, eligible: SeasonLoad, cutoff: date) -> NDArray[np.float64]:
    if "model_points" in eligible.data or np.any(_dates(eligible) >= np.datetime64(cutoff)):
        raise ValueError("only strictly earlier outcome-free keys may request training points")
    digest = next(
        item["sha256"]
        for item in eligible.row_manifest["output_artifacts"]
        if item["filename"] == "model_row.parquet"
    )
    checked_file(model, digest)
    keys = {column: np.asarray(eligible.data[column]) for column in JOIN_COLUMNS}
    # DuckDB's NumPy scan treats datetime64 units as TIMESTAMP. An explicit date representation
    # keeps the exact (timezone-free) Eastern played date in the join.
    keys["game_date"] = _dates(eligible).astype("datetime64[us]")
    position = np.arange(len(keys["game_id"]), dtype=np.int64)
    with duckdb.connect() as connection:
        connection.register("eligible", {**keys, "position": position})
        result = connection.execute(
            TRAINING_POINTS_SQL, [str(model), cutoff, eligible.season]
        ).fetchnumpy()
    if not np.array_equal(result["position"], position) or np.any(
        np.ma.getmaskarray(result["model_points"])
    ):
        raise ValueError("training outcomes do not match the exact registered possession keys")
    points = np.asarray(result["model_points"], dtype=np.float64)
    if (
        not np.isfinite(points).all()
        or np.any(points < 0)
        or np.any(points > np.finfo(np.float64).max / 100.0)
    ):
        raise ValueError("training points must be finite, nonnegative and scale to points per 100")
    return points
