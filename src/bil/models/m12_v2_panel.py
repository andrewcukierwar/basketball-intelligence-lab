"""M12 v2 possession panel (#681, parent #666 core spec sections 1-2).

Additive loader over the frozen v1 pin-verified inputs. It reuses, read-only,
``m12_luck._load_season`` / ``_season_targets`` / ``prior_pools`` /
``check_season_boundary`` and ``m12_impact.build_panel`` so the returned
``base`` is an ordinary v1 ``PossessionPanel`` (v1 helpers such as
``_subdesign`` work unchanged), and adds 1:1-aligned arrays:

* ``possession_seq`` / ``stream_revision`` / ``game_id`` possession keys;
* ``stratum_code`` per possession (see ``STRATUM_CODES``) plus the per-season
  stratum map ``SEASON_STRATUM``;
* ``context`` (n, 8) pre-possession columns ``CONTEXT_COLUMNS`` with the
  canonical #223/#607 semantics (margin before the possession from the offense
  perspective clipped to [-20, 20]; ``end_of_period`` = at most 24 s remain in
  the period; ``final_two_minutes`` = period >= 4 and at most 120 s remain;
  ``offense_home`` is +1/-1 and 0 only when the site is known neutral), and a
  ``neutral_unknown`` flag (True only where the pinned
  ``game-context-v3-release`` lacks the game; the pilot ``neutral_site`` is
  NULL everywhere, so neutral identification comes from that release, verified
  exactly as the repo verifies it);
* ``offense_home_designated``: the pre-recode +/-1 designated-home coding of
  ``offense_home`` (pilot official home), kept for audit so the xpm-exact
  designated coding remains recoverable cell-for-cell;
* ``y_luck_pp100``: the #547 ``ft3p`` luck-adjusted training target
  (points per possession x 100) with strictly-earlier shooter hats. Training
  only -- scoring always uses the raw ``base.y_pp100``.

Context is reconstructed additively from the same pinned pilot/split ledgers
(``canonical_views`` verifies the pilot/row pins exactly as ``_load_season``
does, and the split-manifest/output hashes are re-verified here): score and
clock are the event cumulative strictly before the possession's ``start_seq``
(ASOF, scout-validated against ``xpm-possessions-v3``), with the clock clamped
to the period start exactly as #223/#607/xPM do. Rows are re-aligned to the
``_load_season`` possession order by the full (game, stream, possession_seq)
key and fail closed on any missing/extra/duplicate key.

Seasons (start-year keys): canonical ``season_sources()`` (2004-2010, 2012,
2014-2016 = ``canonical_history``; 2023/2024 = ``gold``; 2025 = ``silver``),
``regular_season_sources()`` (2002, 2003, 2011, 2013 = ``continuous_490``,
regular only), and 2017 (``training_only_partial_season``, regular only, from
``stint-split-v2-issue666`` emitted by ``scripts/m12_v2_emit_2017.py``).
Primary scope is 2002-2025. Bronze 1996-2001 sources are registered with their
scout-verified pins so the loader accepts them once ledgers are emitted to
``stint-split-v2-issue666-bronze`` (documented follow-up, out of primary scope).

Luck chain: seasons are processed chronologically. The first primary season
(2002) is the seed with empty prior pools (audit flag ``luck_seed_empty``);
for any later requested subset the immediately preceding season is loaded
prior-only so its complete-season ``prior_pools`` are the correct
strictly-earlier pools, with ``check_season_boundary`` enforced.
``with_luck=False`` skips the chain.

Per-season npz caches (see ``write_panel_caches`` /
``load_panel_v2_from_cache``) store every array needed to rebuild a subset
panel via v1 ``build_panel``; the cache manifest records each file's SHA-256
and its pinned inputs, and the cache loader verifies hashes fail-closed
against it. The manifest itself is not authenticated by the loader:
downstream consumers MUST pin the cache-manifest SHA-256 (recorded in
``docs/research/m12-v2-panel-issue-681.md``) in their config.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.models.lebron.luck import SeasonSource, season_sources
from bil.models.m12_impact import PossessionPanel, build_panel
from bil.models.m12_luck import (
    SPLIT_TABLES,
    LuckConfig,
    _load_season,
    _season_targets,
    _sha256_file,
    _verify_file,
    check_season_boundary,
    prior_pools,
)

VERSION = "m12-v2-panel-issue681-v2"
CACHE_VERSION = "m12-v2-panel-cache-v2"
CONTEXT_COLUMNS: tuple[str, ...] = (
    "offense_home",
    "margin_clipped",
    "period_2",
    "period_3",
    "period_4",
    "overtime",
    "end_of_period",
    "final_two_minutes",
)
STRATUM_GOLD = "gold"
STRATUM_SILVER = "silver"
STRATUM_CANONICAL_HISTORY = "canonical_history"
STRATUM_CONTINUOUS_490 = "continuous_490"
STRATUM_TRAINING_ONLY_PARTIAL = "training_only_partial_season"
STRATUM_BRONZE = "bronze_historical"
STRATUM_CODES: dict[str, int] = {
    STRATUM_GOLD: 0,
    STRATUM_SILVER: 1,
    STRATUM_CANONICAL_HISTORY: 2,
    STRATUM_CONTINUOUS_490: 3,
    STRATUM_TRAINING_ONLY_PARTIAL: 4,
    STRATUM_BRONZE: 5,
}
PRIMARY_SEASONS: tuple[int, ...] = tuple(range(2002, 2026))
BRONZE_SEASONS: tuple[int, ...] = tuple(range(1996, 2002))
SUPPORTED_SEASONS: tuple[int, ...] = BRONZE_SEASONS + PRIMARY_SEASONS
PRIMARY_SEED_YEAR = 2002
BRONZE_SEED_YEAR = 1996


def _primary_stratum(year: int) -> str:
    if year in (2023, 2024):
        return STRATUM_GOLD
    if year == 2025:
        return STRATUM_SILVER
    if year in (2002, 2003, 2011, 2013):
        return STRATUM_CONTINUOUS_490
    if year == 2017:
        return STRATUM_TRAINING_ONLY_PARTIAL
    return STRATUM_CANONICAL_HISTORY


SEASON_STRATUM: dict[int, str] = {y: _primary_stratum(y) for y in PRIMARY_SEASONS}

# 2017-18 v3v2 pilot/row pins (mirrored in scripts/m12_v2_emit_2017.py; both
# paths verify these against the manifest files on disk and fail closed).
SEASON_2017_PILOT_BUILD = "issue-490-v3v2-fouls-v1"
SEASON_2017_ROW_SET = "issue-490-v3v2-fouls-v1-rows"
SEASON_2017_PILOT_MANIFEST_SHA256 = (
    "2cab6c95a7056dcdca0b7ccbb9385bd57649c3d7aad9b43159cc52d513ad37d8"
)
SEASON_2017_ROW_MANIFEST_SHA256 = "1fa6ee47ad1c8764e965e43ae73a546bb8dc0fc4ac97e77c69fceaff3e2f26a9"
SPLIT_ROOT_REVIEWED = "stint-split-v1-reviewed"
SPLIT_ROOT_ISSUE490 = "stint-split-v1-issue490"
SPLIT_ROOT_V2_2017 = "stint-split-v2-issue666"
SPLIT_ROOT_BRONZE = "stint-split-v2-issue666-bronze"
# Pinned game-context-v3 release (neutral-site identification). Mirrors
# bil.evaluation.m12_environment.LEDGER_MANIFEST and its checked() verification:
# manifest.json SHA-256 must equal the pin, and game_context.parquet must hash
# to the manifest's output_sha256. Tier is retrospective (schedule/venue based).
GAME_CONTEXT_RELEASE_NAME = "game-context-v3-release"
GAME_CONTEXT_LEDGER_MANIFEST_SHA256 = (
    "a60ea834a2f65bc7df7936f4f04cad654cce4aac73716d0a4efeca80a511b48b"
)

# Bronze 1996-2001 scout-verified pilot/row pins (S01 section 5). Ledgers are not
# emitted yet; registration lets the loader accept the seasons once they are.
BRONZE_PINS: dict[int, tuple[str, str, str, str]] = {
    # year: (pilot_build, pilot_manifest_sha256, row_set, row_manifest_sha256)
    1996: (
        "issue-491-two-rules-v4",
        "67e4363de7bd4b2973fa572f2e621f3a98f86d2b2ee89853ee04d86dae0aa3c8",
        "issue-491-rows-v1",
        "ea9564666b886d012d1fcdc866e417323d036755161c83913046c65f0459ede7",
    ),
    1997: (
        "issue-491-two-rules-v4",
        "99d9502d9fb81ea2e8bd7029872f5cc2c514c75ba019a244f401129a5127e27d",
        "issue-491-rows-v1",
        "9a76e1530fab4583fc110bb1e888786f17339a5c4cea5fccc72b50d75b5287c5",
    ),
    1998: (
        "issue-491-two-rules-v4",
        "16b4b96a97d2f8468bb3af2b99baea0858c58f3bdc07837bfec0242607fc6b09",
        "issue-491-rows-v1",
        "ea7236ad52f868bd7c300315c952d9b551bc634be3c3b73bee44bddd197e58ba",
    ),
    1999: (
        "issue-491-two-rules-v4",
        "43e6f9188924cc4d77f95d4c91bb3f91b624aef80f2f1d421071bfa9471b2002",
        "issue-491-rows-v1",
        "4d10b3556c001ae86de77b19c82da3fa90a29c5caff45e9d4aca9fd7d2b60a20",
    ),
    2000: (
        "issue-491-two-rules-v4",
        "d4cb41f0c6f8bb06a1a33358e2ce81c7ccd86480c5ce933ef98917496c2d1b34",
        "issue-491-rows-v1",
        "4b1869e516226951136a560a77dfddb36a9b23aa1a6447eeb5f8a829ed792914",
    ),
    2001: (
        "issue-53-two-rules-v1",
        "f83a5f416745efecc8739048a15fa49701c8dbf59fb644394250a72788c9cf54",
        "issue-491-rows-v1",
        "56d620d2c8c4ad7cfad642b082f9fb3544a4a6bce08783d381036ce22970c30b",
    ),
}

SplitRoots = Mapping[int, Path | str] | Path | str | None


def season_label(year: int) -> str:
    return f"{year}-{(year + 1) % 100:02d}"


@dataclass(frozen=True)
class SeasonRegistration:
    year: int
    label: str
    stratum: str
    split_root_name: str
    source: SeasonSource


@lru_cache(maxsize=1)
def _registrations_cached() -> dict[int, SeasonRegistration]:
    regs: dict[int, SeasonRegistration] = {}
    for source in season_sources():
        stratum = _primary_stratum(source.year)
        regs[source.year] = SeasonRegistration(
            source.year, source.label, stratum, SPLIT_ROOT_REVIEWED, source
        )
    from bil.data.stint_split import regular_season_sources

    for source in regular_season_sources():
        regs[source.year] = SeasonRegistration(
            source.year,
            source.label,
            STRATUM_CONTINUOUS_490,
            SPLIT_ROOT_ISSUE490,
            source,
        )
    source_2017 = SeasonSource(
        2017,
        "2017-18",
        SEASON_2017_PILOT_BUILD,
        SEASON_2017_PILOT_MANIFEST_SHA256,
        SEASON_2017_ROW_SET,
        SEASON_2017_ROW_MANIFEST_SHA256,
    )
    regs[2017] = SeasonRegistration(
        2017, "2017-18", STRATUM_TRAINING_ONLY_PARTIAL, SPLIT_ROOT_V2_2017, source_2017
    )
    for year, (pilot_build, pilot_sha, row_set, row_sha) in BRONZE_PINS.items():
        source = SeasonSource(year, season_label(year), pilot_build, pilot_sha, row_set, row_sha)
        regs[year] = SeasonRegistration(
            year, source.label, STRATUM_BRONZE, SPLIT_ROOT_BRONZE, source
        )
    return regs


def _registrations() -> dict[int, SeasonRegistration]:
    return dict(_registrations_cached())


def season_registration(year: int) -> SeasonRegistration:
    regs = _registrations()
    if year not in regs:
        raise ValueError(
            f"season {year} is not supported by m12_v2_panel (supported: "
            f"{SUPPORTED_SEASONS[0]}-{SUPPORTED_SEASONS[-1]})"
        )
    return regs[year]


def _resolve_split_root(data_root: Path, reg: SeasonRegistration, split_roots: SplitRoots) -> Path:
    if split_roots is None:
        return data_root / "processed" / reg.split_root_name
    if isinstance(split_roots, (Path, str)):
        return Path(split_roots)
    if reg.year not in split_roots:
        raise ValueError(f"split_roots mapping has no entry for season {reg.year}")
    return Path(split_roots[reg.year])


# --- context columns (pure; canonical #223/#607 semantics) -------------------

_REGULATION_PERIOD_MS = 720_000.0
_OVERTIME_PERIOD_MS = 300_000.0


def _period_start_ms(period: NDArray[np.int64]) -> NDArray[np.float64]:
    regulation = np.minimum(period - 1, 4) * _REGULATION_PERIOD_MS
    overtime = np.maximum(period - 5, 0) * _OVERTIME_PERIOD_MS
    return (regulation + overtime).astype(np.float64)


def _period_end_ms(period: NDArray[np.int64]) -> NDArray[np.float64]:
    length = np.where(period <= 4, _REGULATION_PERIOD_MS, _OVERTIME_PERIOD_MS)
    return _period_start_ms(period) + length


def build_context_columns(
    *,
    period: NDArray[np.int64],
    home_before: NDArray[np.float64],
    away_before: NDArray[np.float64],
    offense_home: NDArray[np.bool_],
    neutral: NDArray[np.bool_],
    elapsed_before_ms: NDArray[np.float64],
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Canonical 8 context columns (in ``CONTEXT_COLUMNS`` order) + remaining seconds.

    ``neutral`` is the known-neutral flag (from the pinned
    ``game-context-v3-release`` in the panel loader; the pilot flag is NULL
    everywhere); games the release does not cover pass ``neutral=False`` and
    are carried separately via ``neutral_unknown``, coding ``offense_home``
    as +/-1 from the designated home team exactly as #223/#607/xPM do. The
    pre-possession clock is clamped up to the period start (the #223 rule for
    a prior event in an earlier period / no prior event).
    """
    period = np.asarray(period, dtype=np.int64)
    n = len(period)
    for name, arr in (
        ("home_before", home_before),
        ("away_before", away_before),
        ("offense_home", offense_home),
        ("neutral", neutral),
        ("elapsed_before_ms", elapsed_before_ms),
    ):
        if len(np.asarray(arr)) != n:
            raise ValueError(f"context arrays misaligned: {name}")
    if n and int(np.min(period, axis=0)) < 1:
        raise ValueError("period must be >= 1")
    home_before = np.asarray(home_before, dtype=np.float64)
    away_before = np.asarray(away_before, dtype=np.float64)
    offense_home = np.asarray(offense_home, dtype=bool)
    neutral = np.asarray(neutral, dtype=bool)
    elapsed = np.maximum(np.asarray(elapsed_before_ms, dtype=np.float64), _period_start_ms(period))
    margin = np.where(offense_home, home_before - away_before, away_before - home_before)
    remaining_s = (_period_end_ms(period) - elapsed) / 1000.0
    columns = np.column_stack(
        [
            np.where(neutral, 0.0, np.where(offense_home, 1.0, -1.0)),
            np.clip(margin, -20.0, 20.0),
            (period == 2).astype(np.float64),
            (period == 3).astype(np.float64),
            (period == 4).astype(np.float64),
            (period >= 5).astype(np.float64),
            (remaining_s <= 24.0).astype(np.float64),
            ((period >= 4) & (remaining_s <= 120.0)).astype(np.float64),
        ]
    ).astype(np.float64, copy=False)
    return columns, remaining_s


@dataclass
class PanelV2:
    """v1 ``PossessionPanel`` plus 1:1-aligned v2 arrays (see module docstring).

    Range-validated fail-closed: ``offense_home`` in {-1, 0, 1} and equal to
    ``offense_home_designated`` or 0; ``margin_clipped`` in [-20, 20]; the six
    dummy columns in {0, 1}; ``offense_home_designated`` in {-1, 1};
    ``y_luck_pp100`` finite and >= -1e-6 (nonnegative up to the frozen
    builder's float tolerance).
    """

    base: PossessionPanel
    possession_seq: NDArray[np.int64]
    stream_revision: NDArray[np.int64]
    game_id: NDArray[Any]
    stratum_code: NDArray[np.int64]
    context: NDArray[np.float64]
    offense_home_designated: NDArray[np.float64]
    neutral_unknown: NDArray[np.bool_]
    y_luck_pp100: NDArray[np.float64] | None = None

    def __post_init__(self) -> None:
        n = len(self.base.season)
        if self.context.shape != (n, 8):
            raise ValueError(f"context must be (n, 8) aligned with base; got {self.context.shape}")
        for name, arr in (
            ("possession_seq", self.possession_seq),
            ("stream_revision", self.stream_revision),
            ("game_id", self.game_id),
            ("stratum_code", self.stratum_code),
            ("offense_home_designated", self.offense_home_designated),
            ("neutral_unknown", self.neutral_unknown),
        ):
            if len(np.asarray(arr)) != n:
                raise ValueError(f"{name} misaligned with base possessions")
        if not np.all(np.isfinite(self.context)):
            raise ValueError("context must be finite")
        if n:
            designated = np.asarray(self.offense_home_designated, dtype=np.float64)
            if not np.all(np.isfinite(designated)) or not np.all(np.isin(designated, (-1.0, 1.0))):
                raise ValueError("offense_home_designated values must be in {-1, 1}")
            offense_home = self.context[:, 0]
            if not np.all(np.isin(offense_home, (-1.0, 0.0, 1.0))):
                raise ValueError("context offense_home values must be in {-1, 0, 1}")
            if not np.all((offense_home == designated) | (offense_home == 0.0)):
                raise ValueError(
                    "context offense_home must equal offense_home_designated or 0 (neutral)"
                )
            if float(np.max(np.abs(self.context[:, 1]))) > 20.0:
                raise ValueError("context margin_clipped must be in [-20, 20]")
            if not np.all(np.isin(self.context[:, 2:], (0.0, 1.0))):
                raise ValueError(
                    "context dummy columns (period_2..final_two_minutes) must be in {0, 1}"
                )
        if self.y_luck_pp100 is not None:
            if len(self.y_luck_pp100) != n:
                raise ValueError("y_luck_pp100 misaligned with base possessions")
            if not np.all(np.isfinite(self.y_luck_pp100)):
                raise ValueError("y_luck_pp100 must be finite")
            if n and float(np.min(np.asarray(self.y_luck_pp100, dtype=np.float64), axis=0)) < -1e-6:
                raise ValueError("y_luck_pp100 must be nonnegative (tolerance 1e-6)")

    @property
    def stratum(self) -> NDArray[np.int64]:
        """Per-possession stratum codes (alias of ``stratum_code``)."""
        return self.stratum_code

    @property
    def n_possessions(self) -> int:
        return int(len(self.base.season))

    def stratum_of(self, year: int) -> str:
        return SEASON_STRATUM.get(year) or season_registration(year).stratum

    def season_strata(self) -> dict[int, str]:
        return {int(y): self.stratum_of(int(y)) for y in np.unique(self.base.season)}


# --- pinned game-context-v3 release (neutral-site identification) ------------


@dataclass(frozen=True)
class _GameContext:
    neutral_by_game: dict[str, bool]
    designated_home_by_game: dict[str, str]
    manifest_sha256: str
    output_sha256: str


def _normalize_team_id(team: Any) -> str:
    text = str(team)
    return str(int(text)) if text.lstrip("-").isdigit() else text


def _parse_game_context_rows(
    rows: Sequence[tuple[Any, Any, Any, Any]],
) -> tuple[dict[str, bool], dict[str, str]]:
    """(game_id, team_id, designated_home, neutral_site) rows -> per-game maps.

    Fails closed on null flags, inconsistent neutral flags within a game, or
    a game without exactly one designated-home row.
    """
    neutral_by_game: dict[str, bool] = {}
    designated_by_game: dict[str, str] = {}
    designated_count: dict[str, int] = {}
    for game_id, team_id, designated_home, neutral_site in rows:
        gid = str(game_id)
        if neutral_site is not True and neutral_site is not False:
            raise ValueError(
                f"game-context {gid}: neutral_site must be boolean, got {neutral_site!r}"
            )
        if designated_home is not True and designated_home is not False:
            raise ValueError(
                f"game-context {gid}: designated_home must be boolean, got {designated_home!r}"
            )
        if gid in neutral_by_game and neutral_by_game[gid] != neutral_site:
            raise ValueError(f"game-context {gid}: inconsistent neutral_site across rows")
        neutral_by_game[gid] = bool(neutral_site)
        if designated_home:
            designated_by_game[gid] = _normalize_team_id(team_id)
            designated_count[gid] = designated_count.get(gid, 0) + 1
    for gid, count in designated_count.items():
        if count != 1:
            raise ValueError(f"game-context {gid}: {count} designated-home rows, expected 1")
    missing = sorted(set(neutral_by_game) - set(designated_count))
    if missing:
        raise ValueError(f"game-context {missing[0]}: no designated-home row")
    return neutral_by_game, designated_by_game


def _load_game_context(data_root: Path) -> _GameContext:
    """Load neutral/designated-home maps from the pin-verified v3 release.

    Verification mirrors the repo's (``bil.evaluation.m12_environment``): the
    release manifest file must hash to ``GAME_CONTEXT_LEDGER_MANIFEST_SHA256``
    and ``game_context.parquet`` must hash to the manifest's ``output_sha256``.
    """
    root = data_root / "processed" / GAME_CONTEXT_RELEASE_NAME
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"game-context release manifest missing at {manifest_path}")
    manifest_sha = _sha256_file(manifest_path)
    if manifest_sha != GAME_CONTEXT_LEDGER_MANIFEST_SHA256:
        raise ValueError(f"game-context ledger manifest drift: {manifest_sha}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    output_sha = manifest.get("output_sha256")
    if not isinstance(output_sha, str) or not output_sha:
        raise ValueError("game-context manifest missing output_sha256")
    parquet_path = root / "game_context.parquet"
    _verify_file(parquet_path, output_sha, what="game-context-v3 game_context.parquet")

    import duckdb

    from bil.models.lebron.luck import _quote

    con = duckdb.connect()
    con.execute("SET threads = 2")
    try:
        rows = con.execute(
            "SELECT game_id, team_id, designated_home, neutral_site "
            f"FROM read_parquet({_quote(str(parquet_path))})"
        ).fetchall()
    finally:
        con.close()
    neutral_by_game, designated_by_game = _parse_game_context_rows(rows)
    return _GameContext(
        neutral_by_game=neutral_by_game,
        designated_home_by_game=designated_by_game,
        manifest_sha256=manifest_sha,
        output_sha256=output_sha,
    )


def _luck_seed_empty(
    prior_shooter: Mapping[tuple[str, str], tuple[int, int]],
    prior_league: Mapping[str, float | None],
    prior_max_day: Any,
) -> bool:
    """True when the luck chain starts with no prior-season pools at all."""
    return (
        prior_max_day is None
        and not prior_shooter
        and all(rate is None for rate in prior_league.values())
    )


# --- additive context query over the pinned ledgers --------------------------


@dataclass
class _ContextRows:
    game_id: list[str]
    stream_revision: NDArray[np.int64]
    possession_seq: NDArray[np.int64]
    period: NDArray[np.int64]
    home_before: NDArray[np.float64]
    away_before: NDArray[np.float64]
    designated_home: NDArray[np.bool_]
    neutral: NDArray[np.bool_]
    neutral_unknown: NDArray[np.bool_]
    elapsed_before_ms: NDArray[np.float64]
    has_prior_event: NDArray[np.bool_]
    n_games: int
    n_games_covered: int
    n_neutral_games: int


def _verify_split_manifest(split_dir: Path, source: SeasonSource) -> str:
    """Mirror ``_load_season``'s split pin/hash verification; return manifest SHA-256."""
    manifest_path = split_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"{source.label}: split manifest missing at {manifest_path}")
    manifest_sha = _sha256_file(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("pilot_manifest_sha256") != source.pilot_manifest_sha256:
        raise ValueError(f"{source.label}: split pilot lineage differs from the season source")
    if manifest.get("row_manifest_sha256") != source.row_manifest_sha256:
        raise ValueError(f"{source.label}: split row lineage differs from the season source")
    outputs = manifest.get("output_sha256")
    if not isinstance(outputs, dict) or not set(SPLIT_TABLES).issubset(outputs):
        raise ValueError(f"{source.label}: split manifest missing required output hashes")
    for name, digest in sorted(outputs.items()):
        _verify_file(split_dir / f"{name}.parquet", str(digest), what=f"{source.label} {name}")
    return manifest_sha


def _load_context_rows(
    data_root: Path,
    split_root: Path,
    source: SeasonSource,
    game_context: _GameContext,
) -> _ContextRows:
    """Pre-possession score/clock per split possession, from the pinned ledgers.

    Score/clock are cumulative event state strictly before the possession's
    first segment ``start_seq``; designated home/away come from the official
    game revision (the same join ``_load_season`` uses) and neutral coverage
    from the pinned game-context-v3 release, cross-checked against the pilot
    designated home. Fails closed on possessions whose segments disagree on
    period or offense team and on designated-home disagreement.
    """
    from bil.data.stint_split import canonical_views
    from bil.models.lebron.luck import _quote

    split_dir = split_root / source.label
    _verify_split_manifest(split_dir, source)
    import duckdb

    con = duckdb.connect()
    con.execute("SET threads = 2")
    con.execute("SET memory_limit = '512MB'")
    try:
        canonical_views(con, data_root, source)  # verifies pilot+row pins/hashes
        con.execute(
            "CREATE VIEW split_possession_segment AS SELECT * FROM "
            f"read_parquet({_quote(str(split_dir / 'possession_segment.parquet'))})"
        )
        rows = con.execute(
            """
            WITH poss AS (
              SELECT game_id, stream_revision, possession_seq,
                     min(period) AS period, max(period) AS period_hi,
                     min(start_seq) AS start_seq,
                     min(offense_team_id) AS offense_team_id,
                     max(offense_team_id) AS offense_team_hi,
                     min(game_date) AS game_date
              FROM split_possession_segment
              GROUP BY game_id, stream_revision, possession_seq
            ), cum AS (
              SELECT game_id, stream_revision, seq, elapsed_ms,
                     sum(home_delta) OVER w AS home_points,
                     sum(away_delta) OVER w AS away_points
              FROM event
              WINDOW w AS (PARTITION BY game_id, stream_revision ORDER BY seq
                           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
            )
            SELECT p.game_id, p.stream_revision, p.possession_seq, p.period, p.period_hi,
                   p.offense_team_id, p.offense_team_hi,
                   g.home_team_id, g.away_team_id,
                   coalesce(c.home_points, 0) AS home_before,
                   coalesce(c.away_points, 0) AS away_before,
                   coalesce(c.elapsed_ms, 0) AS elapsed_before_ms,
                   c.seq AS prior_seq
            FROM poss p
            JOIN game_stream gs
              ON (p.game_id, p.stream_revision) = (gs.game_id, gs.revision)
            JOIN game g
              ON (gs.game_id, gs.official_game_revision) = (g.game_id, g.revision)
            ASOF LEFT JOIN cum c
              ON c.game_id = p.game_id AND c.stream_revision = p.stream_revision
             AND p.start_seq > c.seq
            ORDER BY p.game_date, p.game_id, p.possession_seq
            """
        ).fetchall()
    finally:
        con.close()

    game_id: list[str] = []
    stream_revision: list[int] = []
    possession_seq: list[int] = []
    period: list[int] = []
    home_before: list[float] = []
    away_before: list[float] = []
    designated_home: list[bool] = []
    neutral: list[bool] = []
    neutral_unknown: list[bool] = []
    elapsed_before: list[float] = []
    has_prior: list[bool] = []
    pilot_home_by_game: dict[str, str] = {}
    for row in rows:
        (
            gid,
            rev,
            seq,
            per,
            per_hi,
            offense_team,
            offense_hi,
            home_team,
            away_team,
            home_pts,
            away_pts,
            elapsed_ms,
            prior_seq,
        ) = row
        if per != per_hi or str(offense_team) != str(offense_hi):
            raise ValueError(
                f"{source.label}: segments disagree on period/offense for "
                f"possession ({gid}, {rev}, {seq})"
            )
        if str(offense_team) not in (str(home_team), str(away_team)):
            raise ValueError(
                f"{source.label}: offense team {offense_team} is neither home nor away "
                f"for game {gid}"
            )
        gid_str = str(gid)
        pilot_home_by_game.setdefault(gid_str, _normalize_team_id(home_team))
        covered = gid_str in game_context.neutral_by_game
        game_id.append(gid_str)
        stream_revision.append(int(rev))
        possession_seq.append(int(seq))
        period.append(int(per))
        home_before.append(float(home_pts))
        away_before.append(float(away_pts))
        designated_home.append(str(offense_team) == str(home_team))
        neutral.append(bool(game_context.neutral_by_game.get(gid_str, False)))
        neutral_unknown.append(not covered)
        elapsed_before.append(float(elapsed_ms))
        has_prior.append(prior_seq is not None)
    disagreements = sorted(
        gid
        for gid, pilot_home in pilot_home_by_game.items()
        if gid in game_context.designated_home_by_game
        and game_context.designated_home_by_game[gid] != pilot_home
    )
    if disagreements:
        raise ValueError(
            f"{source.label}: game-context designated home disagrees with pilot "
            f"home for {len(disagreements)} games (first: {disagreements[0]})"
        )
    covered_games = {g for g in pilot_home_by_game if g in game_context.neutral_by_game}
    neutral_games = {g for g in covered_games if game_context.neutral_by_game[g]}
    return _ContextRows(
        game_id=game_id,
        stream_revision=np.asarray(stream_revision, dtype=np.int64),
        possession_seq=np.asarray(possession_seq, dtype=np.int64),
        period=np.asarray(period, dtype=np.int64),
        home_before=np.asarray(home_before, dtype=np.float64),
        away_before=np.asarray(away_before, dtype=np.float64),
        designated_home=np.asarray(designated_home, dtype=bool),
        neutral=np.asarray(neutral, dtype=bool),
        neutral_unknown=np.asarray(neutral_unknown, dtype=bool),
        elapsed_before_ms=np.asarray(elapsed_before, dtype=np.float64),
        has_prior_event=np.asarray(has_prior, dtype=bool),
        n_games=len(pilot_home_by_game),
        n_games_covered=len(covered_games),
        n_neutral_games=len(neutral_games),
    )


# --- per-season blocks -------------------------------------------------------


@dataclass
class _SeasonBlock:
    year: int
    label: str
    stratum: str
    known_ord: NDArray[np.int64]
    game_code: NDArray[np.int64]
    regular: NDArray[np.bool_]
    y_pp100: NDArray[np.float64]
    offense_team: NDArray[Any]
    defense_team: NDArray[Any]
    stable: NDArray[np.bool_]
    possession_seq: NDArray[np.int64]
    stream_revision: NDArray[np.int64]
    game_id: NDArray[Any]
    context: NDArray[np.float64]
    offense_home_designated: NDArray[np.float64]
    neutral_unknown: NDArray[np.bool_]
    y_luck_pp100: NDArray[np.float64] | None
    seg_possession: NDArray[np.int64]
    seg_share: NDArray[np.float64]
    seg_offense: NDArray[np.int64]
    seg_defense: NDArray[np.int64]
    audit: dict[str, Any] = field(default_factory=dict)
    inputs: dict[str, Any] = field(default_factory=dict)

    @property
    def n(self) -> int:
        return int(len(self.known_ord))


def _block_from_loaded(
    *,
    reg: SeasonRegistration,
    split_root: Path,
    season_data: Any,
    data_root: Path,
    prior_shooter: Mapping[tuple[str, str], tuple[int, int]],
    prior_league: Mapping[str, float | None],
    stable_prior_shooter: Mapping[tuple[str, str], tuple[int, int]],
    stable_prior_league: Mapping[str, float | None],
    prior_max_day: Any,
    prior_label: str | None,
    with_luck: bool,
    started: float,
    game_context: _GameContext,
) -> _SeasonBlock:
    meta: list[dict[str, Any]] = season_data.audit["_poss_meta"]
    n = len(meta)
    luck_info: dict[str, Any] | None = None
    y_luck: NDArray[np.float64] | None = None
    if with_luck:
        target_min = min(m["known_day"] for m in meta) if meta else None
        if target_min is not None:
            check_season_boundary(
                prior_max_day,
                target_min,
                prior_label=prior_label or "",
                target_label=season_data.label,
            )
        info, targets = _season_targets(
            season_data,
            prior_shooter_counts=dict(prior_shooter),
            prior_league_rates=dict(prior_league),
            stable_prior_shooter_counts=dict(stable_prior_shooter),
            stable_prior_league_rates=dict(stable_prior_league),
            config=LuckConfig(),
        )
        luck_info = info
        control = np.asarray([float(m["control_points"]) for m in meta], dtype=np.float64)
        if not np.array_equal(np.asarray(targets["raw"], dtype=np.float64), control):
            raise ValueError(f"{reg.label}: luck raw targets misaligned with control points")
        ft3p = np.asarray(targets["ft3p"], dtype=np.float64)
        if len(ft3p) != n:
            raise ValueError(f"{reg.label}: luck targets misaligned with possessions")
        y_luck = ft3p * 100.0

    rows = _load_context_rows(data_root, split_root, reg.source, game_context)
    if len(rows.game_id) != n:
        raise ValueError(
            f"{reg.label}: context possessions ({len(rows.game_id)}) != panel possessions ({n})"
        )
    index_of = {
        (gid, int(rev), int(seq)): i
        for i, (gid, rev, seq) in enumerate(
            zip(rows.game_id, rows.stream_revision, rows.possession_seq, strict=True)
        )
    }
    if len(index_of) != len(rows.game_id):
        raise ValueError(f"{reg.label}: duplicate context possession keys")
    try:
        order = np.asarray(
            [
                index_of[(str(m["game_id"]), int(m["stream_revision"]), int(m["possession_seq"]))]
                for m in meta
            ],
            dtype=np.int64,
        )
    except KeyError as exc:
        raise ValueError(f"{reg.label}: context query missing panel possession {exc}") from exc

    context, _remaining = build_context_columns(
        period=rows.period[order],
        home_before=rows.home_before[order],
        away_before=rows.away_before[order],
        offense_home=rows.designated_home[order],
        neutral=rows.neutral[order],
        elapsed_before_ms=rows.elapsed_before_ms[order],
    )
    offense_home_designated = np.where(rows.designated_home[order], 1.0, -1.0).astype(np.float64)
    neutral_unknown = rows.neutral_unknown[order]

    y_pp100 = np.asarray([float(m["control_points"]) for m in meta], dtype=np.float64) * 100.0
    regular = np.asarray([m["season_type"] == "regular" for m in meta], dtype=bool)
    stable = np.asarray([bool(m["stable"]) for m in meta], dtype=bool)
    audit: dict[str, Any] = {
        "label": reg.label,
        "year": reg.year,
        "stratum": reg.stratum,
        "split_root": str(split_root),
        "split_manifest_sha256": str(season_data.manifest_sha256),
        "possessions": n,
        "regular_possessions": int(regular.sum()),
        "stable_possessions": int(stable.sum()),
        "segments": int(len(np.asarray(season_data.seg_possession))),
        "control_points_total": int(y_pp100.sum() // 100),
        "context": {
            "columns": list(CONTEXT_COLUMNS),
            "coverage": float(n) / float(n) if n else 0.0,
            "possessions_without_prior_event": int(np.count_nonzero(~rows.has_prior_event[order])),
            "neutral_unknown_possessions": int(neutral_unknown.sum()),
            "neutral_flagged_possessions": int(rows.neutral[order].sum()),
            "games_in_season": int(rows.n_games),
            "games_covered_by_game_context_v3": int(rows.n_games_covered),
            "neutral_games_in_season": int(rows.n_neutral_games),
            "designated_home_disagreements": 0,
            "neutral_source": (
                "game-context-v3-release pin-verified; pilot designated home "
                "retained in offense_home_designated"
            ),
        },
        "with_luck": bool(with_luck),
        "luck_seed_empty": bool(
            with_luck and _luck_seed_empty(prior_shooter, prior_league, prior_max_day)
        ),
        "wall_seconds": float(time.perf_counter() - started),
    }
    if with_luck and y_luck is not None:
        audit["luck_raw_total_pp100"] = float(y_pp100.sum())
        audit["luck_total_pp100"] = float(y_luck.sum())
        audit["luck_minus_raw_total_pp100"] = float(y_luck.sum() - y_pp100.sum())
        audit["possessions_luck_adjusted"] = int(np.count_nonzero(np.abs(y_luck - y_pp100) > 1e-9))
        audit["luck_info"] = luck_info
    inputs = {
        "pilot_build": reg.source.pilot_build,
        "row_set": reg.source.row_set,
        "pilot_manifest_sha256": reg.source.pilot_manifest_sha256,
        "row_manifest_sha256": reg.source.row_manifest_sha256,
        "split_root_name": reg.split_root_name,
        "split_root": str(split_root),
        "split_manifest_sha256": str(season_data.manifest_sha256),
        "game_context_manifest_sha256": game_context.manifest_sha256,
        "game_context_output_sha256": game_context.output_sha256,
    }
    return _SeasonBlock(
        year=reg.year,
        label=reg.label,
        stratum=reg.stratum,
        known_ord=np.asarray([m["known_day"].toordinal() for m in meta], dtype=np.int64),
        game_code=np.asarray([int(m["game_id"]) for m in meta], dtype=np.int64),
        regular=regular,
        y_pp100=y_pp100,
        offense_team=np.asarray([str(m["offense_team"]) for m in meta], dtype=object),
        defense_team=np.asarray([str(m["defense_team"]) for m in meta], dtype=object),
        stable=stable,
        possession_seq=np.asarray([int(m["possession_seq"]) for m in meta], dtype=np.int64),
        stream_revision=np.asarray([int(m["stream_revision"]) for m in meta], dtype=np.int64),
        game_id=np.asarray([str(m["game_id"]) for m in meta], dtype=object),
        context=context,
        offense_home_designated=offense_home_designated,
        neutral_unknown=neutral_unknown,
        y_luck_pp100=y_luck,
        seg_possession=np.asarray(season_data.seg_possession, dtype=np.int64),
        seg_share=np.asarray(season_data.seg_share, dtype=np.float64),
        seg_offense=np.asarray(season_data.seg_offense, dtype=np.int64),
        seg_defense=np.asarray(season_data.seg_defense, dtype=np.int64),
        audit=audit,
        inputs=inputs,
    )


def _validate_seasons(seasons: Sequence[int]) -> list[int]:
    years = [int(y) for y in seasons]
    if not years:
        raise ValueError("seasons must be nonempty")
    if len(set(years)) != len(years):
        raise ValueError(f"duplicate seasons: {sorted(years)}")
    for year in years:
        season_registration(year)
    return years


def _iter_season_blocks(
    data_root: Path,
    seasons: Sequence[int],
    *,
    split_roots: SplitRoots = None,
    with_luck: bool = True,
) -> Iterator[_SeasonBlock]:
    requested = _validate_seasons(seasons)
    requested_set = set(requested)
    if with_luck:
        lo, hi = min(requested), max(requested)
        if lo in (PRIMARY_SEED_YEAR, BRONZE_SEED_YEAR):
            chain_start = lo  # seed season: empty prior pools
        else:
            chain_start = lo - 1
        chain = list(range(chain_start, hi + 1))
    else:
        chain = sorted(requested_set)

    game_context = _load_game_context(data_root)

    prior_shooter: dict[tuple[str, str], tuple[int, int]] = {}
    prior_league: dict[str, float | None] = {c: None for c in ("ft", "fg3", "fg2")}
    stable_prior_shooter: dict[tuple[str, str], tuple[int, int]] = {}
    stable_prior_league: dict[str, float | None] = {c: None for c in ("ft", "fg3", "fg2")}
    prior_max_day: Any = None
    prior_label: str | None = None

    for year in chain:
        reg = season_registration(year)
        split_root = _resolve_split_root(data_root, reg, split_roots)
        is_requested = year in requested_set
        started = time.perf_counter()
        season_data = _load_season(
            data_root, split_root, reg.source, store_possessions=is_requested, ft_evidence=None
        )
        if not is_requested:
            # Prior-only link in the luck chain: complete-season pools only.
            prior_shooter, prior_league = prior_pools(season_data.admitted)
            stable_prior_shooter, stable_prior_league = prior_pools(
                [r for r in season_data.admitted if r.on_stable]
            )
            prior_max_day = max((r.known_day for r in season_data.admitted), default=None)
            prior_label = reg.label
            continue
        block = _block_from_loaded(
            reg=reg,
            split_root=split_root,
            season_data=season_data,
            data_root=data_root,
            prior_shooter=prior_shooter,
            prior_league=prior_league,
            stable_prior_shooter=stable_prior_shooter,
            stable_prior_league=stable_prior_league,
            prior_max_day=prior_max_day,
            prior_label=prior_label,
            with_luck=with_luck,
            started=started,
            game_context=game_context,
        )
        yield block
        if with_luck:
            prior_shooter, prior_league = prior_pools(season_data.admitted)
            stable_prior_shooter, stable_prior_league = prior_pools(
                [r for r in season_data.admitted if r.on_stable]
            )
            prior_max_day = max((r.known_day for r in season_data.admitted), default=None)
            prior_label = reg.label


def _blocks_to_panel(blocks: Sequence[_SeasonBlock]) -> tuple[PanelV2, dict[str, Any]]:
    if not blocks:
        raise ValueError("no season blocks to assemble")
    all_players: set[int] = set()
    for block in blocks:
        all_players.update(int(p) for p in np.unique(block.seg_offense).tolist())
        all_players.update(int(p) for p in np.unique(block.seg_defense).tolist())
    has_luck = [b.y_luck_pp100 is not None for b in blocks]
    if any(has_luck) and not all(has_luck):
        raise ValueError("mixed luck availability across season blocks")
    with_luck = bool(has_luck and all(has_luck))

    season_parts: list[NDArray[np.int64]] = []
    known_parts: list[NDArray[np.int64]] = []
    game_parts: list[NDArray[np.int64]] = []
    regular_parts: list[NDArray[np.bool_]] = []
    y_parts: list[NDArray[np.float64]] = []
    off_parts: list[NDArray[Any]] = []
    def_parts: list[NDArray[Any]] = []
    stable_parts: list[NDArray[np.bool_]] = []
    seg_poss_parts: list[NDArray[np.int64]] = []
    seg_share_parts: list[NDArray[np.float64]] = []
    seg_off_parts: list[NDArray[np.int64]] = []
    seg_def_parts: list[NDArray[np.int64]] = []
    seq_parts: list[NDArray[np.int64]] = []
    rev_parts: list[NDArray[np.int64]] = []
    gid_parts: list[NDArray[Any]] = []
    stratum_parts: list[NDArray[np.int64]] = []
    context_parts: list[NDArray[np.float64]] = []
    designated_parts: list[NDArray[np.float64]] = []
    neutral_parts: list[NDArray[np.bool_]] = []
    luck_parts: list[NDArray[np.float64]] = []
    offset = 0
    audits: dict[str, Any] = {}
    for block in blocks:
        season_parts.append(np.full(block.n, block.year, dtype=np.int64))
        known_parts.append(block.known_ord)
        game_parts.append(block.game_code)
        regular_parts.append(block.regular)
        y_parts.append(block.y_pp100)
        off_parts.append(np.asarray(block.offense_team, dtype=object))
        def_parts.append(np.asarray(block.defense_team, dtype=object))
        stable_parts.append(block.stable)
        seg_poss_parts.append(block.seg_possession + offset)
        seg_share_parts.append(block.seg_share)
        seg_off_parts.append(block.seg_offense)
        seg_def_parts.append(block.seg_defense)
        seq_parts.append(block.possession_seq)
        rev_parts.append(block.stream_revision)
        gid_parts.append(np.asarray(block.game_id, dtype=object))
        stratum_parts.append(np.full(block.n, STRATUM_CODES[block.stratum], dtype=np.int64))
        context_parts.append(block.context)
        designated_parts.append(block.offense_home_designated)
        neutral_parts.append(block.neutral_unknown)
        if with_luck:
            assert block.y_luck_pp100 is not None
            luck_parts.append(block.y_luck_pp100)
        audits[str(block.year)] = block.audit
        offset += block.n

    def _cat(parts: list[Any], empty: Any) -> Any:
        return np.concatenate(parts) if parts else empty

    base = build_panel(
        player_ids=tuple(sorted(all_players)),
        season=_cat(season_parts, np.array([], dtype=np.int64)),
        known_ord=_cat(known_parts, np.array([], dtype=np.int64)),
        game_code=_cat(game_parts, np.array([], dtype=np.int64)),
        regular=_cat(regular_parts, np.array([], dtype=bool)),
        y_pp100=_cat(y_parts, np.array([], dtype=np.float64)),
        offense_team=_cat(off_parts, []),
        defense_team=_cat(def_parts, []),
        stable=_cat(stable_parts, np.array([], dtype=bool)),
        seg_possession=_cat(seg_poss_parts, np.array([], dtype=np.int64)),
        seg_share=_cat(seg_share_parts, np.array([], dtype=float)),
        seg_offense=_cat(seg_off_parts, np.zeros((0, 5), dtype=np.int64)),
        seg_defense=_cat(seg_def_parts, np.zeros((0, 5), dtype=np.int64)),
    )
    panel = PanelV2(
        base=base,
        possession_seq=_cat(seq_parts, np.array([], dtype=np.int64)),
        stream_revision=_cat(rev_parts, np.array([], dtype=np.int64)),
        game_id=_cat(gid_parts, []),
        stratum_code=_cat(stratum_parts, np.array([], dtype=np.int64)),
        context=np.vstack(context_parts) if context_parts else np.zeros((0, 8)),
        offense_home_designated=_cat(designated_parts, np.array([], dtype=np.float64)),
        neutral_unknown=_cat(neutral_parts, np.array([], dtype=bool)),
        y_luck_pp100=np.concatenate(luck_parts) if with_luck and luck_parts else None,
    )
    return panel, audits


def load_panel_v2(
    data_root: Path | str,
    seasons: Sequence[int],
    *,
    split_roots: SplitRoots = None,
    with_luck: bool = True,
) -> tuple[PanelV2, dict[str, Any]]:
    """Load possessions for ``seasons`` (any subset of 1996-2025) as PanelV2.

    ``data_root`` is the ``data`` directory holding ``processed/`` (the v1
    convention). ``split_roots`` optionally overrides the default per-cohort
    split roots: a single path for every season, or a ``{year: path}`` map.
    Panel rows follow the requested season order; audits are keyed by year.
    """
    blocks_by_year = {
        b.year: b
        for b in _iter_season_blocks(
            Path(data_root), seasons, split_roots=split_roots, with_luck=with_luck
        )
    }
    ordered = [blocks_by_year[int(y)] for y in seasons]
    return _blocks_to_panel(ordered)


# --- context validation against xpm-possessions-v3 ---------------------------


def compare_context_to_xpm(
    panel: PanelV2,
    *,
    xpm_game_id: Sequence[Any],
    xpm_stream_revision: NDArray[np.int64],
    xpm_possession_seq: NDArray[np.int64],
    xpm_context: NDArray[np.float64],
) -> dict[str, Any]:
    """Exact-match panel context vs xpm-possessions rows on the full key triple.

    Fails closed (``ValueError`` carrying the per-column mismatch counts) on
    any mismatch in the 8 canonical columns over overlapping possessions.
    Returns the coverage/mismatch audit when every overlap matches exactly.
    Note xpm codes ``offense_home`` from the designated home (+/-1) even for
    neutral games, while the panel codes 0 there: exact validation therefore
    compares a copy whose first column is ``offense_home_designated`` (other
    columns from ``panel.context``), and reports the neutral recodes over the
    overlap separately as ``neutral_recode_overlap``.
    """
    xpm_context = np.asarray(xpm_context, dtype=np.float64)
    m = len(xpm_possession_seq)
    if xpm_context.shape != (m, 8) or len(xpm_stream_revision) != m or len(xpm_game_id) != m:
        raise ValueError("xpm context arrays misaligned")
    panel_index = {
        (str(g), int(r), int(s)): i
        for i, (g, r, s) in enumerate(
            zip(panel.game_id, panel.stream_revision, panel.possession_seq, strict=True)
        )
    }
    if len(panel_index) != panel.n_possessions:
        raise ValueError("duplicate possession keys in panel")
    seen: set[tuple[str, int, int]] = set()
    panel_rows: list[int] = []
    xpm_rows: list[int] = []
    for j, (g, r, s) in enumerate(
        zip(xpm_game_id, xpm_stream_revision, xpm_possession_seq, strict=True)
    ):
        key = (str(g), int(r), int(s))
        if key in seen:
            raise ValueError(f"duplicate xpm possession key {key}")
        seen.add(key)
        i = panel_index.get(key)
        if i is not None:
            panel_rows.append(i)
            xpm_rows.append(j)
    mismatch_by_column = {CONTEXT_COLUMNS[c]: 0 for c in range(8)}
    neutral_recode_overlap = 0
    if panel_rows:
        panel_idx = np.asarray(panel_rows, dtype=np.int64)
        compared = np.array(panel.context[panel_idx], dtype=np.float64, copy=True)
        compared[:, 0] = np.asarray(panel.offense_home_designated, dtype=np.float64)[panel_idx]
        diff = compared != xpm_context[np.asarray(xpm_rows)]
        for c, name in enumerate(CONTEXT_COLUMNS):
            mismatch_by_column[name] = int(np.count_nonzero(diff[:, c]))
        neutral_recode_overlap = int(
            np.count_nonzero(
                panel.context[panel_idx, 0]
                != np.asarray(panel.offense_home_designated, dtype=np.float64)[panel_idx]
            )
        )
    total = sum(mismatch_by_column.values())
    audit: dict[str, Any] = {
        "panel_possessions": panel.n_possessions,
        "xpm_rows": int(m),
        "overlap_possessions": len(panel_rows),
        "mismatch_by_column": mismatch_by_column,
        "mismatched_cells": int(total),
        "compared_offense_home_coding": "offense_home_designated",
        "neutral_recode_overlap": neutral_recode_overlap,
    }
    if total:
        raise ValueError(f"context mismatches vs xpm-possessions-v3: {audit}")
    return audit


# --- per-season caches -------------------------------------------------------


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _block_arrays(block: _SeasonBlock) -> dict[str, Any]:
    return {
        "year": np.asarray(block.year, dtype=np.int64),
        "label": np.asarray(block.label),
        "known_ord": np.asarray(block.known_ord, dtype=np.int64),
        "game_code": np.asarray(block.game_code, dtype=np.int64),
        "regular": np.asarray(block.regular, dtype=bool),
        "y_pp100": np.asarray(block.y_pp100, dtype=np.float64),
        "offense_team": np.asarray(block.offense_team, dtype=str),
        "defense_team": np.asarray(block.defense_team, dtype=str),
        "stable": np.asarray(block.stable, dtype=bool),
        "possession_seq": np.asarray(block.possession_seq, dtype=np.int64),
        "stream_revision": np.asarray(block.stream_revision, dtype=np.int64),
        "game_id": np.asarray(block.game_id, dtype=str),
        "stratum_code": np.asarray(STRATUM_CODES[block.stratum], dtype=np.int64),
        "context": np.asarray(block.context, dtype=np.float64),
        "offense_home_designated": np.asarray(block.offense_home_designated, dtype=np.float64),
        "neutral_unknown": np.asarray(block.neutral_unknown, dtype=bool),
        "y_luck_pp100": (
            np.asarray(block.y_luck_pp100, dtype=np.float64)
            if block.y_luck_pp100 is not None
            else np.array([], dtype=np.float64)
        ),
        "with_luck": np.asarray(block.y_luck_pp100 is not None),
        "seg_possession": np.asarray(block.seg_possession, dtype=np.int64),
        "seg_share": np.asarray(block.seg_share, dtype=np.float64),
        "seg_offense": np.asarray(block.seg_offense, dtype=np.int64),
        "seg_defense": np.asarray(block.seg_defense, dtype=np.int64),
    }


def _write_block(block: _SeasonBlock, cache_dir: Path) -> dict[str, Any]:
    filename = f"{block.label}.npz"
    destination = cache_dir / filename
    if destination.exists():
        raise FileExistsError(f"refusing to overwrite cache file {destination}")
    tmp = cache_dir / f".{filename}.tmp"
    with tmp.open("xb") as handle:
        np.savez(handle, **_block_arrays(block))
    tmp.rename(destination)
    return {
        "year": block.year,
        "label": block.label,
        "stratum": block.stratum,
        "file": filename,
        "sha256": _sha256(destination),
        "possessions": block.n,
        "regular_possessions": int(np.asarray(block.regular).sum()),
        "stable_possessions": int(np.asarray(block.stable).sum()),
        "with_luck": bool(block.y_luck_pp100 is not None),
        "inputs": dict(block.inputs),
        "audit": dict(block.audit),
    }


def _write_manifest(
    cache_dir: Path, entries: dict[int, dict[str, Any]], *, with_luck: bool
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "version": CACHE_VERSION,
        "panel_version": VERSION,
        "with_luck": bool(with_luck),
        "seasons": {str(year): entries[year] for year in sorted(entries)},
    }
    path = cache_dir / "manifest.json"
    with path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return manifest


def write_panel_caches(
    data_root: Path | str,
    seasons: Sequence[int],
    cache_dir: Path | str,
    *,
    split_roots: SplitRoots = None,
    with_luck: bool = True,
) -> dict[str, Any]:
    """Stream per-season npz caches + SHA-256 manifest for ``seasons``.

    Exclusive-create: refuses an existing manifest or per-season file. Blocks
    are written and discarded one season at a time (bounded memory); the luck
    chain is sequential exactly as in ``load_panel_v2``.
    """
    cache_dir = Path(cache_dir)
    if (cache_dir / "manifest.json").exists():
        raise FileExistsError(f"refusing to overwrite cache manifest in {cache_dir}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    entries: dict[int, dict[str, Any]] = {}
    for block in _iter_season_blocks(
        Path(data_root), seasons, split_roots=split_roots, with_luck=with_luck
    ):
        entries[block.year] = _write_block(block, cache_dir)
    return _write_manifest(cache_dir, entries, with_luck=with_luck)


def _panel_to_blocks(
    panel: PanelV2, input_manifest: Mapping[int, Mapping[str, Any]] | None
) -> list[_SeasonBlock]:
    base = panel.base
    blocks: list[_SeasonBlock] = []
    for year in sorted(int(y) for y in np.unique(base.season)):
        rows = np.flatnonzero(base.season == year)
        remap = np.full(len(base.season), -1, dtype=np.int64)
        remap[rows] = np.arange(len(rows))
        seg_mask = remap[base.seg_possession] >= 0
        inputs = dict((input_manifest or {}).get(year, {}))
        audit = {
            "label": season_label(year),
            "year": year,
            "stratum": panel.stratum_of(year),
            "possessions": int(len(rows)),
            "regular_possessions": int(base.regular[rows].sum()),
            "stable_possessions": int(base.stable[rows].sum()),
            "from_in_memory_panel": True,
        }
        blocks.append(
            _SeasonBlock(
                year=year,
                label=season_label(year),
                stratum=panel.stratum_of(year),
                known_ord=base.known_ord[rows],
                game_code=base.game_code[rows],
                regular=base.regular[rows],
                y_pp100=base.y_pp100[rows],
                offense_team=np.asarray(base.offense_team, dtype=object)[rows],
                defense_team=np.asarray(base.defense_team, dtype=object)[rows],
                stable=base.stable[rows],
                possession_seq=np.asarray(panel.possession_seq)[rows],
                stream_revision=np.asarray(panel.stream_revision)[rows],
                game_id=np.asarray(panel.game_id, dtype=object)[rows],
                context=np.asarray(panel.context)[rows],
                offense_home_designated=np.asarray(panel.offense_home_designated)[rows],
                neutral_unknown=np.asarray(panel.neutral_unknown)[rows],
                y_luck_pp100=(
                    np.asarray(panel.y_luck_pp100)[rows] if panel.y_luck_pp100 is not None else None
                ),
                seg_possession=remap[base.seg_possession[seg_mask]],
                seg_share=base.seg_share[seg_mask],
                seg_offense=base.seg_offense[seg_mask],
                seg_defense=base.seg_defense[seg_mask],
                audit=audit,
                inputs=inputs,
            )
        )
    return blocks


def save_panel_v2_cache(
    panel: PanelV2,
    cache_dir: Path | str,
    *,
    input_manifest: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Write per-season caches for an in-memory ``PanelV2`` (exclusive-create)."""
    cache_dir = Path(cache_dir)
    if (cache_dir / "manifest.json").exists():
        raise FileExistsError(f"refusing to overwrite cache manifest in {cache_dir}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    entries: dict[int, dict[str, Any]] = {}
    for block in _panel_to_blocks(panel, input_manifest):
        entries[block.year] = _write_block(block, cache_dir)
    return _write_manifest(cache_dir, entries, with_luck=panel.y_luck_pp100 is not None)


def _block_from_cache(
    cache_dir: Path, entry: Mapping[str, Any], *, verify_hashes: bool
) -> _SeasonBlock:
    filename = str(entry["file"])
    if Path(filename).name != filename:
        raise ValueError(f"cache manifest file entry is not a basename: {filename!r}")
    path = cache_dir / filename
    if verify_hashes:
        expected = str(entry["sha256"])
        actual = _sha256(path)
        if actual != expected:
            raise ValueError(f"{filename}: cache SHA-256 {actual} differs from manifest {expected}")
    with np.load(path, allow_pickle=False) as data:
        arrays = {key: data[key] for key in data.files}
    if "offense_home_designated" not in arrays:
        raise ValueError(
            f"{filename}: missing offense_home_designated (v1 cache format); "
            f"use {CACHE_VERSION} caches (see panel-cache-v2)"
        )
    year = int(np.asarray(arrays["year"]))
    if year != int(entry["year"]):
        raise ValueError(f"{filename}: cached year {year} != manifest {entry['year']}")
    label = str(np.asarray(arrays["label"]))
    if label != str(entry["label"]):
        raise ValueError(f"{filename}: cached label {label} != manifest {entry['label']}")
    n = int(len(np.asarray(arrays["known_ord"])))
    if int(entry.get("possessions", n)) != n:
        raise ValueError(
            f"{filename}: cached possessions {n} != manifest {entry.get('possessions')}"
        )
    y_luck_arr = np.asarray(arrays["y_luck_pp100"], dtype=np.float64)
    has_luck = bool(np.asarray(arrays["with_luck"]))
    if has_luck != (len(y_luck_arr) == n):
        raise ValueError(f"{filename}: luck flag/array inconsistent")
    if "with_luck" in entry and bool(entry["with_luck"]) != has_luck:
        raise ValueError(f"{filename}: manifest luck flag differs from cache contents")
    stratum_code = int(np.asarray(arrays["stratum_code"]))
    code_to_name = {code: name for name, code in STRATUM_CODES.items()}
    if stratum_code not in code_to_name:
        raise ValueError(f"{filename}: unknown stratum code {stratum_code}")
    return _SeasonBlock(
        year=year,
        label=label,
        stratum=code_to_name[stratum_code],
        known_ord=np.asarray(arrays["known_ord"], dtype=np.int64),
        game_code=np.asarray(arrays["game_code"], dtype=np.int64),
        regular=np.asarray(arrays["regular"], dtype=bool),
        y_pp100=np.asarray(arrays["y_pp100"], dtype=np.float64),
        offense_team=np.asarray(arrays["offense_team"], dtype=object),
        defense_team=np.asarray(arrays["defense_team"], dtype=object),
        stable=np.asarray(arrays["stable"], dtype=bool),
        possession_seq=np.asarray(arrays["possession_seq"], dtype=np.int64),
        stream_revision=np.asarray(arrays["stream_revision"], dtype=np.int64),
        game_id=np.asarray(arrays["game_id"], dtype=object),
        context=np.asarray(arrays["context"], dtype=np.float64),
        offense_home_designated=np.asarray(arrays["offense_home_designated"], dtype=np.float64),
        neutral_unknown=np.asarray(arrays["neutral_unknown"], dtype=bool),
        y_luck_pp100=y_luck_arr if has_luck else None,
        seg_possession=np.asarray(arrays["seg_possession"], dtype=np.int64),
        seg_share=np.asarray(arrays["seg_share"], dtype=np.float64),
        seg_offense=np.asarray(arrays["seg_offense"], dtype=np.int64),
        seg_defense=np.asarray(arrays["seg_defense"], dtype=np.int64),
        audit=dict(entry.get("audit", {})),
        inputs=dict(entry.get("inputs", {})),
    )


def load_panel_v2_from_cache(
    cache_dir: Path | str,
    seasons: Sequence[int],
    *,
    verify_hashes: bool = True,
) -> tuple[PanelV2, dict[str, Any]]:
    """Reconstruct a ``PanelV2`` for ``seasons`` from per-season caches.

    Verifies every requested file's SHA-256 against ``manifest.json`` (unless
    ``verify_hashes=False``) and rebuilds the v1 base with ``build_panel`` over
    the union of the requested seasons' players. Panel rows follow the
    requested season order.
    """
    cache_dir = Path(cache_dir)
    manifest: dict[str, Any] = json.loads((cache_dir / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("version") != CACHE_VERSION:
        raise ValueError(
            f"cache manifest version {manifest.get('version')!r} != {CACHE_VERSION!r}; "
            "v1 caches predate the neutral-site recode — use panel-cache-v2 caches"
        )
    entries: Mapping[str, Any] = manifest.get("seasons", {})
    blocks: list[_SeasonBlock] = []
    for year in _validate_cache_seasons(seasons):
        entry = entries.get(str(year))
        if entry is None:
            raise ValueError(f"cache manifest in {cache_dir} has no season {year}")
        block = _block_from_cache(cache_dir, entry, verify_hashes=verify_hashes)
        block.audit = {
            **block.audit,
            "cache": {
                "file": str(entry["file"]),
                "sha256": str(entry["sha256"]),
                "hash_verified": bool(verify_hashes),
            },
        }
        blocks.append(block)
    return _blocks_to_panel(blocks)


def _validate_cache_seasons(seasons: Sequence[int]) -> list[int]:
    years = [int(y) for y in seasons]
    if not years:
        raise ValueError("seasons must be nonempty")
    if len(set(years)) != len(years):
        raise ValueError(f"duplicate seasons: {sorted(years)}")
    return years


load_cached_panel_v2 = load_panel_v2_from_cache
