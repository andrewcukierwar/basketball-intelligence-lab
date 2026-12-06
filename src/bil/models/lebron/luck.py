"""Luck-adjusted possession outcomes for the LEBRON reference (#314, spec §3.1 and §4).

For every canonical model row, adjusted points = points + Σ_FTA (p̂_FT − made) + 3·Σ_3PA (p̂_3P − made).
Two-point shots and offensive rebounds stay unadjusted (Inferred from S6's scope).

**Ownership.** An attempt adjusts the possession whose ``model_points`` would hold its points:

- A made attempt belongs to the possession ``score_allocation`` credits, which reproduces
  ``model_points`` exactly.
- A missed attempt belongs to the unique pilot possession whose event range contains it and whose
  offense is the shooter's team. On 2018–19 this rule matched the allocation for every allocated
  make. Ambiguous or uncovered misses are counted and left unadjusted.
- V3 team heaves (2025–26 silver: ``Heave``, a team field-goal attempt with no shooter) are not
  field goals in V3 or box 3PA, so they are not adjusted.
- Technical and flagrant free throws are never allocated to a possession (their points are outside
  ``model_points``), so they are not adjusted. And-one and clear-path free throws are ordinary
  possession free throws. End-of-period heaves stay in 3PA, as in published season 3P%.

**p̂** comes from pinned box-score logs (regular season, play-in and playoffs). They cover every
game, including games the warehouse did not accept, and the prior seasons needed for padding.

| Column | p̂ | Clock |
| --- | --- | --- |
| ``shooter_season`` | shooter's season FT% / 3P% | season-long (look-ahead) |
| ``team_season`` | defending team's season opponent FT% / 3P% | season-long (look-ahead) |
| ``shooter_padded_season`` | (made + X·league) / (att + X) | season-long (look-ahead) |
| ``shooter_asof`` | games before the date, padded with X toward the shooter's prior season | strict as-of |
| ``team_asof`` | games before the date, padded with X toward the team's prior season | strict as-of |
| ``shooter_padded_asof`` | games before the date, padded with X toward the prior-season league | strict as-of |
| ``shooter_modelrow_season`` | shooter's season FT% / 3P% over his model-row attempts (#392) | season-long (look-ahead) |
| ``shooter_modelrow_asof`` | as ``shooter_asof``, but this season's counts are the shooter's earlier model-row attempts (#392) | strict as-of |

**Model-row p̂ (#392, ``lebron-luck-v4``).** Box-log season rates include attempts in
possessions the model drops (``multiple_lineups``, period ends). Using them as p̂ shifts the
adjustment by a team-dependent −0.8 to −1.3 per 100 (#314, #382). The ``modelrow`` columns
count only the attempts this build owns on a model row. The prior season still comes from the
box logs. The other columns are unchanged from ``lebron-luck-v3``.

Prior-season rates are themselves padded with X toward the prior-season league rate, so a
player or team without a prior season starts at the league rate. X is S7's 24.11 FTA and
242.61 3PA. Variants: A ``goldstein-split`` uses ``shooter_*`` for the offense fit and ``team_*``
for the defense fit; B ``shooter-season`` uses ``shooter_*``; C ``shooter-padded`` uses
``shooter_padded_*``; N ``none`` is ``model_points``. LEBRON v2 (#392) uses
``shooter_modelrow_*`` in place of ``shooter_*`` for A and B.

Usage:
    python -m bil.models.lebron.luck --data data --out data/processed/lebron-luck-v4
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import tarfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

import duckdb

from bil.models.ei_2025_silver_replay import SILVER_2025_PIN
from bil.models.rapm.expanded_inputs import REGISTRATION_SHA256
from bil.models.rapm.multiseason import SEASON_PINS

CONTRACT = "lebron-luck-issue-392-v4"
REGISTRATION = Path("docs/research/expanded-rapm-cohort-v1.json")
COHORT = "conditional_16"
X_FT = 24.11
X_3P = 242.61
BOX_GAME_PREFIXES = ("002", "004", "005")  # regular season, playoffs, play-in
P_HAT = (
    "shooter_season",
    "team_season",
    "shooter_padded_season",
    "shooter_asof",
    "team_asof",
    "shooter_padded_asof",
    "shooter_modelrow_season",  # #392 (lebron-luck-v4): counts from model-row attempts
    "shooter_modelrow_asof",
)
ADJUSTED_CLASSES = ("fg3", "ft")
POINTS = {"fg2": 2, "fg3": 3, "ft": 1, "ft_technical": 1, "ft_flagrant": 1}

# Box-score log snapshots by season start year: (snapshot, player logs SHA-256, team logs SHA-256).
BOX_PINS: dict[int, tuple[str, str, str]] = {
    2003: (
        "batch4-v1",
        "7a460750008ca8f7be62634f43572ab9c8cf8101f2b24451827b4fb1da9652b0",
        "37317de5a137631fa2df1ef7276bcccb58d5e8b696d4bb75cefda28af7cb33fd",
    ),
    2004: (
        "issue-97-v1",
        "83662facc36fef3525acbc1b17096658d764a67a88aafb48947d044419d9db79",
        "542d70c7a535ed628e36c3ca40272ae70965f700d64f5983fd98c27909cc2123",
    ),
    2005: (
        "issue-97-v1",
        "315c603c625f5a2b6123a48ac32605442dc3ae2ad3c92266310f9c080a9eacad",
        "c460a8d6054c0d61096191693c3c86aabb9d30f3e010fb1e50d2c6d31aa856d1",
    ),
    2006: (
        "issue-97-v1",
        "bf594dbe485a0ee29e529199e46316ab85f96ce1644c638bd423262f43d43b4b",
        "2579eb3e0bf3ce0c7342ade5d50d001260925501b6cadbdcfed0020576b66c95",
    ),
    2007: (
        "issue-97-v1",
        "dc2f4393e6342f822649e37c06ecfd469c1e7df3369146d4ded4bc1e8b95b022",
        "dad17a19b2c97fa8935756568b48b9a46b7271a820efaf512502f4d2aaff6473",
    ),
    2008: (
        "issue-111-v1",
        "89b6f3175fd3949f47cc630ef92c5483911b17461bc5edf3f3e9a92c9dd27b3e",
        "f4369f6e16ab5302f7eb9ce8deea16dd2494b51332111ef0da9b75148b94f60a",
    ),
    2009: (
        "issue-111-v1",
        "2fa6eb61cf0c46a5f80e565cece0a240d3de31a50b1fcd1734a1743f22a3ade1",
        "22f95aaa23fa7a649c60913715d95b6bce7a69daab90c9df8886823586cec3fd",
    ),
    2010: (
        "issue-90-v1",
        "4bdfd03b37236c054a7282c2e9fa5685e8df4368abb69645657c39ede897416d",
        "14febf00675b74c53f3e7d76383fabfb5128409ad85a9e800b17c973d5186b45",
    ),
    2011: (
        "issue-111-v1",
        "e4e5effe3a2eaa16327b7f3bfd373c70934b52d4f477386f0b38cf5155d53734",
        "ca4099b5aa73b15eb71c57af2b33ea41151d2333517a42d81f09c18f9943c184",
    ),
    2012: (
        "issue-98-v1",
        "aac022ae62eb7413d84d5be2766834ac2b71b14207eec01d4e57226db98b5401",
        "281491dafbdde0b1f05e7ec889a7c23019da3598cddc61fec047fe1ec7e308a5",
    ),
    2013: (
        "issue-98-v1",
        "988bfdf665893ea87aa7d72af02373255ae9af1b414870bda799ba5d539b9673",
        "068d32966fde965a7efd33e318727106d17828e8537e88a164f305450880c1f4",
    ),
    2014: (
        "issue-98-v1",
        "8be6e39f9f7431015b81795c20aada4d475a3967f19ce70b05bf6015377ceb4d",
        "9c122bd1362c0911b5b47cd5992d97c74b6e8060b6a3a09641b0a085c6e70d8c",
    ),
    2015: (
        "issue-98-v1",
        "6875ef5245ee653fb0c8cd2257d09eba81d0645a564c5a57b0693d3be52b9c0a",
        "86e7afe4432057aa3775f03fa4af7bd24704b289172a364d5551e6e527d4e043",
    ),
    2016: (
        "issue-96-v1",
        "98a0ca9890ea831276059cadc837439372bd7b613c7d6b5a51ca6380554c8827",
        "5f437d5802e09e87dda9ce2fd5e73db189d061222cbc9d6e82625862b1d6e950",
    ),
    2017: (
        "issue-25-v1",
        "c85d95c9516468aba14d4afb7de9ba693754d3fb407a529a89ca0ee35af48611",
        "09ce5a1c9ba0db8c3dcd9a79df1dd070726fcb3f8a4a1951cef4b9df3568ee88",
    ),
    2018: (
        "issue-25-v1",
        "c47e47e027c63271cb5e52d85bb7b5855ab338bc176b71a0327f9870d3d0b844",
        "e8e744d71159206a88be82bec62eeeefe54bd8083b8871158af643d1c9c17076",
    ),
    2019: (
        "issue-25-v1",
        "33b2b4be41b9f26a3e249f572d936a341f2a2165e83461267b1a635e552e7200",
        "3bccb3f6d1381d64498172e81afb796815b072b8edfc357fc602a8ef4e9bcf53",
    ),
    2020: (
        "issue-25-v1",
        "e162c06ebf9d1bf19c6cef955142f24213e602c632823f045a39958e76eb95b4",
        "7d5289ca4eb37a692980e1b69d91a967d85546d6203a3a1721311bde596e7713",
    ),
    2021: (
        "issue-25-v1",
        "6cea151853bbd901b84ddff93100eb571c6f8ca73d7124bcf0d127d6a06deb0e",
        "ebfe309962d4d6c31550b25f4d2816d341946f8c2d6e58246faad237ba63f99c",
    ),
    2022: (
        "issue-5-v2",
        "5f378f06b35f36bf2aa928d2fb77c4d14ed87a4f43161f43b4e4de30c601638e",
        "bd3b4a9f745249c970970beffd27813ce2ed7e235a9df20228fde042535a6c43",
    ),
    2023: (
        "issue-52-v1",
        "73ad4a13099b63e3ba4d3bc3d8b2da0b400aea556b265af5004fc1a17452e851",
        "25abfb7b0d94034193c7d848515ff8b70346e7fe07cf26694ca4936bc4b332c6",
    ),
    2024: (
        "issue-52-v1",
        "e974d0e94025b1bbb00af90441f943938230122304c9677c850dc134cff1d3bb",
        "eb3d357ecf0914211c3d62bfd56a020fd61c4853efa925949a4ad9cf0b570397",
    ),
    2025: (
        "issue-133-r3-v1",
        "df9cd24ad752c306a08ef2dbd7bd9160335db507b96efa9ce1650d951392f801",
        "78cb539ad03d9facac58837f0d1938e734fcd62b35d6e5f86206a570c645b2e3",
    ),
}


# --- Arithmetic (S6, S7) ---------------------------------------------------------------------


def pad(made: float, attempts: float, prior: float, x: float) -> float:
    """Medvedovsky padding (S7): (made + X·prior) / (attempts + X)."""
    return (made + x * prior) / (attempts + x)


def regress_rate(
    on_attempts: float, on_rate: float, pool_attempts: float, pool_rate: float
) -> float:
    """S6's teammate 3P% regression: the attempt-weighted mean of the on-court and pool rates."""
    return (on_attempts * on_rate + pool_attempts * pool_rate) / (on_attempts + pool_attempts)


def adjusted_points(
    points: float,
    fta: float,
    ftm: float,
    p_ft: float,
    fg3a: float,
    fg3m: float,
    p_3: float,
) -> float:
    """S6: actual points + ΔFTM + 3·Δ3PM, with Δ = attempts·p̂ − made."""
    return points + (fta * p_ft - ftm) + 3 * (fg3a * p_3 - fg3m)


# --- Raw event classes ------------------------------------------------------------------------


def classify_v2(row: dict[str, str]) -> str | None:
    """Shot or free-throw class of a V2 play-by-play row, from EVENTMSGTYPE and descriptions."""
    kind = row["EVENTMSGTYPE"]
    text = " ".join(row.get(column) or "" for column in ("HOMEDESCRIPTION", "VISITORDESCRIPTION"))
    if kind in ("1", "2"):
        return "fg3" if "3PT" in text else "fg2"
    if kind == "3":
        return free_throw_class(text)
    return None


def classify_v3(row: dict[str, str]) -> str | None:
    """Shot or free-throw class of a V3 action, from ``shotValue`` and ``subType``."""
    if row["actionType"] == "Heave":
        return "team_heave"  # a team field-goal attempt with no shooter, outside box 3PA
    if row["isFieldGoal"] == "1":
        if row["shotValue"] not in ("2", "3"):
            raise ValueError(f"V3 field goal with shotValue {row['shotValue']!r}")
        return "fg3" if row["shotValue"] == "3" else "fg2"
    if row["actionType"] == "Free Throw":
        return free_throw_class(f"{row['subType']} {row['description']}")
    return None


def free_throw_class(text: str) -> str:
    lowered = text.lower()
    if "technical" in lowered:
        return "ft_technical"
    if "flagrant" in lowered:
        return "ft_flagrant"
    return "ft"


def raw_classes(path: Path) -> Iterator[tuple[str, str, str]]:
    """Yield (game ID, source event ID, class) for every shot and free throw in an archive."""
    with tarfile.open(path, "r:xz") as archive:
        members = [m for m in archive if m.isfile() and m.name.endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"expected one CSV in {path.name}")
        handle = archive.extractfile(members[0])
        if handle is None:
            raise ValueError(f"unreadable CSV in {path.name}")
        reader = csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8"))
        fields = set(reader.fieldnames or ())
        if {"GAME_ID", "EVENTNUM", "EVENTMSGTYPE"} <= fields:
            for row in reader:
                cls = classify_v2(row)
                if cls is not None:
                    yield row["GAME_ID"].zfill(10), row["EVENTNUM"], cls
        elif {"gameId", "actionNumber", "isFieldGoal", "shotValue"} <= fields:
            for row in reader:
                cls = classify_v3(row)
                if cls is not None:
                    yield row["gameId"].zfill(10), row["actionNumber"], cls
        else:
            raise ValueError(f"unrecognized play-by-play columns in {path.name}")


# --- Inputs -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class SeasonSource:
    year: int
    label: str
    pilot_build: str
    pilot_manifest_sha256: str
    row_set: str
    row_manifest_sha256: str


def season_sources(registration: Path = REGISTRATION) -> list[SeasonSource]:
    """The canonical history: the registered 16 seasons, 2023–25 gold and 2025–26 silver."""
    if _sha256(registration) != REGISTRATION_SHA256:
        raise ValueError("expanded RAPM cohort registration differs from its pin")
    manifest = json.loads(registration.read_bytes())
    years = set(manifest["nested_cohorts"][COHORT]["seasons"])
    sources = [
        SeasonSource(
            r["year"],
            r["label"],
            r["pilot_build"],
            r["pilot_manifest_sha256"],
            r["row_set"],
            r["row_manifest_sha256"],
        )
        for r in manifest["seasons"]
        if r["year"] in years
    ]
    for year, pin in (
        (2023, SEASON_PINS[2023]),
        (2024, SEASON_PINS[2024]),
        (2025, SILVER_2025_PIN),
    ):
        sources.append(
            SeasonSource(
                year,
                pin.label,
                pin.pilot_build,
                pin.pilot_manifest_sha256,
                pin.row_set,
                pin.row_manifest_sha256,
            )
        )
    return sorted(sources, key=lambda s: s.year)


def _sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _verify(path: Path, expected: str) -> str:
    actual = _sha256(path)
    if actual != expected:
        raise ValueError(f"{path} SHA-256 {actual} differs from the pin {expected}")
    return actual


def _verified_tables(source: SeasonSource, processed: Path) -> dict[str, Path]:
    pilot = processed / source.label / source.pilot_build
    rows = processed / source.label / source.row_set
    _verify(pilot / "manifest.json", source.pilot_manifest_sha256)
    _verify(rows / "manifest.json", source.row_manifest_sha256)
    listed = {
        a["filename"]: a["sha256"]
        for a in json.loads((pilot / "manifest.json").read_bytes())["output_artifacts"]
    }
    tables = {}
    for name in ("event", "event_actor", "possession", "score_allocation"):
        tables[name] = pilot / f"{name}.parquet"
        _verify(tables[name], listed[f"{name}.parquet"])
    row_listed = {
        a["filename"]: a["sha256"]
        for a in json.loads((rows / "manifest.json").read_bytes())["output_artifacts"]
    }
    for name in ("model_row", "possession_disposition"):
        tables[name] = rows / f"{name}.parquet"
        _verify(tables[name], row_listed[f"{name}.parquet"])
    return tables


def _box_paths(raw: Path, year: int) -> tuple[Path, Path]:
    snapshot, player_sha, team_sha = BOX_PINS[year]
    folder = raw / f"{year}-{(year + 1) % 100:02d}" / snapshot
    player, team = folder / "player_game_logs.parquet", folder / "team_game_logs.parquet"
    _verify(player, player_sha)
    _verify(team, team_sha)
    return player, team


def _artifact(raw: Path, label: str, artifact_id: str) -> Path:
    name, _, digest = artifact_id.partition("@")
    for candidate in sorted((raw / label).glob(f"*/{name}")):
        if _sha256(candidate) == digest:
            return candidate
    raise FileNotFoundError(f"no archive {artifact_id} under {raw / label}")


# --- Season build -----------------------------------------------------------------------------

ATTEMPT_SQL = """
CREATE OR REPLACE TEMP TABLE attempt AS
SELECT e.game_id, e.stream_revision, e.seq, e.team_id,
       CAST(a.player_id AS BIGINT) AS shooter_id, c.cls,
       abs(e.home_delta + e.away_delta) AS pts
FROM ev e
LEFT JOIN (SELECT * FROM ea WHERE role = 'shooter') a
  ON a.game_id = e.game_id AND a.stream_revision = e.stream_revision AND a.seq = e.seq
LEFT JOIN cls c ON c.game_id = e.game_id AND c.event_id = e.source_event_id
WHERE e.kind IN ('shot', 'free_throw')
"""

OWNED_SQL = """
CREATE OR REPLACE TEMP TABLE owned AS
WITH alloc AS (
  SELECT game_id, stream_revision, seq,
         count(DISTINCT possession_seq) AS n, any_value(possession_seq) AS possession_seq
  FROM sa GROUP BY ALL
), cand AS (
  SELECT t.game_id, t.stream_revision, t.seq,
         list(p.possession_seq ORDER BY p.possession_seq)
           FILTER (WHERE p.possession_seq IS NOT NULL) AS candidates
  FROM attempt t
  LEFT JOIN pos p ON p.game_id = t.game_id AND p.stream_revision = t.stream_revision
    AND t.seq BETWEEN p.start_seq AND p.end_seq AND p.offense_team_id = t.team_id
  WHERE t.cls IN ('fg3', 'ft')
  GROUP BY ALL
)
SELECT t.*, a.possession_seq AS allocated, coalesce(c.candidates, []) AS candidates,
  CASE
    WHEN t.pts > 0 AND a.n > 1 THEN 'made_multiply_allocated'
    WHEN t.pts > 0 AND a.possession_seq IS NULL THEN 'made_unallocated'
    WHEN t.pts > 0 AND NOT list_contains(coalesce(c.candidates, []), a.possession_seq)
      THEN 'made_outside_range'
    WHEN t.pts > 0 THEN 'owned'
    WHEN len(coalesce(c.candidates, [])) = 0 THEN 'miss_no_possession'
    WHEN len(c.candidates) > 1 THEN 'miss_ambiguous'
    ELSE 'owned'
  END AS ownership,
  CASE WHEN t.pts > 0 THEN a.possession_seq
       WHEN len(coalesce(c.candidates, [])) = 1 THEN c.candidates[1] END AS possession_seq
FROM attempt t
JOIN cand c USING (game_id, stream_revision, seq)
LEFT JOIN alloc a USING (game_id, stream_revision, seq)
"""

BOX_SQL = """
CREATE OR REPLACE TEMP TABLE pgame AS
SELECT year, CAST(player_id AS BIGINT) AS id, game_date,
       sum(coalesce(ftm, 0)) AS ftm, sum(coalesce(fta, 0)) AS fta,
       sum(coalesce(fg3m, 0)) AS fg3m, sum(coalesce(fg3a, 0)) AS fg3a
FROM (SELECT {now} AS year, * FROM read_parquet({player_now}) UNION ALL BY NAME
      SELECT {prev} AS year, * FROM read_parquet({player_prev}))
WHERE substr(lpad(CAST(game_id AS VARCHAR), 10, '0'), 1, 3) IN {prefixes}
GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE tgame AS
SELECT year, CAST(opp_team_id AS BIGINT) AS id, game_date,
       sum(coalesce(ftm, 0)) AS ftm, sum(coalesce(fta, 0)) AS fta,
       sum(coalesce(fg3m, 0)) AS fg3m, sum(coalesce(fg3a, 0)) AS fg3a
FROM (SELECT {now} AS year, * FROM read_parquet({team_now}) UNION ALL BY NAME
      SELECT {prev} AS year, * FROM read_parquet({team_prev}))
WHERE substr(lpad(CAST(game_id AS VARCHAR), 10, '0'), 1, 3) IN {prefixes}
GROUP BY ALL;
"""

RATE_SQL = """
CREATE OR REPLACE TEMP TABLE league AS
SELECT year, sum(ftm) / sum(fta) AS ft, sum(fg3m) / sum(fg3a) AS fg3 FROM tgame GROUP BY year;
CREATE OR REPLACE TEMP TABLE ptot AS
SELECT year, id, sum(ftm) ftm, sum(fta) fta, sum(fg3m) fg3m, sum(fg3a) fg3a FROM pgame GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE ttot AS
SELECT year, id, sum(ftm) ftm, sum(fta) fta, sum(fg3m) fg3m, sum(fg3a) fg3a FROM tgame GROUP BY ALL;
CREATE OR REPLACE TEMP TABLE pcum AS
SELECT id, game_date,
  sum(ftm) OVER w ftm, sum(fta) OVER w fta, sum(fg3m) OVER w fg3m, sum(fg3a) OVER w fg3a
FROM pgame WHERE year = {now} WINDOW w AS (PARTITION BY id ORDER BY game_date);
CREATE OR REPLACE TEMP TABLE tcum AS
SELECT id, game_date,
  sum(ftm) OVER w ftm, sum(fta) OVER w fta, sum(fg3m) OVER w fg3m, sum(fg3a) OVER w fg3a
FROM tgame WHERE year = {now} WINDOW w AS (PARTITION BY id ORDER BY game_date);
CREATE OR REPLACE TEMP TABLE base AS
SELECT o.*, m.game_date, m.offense_team_id, m.defense_team_id,
  CASE WHEN o.cls = 'ft' THEN {x_ft} ELSE {x_3p} END AS x,
  CASE WHEN o.cls = 'ft' THEN 1 ELSE 3 END AS value,
  CASE WHEN o.pts > 0 THEN 1 ELSE 0 END AS made
FROM owned o
JOIN mr m ON m.game_id = o.game_id AND m.stream_revision = o.stream_revision
  AND m.possession_seq = o.possession_seq
WHERE o.ownership = 'owned';
-- #392: the shooter's model-row attempts (owned, on a model row) per date, cumulative
-- (inclusive; joined strictly before the date) and season totals.
CREATE OR REPLACE TEMP TABLE mgame AS
SELECT shooter_id AS id, game_date,
  sum(made) FILTER (WHERE cls = 'ft') AS ftm, count(*) FILTER (WHERE cls = 'ft') AS fta,
  sum(made) FILTER (WHERE cls = 'fg3') AS fg3m, count(*) FILTER (WHERE cls = 'fg3') AS fg3a
FROM base GROUP BY shooter_id, game_date;
CREATE OR REPLACE TEMP TABLE mcum AS
SELECT id, game_date,
  sum(coalesce(ftm, 0)) OVER w ftm, sum(fta) OVER w fta,
  sum(coalesce(fg3m, 0)) OVER w fg3m, sum(fg3a) OVER w fg3a
FROM mgame WINDOW w AS (PARTITION BY id ORDER BY game_date);
CREATE OR REPLACE TEMP TABLE mtot AS
SELECT id, sum(coalesce(ftm, 0)) ftm, sum(fta) fta, sum(coalesce(fg3m, 0)) fg3m, sum(fg3a) fg3a
FROM mgame GROUP BY id;
CREATE OR REPLACE TEMP TABLE rated AS
WITH joined AS (
  SELECT b.*,
    CASE WHEN b.cls = 'ft' THEN ls.ft ELSE ls.fg3 END AS l_s,
    CASE WHEN b.cls = 'ft' THEN lp.ft ELSE lp.fg3 END AS l_p,
    CASE WHEN b.cls = 'ft' THEN ps.ftm ELSE ps.fg3m END AS m_s,
    CASE WHEN b.cls = 'ft' THEN ps.fta ELSE ps.fg3a END AS a_s,
    CASE WHEN b.cls = 'ft' THEN pp.ftm ELSE pp.fg3m END AS m_p,
    CASE WHEN b.cls = 'ft' THEN pp.fta ELSE pp.fg3a END AS a_p,
    CASE WHEN b.cls = 'ft' THEN pc.ftm ELSE pc.fg3m END AS m_b,
    CASE WHEN b.cls = 'ft' THEN pc.fta ELSE pc.fg3a END AS a_b,
    CASE WHEN b.cls = 'ft' THEN ts.ftm ELSE ts.fg3m END AS om_s,
    CASE WHEN b.cls = 'ft' THEN ts.fta ELSE ts.fg3a END AS oa_s,
    CASE WHEN b.cls = 'ft' THEN tp.ftm ELSE tp.fg3m END AS om_p,
    CASE WHEN b.cls = 'ft' THEN tp.fta ELSE tp.fg3a END AS oa_p,
    CASE WHEN b.cls = 'ft' THEN tc.ftm ELSE tc.fg3m END AS om_b,
    CASE WHEN b.cls = 'ft' THEN tc.fta ELSE tc.fg3a END AS oa_b,
    CASE WHEN b.cls = 'ft' THEN mc.ftm ELSE mc.fg3m END AS mm_b,
    CASE WHEN b.cls = 'ft' THEN mc.fta ELSE mc.fg3a END AS ma_b,
    CASE WHEN b.cls = 'ft' THEN mt.ftm ELSE mt.fg3m END AS mm_s,
    CASE WHEN b.cls = 'ft' THEN mt.fta ELSE mt.fg3a END AS ma_s
  FROM base b
  JOIN league ls ON ls.year = {now}
  JOIN league lp ON lp.year = {prev}
  LEFT JOIN ptot ps ON ps.year = {now} AND ps.id = b.shooter_id
  LEFT JOIN ptot pp ON pp.year = {prev} AND pp.id = b.shooter_id
  LEFT JOIN ttot ts ON ts.year = {now} AND ts.id = CAST(b.defense_team_id AS BIGINT)
  LEFT JOIN ttot tp ON tp.year = {prev} AND tp.id = CAST(b.defense_team_id AS BIGINT)
  ASOF LEFT JOIN pcum pc ON pc.id = b.shooter_id AND b.game_date > pc.game_date
  ASOF LEFT JOIN tcum tc ON tc.id = CAST(b.defense_team_id AS BIGINT)
    AND b.game_date > tc.game_date
  LEFT JOIN mtot mt ON mt.id = b.shooter_id
  ASOF LEFT JOIN mcum mc ON mc.id = b.shooter_id AND b.game_date > mc.game_date
), filled AS (
  SELECT * REPLACE (
    coalesce(m_s, 0) AS m_s, coalesce(a_s, 0) AS a_s, coalesce(m_p, 0) AS m_p,
    coalesce(a_p, 0) AS a_p, coalesce(m_b, 0) AS m_b, coalesce(a_b, 0) AS a_b,
    coalesce(om_s, 0) AS om_s, coalesce(oa_s, 0) AS oa_s, coalesce(om_p, 0) AS om_p,
    coalesce(oa_p, 0) AS oa_p, coalesce(om_b, 0) AS om_b, coalesce(oa_b, 0) AS oa_b,
    coalesce(mm_b, 0) AS mm_b, coalesce(ma_b, 0) AS ma_b, coalesce(mm_s, 0) AS mm_s,
    coalesce(ma_s, 0) AS ma_s)
  FROM joined
)
SELECT *,
  CASE WHEN a_s > 0 THEN m_s / a_s ELSE l_s END AS p_shooter_season,
  CASE WHEN oa_s > 0 THEN om_s / oa_s ELSE l_s END AS p_team_season,
  (m_s + x * l_s) / (a_s + x) AS p_shooter_padded_season,
  (m_b + x * ((m_p + x * l_p) / (a_p + x))) / (a_b + x) AS p_shooter_asof,
  (om_b + x * ((om_p + x * l_p) / (oa_p + x))) / (oa_b + x) AS p_team_asof,
  (m_b + x * l_p) / (a_b + x) AS p_shooter_padded_asof,
  CASE WHEN ma_s > 0 THEN mm_s / ma_s ELSE l_s END AS p_shooter_modelrow_season,
  (mm_b + x * ((m_p + x * l_p) / (a_p + x))) / (ma_b + x) AS p_shooter_modelrow_asof
FROM filled;
"""

POSSESSION_SQL = """
SELECT m.game_id, m.stream_revision, m.possession_seq, m.game_date, m.season_start_year,
  m.season_type, m.offense_team_id, m.defense_team_id, m.model_points,
  CAST(count(r.seq) FILTER (WHERE r.cls = 'ft') AS INTEGER) AS fta,
  CAST(coalesce(sum(r.made) FILTER (WHERE r.cls = 'ft'), 0) AS INTEGER) AS ftm,
  CAST(count(r.seq) FILTER (WHERE r.cls = 'fg3') AS INTEGER) AS fg3a,
  CAST(coalesce(sum(r.made) FILTER (WHERE r.cls = 'fg3'), 0) AS INTEGER) AS fg3m,
  {adjusted}
FROM mr m
LEFT JOIN rated r ON r.game_id = m.game_id AND r.stream_revision = m.stream_revision
  AND r.possession_seq = m.possession_seq
GROUP BY m.game_id, m.stream_revision, m.possession_seq, m.game_date, m.season_start_year,
  m.season_type, m.offense_team_id, m.defense_team_id, m.model_points
ORDER BY m.game_id, m.stream_revision, m.possession_seq
"""


def _quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _script(db: duckdb.DuckDBPyConnection, sql: str) -> None:
    for statement in sql.split(";\n"):
        if statement.strip():
            db.execute(statement)


def _one(connection: duckdb.DuckDBPyConnection, sql: str) -> Any:
    row = connection.execute(sql).fetchone()
    if row is None:
        raise ValueError("query returned no row")
    return row[0]


def build_season(source: SeasonSource, data_root: Path, out: Path, temp: Path) -> dict[str, Any]:
    """Write one season's luck-adjusted possessions and return its receipt and diagnostics."""
    processed, raw = data_root / "processed", data_root / "raw"
    tables = _verified_tables(source, processed)
    db = duckdb.connect()
    db.execute(f"SET temp_directory = {_quote(str(temp))}")
    for name, view in (
        ("event", "ev"),
        ("event_actor", "ea"),
        ("possession", "pos"),
        ("score_allocation", "sa"),
        ("model_row", "mr"),
        ("possession_disposition", "pd"),
    ):
        db.execute(f"CREATE VIEW {view} AS SELECT * FROM read_parquet({_quote(str(tables[name]))})")
    if _one(db, "SELECT count(*) FROM ev WHERE revises_seq IS NOT NULL"):
        raise ValueError(f"{source.label} has revised events; the ownership rule assumes none")
    artifacts = [
        r[0]
        for r in db.execute(
            "SELECT DISTINCT source_refs[1].artifact_id FROM ev "
            "WHERE kind IN ('shot', 'free_throw') ORDER BY 1"
        ).fetchall()
    ]
    classes: dict[tuple[str, str], str] = {}
    archive_digests = {}
    for artifact_id in artifacts:
        path = _artifact(raw, source.label, artifact_id)
        archive_digests[artifact_id] = str(path.relative_to(data_root))
        for game, event, cls in raw_classes(path):
            if classes.setdefault((game, event), cls) != cls:
                raise ValueError(f"{source.label} event {game}/{event} has conflicting classes")
    db.execute("CREATE TABLE cls (game_id VARCHAR, event_id VARCHAR, cls VARCHAR)")
    db.executemany("INSERT INTO cls VALUES (?, ?, ?)", [(g, e, c) for (g, e), c in classes.items()])
    db.execute(ATTEMPT_SQL)
    unmatched = _one(
        db,
        "SELECT count(*) FROM attempt WHERE cls IS NULL "
        "OR (shooter_id IS NULL AND cls <> 'team_heave')",
    )
    duplicated = _one(
        db,
        "SELECT count(*) FROM (SELECT 1 FROM attempt "
        "GROUP BY game_id, stream_revision, seq HAVING count(*) > 1)",
    )
    if unmatched or duplicated:
        raise ValueError(f"{source.label}: {unmatched} unmatched, {duplicated} duplicated attempts")
    inconsistent = _one(
        db,
        "SELECT count(*) FROM attempt WHERE pts NOT IN (0, CASE cls WHEN 'fg2' THEN 2 "
        "WHEN 'fg3' THEN 3 WHEN 'team_heave' THEN 0 ELSE 1 END)",
    )
    if inconsistent:
        raise ValueError(f"{source.label}: {inconsistent} attempts whose score change contradicts")

    db.execute(OWNED_SQL)
    player_now, team_now = _box_paths(raw, source.year)
    player_prev, team_prev = _box_paths(raw, source.year - 1)
    values = {
        "now": source.year,
        "prev": source.year - 1,
        "x_ft": repr(X_FT),
        "x_3p": repr(X_3P),
        "prefixes": "(" + ", ".join(_quote(p) for p in BOX_GAME_PREFIXES) + ")",
        "player_now": _quote(str(player_now)),
        "player_prev": _quote(str(player_prev)),
        "team_now": _quote(str(team_now)),
        "team_prev": _quote(str(team_prev)),
    }
    _script(db, BOX_SQL.format(**values))
    _script(db, RATE_SQL.format(**values))
    adjusted = ",\n  ".join(
        f"m.model_points + coalesce(sum(r.value * (r.p_{name} - r.made) ORDER BY r.seq), 0) AS adj_{name}"
        for name in P_HAT
    )
    db.execute(f"CREATE TEMP TABLE result AS {POSSESSION_SQL.format(adjusted=adjusted)}")

    rows = _one(db, "SELECT count(*) FROM result")
    if rows != _one(db, "SELECT count(*) FROM mr"):
        raise ValueError(f"{source.label}: output rows differ from model rows")
    accounting = _one(
        db,
        "SELECT count(*) FROM result WHERE model_points - 3 * fg3m - ftm < 0 "
        "OR (CAST(model_points AS INTEGER) - 3 * fg3m - ftm) % 2 <> 0",
    )
    if accounting:
        raise ValueError(f"{source.label}: {accounting} rows break the points identity")
    owned_made = _one(db, "SELECT count(*) FROM rated WHERE made = 1")
    allocated_made = _one(
        db,
        "SELECT count(*) FROM owned o JOIN mr m ON m.game_id = o.game_id "
        "AND m.stream_revision = o.stream_revision AND m.possession_seq = o.allocated "
        "WHERE o.pts > 0",
    )
    if owned_made != allocated_made:
        raise ValueError(f"{source.label}: owned makes {owned_made} != allocated {allocated_made}")

    target = out / f"{source.label}.parquet"
    db.execute(f"COPY result TO {_quote(str(target))} (FORMAT parquet)")
    attempts = out / f"{source.label}.attempts.parquet"
    p_hats = ", ".join(f"p_{name}" for name in P_HAT)
    db.execute(
        "COPY (SELECT game_id, stream_revision, seq, possession_seq, game_date, shooter_id, "
        f"team_id AS offense_team_id, defense_team_id, cls, made, {p_hats} FROM rated "
        f"ORDER BY game_id, stream_revision, seq) TO {_quote(str(attempts))} (FORMAT parquet)"
    )
    receipt = {
        "season_start_year": source.year,
        "label": source.label,
        "pilot_build": source.pilot_build,
        "pilot_manifest_sha256": source.pilot_manifest_sha256,
        "row_set": source.row_set,
        "row_manifest_sha256": source.row_manifest_sha256,
        "play_by_play_archives": archive_digests,
        "box_pins": {str(y): list(BOX_PINS[y]) for y in (source.year - 1, source.year)},
        "output": target.name,
        "output_sha256": _sha256(target),
        "attempts_output": attempts.name,
        "attempts_output_sha256": _sha256(attempts),
        "attempts": _one(db, "SELECT count(*) FROM rated"),
        "rows": rows,
    }
    receipt["diagnostics"] = _diagnostics(db)
    db.close()
    return receipt


def _diagnostics(db: duckdb.DuckDBPyConnection) -> dict[str, Any]:
    ownership = {
        f"{cls}/{state}": n
        for cls, state, n in db.execute(
            "SELECT cls, ownership, count(*) FROM owned GROUP BY ALL ORDER BY ALL"
        ).fetchall()
    }
    owned_not_row = _one(
        db,
        "SELECT count(*) FROM owned o ANTI JOIN mr m ON m.game_id = o.game_id "
        "AND m.stream_revision = o.stream_revision AND m.possession_seq = o.possession_seq "
        "WHERE o.ownership = 'owned'",
    )
    excluded = {
        f"{cls}/made={int(made)}": n
        for cls, made, n in db.execute(
            "SELECT cls, pts > 0, count(*) FROM attempt "
            "WHERE cls IN ('ft_technical', 'ft_flagrant', 'team_heave') GROUP BY ALL ORDER BY ALL"
        ).fetchall()
    }
    missing_box = _one(db, "SELECT count(*) FROM rated WHERE a_s = 0")
    missing_team = _one(db, "SELECT count(*) FROM rated WHERE oa_s = 0 OR oa_p = 0")
    by_disposition = {
        f"{cls}/{reason}": {"attempts": n, "made": int(made)}
        for cls, reason, n, made in db.execute(
            "SELECT o.cls, coalesce(d.reason, 'no_disposition'), count(*), "
            "sum(CASE WHEN o.pts > 0 THEN 1 ELSE 0 END) FROM owned o "
            "LEFT JOIN pd d ON d.game_id = o.game_id AND d.stream_revision = o.stream_revision "
            "AND d.possession_seq = o.possession_seq WHERE o.ownership = 'owned' "
            "GROUP BY ALL ORDER BY ALL"
        ).fetchall()
    }
    stats: dict[str, Any] = {}
    for name in P_HAT:
        mean, sd, mean_abs = db.execute(
            f"SELECT avg(adj_{name} - model_points), stddev_pop(adj_{name} - model_points), "
            f"avg(abs(adj_{name} - model_points)) FROM result"
        ).fetchone() or (0.0, 0.0, 0.0)
        stats[name] = {
            "mean_adjustment": round(float(mean), 6),
            "sd_adjustment": round(float(sd), 6),
            "mean_abs_adjustment": round(float(mean_abs), 6),
        }
    points_sd = float(_one(db, "SELECT stddev_pop(model_points) FROM result"))
    differences = {
        f"{a}-vs-{b}": round(
            float(_one(db, f"SELECT stddev_pop(adj_{a} - adj_{b}) FROM result")), 6
        )
        for a, b in (
            ("shooter_season", "team_season"),
            ("shooter_season", "shooter_padded_season"),
            ("shooter_season", "shooter_asof"),
            ("team_season", "team_asof"),
        )
    }
    teams = []
    for team, side, n, *values in db.execute(
        "SELECT team, side, count(*), "
        + ", ".join(f"100 * avg(adj_{n} - model_points)" for n in P_HAT)
        + " FROM (SELECT offense_team_id AS team, 'offense' AS side, * FROM result "
        "UNION ALL SELECT defense_team_id, 'defense', * FROM result) GROUP BY ALL ORDER BY ALL"
    ).fetchall():
        teams.append(
            {
                "team_id": team,
                "side": side,
                "possessions": n,
                **{
                    f"adj_per_100_{k}": round(float(v), 4)
                    for k, v in zip(P_HAT, values, strict=True)
                },
            }
        )
    return {
        "attempt_ownership": ownership,
        "owned_outside_model_rows": owned_not_row,
        "owned_by_disposition": by_disposition,
        "owned_attempts_without_team_box": missing_team,
        "excluded_technical_flagrant_team_heave": excluded,
        "owned_attempts_without_shooter_box": missing_box,
        "points_sd": round(points_sd, 6),
        "adjustment": stats,
        "sd_between_columns": differences,
        "team_per_100": teams,
    }


def run(data_root: Path, out: Path, seasons: Sequence[int] | None = None) -> dict[str, Any]:
    if out.exists():
        raise FileExistsError(f"{out} exists; each build uses a new output directory")
    sources = [s for s in season_sources() if seasons is None or s.year in seasons]
    staging = out.with_name(out.name + ".partial")
    staging.mkdir(parents=True)
    temp = staging / "duckdb-temp"
    temp.mkdir()
    receipts = [build_season(s, data_root, staging, temp) for s in sources]
    temp.rmdir()
    manifest = {
        "contract": CONTRACT,
        "code_sha256": _sha256(Path(__file__)),
        "x_ft": X_FT,
        "x_3p": X_3P,
        "box_game_prefixes": list(BOX_GAME_PREFIXES),
        "p_hat_columns": list(P_HAT),
        "variants": {
            "A_goldstein_split": {"offense_fit": "adj_shooter_*", "defense_fit": "adj_team_*"},
            "A_v2_modelrow": {
                "offense_fit": "adj_shooter_modelrow_*",
                "defense_fit": "adj_team_*",
            },
            "B_shooter_season": "adj_shooter_*",
            "C_shooter_padded": "adj_shooter_padded_*",
            "N_none": "model_points",
        },
        "seasons": receipts,
    }
    body = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    (staging / "manifest.json").write_text(body)
    staging.rename(out)
    return manifest


def summary_rows(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per season of headline magnitudes, for the research note."""
    rows = []
    for s in manifest["seasons"]:
        d = s["diagnostics"]
        rows.append(
            {
                "season": s["label"],
                "rows": s["rows"],
                "points_sd": d["points_sd"],
                **{
                    f"sd_{k}": d["adjustment"][k]["sd_adjustment"]
                    for k in ("shooter_season", "team_season", "shooter_asof", "team_asof")
                },
                "team_season_net_sd_per_100": _team_spread(d["team_per_100"]),
            }
        )
    return rows


def _team_spread(teams: list[dict[str, Any]]) -> float:
    return _spread([t["adj_per_100_team_season"] for t in teams if t["side"] == "defense"])


def summarize(build: Path) -> dict[str, Any]:
    """Aggregate-only summary of a finished build for the research note (no possession rows)."""
    manifest_bytes = (build / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    pairs = (
        ("shooter_season", "team_season"),
        ("shooter_season", "shooter_padded_season"),
        ("shooter_season", "shooter_asof"),
        ("team_season", "team_asof"),
        ("shooter_asof", "shooter_padded_asof"),
    )
    seasons = []
    db = duckdb.connect()
    for receipt in manifest["seasons"]:
        path = build / receipt["output"]
        _verify(path, receipt["output_sha256"])
        _verify(build / receipt["attempts_output"], receipt["attempts_output_sha256"])
        source = f"read_parquet({_quote(str(path))})"
        corr = {
            f"{a}-vs-{b}": round(
                float(
                    _one(
                        db,
                        f"SELECT corr(adj_{a} - model_points, adj_{b} - model_points) FROM {source}",
                    )
                ),
                4,
            )
            for a, b in pairs
        }
        fta, ftm, fg3a, fg3m = db.execute(
            f"SELECT sum(fta), sum(ftm), sum(fg3a), sum(fg3m) FROM {source}"
        ).fetchone() or (0, 0, 0, 0)
        diagnostics = receipt["diagnostics"]
        defense = [t for t in diagnostics["team_per_100"] if t["side"] == "defense"]
        offense = [t for t in diagnostics["team_per_100"] if t["side"] == "offense"]
        disposition = diagnostics["owned_by_disposition"]
        coverage = {}
        for cls in ADJUSTED_CLASSES:
            cells = {
                k.split("/", 1)[1]: v for k, v in disposition.items() if k.startswith(cls + "/")
            }
            total = sum(v["attempts"] for v in cells.values())
            coverage[cls] = {
                "owned": total,
                "in_model_rows_share": round(
                    cells.get("eligible", {"attempts": 0})["attempts"] / total, 4
                ),
                "make_rate_by_disposition": {
                    reason: round(v["made"] / v["attempts"], 4)
                    for reason, v in sorted(cells.items())
                },
                "attempts_by_disposition": {
                    reason: v["attempts"] for reason, v in sorted(cells.items())
                },
            }
        seasons.append(
            {
                "season": receipt["label"],
                "rows": receipt["rows"],
                "owned_fta": int(fta),
                "owned_ft_pct": round(ftm / fta, 4),
                "owned_fg3a": int(fg3a),
                "owned_fg3_pct": round(fg3m / fg3a, 4),
                "points_sd": diagnostics["points_sd"],
                "adjustment": diagnostics["adjustment"],
                "sd_between_columns": diagnostics["sd_between_columns"],
                "correlation_of_adjustments": corr,
                "attempt_ownership": diagnostics["attempt_ownership"],
                "excluded": diagnostics["excluded_technical_flagrant_team_heave"],
                "owned_attempts_without_shooter_box": diagnostics[
                    "owned_attempts_without_shooter_box"
                ],
                "owned_outside_model_rows": diagnostics["owned_outside_model_rows"],
                "owned_coverage": coverage,
                "owned_attempts_without_team_box": diagnostics["owned_attempts_without_team_box"],
                "team_offense_level_shift_per_100": {
                    name: {
                        "mean": round(
                            sum(t[f"adj_per_100_{name}"] for t in offense) / len(offense), 4
                        ),
                        "sd": _spread([t[f"adj_per_100_{name}"] for t in offense]),
                    }
                    for name in (
                        "shooter_season",
                        "shooter_asof",
                        "shooter_padded_season",
                        "shooter_modelrow_season",
                        "shooter_modelrow_asof",
                    )
                },
                "team_defense_per_100_sd": {
                    name: _spread([t[f"adj_per_100_{name}"] for t in defense]) for name in P_HAT
                },
                "team_per_100": diagnostics["team_per_100"],
            }
        )
    db.close()
    return {
        "contract": manifest["contract"],
        "build_manifest_sha256": sha256(manifest_bytes).hexdigest(),
        "x_ft": manifest["x_ft"],
        "x_3p": manifest["x_3p"],
        "variants": manifest["variants"],
        "seasons": seasons,
    }


def _spread(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return round(math.sqrt(sum((v - mean) ** 2 for v in values) / len(values)), 4)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path, required=True, help="the build directory")
    parser.add_argument("--season", type=int, action="append", help="limit to these start years")
    parser.add_argument(
        "--summary", type=Path, help="summarize an existing build into this JSON file instead"
    )
    args = parser.parse_args()
    if args.summary is not None:
        body = json.dumps(summarize(args.out), indent=2, sort_keys=True) + "\n"
        args.summary.write_text(body)
        return
    manifest = run(args.data, args.out, args.season)
    for row in summary_rows(manifest):
        print(json.dumps(row))


if __name__ == "__main__":
    main()
