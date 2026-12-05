"""Offensive role proxy for the LEBRON reference (#315, spec §3.3 and §4).

**Original/Experimental.** BBall Index roles use Synergy play types and tracked drives (S2), which
BIL does not have. This module builds a proxy from public shot detail, V3 play-by-play, box logs
and roster heights. It fits no BBall Index role label and no LEBRON value.

Inputs are regular-season and playoff games (shot detail has no play-in games). Box logs are
verified against ``BOX_PINS``; shot detail, V3 and roster files are hashed into the manifest.
Standardized features are clipped at ±``Z_CLIP``.

Features per player and window (sums over games, so both clocks share one definition):

- Shot location mix (shot detail ``SHOT_ZONE_BASIC``): restricted area, paint, mid-range,
  corner 3, above-the-break 3.
- Assisted share of made rim shots, of made threes, and the unassisted share of all makes (V3
  descriptions carry the assister).
- Shot action mix (shot detail ``ACTION_TYPE``): driving, pull-up, step-back, cutting, putback
  (putback, tip, follow-up), hook/post (hook, post), alley-oop, dunk. Pull-up and step-back
  labels are absent before 2007-08 and sparse until about 2010-11; cutting starts in 2015-16.
- Box: 3PA rate, FT rate, and minute-weighted AST%, USG%, OREB%.
- Roster height in inches, where the roster lists it.

**Dated parents.** The parent for season *s* is fit on the descriptive features of the ended
seasons *s*−3 to *s*−1 (players with ≥ 500 minutes). It holds the standardization, the
``lebron-classic`` cut points and the ``lebron-2026`` centroids. Refit centroids are matched to
the previous parent's labels by minimum-distance assignment, so archetype identity persists.
2004–05 has no ended season: its descriptive roles use a parent fit on 2004–05 itself (flagged
``in_sample_parent``), and as-of outputs start in 2005–06.

**lebron-classic** assigns one of the 12 S2 roles by threshold rules on parent-standardized
scores (see ``classic_roles``). The rules and cut-point quantiles are Original: S2 publishes
the role names and inputs, not the cut points.

**lebron-2026** fits k-means (k = 12) on the parent pool, then gives each player GMM membership
probabilities with those centroids fixed, a shared diagonal variance and the parent's cluster
shares.

**Clocks.** Descriptive: one row per player-season from that season's games. As-of: one row per
player-game, from that season's earlier games in (game date, game id) order; a player has one
game per date except where the source dates a resumed game to its original date. Below a 100-minute floor
the current-season features are ignored. Above it, membership is padded toward the player's
prior-season descriptive membership with weight m / (m + 500 minutes). A player with no prior
season is padded toward the parent's role shares. Later games never change an earlier row.

**Aligned build (#382, Experimental).** ``--aligned`` keeps every rule above except the as-of
prior membership. Instead of the prior season's descriptive membership, which was scored under
that season's parent, it re-scores the player's latest season within the parent window (*s*−3
to *s*−1) under parent *s*. A player who missed *s*−1 keeps a prior, and every blended membership
uses one centroid basis. It also writes ``rescored.parquet``: each parent window season scored
under parent *s*, which the aligned box prior pools. Parent *s* is fit on ended seasons only, so
the re-scoring remains strictly as-of. The default build is unchanged.

Usage:
    python -m bil.models.lebron.roles --out data/processed/lebron-roles-v3 \\
        --summary docs/research/lebron-roles-v1.json
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import tarfile
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy.optimize import linear_sum_assignment  # type: ignore[import-untyped]

from bil.models.lebron.luck import BOX_PINS, _quote, _sha256, _verify

CONTRACT = "lebron-roles-issue-315-v2"
ALIGNED_CONTRACT = "lebron-roles-issue-382-aligned-v1"
SEASONS = tuple(range(2004, 2026))
PARENT_WINDOW = 3
# Regular season and playoffs. Shot detail has no play-in (005) games, so box-only play-in rows
# would mix sources; they are left out of role inputs.
ROLE_GAME_PREFIXES = ("002", "004")
# Standardized features are clipped here, so a few extreme players cannot form an archetype.
Z_CLIP = 4.0
QUALIFIED_MINUTES = 500.0
ASOF_FLOOR_MINUTES = 100.0
PAD_MINUTES = 500.0
K = 12
KMEANS_RESTARTS = 20
KMEANS_SEED = 315
ROSTERS = Path("player-identity-2026-11-29/sportsdataverse-rosters")

FloatArray = NDArray[np.float64]

ROLES = (
    "Primary Ball Handler",
    "Secondary Ball Handler",
    "Shot Creator",
    "Slasher",
    "Athletic Finisher",
    "Off Screen Shooter",
    "Movement Shooter",
    "Stationary Shooter",
    "Versatile Big",
    "Post Scorer",
    "Stretch Big",
    "Roll & Cut Big",
)
FEATURES = (
    "rim_share",
    "paint_share",
    "mid_share",
    "corner3_share",
    "ab3_share",
    "ast_rim_share",
    "ast3_share",
    "unassisted_share",
    "drive_share",
    "pullup_share",
    "stepback_share",
    "cut_share",
    "putback_share",
    "post_share",
    "alleyoop_share",
    "dunk_share",
    "fg3a_rate",
    "ft_rate",
    "ast_pct",
    "usg_pct",
    "oreb_pct",
    "height_in",
)
SUM_COLUMNS = (
    "minutes",
    "fga",
    "fg3a",
    "fta",
    "usg_min",
    "ast_min",
    "oreb_min",
    "shots",
    "rim",
    "paint",
    "mid",
    "corner3",
    "ab3",
    "made_rim",
    "ast_rim",
    "made3",
    "ast3",
    "made",
    "ast",
    "drive",
    "pullup",
    "stepback",
    "cut",
    "putback",
    "post",
    "alleyoop",
    "dunk",
)
# (feature, numerator, denominator); ``None`` numerator marks 1 − numerator/denominator.
RATIOS: tuple[tuple[str, str, str], ...] = (
    ("rim_share", "rim", "shots"),
    ("paint_share", "paint", "shots"),
    ("mid_share", "mid", "shots"),
    ("corner3_share", "corner3", "shots"),
    ("ab3_share", "ab3", "shots"),
    ("ast_rim_share", "ast_rim", "made_rim"),
    ("ast3_share", "ast3", "made3"),
    ("unassisted_share", "ast", "made"),
    ("drive_share", "drive", "shots"),
    ("pullup_share", "pullup", "shots"),
    ("stepback_share", "stepback", "shots"),
    ("cut_share", "cut", "shots"),
    ("putback_share", "putback", "shots"),
    ("post_share", "post", "shots"),
    ("alleyoop_share", "alleyoop", "shots"),
    ("dunk_share", "dunk", "shots"),
    ("fg3a_rate", "fg3a", "fga"),
    ("ft_rate", "fta", "fga"),
    ("ast_pct", "ast_min", "minutes"),
    ("usg_pct", "usg_min", "minutes"),
    ("oreb_pct", "oreb_min", "minutes"),
)


# --- Inputs -----------------------------------------------------------------------------------


def _label(year: int) -> str:
    return f"{year}-{(year + 1) % 100:02d}"


def _archive(raw: Path, year: int, stem: str) -> Path:
    """The season archive in the box snapshot's folder if present, else the first by name."""
    folder = raw / _label(year)
    preferred = folder / BOX_PINS[year][0] / f"{stem}.tar.xz"
    if preferred.exists():
        return preferred
    found = sorted(folder.glob(f"*/{stem}.tar.xz"))
    if not found:
        raise FileNotFoundError(f"no {stem}.tar.xz under {folder}")
    return found[0]


def _csv_rows(path: Path) -> Iterator[dict[str, str]]:
    with tarfile.open(path, "r:xz") as archive:
        members = [m for m in archive if m.isfile() and m.name.endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"expected one CSV in {path.name}")
        handle = archive.extractfile(members[0])
        if handle is None:
            raise ValueError(f"unreadable CSV in {path.name}")
        yield from csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8"))


def height_inches(text: str | None) -> float | None:
    """Roster height such as ``6-10`` in inches; ``None`` when absent or malformed."""
    if not text or "-" not in text:
        return None
    feet, _, inches = text.partition("-")
    if not (feet.isdigit() and inches.isdigit()):
        return None
    return 12.0 * int(feet) + int(inches)


@dataclass
class SeasonInputs:
    year: int
    digests: dict[str, str] = field(default_factory=dict)


def _load_rows(
    db: duckdb.DuckDBPyConnection,
    table: str,
    columns: Mapping[str, str],
    rows: Sequence[tuple[Any, ...]],
) -> None:
    """Bulk-load Python rows through a temporary CSV (much faster than ``executemany``)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{table}.csv"
        with path.open("w", newline="") as handle:
            csv.writer(handle).writerows(rows)
        spec = ", ".join(f"'{name}': '{kind}'" for name, kind in columns.items())
        db.execute(
            f"CREATE OR REPLACE TEMP TABLE {table} AS SELECT * FROM read_csv("
            f"{_quote(str(path))}, header = false, columns = {{{spec}}})"
        )


def load_player_games(db: duckdb.DuckDBPyConnection, raw: Path, year: int) -> SeasonInputs:
    """Create ``pg_<year>``: one row per player-game with summable role inputs."""
    inputs = SeasonInputs(year)
    shot_rows: list[tuple[Any, ...]] = []
    assisted: list[tuple[str, int, bool]] = []
    for po in ("", "po_"):
        shot_path = _archive(raw, year, f"shotdetail_{po}{year}")
        v3_path = _archive(raw, year, f"nbastatsv3_{po}{year}")
        for path in (shot_path, v3_path):
            inputs.digests[str(path.relative_to(raw))] = _sha256(path)
        for row in _csv_rows(shot_path):
            shot_rows.append(
                (
                    row["GAME_ID"].zfill(10),
                    int(row["GAME_EVENT_ID"]),
                    int(row["PLAYER_ID"]),
                    row["SHOT_ZONE_BASIC"],
                    row["ACTION_TYPE"].lower(),
                    row["SHOT_TYPE"].startswith("3"),
                    row["SHOT_MADE_FLAG"] == "1",
                )
            )
        for row in _csv_rows(v3_path):
            if row["isFieldGoal"] == "1" and row["shotResult"] == "Made":
                assisted.append(
                    (
                        row["gameId"].zfill(10),
                        int(row["actionNumber"]),
                        "AST)" in row["description"],
                    )
                )
    _load_rows(
        db,
        f"shot_{year}",
        {
            "game_id": "VARCHAR",
            "event_id": "INTEGER",
            "player_id": "BIGINT",
            "zone": "VARCHAR",
            "action": "VARCHAR",
            "three": "BOOLEAN",
            "made": "BOOLEAN",
        },
        shot_rows,
    )
    _load_rows(
        db,
        f"ast_{year}",
        {"game_id": "VARCHAR", "event_id": "INTEGER", "assisted": "BOOLEAN"},
        assisted,
    )
    box_snapshot, player_sha, _ = BOX_PINS[year]
    box = raw / _label(year) / box_snapshot / "player_game_logs.parquet"
    inputs.digests[str(box.relative_to(raw))] = _verify(box, player_sha)
    prefixes = "(" + ", ".join(_quote(p) for p in ROLE_GAME_PREFIXES) + ")"
    db.execute(
        f"""
        CREATE OR REPLACE TEMP TABLE pg_{year} AS
        WITH s AS (
          SELECT s.game_id, s.player_id,
            count(*) AS shots,
            count(*) FILTER (WHERE zone = 'Restricted Area') AS rim,
            count(*) FILTER (WHERE zone = 'In The Paint (Non-RA)') AS paint,
            count(*) FILTER (WHERE zone = 'Mid-Range') AS mid,
            count(*) FILTER (WHERE zone IN ('Left Corner 3', 'Right Corner 3')) AS corner3,
            count(*) FILTER (WHERE zone = 'Above the Break 3') AS ab3,
            count(*) FILTER (WHERE made AND zone = 'Restricted Area') AS made_rim,
            count(*) FILTER (WHERE made AND zone = 'Restricted Area' AND a.assisted) AS ast_rim,
            count(*) FILTER (WHERE made AND three) AS made3,
            count(*) FILTER (WHERE made AND three AND a.assisted) AS ast3,
            count(*) FILTER (WHERE made) AS made,
            count(*) FILTER (WHERE made AND a.assisted) AS ast,
            count(*) FILTER (WHERE action LIKE '%driving%') AS drive,
            count(*) FILTER (WHERE action LIKE '%pull%') AS pullup,
            count(*) FILTER (WHERE action LIKE '%step back%') AS stepback,
            count(*) FILTER (WHERE action LIKE '%cutting%') AS cut,
            count(*) FILTER (WHERE action LIKE '%putback%' OR action LIKE '%tip%'
                             OR action LIKE '%follow up%') AS putback,
            count(*) FILTER (WHERE action LIKE '%hook%' OR action LIKE '%post%') AS post,
            count(*) FILTER (WHERE action LIKE '%alley oop%') AS alleyoop,
            count(*) FILTER (WHERE action LIKE '%dunk%') AS dunk
          FROM shot_{year} s
          LEFT JOIN ast_{year} a ON a.game_id = s.game_id AND a.event_id = s.event_id
          GROUP BY ALL
        )
        SELECT b.player_id::BIGINT AS player_id, lpad(b.game_id::VARCHAR, 10, '0') AS game_id,
          b.game_date::DATE AS game_date, coalesce(b.min, 0)::DOUBLE AS minutes,
          coalesce(b.fga, 0)::DOUBLE AS fga, coalesce(b.fg3a, 0)::DOUBLE AS fg3a,
          coalesce(b.fta, 0)::DOUBLE AS fta,
          coalesce(b.usg_pct * b.min, 0)::DOUBLE AS usg_min,
          coalesce(b.ast_pct * b.min, 0)::DOUBLE AS ast_min,
          coalesce(b.oreb_pct * b.min, 0)::DOUBLE AS oreb_min,
          {", ".join(f"coalesce(s.{c}, 0)::DOUBLE AS {c}" for c in SUM_COLUMNS[7:])}
        FROM read_parquet({_quote(str(box))}) b
        LEFT JOIN s ON s.game_id = lpad(b.game_id::VARCHAR, 10, '0')
          AND s.player_id = b.player_id::BIGINT
        WHERE substr(lpad(b.game_id::VARCHAR, 10, '0'), 1, 3) IN {prefixes}
          AND coalesce(b.min, 0) > 0
        """
    )
    unmatched = db.execute(
        f"SELECT count(*) FROM shot_{year} s ANTI JOIN pg_{year} p "
        "ON p.game_id = s.game_id AND p.player_id = s.player_id"
    ).fetchone()
    total = db.execute(f"SELECT count(*) FROM shot_{year}").fetchone()
    if unmatched is None or total is None or unmatched[0] > 0.001 * total[0]:
        raise ValueError(f"{_label(year)}: shots outside box player-games: {unmatched}/{total}")
    # Reverse direction: box field-goal attempts that shot detail does not carry.
    shots, fga = db.execute(f"SELECT sum(shots), sum(fga) FROM pg_{year}").fetchone() or (0, 0)
    if not fga or abs(shots - fga) > 0.001 * fga:
        raise ValueError(f"{_label(year)}: shot rows {shots} vs box FGA {fga}")
    return inputs


def load_heights(raw: Path, year: int) -> tuple[dict[int, float], str]:
    path = raw / ROSTERS / f"rosters_{year + 1}.parquet"
    with duckdb.connect() as db:
        rows = db.execute(
            f"SELECT DISTINCT player_id::BIGINT, height FROM read_parquet({_quote(str(path))})"
        ).fetchall()
    heights: dict[int, float] = {}
    for pid, text in rows:
        if (h := height_inches(text)) is not None:
            heights[int(pid)] = max(h, heights.get(int(pid), h))  # deterministic if listed twice
    return heights, _sha256(path)


# --- Features ---------------------------------------------------------------------------------


def features(sums: Mapping[str, FloatArray], height: FloatArray) -> FloatArray:
    """Feature matrix (rows × FEATURES) from summed inputs; NaN where a denominator is zero."""
    columns = []
    for name, numerator, denominator in RATIOS:
        top, bottom = sums[numerator], sums[denominator]
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(bottom > 0, top / np.where(bottom > 0, bottom, 1.0), np.nan)
        columns.append(1.0 - ratio if name == "unassisted_share" else ratio)
    columns.append(height)
    return np.column_stack(columns).astype(np.float64)


# --- Parents ----------------------------------------------------------------------------------


@dataclass
class Parent:
    """A dated parent: standardization, classic cut points and 2026 mixture components."""

    season: int
    fit_seasons: tuple[int, ...]
    mean: FloatArray
    sd: FloatArray
    cuts: dict[str, float]
    classic_shares: FloatArray
    centroids: FloatArray  # in this parent's standardized space
    variance: FloatArray
    weights: FloatArray
    raw_centroids: FloatArray  # centroids in raw feature units, for label matching

    def standardize(self, x: FloatArray) -> FloatArray:
        filled = np.where(np.isnan(x), self.mean, x)
        return np.clip((filled - self.mean) / self.sd, -Z_CLIP, Z_CLIP)

    def to_json(self) -> dict[str, Any]:
        return {
            "season": _label(self.season),
            "fit_seasons": [_label(s) for s in self.fit_seasons],
            "mean": dict(zip(FEATURES, _r(self.mean), strict=True)),
            "sd": dict(zip(FEATURES, _r(self.sd), strict=True)),
            "classic_cuts": {k: round(v, 6) for k, v in sorted(self.cuts.items())},
            "classic_shares": dict(zip(ROLES, _r(self.classic_shares), strict=True)),
            "archetype_weights": _r(self.weights),
            "archetype_centroids_raw": [
                dict(zip(FEATURES, _r(c), strict=True)) for c in self.raw_centroids
            ],
        }


def _r(values: FloatArray) -> list[float]:
    return [round(float(v), 6) for v in values]


def _z(z: FloatArray, name: str) -> FloatArray:
    return z[:, FEATURES.index(name)]


def _scores(z: FloatArray) -> dict[str, FloatArray]:
    """Composite scores in parent-standardized units (Original)."""
    return {
        "big": _z(z, "oreb_pct")
        + _z(z, "rim_share")
        + _z(z, "putback_share")
        + _z(z, "dunk_share")
        + _z(z, "height_in")
        - _z(z, "fg3a_rate")
        - _z(z, "ast_pct"),
        "slash": _z(z, "rim_share") + _z(z, "drive_share") + _z(z, "ft_rate"),
        "finish": _z(z, "dunk_share")
        + _z(z, "alleyoop_share")
        + _z(z, "cut_share")
        + _z(z, "rim_share"),
        "create": _z(z, "usg_pct") + _z(z, "unassisted_share"),
        "corner": _z(z, "corner3_share") - _z(z, "ab3_share"),
        "offdribble": _z(z, "pullup_share") + _z(z, "stepback_share"),
    }


# Cut points as quantiles of the parent's qualified pool (Original).
CUT_QUANTILES = {
    "big": ("all", "big", 0.70),
    "big_stretch": ("big", "fg3a_rate", 0.75),
    "big_stretch_floor": ("all", "fg3a_rate", 0.40),
    "big_post": ("big", "post_share", 0.70),
    "big_post_usg": ("big", "usg_pct", 0.50),
    "big_versatile": ("big", "ast_pct", 0.70),
    "gw_primary": ("gw", "ast_pct", 0.85),
    "gw_secondary": ("gw", "ast_pct", 0.65),
    "gw_creator": ("gw", "create", 0.70),
    "gw_slasher": ("gw", "slash", 0.70),
    "gw_finisher": ("gw", "finish", 0.75),
    "gw_shooter": ("gw", "fg3a_rate", 0.50),
    "gw_volume3": ("gw", "fg3a_rate", 0.75),
    "gw_stationary": ("gw", "corner", 0.60),
    "gw_stationary_usg": ("gw", "usg_pct", 0.50),
    "gw_movement": ("gw", "offdribble", 0.50),
}


def _value(z: FloatArray, scores: Mapping[str, FloatArray], name: str) -> FloatArray:
    return scores[name] if name in scores else _z(z, name)


def fit_cuts(z: FloatArray) -> dict[str, float]:
    scores = _scores(z)
    cuts = {"big": float(np.quantile(scores["big"], CUT_QUANTILES["big"][2]))}
    big = scores["big"] >= cuts["big"]
    pools = {"all": np.ones_like(big), "big": big, "gw": ~big}
    for name, (pool, column, q) in CUT_QUANTILES.items():
        if name == "big":
            continue
        mask = pools[pool]
        cuts[name] = float(np.quantile(_value(z, scores, column)[mask], q))
    return cuts


def classic_roles(z: FloatArray, cuts: Mapping[str, float]) -> NDArray[np.int64]:
    """Assign one of the 12 S2 roles by ordered threshold rules (Original)."""
    s = _scores(z)
    role = np.full(z.shape[0], -1, dtype=np.int64)

    def assign(mask: NDArray[np.bool_], name: str) -> None:
        role[(role < 0) & mask] = ROLES.index(name)

    big = s["big"] >= cuts["big"]
    fg3a_rate = _z(z, "fg3a_rate")
    # Playmaking bigs first, then bigs who shoot threes by league (not only big) standards.
    assign(big & (_z(z, "ast_pct") >= cuts["big_versatile"]), "Versatile Big")
    assign(
        big & (fg3a_rate >= cuts["big_stretch"]) & (fg3a_rate >= cuts["big_stretch_floor"]),
        "Stretch Big",
    )
    assign(
        big
        & (_z(z, "post_share") >= cuts["big_post"])
        & (_z(z, "usg_pct") >= cuts["big_post_usg"]),
        "Post Scorer",
    )
    assign(big, "Roll & Cut Big")
    assign(_z(z, "ast_pct") >= cuts["gw_primary"], "Primary Ball Handler")
    # High-usage self-creators before secondary handlers, so scorers who also pass stay scorers.
    assign(s["create"] >= cuts["gw_creator"], "Shot Creator")
    assign(_z(z, "ast_pct") >= cuts["gw_secondary"], "Secondary Ball Handler")
    shooter = fg3a_rate >= cuts["gw_shooter"]
    # Slashers and finishers are rim players: top-quartile three-point volume skips both.
    volume3 = fg3a_rate >= cuts["gw_volume3"]
    assign(~volume3 & (s["slash"] >= cuts["gw_slasher"]), "Slasher")
    assign(~volume3 & (s["finish"] >= cuts["gw_finisher"]), "Athletic Finisher")
    assign(
        shooter
        & (s["corner"] >= cuts["gw_stationary"])
        & (_z(z, "usg_pct") < cuts["gw_stationary_usg"]),
        "Stationary Shooter",
    )
    assign(shooter & (s["offdribble"] >= cuts["gw_movement"]), "Movement Shooter")
    assign(shooter, "Off Screen Shooter")
    # Remaining guards and wings: the family whose margin over its cut point is largest.
    margins = np.column_stack(
        [
            _z(z, "ast_pct") - cuts["gw_secondary"],
            s["create"] - cuts["gw_creator"],
            s["slash"] - cuts["gw_slasher"],
            s["finish"] - cuts["gw_finisher"],
            _z(z, "fg3a_rate") - cuts["gw_shooter"],
        ]
    )
    fallback = np.array(
        [
            ROLES.index(r)
            for r in (
                "Secondary Ball Handler",
                "Shot Creator",
                "Slasher",
                "Athletic Finisher",
                "Stationary Shooter",
            )
        ]
    )
    left = role < 0
    role[left] = fallback[np.argmax(margins[left], axis=1)]
    return role


def kmeans(x: FloatArray, k: int, seed: int, restarts: int) -> tuple[FloatArray, NDArray[np.int64]]:
    """Lloyd's k-means with k-means++ starts; the best of ``restarts`` by inertia."""
    rng = np.random.default_rng(seed)
    best: tuple[float, FloatArray, NDArray[np.int64]] | None = None
    for _ in range(restarts):
        centers = x[[int(rng.integers(len(x)))]]
        while len(centers) < k:
            d2 = np.min(((x[:, None, :] - centers[None]) ** 2).sum(-1), axis=1)
            centers = np.vstack([centers, x[int(rng.choice(len(x), p=d2 / d2.sum()))]])
        labels = np.zeros(len(x), dtype=np.int64)
        for _ in range(300):
            labels = np.argmin(((x[:, None, :] - centers[None]) ** 2).sum(-1), axis=1)
            updated = np.array(
                [x[labels == j].mean(0) if np.any(labels == j) else centers[j] for j in range(k)]
            )
            if np.allclose(updated, centers):
                break
            centers = updated
        inertia = float(((x - centers[labels]) ** 2).sum())
        if best is None or inertia < best[0]:
            best = (inertia, centers, labels)
    assert best is not None
    return best[1], best[2]


def _canonical_order(raw_centroids: FloatArray) -> NDArray[np.int64]:
    """First parent: order archetypes by 3PA rate, then AST%, so labels are deterministic."""
    keys = np.lexsort(
        (
            raw_centroids[:, FEATURES.index("ast_pct")],
            raw_centroids[:, FEATURES.index("fg3a_rate")],
        )
    )
    return np.asarray(keys, dtype=np.int64)


def parent_window(season: int, available: Sequence[int]) -> tuple[int, ...]:
    """Ended seasons a parent for ``season`` may use: up to the previous ``PARENT_WINDOW``.

    The first season has none, so it falls back to itself (flagged ``in_sample_parent``).
    """
    ended = tuple(y for y in range(season - PARENT_WINDOW, season) if y in available)
    return ended or (season,)


def fit_parent(
    season: int,
    fit_seasons: tuple[int, ...],
    x: FloatArray,
    minutes: FloatArray,
    previous: Parent | None,
) -> Parent:
    pool = x[minutes >= QUALIFIED_MINUTES]
    mean = np.nanmean(pool, axis=0)
    sd = np.nanstd(pool, axis=0)
    sd = np.where(sd > 1e-9, sd, 1.0)
    z = np.clip((np.where(np.isnan(pool), mean, pool) - mean) / sd, -Z_CLIP, Z_CLIP)
    cuts = fit_cuts(z)
    roles = classic_roles(z, cuts)
    shares = np.bincount(roles, minlength=K).astype(np.float64) / len(roles)
    centers, labels = kmeans(z, K, KMEANS_SEED + season, KMEANS_RESTARTS)
    raw_centers = centers * sd + mean
    if previous is None:
        order = _canonical_order(raw_centers)
    else:
        target = (previous.raw_centroids - mean) / sd
        cost = ((centers[:, None, :] - target[None]) ** 2).sum(-1)
        rows, cols = linear_sum_assignment(cost)
        order = np.empty(K, dtype=np.int64)
        order[cols] = rows  # new label j takes the centroid matched to previous label j
    centers, raw_centers = centers[order], raw_centers[order]
    relabel = np.empty(K, dtype=np.int64)
    relabel[order] = np.arange(K)
    labels = relabel[labels]
    variance = np.maximum(((z - centers[labels]) ** 2).mean(0), 1e-6)
    weights = np.bincount(labels, minlength=K).astype(np.float64) / len(labels)
    return Parent(
        season, fit_seasons, mean, sd, cuts, shares, centers, variance, weights, raw_centers
    )


def soft_membership(parent: Parent, x: FloatArray) -> FloatArray:
    """Fixed-centroid GMM posteriors with the parent's shared diagonal variance."""
    z = parent.standardize(x)
    log_density = -0.5 * (((z[:, None, :] - parent.centroids[None]) ** 2) / parent.variance).sum(-1)
    log_post = log_density + np.log(np.maximum(parent.weights, 1e-12))
    log_post -= log_post.max(axis=1, keepdims=True)
    post = np.exp(log_post)
    return np.asarray(post / post.sum(axis=1, keepdims=True), dtype=np.float64)


def classic_onehot(parent: Parent, x: FloatArray) -> FloatArray:
    roles = classic_roles(parent.standardize(x), parent.cuts)
    return np.eye(K, dtype=np.float64)[roles]


def rescore_window(
    parent: Parent, window: Sequence[tuple[int, FloatArray, NDArray[np.int64]]]
) -> tuple[list[dict[str, Any]], dict[int, tuple[FloatArray, FloatArray]]]:
    """#382: score each (season, features, ids) of a parent's window under that parent.

    Returns one frame per season, and each player's (classic, soft) membership from his latest
    season in the window (``window`` is in ascending season order)."""
    frames: list[dict[str, Any]] = []
    latest: dict[int, tuple[FloatArray, FloatArray]] = {}
    for prev, x, ids in window:
        classic, soft = classic_onehot(parent, x), soft_membership(parent, x)
        frames.append(
            {
                "parent_season": np.full(len(ids), parent.season, dtype=np.int64),
                "season_start_year": np.full(len(ids), prev, dtype=np.int64),
                "player_id": ids,
                **{f"c{k:02d}": classic[:, k] for k in range(K)},
                **{f"p{k:02d}": soft[:, k] for k in range(K)},
            }
        )
        for i, pid in enumerate(ids.tolist()):
            latest[pid] = (classic[i], soft[i])
    return frames, latest


def asof_sql(table: str) -> str:
    """Per player-game sums over the player's earlier games of the season (strictly before)."""
    sums = ", ".join(f"coalesce(sum({c}) OVER w, 0) AS {c}" for c in SUM_COLUMNS)
    return (
        f"SELECT player_id, game_id, game_date, {sums} FROM {table} "
        "WINDOW w AS (PARTITION BY player_id ORDER BY game_date, game_id "
        "ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) "
        "ORDER BY player_id, game_date, game_id"
    )


def current_weight(minutes: FloatArray) -> FloatArray:
    """Weight on current-season membership: 0 below the floor, else m / (m + pad)."""
    return np.where(minutes >= ASOF_FLOOR_MINUTES, minutes / (minutes + PAD_MINUTES), 0.0)


def pad_membership(current: FloatArray, prior: FloatArray, minutes: FloatArray) -> FloatArray:
    weight = current_weight(minutes)[:, None]
    return np.asarray(weight * current + (1 - weight) * prior, dtype=np.float64)


# --- Build ------------------------------------------------------------------------------------


_DUCK_TYPES = {"b": "BOOLEAN", "i": "BIGINT", "f": "DOUBLE", "U": "VARCHAR", "O": "VARCHAR"}


def _write_parquet(
    db: duckdb.DuckDBPyConnection,
    columns: Mapping[str, NDArray[Any]],
    path: Path,
    order: str,
    staging: Path,
) -> None:
    """Write numpy columns to Parquet through a typed CSV (no pandas or pyarrow needed)."""
    names = list(columns)
    types = {}
    for name in names:
        kind = columns[name].dtype.kind
        types[name] = "DATE" if kind == "M" else _DUCK_TYPES[kind]
    scratch = staging / (path.stem + ".csv")
    with scratch.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(names)
        cells = [
            columns[n].astype("datetime64[D]").astype(str) if types[n] == "DATE" else columns[n]
            for n in names
        ]
        for row in zip(*cells, strict=True):
            writer.writerow([repr(float(v)) if isinstance(v, np.floating) else v for v in row])
    spec = "{" + ", ".join(f"{_quote(n)}: {_quote(t)}" for n, t in types.items()) + "}"
    db.execute(
        f"COPY (SELECT * FROM read_csv({_quote(str(scratch))}, header = true, columns = {spec}) "
        f"ORDER BY {order}) TO {_quote(str(path))} (FORMAT parquet)"
    )
    scratch.unlink()


def _sums(db: duckdb.DuckDBPyConnection, sql: str) -> dict[str, NDArray[Any]]:
    return dict(db.execute(sql).fetchnumpy())


def run(data_root: Path, out: Path, aligned: bool = False) -> dict[str, Any]:
    """Build the roles. ``aligned`` is #382's Experimental re-scoring (see the module docstring)."""
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    raw = data_root / "raw"
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    db = duckdb.connect()
    digests: dict[str, str] = {}
    season_sums: dict[int, dict[str, NDArray[Any]]] = {}
    heights: dict[int, dict[int, float]] = {}
    for year in SEASONS:
        digests.update(load_player_games(db, raw, year).digests)
        heights[year], digest = load_heights(raw, year)
        digests[str(ROSTERS / f"rosters_{year + 1}.parquet")] = digest
        # Ordered sums: parallel float aggregation is otherwise not bit-reproducible.
        ordered = ", ".join(f"sum({c} ORDER BY game_date, game_id) AS {c}" for c in SUM_COLUMNS)
        season_sums[year] = _sums(
            db, f"SELECT player_id, {ordered} FROM pg_{year} GROUP BY player_id ORDER BY player_id"
        )

    def season_x(year: int) -> tuple[FloatArray, FloatArray, NDArray[np.int64]]:
        sums = season_sums[year]
        ids = np.asarray(sums["player_id"], dtype=np.int64)
        h = np.array([heights[year].get(int(i), np.nan) for i in ids])
        return features(sums, h), np.asarray(sums["minutes"], dtype=np.float64), ids

    parents: dict[int, Parent] = {}
    previous: Parent | None = None
    descriptive: list[dict[str, Any]] = []
    prior_classic: dict[int, dict[int, FloatArray]] = {}
    prior_soft: dict[int, dict[int, FloatArray]] = {}
    asof_frames: list[dict[str, Any]] = []
    rescored_frames: list[dict[str, Any]] = []
    for year in SEASONS:
        fit_years = parent_window(year, tuple(season_sums))
        stacked = [season_x(y) for y in fit_years]
        parent = fit_parent(
            year,
            fit_years,
            np.vstack([s[0] for s in stacked]),
            np.concatenate([s[1] for s in stacked]),
            previous,
        )
        parents[year], previous = parent, parent
        x, minutes, ids = season_x(year)
        classic = classic_onehot(parent, x)
        soft = soft_membership(parent, x)
        prior_classic[year] = dict(zip(ids.tolist(), classic, strict=True))
        prior_soft[year] = dict(zip(ids.tolist(), soft, strict=True))
        for i, pid in enumerate(ids.tolist()):
            descriptive.append(
                {
                    "season_start_year": year,
                    "player_id": pid,
                    "minutes": float(minutes[i]),
                    "in_sample_parent": fit_years == (year,),
                    "classic_role": ROLES[int(np.argmax(classic[i]))],
                    **{f"p{k:02d}": float(soft[i, k]) for k in range(K)},
                    **{f: float(x[i, j]) for j, f in enumerate(FEATURES)},
                }
            )
        # Aligned: the parent window's seasons re-scored under this parent; the latest wins.
        latest: dict[int, tuple[FloatArray, FloatArray]] = {}
        if aligned and fit_years != (year,):
            window = [(prev, *season_x(prev)[::2]) for prev in fit_years]
            frames, latest = rescore_window(parent, window)
            rescored_frames.extend(frames)
        if year == SEASONS[0]:
            continue
        cum = _sums(db, asof_sql(f"pg_{year}"))
        aids = np.asarray(cum["player_id"], dtype=np.int64)
        h = np.array([heights[year].get(int(i), np.nan) for i in aids])
        ax = features(cum, h)
        m = np.asarray(cum["minutes"], dtype=np.float64)
        weight = current_weight(m)
        if aligned:
            pc = np.array([latest.get(int(i), (parent.classic_shares,))[0] for i in aids])
            ps = np.array([latest[int(i)][1] if int(i) in latest else parent.weights for i in aids])
            has_prior = np.array([int(i) in latest for i in aids])
        else:
            pc = np.array(
                [prior_classic[year - 1].get(int(i), parent.classic_shares) for i in aids]
            )
            ps = np.array([prior_soft[year - 1].get(int(i), parent.weights) for i in aids])
            has_prior = np.array([int(i) in prior_classic[year - 1] for i in aids])
        classic_mix = pad_membership(classic_onehot(parent, ax), pc, m)
        soft_mix = pad_membership(soft_membership(parent, ax), ps, m)
        asof_frames.append(
            {
                "season_start_year": np.full(len(aids), year, dtype=np.int64),
                "player_id": aids,
                "game_id": np.asarray(cum["game_id"]),
                "game_date": np.asarray(cum["game_date"]),
                "minutes_before": m,
                "current_weight": weight,
                "has_prior_season": has_prior,
                "classic_role": np.array([ROLES[int(r)] for r in np.argmax(classic_mix, 1)]),
                **{f"c{k:02d}": classic_mix[:, k] for k in range(K)},
                **{f"p{k:02d}": soft_mix[:, k] for k in range(K)},
            }
        )
    descriptive_path = staging / "descriptive.parquet"
    desc_columns = {k: np.array([row[k] for row in descriptive]) for k in descriptive[0]}
    _write_parquet(db, desc_columns, descriptive_path, "season_start_year, player_id", staging)
    asof_columns = {k: np.concatenate([frame[k] for frame in asof_frames]) for k in asof_frames[0]}
    asof_path = staging / "asof.parquet"
    _write_parquet(
        db, asof_columns, asof_path, "season_start_year, player_id, game_date, game_id", staging
    )
    outputs = [descriptive_path, asof_path]
    if aligned:
        rescored_columns = {
            k: np.concatenate([frame[k] for frame in rescored_frames]) for k in rescored_frames[0]
        }
        rescored_path = staging / "rescored.parquet"
        _write_parquet(
            db,
            rescored_columns,
            rescored_path,
            "parent_season, season_start_year, player_id",
            staging,
        )
        outputs.append(rescored_path)
    parents_json = {_label(y): p.to_json() for y, p in parents.items()}
    (staging / "parents.json").write_text(json.dumps(parents_json, indent=2, sort_keys=True) + "\n")
    manifest: dict[str, Any] = {
        "contract": ALIGNED_CONTRACT if aligned else CONTRACT,
        "code_sha256": _sha256(Path(__file__)),
        "roles": list(ROLES),
        "features": list(FEATURES),
        "constants": {
            "parent_window": PARENT_WINDOW,
            "qualified_minutes": QUALIFIED_MINUTES,
            "asof_floor_minutes": ASOF_FLOOR_MINUTES,
            "pad_minutes": PAD_MINUTES,
            "z_clip": Z_CLIP,
            "game_prefixes": list(ROLE_GAME_PREFIXES),
            "k": K,
            "kmeans_restarts": KMEANS_RESTARTS,
            "kmeans_seed_base": KMEANS_SEED,
            "cut_quantiles": {k: list(v) for k, v in CUT_QUANTILES.items()},
        },
        "inputs_sha256": dict(sorted(digests.items())),
        "outputs_sha256": {p.name: _sha256(p) for p in (*outputs, staging / "parents.json")},
    }
    if aligned:
        manifest["constants"]["aligned_issue_382"] = True
    (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    staging.rename(out)
    return manifest


# --- Summary ----------------------------------------------------------------------------------

FACE_VALIDITY = {
    2544: "LeBron James",
    201939: "Stephen Curry",
    203999: "Nikola Jokic",
    203497: "Rudy Gobert",
    201599: "DeAndre Jordan",
    2594: "Kyle Korver",
    959: "Steve Nash",
    1717: "Dirk Nowitzki",
    2730: "Dwight Howard",
    201566: "Russell Westbrook",
    202691: "Klay Thompson",
    201142: "Kevin Durant",
    203507: "Giannis Antetokounmpo",
    1628983: "Shai Gilgeous-Alexander",
    977: "Kobe Bryant",
    406: "Shaquille O'Neal",
    2546: "Carmelo Anthony",
    1629029: "Luka Doncic",
}


def summarize(build: Path, raw: Path) -> dict[str, Any]:
    """Coverage, stability, box-rate separation and face-validity examples (aggregate only)."""
    manifest_bytes = (build / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    for name, digest in manifest["outputs_sha256"].items():
        _verify(build / name, digest)
    db = duckdb.connect()
    desc = f"read_parquet({_quote(str(build / 'descriptive.parquet'))})"
    asof = f"read_parquet({_quote(str(build / 'asof.parquet'))})"
    soft = " + ".join(f"a.p{k:02d} * b.p{k:02d}" for k in range(K))
    coverage = {}
    for year, players, qualified, minutes, in_sample in db.execute(
        f"SELECT season_start_year, count(*), count(*) FILTER (WHERE minutes >= {QUALIFIED_MINUTES}), "
        f"sum(minutes), bool_or(in_sample_parent) FROM {desc} GROUP BY 1 ORDER BY 1"
    ).fetchall():
        coverage[_label(year)] = {
            "players": players,
            "qualified_players": qualified,
            "minutes": round(minutes, 1),
            "in_sample_parent": in_sample,
        }
    stability = {}
    for year, n, same, overlap in db.execute(
        f"SELECT b.season_start_year, count(*), avg(CASE WHEN a.classic_role = b.classic_role "
        f"THEN 1 ELSE 0 END), avg({soft}) FROM {desc} a JOIN {desc} b "
        "ON b.player_id = a.player_id AND b.season_start_year = a.season_start_year + 1 "
        f"WHERE a.minutes >= {QUALIFIED_MINUTES} AND b.minutes >= {QUALIFIED_MINUTES} "
        "GROUP BY 1 ORDER BY 1"
    ).fetchall():
        stability[_label(year)] = {
            "pairs": n,
            "classic_same_role": round(same, 4),
            "archetype_probability_overlap": round(overlap, 4),
        }
    role_mix = {
        _label(year): {role: count for role, count in rows}
        for year, rows in _grouped(
            db.execute(
                f"SELECT season_start_year, classic_role, count(*) FROM {desc} "
                f"WHERE minutes >= {QUALIFIED_MINUTES} GROUP BY ALL ORDER BY ALL"
            ).fetchall()
        )
    }
    separation = _separation(db, desc, raw)
    examples = {}
    for pid, name in FACE_VALIDITY.items():
        rows = db.execute(
            "SELECT season_start_year, classic_role, minutes, "
            + ", ".join(f"p{k:02d}" for k in range(K))
            + f" FROM {desc} WHERE player_id = {pid} AND minutes >= {QUALIFIED_MINUTES} "
            "ORDER BY 1"
        ).fetchall()
        examples[name] = [
            {
                "season": _label(r[0]),
                "classic_role": r[1],
                "top_archetype": int(np.argmax(r[3:])),
                "top_probability": round(float(max(r[3:])), 3),
            }
            for r in rows
        ]
    asof_rows = db.execute(f"SELECT count(*), count(DISTINCT player_id) FROM {asof}").fetchone()
    return {
        "contract": manifest["contract"],
        "build_manifest_sha256": sha256(manifest_bytes).hexdigest(),
        "constants": manifest["constants"],
        "coverage": coverage,
        "asof_rows": asof_rows[0] if asof_rows else 0,
        "stability": stability,
        "classic_role_mix_qualified": role_mix,
        "box_rate_separation_r2": separation,
        "face_validity": examples,
        "parents": json.loads((build / "parents.json").read_text()),
    }


def _grouped(rows: Sequence[tuple[Any, ...]]) -> list[tuple[Any, list[tuple[Any, Any]]]]:
    out: dict[Any, list[tuple[Any, Any]]] = {}
    for key, a, b in rows:
        out.setdefault(key, []).append((a, b))
    return list(out.items())


SEPARATION_RATES = ("pts", "ast", "reb", "fg3a", "stl", "blk", "tov", "oreb")


def _separation(db: duckdb.DuckDBPyConnection, desc: str, raw: Path) -> dict[str, Any]:
    """Share of between-player variance in per-36 box rates explained by roles (qualified)."""
    result: dict[str, Any] = {}
    for year in SEASONS:
        snapshot, _, _ = BOX_PINS[year]
        box = raw / _label(year) / snapshot / "player_game_logs.parquet"
        prefixes = "(" + ", ".join(_quote(p) for p in ROLE_GAME_PREFIXES) + ")"
        rows = db.execute(
            f"""
            WITH b AS (
              SELECT player_id::BIGINT AS player_id, sum(min) AS m,
                {", ".join(f"36 * sum({c}) / sum(min) AS {c}" for c in SEPARATION_RATES)}
              FROM read_parquet({_quote(str(box))})
              WHERE substr(lpad(game_id::VARCHAR, 10, '0'), 1, 3) IN {prefixes}
              GROUP BY 1 HAVING sum(min) >= {QUALIFIED_MINUTES}
            )
            SELECT d.classic_role, {", ".join(f"d.p{k:02d}" for k in range(K))},
              {", ".join(f"b.{c}" for c in SEPARATION_RATES)}
            FROM b JOIN {desc} d ON d.player_id = b.player_id AND d.season_start_year = {year}
            """
        ).fetchall()
        roles = np.array([ROLES.index(r[0]) for r in rows])
        probs = np.array([r[1 : 1 + K] for r in rows], dtype=np.float64)
        y = np.array([r[1 + K :] for r in rows], dtype=np.float64)
        classic = np.eye(K)[roles]
        result[_label(year)] = {
            "players": len(rows),
            "classic": {c: _r2(classic, y[:, j]) for j, c in enumerate(SEPARATION_RATES)},
            "archetype_soft": {c: _r2(probs, y[:, j]) for j, c in enumerate(SEPARATION_RATES)},
        }
    return result


def _r2(design: FloatArray, y: FloatArray) -> float:
    """R² of y on group membership (a soft design gives membership-weighted group means)."""
    coef, *_ = np.linalg.lstsq(design, y, rcond=None)
    residual = y - design @ coef
    total = float(((y - y.mean()) ** 2).sum())
    return round(1.0 - float((residual**2).sum()) / total, 4) if total > 0 else math.nan


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, help="write the aggregate summary JSON here")
    parser.add_argument("--summary-only", action="store_true", help="summarize an existing build")
    parser.add_argument(
        "--aligned", action="store_true", help="#382 Experimental: re-score priors under parent s"
    )
    args = parser.parse_args()
    if not args.summary_only:
        run(args.data, args.out, args.aligned)
    if args.summary is not None:
        body = json.dumps(summarize(args.out, args.data / "raw"), indent=2, sort_keys=True)
        args.summary.write_text(body + "\n")


if __name__ == "__main__":
    main()
