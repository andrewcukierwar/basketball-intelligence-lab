"""Point-in-time rating contract and artifact loaders for the M11 benchmark."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from numpy.typing import NDArray

from bil.models.rapm.multiseason import CONTEXT_COLUMNS
from bil.models.team_outcomes import Snapshot

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]


@dataclass(frozen=True)
class RatingSnapshot:
    """A daily batch of canonical rating rows, sharing metadata and a native cold prior."""

    model_id: str
    config_hash: str
    as_of_date: date
    season: int
    player_id: IntArray
    o_impact: FloatArray
    d_impact: FloatArray
    uncertainty_std: FloatArray | None = None
    clock_type: str = "pregame"
    cold: tuple[float, float] = (0.0, 0.0)
    game_cold: float | None = None
    native_level: float | None = None
    native_gamma: FloatArray | None = None

    def __post_init__(self) -> None:
        if (
            self.player_id.ndim != 1
            or np.any(self.player_id <= 0)
            or np.any(np.diff(self.player_id) <= 0)
        ):
            raise ValueError("Snapshot player IDs must be positive, unique and sorted")
        for values in (self.o_impact, self.d_impact):
            if values.shape != self.player_id.shape or not np.isfinite(values).all():
                raise ValueError("Invalid rating values")
        if self.uncertainty_std is not None and (
            self.uncertainty_std.shape != self.player_id.shape
            or np.isinf(self.uncertainty_std).any()
            or (self.uncertainty_std < 0).any()
        ):
            raise ValueError("Invalid rating uncertainty")
        if not np.isfinite(self.cold).all() or len(self.cold) != 2:
            raise ValueError("Invalid cold prior")
        if self.native_level is not None and not np.isfinite(self.native_level):
            raise ValueError("Invalid native scoring level")
        if self.native_gamma is not None and (
            self.native_level is None
            or self.native_gamma.shape != (len(CONTEXT_COLUMNS),)
            or not np.isfinite(self.native_gamma).all()
        ):
            raise ValueError("Invalid native context")

    @property
    def total_impact(self) -> FloatArray:
        return self.o_impact + self.d_impact

    def component(self, players: IntArray, side: int, *, native: bool) -> tuple[FloatArray, int]:
        ratings = (self.o_impact, self.d_impact)[side]
        idx = np.searchsorted(self.player_id, players)
        present = idx < self.player_id.size
        present[present] = self.player_id[idx[present]] == players[present]
        # Compare each role relative to its snapshot mean. Unknown players receive a
        # neutral deviation in matched views, and the published cold prior in native views.
        result = np.full(players.shape, self.cold[side] if native else 0.0)
        if present.any():
            result[present] = ratings[idx[present]] - (0.0 if native else ratings.mean())
        return result, int(present.size - present.sum())

    def team(self) -> Snapshot:
        return Snapshot(
            self.as_of_date,
            dict(zip(self.player_id.tolist(), self.total_impact.tolist(), strict=True)),
            sum(self.cold) if self.game_cold is None else self.game_cold,
            self.model_id,
        )


class RatingAdapter(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def config_hash(self) -> str: ...

    def snapshot(self, season: int, day: date) -> RatingSnapshot: ...


@dataclass(frozen=True)
class DailyRatings:
    model_id: str
    config_hash: str
    days: dict[tuple[int, date], RatingSnapshot]
    carry: dict[tuple[int, date], date] = field(default_factory=dict)

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        source_day = self.carry.get((season, day), day)
        if source_day > day:
            raise ValueError(f"{self.model_id}: future source for {season}/{day}")
        try:
            return self.days[season, source_day]
        except KeyError as exc:
            raise ValueError(
                f"{self.model_id}: missing pregame snapshot for {season}/{day}"
            ) from exc


@dataclass(frozen=True)
class HeldRatings:
    """Explicitly use a common earlier checkpoint for a registered postseason diagnostic."""

    source: RatingAdapter
    checkpoints: dict[int, date]

    @property
    def model_id(self) -> str:
        return self.source.model_id

    @property
    def config_hash(self) -> str:
        return self.source.config_hash

    def snapshot(self, season: int, day: date) -> RatingSnapshot:
        checkpoint = self.checkpoints[season]
        if day <= checkpoint:
            raise ValueError("Held checkpoint must precede every postseason prediction")
        return checked_snapshot(self.source, season, checkpoint)


def checked_snapshot(adapter: RatingAdapter, season: int, day: date) -> RatingSnapshot:
    snapshot = adapter.snapshot(season, day)
    source = adapter.carry.get((season, day), day) if isinstance(adapter, DailyRatings) else day
    valid_date = (
        snapshot.as_of_date < day
        if isinstance(adapter, HeldRatings)
        else snapshot.as_of_date == source <= day
    )
    if (
        not valid_date
        or snapshot.season != season
        or snapshot.clock_type != "pregame"
        or snapshot.model_id != adapter.model_id
        or snapshot.config_hash != adapter.config_hash
    ):
        raise ValueError(f"{adapter.model_id}: invalid pregame clock mismatch for {season}/{day}")

    return snapshot


def from_records(
    model: str,
    config_hash: str,
    records: list[tuple[Any, ...]],
    heads: dict[tuple[int, date], tuple[float, Any, float, float]] | None = None,
) -> DailyRatings:
    groups: dict[tuple[int, date], list[tuple[Any, ...]]] = defaultdict(list)
    for season, day, *values in records:
        groups[season, day].append(tuple(values))
    snapshots = {}
    for (season, day), rows in groups.items():
        ids, offense, defense, uncertainty = zip(*sorted(rows, key=lambda row: row[0]), strict=True)
        level, gamma, off, deff = (heads or {}).get((season, day), (None, None, 0.0, 0.0))
        snapshots[season, day] = RatingSnapshot(
            model,
            config_hash,
            day,
            season,
            np.array(ids, dtype=np.int64),
            np.array(offense, dtype=np.float64),
            np.array(defense, dtype=np.float64),
            None
            if all(x is None for x in uncertainty)
            else np.array(uncertainty, dtype=np.float64),
            cold=(off, deff),
            game_cold=-2.7 if model == "lebron" else None,
            native_level=level,
            native_gamma=None if gamma is None else np.array(gamma, dtype=np.float64),
        )
    return DailyRatings(model, config_hash, snapshots)


def canonical_parquet(model: str, config_hash: str, path: Path) -> DailyRatings:
    """Canonical interchange for PIPM, BPM and future daily model artifacts."""
    import duckdb

    with duckdb.connect() as db:
        parquet = db.read_parquet(str(path))
        uncertainty = "uncertainty_std" if "uncertainty_std" in parquet.columns else "NULL"
        parquet.create_view("ratings")
        metadata = db.execute("""
            SELECT DISTINCT model_id, config_hash, clock_type FROM ratings
        """).fetchall()
        if metadata != [(model, config_hash, "pregame")]:
            raise ValueError(f"{path}: incompatible rating metadata")
        bad = db.execute("""
            SELECT count(*) FROM ratings
            WHERE fit_through IS NULL OR as_of_date IS NULL OR fit_through >= as_of_date
               OR total_impact IS NULL OR NOT isfinite(total_impact)
               OR abs(total_impact - o_impact - d_impact) > 1e-7
        """).fetchone()
        if bad != (0,):
            raise ValueError(f"{path}: invalid chronology or inconsistent total")
        rows = db.execute(f"""
            SELECT season, as_of_date, player_id, o_impact, d_impact, {uncertainty}
            FROM ratings
        """).fetchall()
    return from_records(model, config_hash, rows)
