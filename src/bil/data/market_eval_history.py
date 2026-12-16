"""Historical eval-only market odds benchmark (#671, ADR-0084).

Pins open historical NBA odds copies (2014-15 to 2025-26) byte-for-byte, parses them
into one long quote table keyed by canonical NBA ``game_id``, picks a line of record
per game, market and phase from a precedence order fixed in advance, and reports
coverage against the canonical schedule.

The store is **evaluation-only**. Training, feature and calibration code must never
import this module or read its paths. ``tests/test_market_eval_lineage.py`` scans
``src/bil`` for both, and this module's name and default paths contain
``market_eval`` / ``market-eval`` so that scan covers them.

Rights (maintainer decision 2026-12-16, ADR-0084): the inputs are open copies with
mixed or missing licenses, and SBR's terms bar reuse without consent. They are pinned
privately for noncommercial research with no redistribution, as in ADR-0082.
ESPN-derived copies (llimllib's DraftKings and ESPN BET rows) are allowed only as gap
fill, so they rank last in every precedence list.

Commands:

* ``pin`` copies each pinned source into a content-addressed 0444 store, either from
  local files whose SHA-256 matches or by download from an allow-listed open host. It
  refuses any byte that does not match the pin.
* ``build`` writes ``quotes.parquet``, ``lines.parquet``, ``coverage.json`` and
  ``manifest.json`` into a new output directory.
* ``report`` prints the coverage summary and the acceptance verdict for a build.

Conventions: ``home_spread`` is the home team's line, negative when the home team is
favoured. ``total`` is the game total. ``ml_home``/``ml_away`` are American odds.
``home_win_prob`` is the vig-free home win probability: proportional normalization of
the two American prices, or the source's own no-vig figure.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import stat
import statistics
import sys
import urllib.parse
import urllib.request
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

VERSION = "market-eval-history-671-v1"
DEFAULT_STORE = Path("data/raw/external/market-eval/historical-671")
DEFAULT_OUT_ROOT = Path("data/processed/market-eval-671")
DEFAULT_SCHEDULE_ROOT = Path("data/raw/m12-sdv")
USE = "evaluation_only_never_training"

FIRST_END_YEAR = 2015  # 2014-15
LAST_END_YEAR = 2026  # 2025-26
AC_END_YEARS = (2022, 2023, 2024, 2025, 2026)  # 2021-22 .. 2025-26
AC_FLOOR = 0.98
NBA_TEAM_MIN, NBA_TEAM_MAX = 1610612737, 1610612766
DOWNLOAD_HOSTS = ("raw.githubusercontent.com", "huggingface.co", "web.archive.org")
REDIRECT_HOST_SUFFIXES = (".hf.co", ".huggingface.co")

MARKETS = ("spread", "total", "moneyline")
PHASES = ("open", "close")

# Plausibility bounds; quotes outside them are flagged, never repaired.
MAX_ABS_SPREAD = 25.0
TOTAL_RANGE = (150.0, 300.0)
# Cross-source outlier rule: skip a candidate whose value is further than this from the
# median of at least two other sources' values for the same game, market and phase.
OUTLIER_TOL = {"spread": 3.0, "total": 6.0, "moneyline": 0.15}
# Spread/moneyline self-consistency: with |home_spread| >= this, the moneyline must
# favour the same side.
CONFLICT_MIN_SPREAD = 3.0


@dataclass(frozen=True)
class PinnedSource:
    key: str
    source_id: str
    kind: str
    end_year: int | None
    url: str
    sha256: str
    size: int
    provenance: str
    rights: str
    espn_derived: bool = False


_SBR_URL = (
    "https://web.archive.org/web/{stamp}id_/https://sportsbookreviewsonline.com/"
    "scoresoddsarchives/nba/nba%20odds%20{season}.xlsx"
)
_SBR_RIGHTS = (
    "SBR terms (Wayback 2024-04-21): 'You may not use or reproduce any content or materials "
    "on our website without our express written consent.' Pinned from Wayback under the "
    "2026-12-16 maintainer decision: private, noncommercial, eval-only, no redistribution."
)
_SBR_PINS = (
    (
        2015,
        "20230123013506",
        "9a9a6f34c615ba802b7df89bc7347693c526310f63c05cacba88fc9f798d891f",
        185154,
    ),
    (
        2016,
        "20230123013503",
        "817f8538b4ac5a13cd5f1fe9c6cd64467b05b581a6865bfbdce17a0db089b425",
        185196,
    ),
    (
        2017,
        "20230123013528",
        "aa4b15fa01504dd36b71c2f5f99698a1c46826e9f292188306a811c69cd0f659",
        184921,
    ),
    (
        2018,
        "20230123013501",
        "3aa394a83c87169f17206a0d7179d8fe540c8da2e530585e353daaf9bff73f6c",
        185383,
    ),
    (
        2019,
        "20230123013502",
        "a1e6c3bc472208b75a1c14a4f1fd12df25809ba3bb794c194dc3f9cc5e249b82",
        184148,
    ),
    (
        2020,
        "20230123013521",
        "f30cf77496629190bdb9b050625bc1fd66805fac90030fc99b365974abcdf3da",
        161401,
    ),
    (
        2021,
        "20230123013525",
        "3a0762457f980a8a44394d3a63a480205e16f73dd933fd2cf6c5f77c0cc6ec0f",
        167504,
    ),
    (
        2022,
        "20230123013503",
        "23f287c2723db80ed3978557d37f34f5b7957cf638d709ad2923282aae6d09f4",
        183871,
    ),
    (
        2023,
        "20230123013519",
        "29ee5af73be64b3c4d2a50ae07dd3a1593e6ab90975ab6ed7ce5dbb2c9dbab28",
        95253,
    ),
)
_YAHOO_COMMIT = "f1928affbc3953b24c289bf2fd056b54257f242e"
_YAHOO_PINS = (
    (2022, "2021", "47c678f4bae048dc6099e6ca1f2c75a143ac06a7e661b5df86d44e30a43823ea", 341080),
    (2023, "2022", "1405d3cab397a68f984970e811e60d0a8101fb3763398c7459ee7138293c9cb1", 347492),
    (2024, "2023", "ab265bb6cb2cd1e857e021b2993f3f422505a10f3ab35e9d5cc9787ed068a0e4", 328565),
    (2025, "2024", "a9cce161a7752f483f23aa4be039b139b0bd21c7442de23427984cc941aefe61", 347061),
)
_HOOPR_COMMIT = "07d02d1f9601bf156b2df1e618171e364d0de5d5"

SOURCES: tuple[PinnedSource, ...] = (
    *(
        PinnedSource(
            key=f"sbr-{end - 1}-{str(end)[2:]}",
            source_id="sbr_xlsx",
            kind="sbr_xlsx",
            end_year=end,
            url=_SBR_URL.format(stamp=stamp, season=f"{end - 1}-{str(end)[2:]}"),
            sha256=digest,
            size=size,
            provenance="SportsBookReviewsOnline season archive (book and close definition "
            "undocumented); Wayback capture " + stamp,
            rights=_SBR_RIGHTS,
        )
        for end, stamp, digest, size in _SBR_PINS
    ),
    PinnedSource(
        key="hoopr-oddsapi-close",
        source_id="oddsapi_consensus",
        kind="hoopr_parquet",
        end_year=None,
        url="https://raw.githubusercontent.com/sportsdataverse/hoopR-nba-data/"
        f"{_HOOPR_COMMIT}/nba/betting_lines/closing_lines_odds_api.parquet",
        sha256="b58911bf54af2cff9f33b214787cf90a8e8545ebe4b807e11569e178f542ede7",
        size=117581,
        provenance="The Odds API multi-book consensus (median) closing spread and total, last "
        "snapshot before Odds API commence_time; built by sportsdataverse/hoopR-nba-data",
        rights="hoopR-nba-data README: the CC BY license does not cover betting lines or odds; "
        "The Odds API terms bar redistribution as a raw data product. Private eval-only use.",
    ),
    PinnedSource(
        key="minmaxxxer-2024-25",
        source_id="flashscore_consensus",
        kind="minmaxxxer_csv",
        end_year=2025,
        url="https://huggingface.co/datasets/minmaxxxer/nba-closing-lines-ats-2024-25/resolve/"
        "590ecd2f12c117ed557788792b82935b68e7d835/nba_2024_25_closing_lines_ats.csv",
        sha256="e756b4c09c3ac56070f95ad8b6de78fc1b95a1df1049825a5f329d7ce57968cc",
        size=326163,
        provenance="minmaxxxer Hugging Face dataset: median consensus across bookmakers, "
        "opening and latest-as-closing lines; moneyline as no-vig probability",
        rights="Dataset card: CC BY 4.0 (upstream bookmaker/aggregator rights not asserted).",
    ),
    PinnedSource(
        key="minmaxxxer-2025-26",
        source_id="flashscore_consensus",
        kind="minmaxxxer_csv",
        end_year=2026,
        url="https://huggingface.co/datasets/minmaxxxer/nba-closing-lines-ats-2025-26/resolve/"
        "e0e54a9cb67ae1264068652b9a34523ab64e48ee/nba_2025_26_closing_lines_ats.csv",
        sha256="9ff4950cd96dc97da58dd64632444e5865d39f1e02a0673533a924f895d1ecae",
        size=326818,
        provenance="minmaxxxer Hugging Face dataset: median consensus across bookmakers, "
        "opening and latest-as-closing lines; moneyline as no-vig probability",
        rights="Dataset card: CC BY 4.0 (upstream bookmaker/aggregator rights not asserted).",
    ),
    *(
        PinnedSource(
            key=f"yahoo-mgm-{end - 1}-{str(end)[2:]}",
            source_id="yahoo_betmgm",
            kind="yahoo_csv",
            end_year=end,
            url=f"https://raw.githubusercontent.com/csdurfee/scrape_yahoo_odds/{_YAHOO_COMMIT}/"
            f"yahoo_scrapes/{folder}/odds.csv",
            sha256=digest,
            size=size,
            provenance="csdurfee/scrape_yahoo_odds: BetMGM pregame lines archived on Yahoo "
            "(closing as displayed after the game; no timestamps)",
            rights="GitHub repo has no license; Kaggle mirror says CC BY-SA 4.0, which does not "
            "clear Yahoo/BetMGM rights. Private eval-only use.",
        )
        for end, folder, digest, size in _YAHOO_PINS
    ),
    PinnedSource(
        key="llimllib-espn-2025-26",
        source_id="espn_books",
        kind="llimllib_parquet",
        end_year=2026,
        url="https://basketball-data.billmill.org/nba/nba.duckdb (DuckDB COPY of "
        "nba.betting_lines WHERE season BETWEEN 2022 AND 2026; llimllib/nba_data@5e0a866)",
        sha256="7142629b3923a93b5b72136f7bdf21c45d26a7fabd1bc97d71083a0416fbb9f6",
        size=127668,
        provenance="llimllib/nba_data betting_lines; only ESPN providers 100 (DraftKings) and "
        "58 (ESPN BET) are read, from ESPN's odds API open/close blocks",
        rights="No license in llimllib/nba_data; ESPN-derived (Disney terms caution). Gap fill "
        "only, per the 2026-12-16 maintainer decision.",
        espn_derived=True,
    ),
)

# Line-of-record precedence, fixed before any BIL comparison (ADR-0084). Timestamped
# multi-book consensus first, then other consensus, single named books, SBR, and the
# ESPN-derived books last (gap fill only).
PRECEDENCE: dict[tuple[str, str], tuple[str, ...]] = {
    ("spread", "close"): (
        "oddsapi_consensus",
        "flashscore_consensus",
        "yahoo_betmgm",
        "sbr_xlsx",
        "espn_draftkings",
        "espn_espnbet",
    ),
    ("total", "close"): (
        "oddsapi_consensus",
        "flashscore_consensus",
        "yahoo_betmgm",
        "sbr_xlsx",
        "espn_draftkings",
        "espn_espnbet",
    ),
    ("moneyline", "close"): (
        "flashscore_consensus",
        "yahoo_betmgm",
        "sbr_xlsx",
        "espn_draftkings",
        "espn_espnbet",
    ),
    ("spread", "open"): ("sbr_xlsx", "flashscore_consensus", "espn_draftkings", "espn_espnbet"),
    ("total", "open"): ("sbr_xlsx", "flashscore_consensus", "espn_draftkings", "espn_espnbet"),
    ("moneyline", "open"): ("flashscore_consensus", "espn_draftkings", "espn_espnbet"),
}
ESPN_SOURCE_IDS = frozenset({"espn_draftkings", "espn_espnbet"})
_ESPN_PROVIDERS = {"100": "espn_draftkings", "58": "espn_espnbet"}


# --------------------------------------------------------------------------- store


def _write_object(store: Path, payload: bytes, suffix: str) -> tuple[str, Path, bool]:
    digest = sha256(payload).hexdigest()
    dest = store / "objects" / digest[:2] / f"{digest}{suffix}"
    if dest.exists():
        if sha256(dest.read_bytes()).hexdigest() != digest:
            raise ValueError(f"corrupt existing object at {dest}")
        return digest, dest, False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.tmp")
    with open(tmp, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    os.replace(tmp, dest)
    return digest, dest, True


def _suffix(source: PinnedSource) -> str:
    return {
        "sbr_xlsx": ".xlsx",
        "hoopr_parquet": ".parquet",
        "llimllib_parquet": ".parquet",
        "minmaxxxer_csv": ".csv",
        "yahoo_csv": ".csv",
    }[source.kind]


def object_path(store: Path, source: PinnedSource) -> Path:
    return store / "objects" / source.sha256[:2] / f"{source.sha256}{_suffix(source)}"


def _index_local(dirs: Sequence[Path], wanted: set[str]) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for root in dirs:
        for path in sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink()):
            if path.stat().st_size > 50_000_000:
                continue
            digest = sha256(path.read_bytes()).hexdigest()
            if digest in wanted and digest not in found:
                found[digest] = path
    return found


def _allowed_url(url: str, *, redirect: bool = False) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https":
        return False
    if host in DOWNLOAD_HOSTS:
        return True
    # Hugging Face `resolve/` URLs redirect to its own CDN; nothing else may.
    return redirect and any(host.endswith(suffix) for suffix in REDIRECT_HOST_SUFFIXES)


class _AllowListRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(  # type: ignore[no-untyped-def]
        self, req, fp, code, msg, headers, newurl
    ):
        if not _allowed_url(newurl, redirect=True):
            raise ValueError(f"refusing redirect to non-allow-listed URL: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str) -> bytes:
    if not _allowed_url(url):
        raise ValueError(f"refusing download from non-allow-listed URL: {url}")
    opener = urllib.request.build_opener(_AllowListRedirect)
    request = urllib.request.Request(url, headers={"User-Agent": "bil-research-pin/1"})
    with opener.open(request, timeout=60) as response:
        data: bytes = response.read()
    return data


def pin_sources(
    store: Path,
    *,
    local_dirs: Sequence[Path] = (),
    download: bool = False,
    sources: Sequence[PinnedSource] = SOURCES,
) -> dict[str, Any]:
    """Copy every pinned source into the store; any hash mismatch is fatal."""
    local = _index_local(local_dirs, {s.sha256 for s in sources})
    entries: list[dict[str, Any]] = []
    missing: list[str] = []
    for source in sources:
        dest = object_path(store, source)
        how = "already_pinned"
        if not dest.exists():
            payload: bytes | None = None
            if source.sha256 in local:
                payload, how = local[source.sha256].read_bytes(), "local_copy"
            elif download and source.url.startswith("https://") and " " not in source.url:
                payload, how = _download(source.url), "download"
            if payload is None:
                missing.append(source.key)
                continue
            if sha256(payload).hexdigest() != source.sha256 or len(payload) != source.size:
                raise ValueError(f"{source.key}: bytes do not match the pinned SHA-256/size")
            _write_object(store, payload, _suffix(source))
        elif sha256(dest.read_bytes()).hexdigest() != source.sha256:
            raise ValueError(f"{source.key}: stored object is corrupt")
        entries.append(
            {
                "key": source.key,
                "source_id": source.source_id,
                "sha256": source.sha256,
                "bytes": source.size,
                "object": str(dest.relative_to(store)),
                "url": source.url,
                "how": how,
            }
        )
    manifest = {
        "version": VERSION,
        "use": USE,
        "pinned": entries,
        "missing": missing,
    }
    manifest_path = store / "pins.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = manifest_path.with_name(f".pins.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, manifest_path)
    return manifest


def _load_object(store: Path, source: PinnedSource) -> bytes:
    path = object_path(store, source)
    payload = path.read_bytes()
    if sha256(payload).hexdigest() != source.sha256:
        raise ValueError(f"{source.key}: object differs from its pin")
    return payload


# ------------------------------------------------------------------------ schedule


@dataclass(frozen=True)
class Game:
    game_id: str
    end_year: int
    season_type: str
    segment: str
    game_date: date
    home: str
    away: str
    home_pts: int | None
    away_pts: int | None


@dataclass
class Schedule:
    games: dict[str, Game]
    by_key: dict[tuple[date, str, str], list[str]]
    espn_to_nba: dict[str, str]
    yahoo_to_nba: dict[str, str]
    espn_fallback: dict[str, tuple[date, str, str]]
    names: dict[str, str] = field(default_factory=dict)

    def lookup(
        self, day: date, home: str, away: str, *, slack: int = 1, neutral: bool = False
    ) -> tuple[str, str, bool] | None:
        """(game_id, method, swapped) for a unique date/team match, else None."""
        for offset in [0] + [d for k in range(1, slack + 1) for d in (-k, k)]:
            when = day + timedelta(days=offset)
            hits = [(g, False) for g in self.by_key.get((when, home, away), [])]
            if neutral:
                hits += [(g, True) for g in self.by_key.get((when, away, home), [])]
            if len(hits) == 1:
                method = "date_teams" if offset == 0 else "date_teams_slack1"
                return hits[0][0], method + ("_neutral_swap" if hits[0][1] else ""), hits[0][1]
            if len(hits) > 1:
                return None
        return None


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


# Short and alternate names seen in the sources, keyed by their normalized form.
_EXTRA_NAMES = {
    "atlanta": "ATL",
    "boston": "BOS",
    "brooklyn": "BKN",
    "charlotte": "CHA",
    "chicago": "CHI",
    "cleveland": "CLE",
    "dallas": "DAL",
    "denver": "DEN",
    "detroit": "DET",
    "goldenstate": "GSW",
    "houston": "HOU",
    "indiana": "IND",
    "laclippers": "LAC",
    "lalakers": "LAL",
    "losangelesclippers": "LAC",
    "memphis": "MEM",
    "miami": "MIA",
    "milwaukee": "MIL",
    "minnesota": "MIN",
    "neworleans": "NOP",
    "neworleanspelicans": "NOP",
    "newyork": "NYK",
    "oklahomacity": "OKC",
    "orlando": "ORL",
    "philadelphia": "PHI",
    "phoenix": "PHX",
    "portland": "POR",
    "sacramento": "SAC",
    "sanantonio": "SAS",
    "toronto": "TOR",
    "utah": "UTA",
    "washington": "WAS",
}


def _segment(season_type: str) -> str:
    return {
        "regular-season": "regular",
        "play-in": "playin_playoffs",
        "playoffs": "playin_playoffs",
        "nba-cup": "cup_final",
    }[season_type]


def load_schedule(root: Path, end_years: Iterable[int]) -> Schedule:
    import duckdb  # pilot extra; imported lazily like other ledger builders

    games: dict[str, Game] = {}
    by_key: dict[tuple[date, str, str], list[str]] = defaultdict(list)
    espn_to_nba: dict[str, str] = {}
    yahoo_to_nba: dict[str, str] = {}
    espn_fallback: dict[str, tuple[date, str, str]] = {}
    names: dict[str, str] = dict(_EXTRA_NAMES)
    with duckdb.connect() as db:
        for year in sorted(set(end_years)):
            nba = root / f"nba_schedule_{year}.parquet"
            if not nba.exists():
                raise FileNotFoundError(f"canonical schedule missing: {nba}")
            rows = db.execute(
                f"""
                SELECT game_id, season_type, game_date, home_team_abbreviation,
                       away_team_abbreviation, home_team_name, away_team_name,
                       home_pts, away_pts
                FROM read_parquet(?)
                WHERE season_type IN ('regular-season','play-in','playoffs','nba-cup')
                  AND home_team_id BETWEEN {NBA_TEAM_MIN} AND {NBA_TEAM_MAX}
                  AND away_team_id BETWEEN {NBA_TEAM_MIN} AND {NBA_TEAM_MAX}
                """,
                [str(nba)],
            ).fetchall()
            for gid, kind, day, home, away, home_nm, away_nm, hpts, apts in rows:
                game = Game(
                    str(gid),
                    year,
                    str(kind),
                    _segment(str(kind)),
                    date.fromisoformat(str(day)[:10]),
                    str(home),
                    str(away),
                    int(hpts) if hpts is not None else None,
                    int(apts) if apts is not None else None,
                )
                games[game.game_id] = game
                by_key[(game.game_date, game.home, game.away)].append(game.game_id)
                names.setdefault(_norm(str(home_nm)), game.home)
                names.setdefault(_norm(str(away_nm)), game.away)
            xwalk = root / "crosswalk" / f"nba_schedule_crosswalk_{year}.parquet"
            if xwalk.exists():
                for espn_id, nba_id, yahoo_id in db.execute(
                    """
                    SELECT espn_game_id, nba_game_id, yahoo_game_id FROM read_parquet(?)
                    WHERE match_confidence = 1 AND nba_game_id IS NOT NULL
                    """,
                    [str(xwalk)],
                ).fetchall():
                    if espn_id:
                        espn_to_nba.setdefault(str(espn_id), str(nba_id))
                    if yahoo_id:
                        yahoo_to_nba.setdefault(str(yahoo_id), str(nba_id))
            espn = root / "espn" / f"nba_schedule_{year}.parquet"
            if espn.exists():
                for espn_id, day, home_nm, away_nm in db.execute(
                    """
                    SELECT id::VARCHAR, game_date::VARCHAR, home_display_name,
                           away_display_name
                    FROM read_parquet(?)
                    """,
                    [str(espn)],
                ).fetchall():
                    home = names.get(_norm(str(home_nm)))
                    away = names.get(_norm(str(away_nm)))
                    if home and away and day:
                        espn_fallback[str(espn_id)] = (date.fromisoformat(day[:10]), home, away)
    return Schedule(games, dict(by_key), espn_to_nba, yahoo_to_nba, espn_fallback, names)


# -------------------------------------------------------------------------- quotes


@dataclass
class Quote:
    game_id: str
    source_id: str
    source_key: str
    phase: str
    home_spread: float | None = None
    total: float | None = None
    ml_home: float | None = None
    ml_away: float | None = None
    home_win_prob: float | None = None
    quote_clock_utc: str | None = None
    reference_clock_utc: str | None = None
    clock_basis: str = "source_label_only"
    join_method: str = ""
    source_ref: str = ""
    flags: list[str] = field(default_factory=list)


def american_to_prob(home: float, away: float) -> float | None:
    """Vig-free home win probability from an American price pair."""

    def implied(price: float) -> float | None:
        if price >= 100:
            return 100.0 / (price + 100.0)
        if price <= -100:
            return -price / (-price + 100.0)
        return None

    ph, pa = implied(home), implied(away)
    if ph is None or pa is None or ph + pa <= 0:
        return None
    return ph / (ph + pa)


def _float(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text == "" or text.lower() in {"nl", "none", "nan", "null"}:
        return None
    if text.lower() == "pk":
        return 0.0
    try:
        return float(text)
    except ValueError:
        return None


@dataclass
class ParseStats:
    counts: Counter[str] = field(default_factory=Counter)

    def add(self, key: str, n: int = 1) -> None:
        self.counts[key] += n


# SBR xlsx ------------------------------------------------------------------------

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def read_xlsx_rows(payload: bytes) -> list[dict[str, str]]:
    """First worksheet as header-keyed string rows (stdlib only)."""
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
            for item in root.findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in item.iter(f"{{{_NS['m']}}}t")))
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    grid: list[dict[str, str]] = []
    for row in sheet.iter(f"{{{_NS['m']}}}row"):
        cells: dict[str, str] = {}
        for cell in row.findall("m:c", _NS):
            col = re.sub(r"\d", "", cell.get("r", ""))
            kind = cell.get("t")
            value = cell.find("m:v", _NS)
            if kind == "inlineStr":
                text = "".join(t.text or "" for t in cell.iter(f"{{{_NS['m']}}}t"))
            elif value is None or value.text is None:
                continue
            elif kind == "s":
                text = shared[int(value.text)]
            else:
                text = value.text
            cells[col] = text.strip()
        grid.append(cells)
    if not grid:
        return []
    header = grid[0]
    return [{header[c]: v for c, v in cells.items() if c in header} for cells in grid[1:]]


def _sbr_line(visitor: str | None, home: str | None) -> tuple[float | None, float | None, str]:
    """(home_spread, total, status) for one SBR Open/Close column pair.

    The favourite's row carries the unsigned spread and the other row the total; the
    total is the value >= 100. ``pk`` is a zero spread. Anything else is ambiguous.
    """
    v_raw, h_raw = (visitor or "").strip(), (home or "").strip()
    v, h = _float(v_raw), _float(h_raw)
    if v is None or h is None:
        return None, None, "missing"
    v_pk, h_pk = v_raw.lower() == "pk", h_raw.lower() == "pk"
    if v >= 100 and h < 100:
        return (0.0 if h_pk else -h), v, "ok"
    if h >= 100 and v < 100:
        return (0.0 if v_pk else v), h, "ok"
    if v_pk or h_pk:
        return 0.0, None, "pk_total_unreadable"
    return None, None, "ambiguous"


def parse_sbr(
    payload: bytes, source: PinnedSource, schedule: Schedule, stats: ParseStats
) -> list[Quote]:
    assert source.end_year is not None
    rows = read_xlsx_rows(payload)
    year = source.end_year - 1
    last_mmdd = -1
    dated: list[tuple[date, dict[str, str]]] = []
    for row in rows:
        mmdd = int(float(row.get("Date", "0") or 0))
        if mmdd <= 0:
            stats.add("sbr_rows_without_date")
            continue
        if last_mmdd >= 0 and mmdd < last_mmdd and last_mmdd >= 900 and mmdd < 900:
            year += 1  # wrap from autumn into the new calendar year
        last_mmdd = mmdd
        dated.append((date(year, mmdd // 100, mmdd % 100), row))
    quotes: list[Quote] = []
    i = 0
    while i < len(dated):
        day, first = dated[i]
        nxt = dated[i + 1][1] if i + 1 < len(dated) else None
        vh, vh_next = first.get("VH"), (nxt or {}).get("VH")
        if nxt is None or not ((vh == "V" and vh_next == "H") or (vh == "N" and vh_next == "N")):
            stats.add("sbr_orphan_rows")
            i += 1
            continue
        i += 2
        neutral = vh == "N"
        away = schedule.names.get(_norm(first.get("Team", "")))
        home = schedule.names.get(_norm(nxt.get("Team", "")))
        if away is None or home is None:
            stats.add("sbr_unknown_team")
            continue
        hit = schedule.lookup(day, home, away, neutral=neutral)
        if hit is None:
            stats.add("sbr_unjoined_pairs")
            continue
        game_id, method, swapped = hit
        game = schedule.games[game_id]
        finals = (_float(first.get("Final")), _float(nxt.get("Final")))
        canon = (game.home_pts, game.away_pts) if swapped else (game.away_pts, game.home_pts)
        if None not in finals and None not in canon and finals != canon:
            stats.add("sbr_final_score_mismatch")  # counted only; SBR has score typos
        ref = f"{source.key}:{first.get('Rot', '')}/{nxt.get('Rot', '')}:{day.isoformat()}"
        ml_v, ml_h = _float(first.get("ML")), _float(nxt.get("ML"))
        for phase, column in (("open", "Open"), ("close", "Close")):
            spread, total, status = _sbr_line(first.get(column), nxt.get(column))
            stats.add(f"sbr_{phase}_{status}")
            quote = Quote(game_id, source.source_id, source.key, phase, join_method=method)
            quote.source_ref = ref
            quote.home_spread = spread
            quote.total = total
            if phase == "close" and ml_v is not None and ml_h is not None:
                quote.ml_home, quote.ml_away = ml_h, ml_v
            if swapped:
                quote.home_spread = None if spread is None else -spread
                quote.ml_home, quote.ml_away = quote.ml_away, quote.ml_home
            quotes.append(quote)
    return quotes


# hoopR Odds API consensus ----------------------------------------------------------


def _iso(text: str) -> datetime:
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"naive timestamp {text!r}")
    return parsed.astimezone(UTC)


def parse_hoopr(
    payload: bytes, source: PinnedSource, schedule: Schedule, stats: ParseStats, tmp: Path
) -> list[Quote]:
    import duckdb

    path = tmp / f"{source.sha256}.parquet"
    path.write_bytes(payload)
    with duckdb.connect() as db:
        rows = db.execute(
            """
            SELECT game_id::VARCHAR, home_point, over_under, commence_time, snapshot,
                   match_method, n_books
            FROM read_parquet(?)
            """,
            [str(path)],
        ).fetchall()
    path.unlink()
    quotes: list[Quote] = []
    for espn_id, home_point, total, commence, snapshot, method, n_books in rows:
        if method != "exact":
            stats.add("hoopr_rejected_non_exact_match")
            continue
        if not commence or not snapshot:
            stats.add("hoopr_rejected_missing_clock")
            continue
        snap, start = _iso(snapshot), _iso(commence)
        if not snap < start:
            stats.add("hoopr_rejected_snapshot_not_before_commence")
            continue
        game_id = schedule.espn_to_nba.get(espn_id)
        join = "espn_crosswalk"
        if game_id is None and espn_id in schedule.espn_fallback:
            day, home, away = schedule.espn_fallback[espn_id]
            hit = schedule.lookup(day, home, away, slack=0)
            if hit is not None:
                game_id, join = hit[0], "espn_schedule_date_teams"
        if game_id is None or game_id not in schedule.games:
            stats.add("hoopr_unjoined")
            continue
        quote = Quote(game_id, source.source_id, source.key, "close", join_method=join)
        quote.home_spread = None if home_point is None else float(home_point)
        quote.total = None if total is None else float(total)
        quote.quote_clock_utc = snap.isoformat().replace("+00:00", "Z")
        quote.reference_clock_utc = start.isoformat().replace("+00:00", "Z")
        quote.clock_basis = "snapshot_before_oddsapi_commence"
        quote.source_ref = f"{source.key}:espn={espn_id}:books={n_books}"
        quotes.append(quote)
    return quotes


# minmaxxxer consensus ----------------------------------------------------------------


def parse_minmaxxxer(
    payload: bytes, source: PinnedSource, schedule: Schedule, stats: ParseStats
) -> list[Quote]:
    quotes: list[Quote] = []
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8"))):
        home = schedule.names.get(_norm(row.get("home_team", "")))
        away = schedule.names.get(_norm(row.get("away_team", "")))
        if home is None or away is None:
            stats.add("minmaxxxer_unknown_team")
            continue
        hit = schedule.lookup(date.fromisoformat(row["date_et"]), home, away)
        if hit is None:
            stats.add("minmaxxxer_unjoined")
            continue
        for phase in PHASES:
            quote = Quote(hit[0], source.source_id, source.key, phase, join_method=hit[1])
            quote.home_spread = _float(row.get(f"{phase}_spread_home"))
            quote.total = _float(row.get(f"{phase}_total"))
            quote.home_win_prob = _float(row.get(f"{phase}_home_win_prob"))
            quote.reference_clock_utc = row.get("start_time_utc") or None
            quote.source_ref = f"{source.key}:{row.get('game_id', '')}"
            quotes.append(quote)
    return quotes


# Yahoo / BetMGM ------------------------------------------------------------------


def parse_yahoo(
    payload: bytes, source: PinnedSource, schedule: Schedule, stats: ParseStats
) -> list[Quote]:
    quotes: list[Quote] = []
    for row in csv.DictReader(io.StringIO(payload.decode("utf-8"))):
        yahoo_id = row.get("game_id", "")
        game_id = schedule.yahoo_to_nba.get(yahoo_id)
        join = "yahoo_crosswalk"
        if game_id is None:
            home = schedule.names.get(_norm(row.get("home_team", "")))
            away = schedule.names.get(_norm(row.get("away_team", "")))
            day = (row.get("game_date") or "")[:10]
            hit = (
                schedule.lookup(date.fromisoformat(day), home, away)
                if home and away and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
                else None
            )
            if hit is None:
                stats.add("yahoo_unjoined")
                continue
            game_id, join = hit[0], hit[1]
        if game_id not in schedule.games:
            stats.add("yahoo_unjoined")
            continue
        quote = Quote(game_id, source.source_id, source.key, "close", join_method=join)
        spread = _float(row.get("spread_home_points"))
        total = _float(row.get("total_over_points"))
        # The spread/total columns are sometimes a live line; keep them only when they
        # match the row's own pregame summary ("-5.5, O/U 221.5" or "O/U 221.5").
        pregame = _YAHOO_PREGAME_RE.match((row.get("pregame_odds") or "").strip())
        if pregame is None:
            stats.add("yahoo_no_pregame_summary")
            spread = total = None
        else:
            fav = abs(float(pregame.group(1))) if pregame.group(1) else 0.0
            if spread is not None and abs(spread) != fav:
                stats.add("yahoo_spread_not_pregame")
                spread = None
            if total is not None and total != float(pregame.group(2)):
                stats.add("yahoo_total_not_pregame")
                total = None
        quote.home_spread, quote.total = spread, total
        ml_h, ml_a = _float(row.get("money_home_odds")), _float(row.get("money_away_odds"))
        if ml_h is not None and ml_a is not None:
            quote.ml_home, quote.ml_away = ml_h, ml_a
        quote.source_ref = f"{source.key}:{yahoo_id}"
        quotes.append(quote)
    return quotes


_YAHOO_PREGAME_RE = re.compile(r"^(?:([+-]?\d+(?:\.\d+)?),\s*)?O/U\s+(\d+(?:\.\d+)?)$")


# llimllib ESPN books ------------------------------------------------------------------


def parse_llimllib(
    payload: bytes, source: PinnedSource, schedule: Schedule, stats: ParseStats, tmp: Path
) -> list[Quote]:
    import duckdb

    path = tmp / f"{source.sha256}.parquet"
    path.write_bytes(payload)
    with duckdb.connect() as db:
        rows = db.execute(
            """
            SELECT game_id, provider_id, season,
                   open_spread, open_total, open_home_moneyline, open_away_moneyline,
                   close_spread, close_total, close_home_moneyline, close_away_moneyline,
                   espn_event_id
            FROM read_parquet(?)
            WHERE provider_id IN ('100', '58')
            """,
            [str(path)],
        ).fetchall()
    path.unlink()
    quotes: list[Quote] = []
    for row in rows:
        game_id, provider, season = str(row[0]), str(row[1]), row[2]
        if season != source.end_year:
            stats.add("llimllib_other_season")
            continue
        if game_id not in schedule.games:
            stats.add("llimllib_unjoined")
            continue
        for phase, base in (("open", 3), ("close", 7)):
            quote = Quote(
                game_id, _ESPN_PROVIDERS[provider], source.key, phase, join_method="nba_game_id"
            )
            spread, total, ml_h, ml_a = row[base : base + 4]
            quote.home_spread = None if spread is None else float(spread)
            quote.total = None if total is None else float(total)
            if ml_h is not None and ml_a is not None:
                quote.ml_home, quote.ml_away = float(ml_h), float(ml_a)
            quote.source_ref = f"{source.key}:espn={row[11]}:provider={provider}"
            quotes.append(quote)
    return quotes


# ------------------------------------------------------------------- validation


def _dedupe(quotes: list[Quote], stats: ParseStats) -> list[Quote]:
    """One quote per (game, source, phase); identical repeats collapse, conflicts drop."""
    groups: dict[tuple[str, str, str], list[Quote]] = defaultdict(list)
    for quote in quotes:
        groups[(quote.game_id, quote.source_id, quote.phase)].append(quote)
    kept: list[Quote] = []
    for key, group in sorted(groups.items()):
        values = {(q.home_spread, q.total, q.ml_home, q.ml_away, q.home_win_prob) for q in group}
        if len(group) == 1:
            kept.append(group[0])
        elif len(values) == 1:
            stats.add(f"dedupe_identical_{key[1]}", len(group) - 1)
            kept.append(group[0])
        else:
            stats.add(f"dedupe_conflict_dropped_{key[1]}", len(group))
    return kept


def _flag(quote: Quote) -> None:
    if quote.ml_home is not None and quote.ml_away is not None and quote.home_win_prob is None:
        quote.home_win_prob = american_to_prob(quote.ml_home, quote.ml_away)
        if quote.home_win_prob is None:
            quote.flags.append("moneyline_invalid")
    if quote.home_spread is not None and abs(quote.home_spread) > MAX_ABS_SPREAD:
        quote.flags.append("spread_out_of_range")
    if quote.total is not None and not TOTAL_RANGE[0] <= quote.total <= TOTAL_RANGE[1]:
        quote.flags.append("total_out_of_range")
    if quote.home_win_prob is not None and not 0.0 < quote.home_win_prob < 1.0:
        quote.flags.append("moneyline_invalid")
    if (
        quote.home_spread is not None
        and quote.home_win_prob is not None
        and abs(quote.home_spread) >= CONFLICT_MIN_SPREAD
        and (quote.home_spread < 0) != (quote.home_win_prob > 0.5)
    ):
        quote.flags.append("spread_moneyline_conflict")


def _value(quote: Quote, market: str) -> float | None:
    if market == "spread":
        return quote.home_spread
    if market == "total":
        return quote.total
    return quote.home_win_prob


def _usable(quote: Quote, market: str) -> bool:
    bad = {
        "spread": {"spread_out_of_range", "spread_moneyline_conflict"},
        "total": {"total_out_of_range"},
        "moneyline": {"moneyline_invalid", "spread_moneyline_conflict"},
    }[market]
    return _value(quote, market) is not None and not bad.intersection(quote.flags)


def select_lines(quotes: Sequence[Quote], stats: ParseStats | None = None) -> list[dict[str, Any]]:
    """Line of record per game, market and phase under the fixed PRECEDENCE.

    ESPN-derived sources are gap fill only: they are considered, and vote, only when
    no other source has a usable quote. Among the voting pool, a candidate is an
    outlier when it is further than ``OUTLIER_TOL`` from the median of the whole pool
    (itself included), which needs at least three quotes; with fewer the precedence
    decides alone. If every pool member is an outlier there is no consensus and no
    line is emitted.
    """
    by_game: dict[tuple[str, str], list[Quote]] = defaultdict(list)
    for quote in quotes:
        by_game[(quote.game_id, quote.phase)].append(quote)
    lines: list[dict[str, Any]] = []
    for (game_id, phase), group in sorted(by_game.items()):
        for market in MARKETS:
            order = PRECEDENCE[(market, phase)]
            cands = [q for q in group if q.source_id in order and _usable(q, market)]
            cands.sort(key=lambda q: order.index(q.source_id))
            primary = [q for q in cands if q.source_id not in ESPN_SOURCE_IDS]
            pool = primary or cands
            pool_vals = [v for v in (_value(q, market) for q in pool) if v is not None]
            ref = statistics.median(pool_vals) if len(pool_vals) >= 3 else None
            chosen: Quote | None = None
            skipped: list[str] = []
            for cand in pool:
                value = _value(cand, market)
                assert value is not None
                if ref is not None and abs(value - ref) > OUTLIER_TOL[market]:
                    skipped.append(cand.source_id)
                    continue
                chosen = cand
                break
            if chosen is None:
                if cands and stats is not None:
                    stats.add(f"no_consensus_{market}_{phase}")
                continue
            value = _value(chosen, market)
            assert value is not None
            spread_vals = [_value(q, market) for q in cands]
            nums = [v for v in spread_vals if v is not None]
            lines.append(
                {
                    "game_id": game_id,
                    "market": market,
                    "phase": phase,
                    "value": value,
                    "ml_home": chosen.ml_home if market == "moneyline" else None,
                    "ml_away": chosen.ml_away if market == "moneyline" else None,
                    "source_id": chosen.source_id,
                    "source_key": chosen.source_key,
                    "espn_derived": chosen.source_id in ESPN_SOURCE_IDS,
                    "clock_basis": chosen.clock_basis,
                    "quote_clock_utc": chosen.quote_clock_utc,
                    "n_sources": len(nums),
                    "max_abs_disagreement": max(abs(v - value) for v in nums) if nums else 0.0,
                    "skipped_outliers": ",".join(skipped),
                }
            )
    return lines


# --------------------------------------------------------------------- coverage


def season_label(end_year: int) -> str:
    return f"{end_year - 1}-{str(end_year)[2:]}"


def coverage(
    schedule: Schedule, lines: Sequence[Mapping[str, Any]], quotes: Sequence[Quote]
) -> dict[str, Any]:
    have: dict[tuple[str, str], set[str]] = defaultdict(set)
    for line in lines:
        have[(str(line["market"]), str(line["phase"]))].add(str(line["game_id"]))
    by_source: dict[tuple[str, str, str], set[str]] = defaultdict(set)
    for quote in quotes:
        for market in MARKETS:
            if _usable(quote, market):
                by_source[(quote.source_id, market, quote.phase)].add(quote.game_id)
    denominators: dict[tuple[int, str], set[str]] = defaultdict(set)
    for game in schedule.games.values():
        denominators[(game.end_year, game.segment)].add(game.game_id)
        denominators[(game.end_year, "all")].add(game.game_id)
    table: list[dict[str, Any]] = []
    for (end_year, segment), denom in sorted(denominators.items()):
        for market in MARKETS:
            for phase in PHASES:
                joined = len(denom & have[(market, phase)])
                row: dict[str, Any] = {
                    "season": season_label(end_year),
                    "segment": segment,
                    "market": market,
                    "phase": phase,
                    "joined": joined,
                    "denominator": len(denom),
                    "pct": round(100.0 * joined / len(denom), 2) if denom else None,
                }
                if segment == "all":
                    row["by_source"] = {
                        src: len(denom & ids)
                        for (src, mkt, ph), ids in sorted(by_source.items())
                        if mkt == market and ph == phase and denom & ids
                    }
                table.append(row)
    ac: list[dict[str, Any]] = []
    for end_year in AC_END_YEARS:
        for market in MARKETS:
            found = [
                r
                for r in table
                if r["season"] == season_label(end_year)
                and r["segment"] == "all"
                and r["market"] == market
                and r["phase"] == "close"
            ]
            # A season absent from the build has no denominator and fails closed.
            n_joined = int(found[0]["joined"]) if found else 0
            n_denom = int(found[0]["denominator"]) if found else 0
            ac.append(
                {
                    "season": season_label(end_year),
                    "market": market,
                    "phase": "close",
                    "pct": found[0]["pct"] if found else None,
                    "pass": n_denom > 0 and n_joined / n_denom >= AC_FLOOR,
                }
            )
    return {"table": table, "acceptance": ac, "ac_pass": all(r["pass"] for r in ac)}


def agreement(quotes: Sequence[Quote]) -> list[dict[str, Any]]:
    """Pairwise closing-line agreement between sources (diagnostic only)."""
    index: dict[tuple[str, str], dict[str, Quote]] = defaultdict(dict)
    for quote in quotes:
        if quote.phase == "close":
            index[(quote.game_id, quote.phase)][quote.source_id] = quote
    pairs: dict[tuple[str, str, str], list[float]] = defaultdict(list)
    for group in index.values():
        ids = sorted(group)
        for i, a in enumerate(ids):
            for b in ids[i + 1 :]:
                for market in ("spread", "total"):
                    if _usable(group[a], market) and _usable(group[b], market):
                        va, vb = _value(group[a], market), _value(group[b], market)
                        assert va is not None and vb is not None
                        pairs[(a, b, market)].append(abs(va - vb))
    out: list[dict[str, Any]] = []
    for (a, b, market), diffs in sorted(pairs.items()):
        out.append(
            {
                "a": a,
                "b": b,
                "market": market,
                "n": len(diffs),
                "median_abs": statistics.median(diffs),
                "within_0_5": round(sum(d <= 0.5 for d in diffs) / len(diffs), 4),
                "within_1_0": round(sum(d <= 1.0 for d in diffs) / len(diffs), 4),
                "over_3_0": sum(d > 3.0 for d in diffs),
            }
        )
    return out


def _corr(pairs: Sequence[tuple[float, float]]) -> dict[str, Any]:
    if len(pairs) < 3:
        return {"n": len(pairs), "corr": None}
    xs, ys = zip(*pairs, strict=True)
    return {"n": len(pairs), "corr": round(statistics.correlation(xs, ys), 4)}


def sign_check(
    schedule: Schedule, lines: Sequence[Mapping[str, Any]], quotes: Sequence[Quote] = ()
) -> dict[str, Any]:
    """Correlation of home spreads with the home margin; every entry should be negative.

    Reported for the closing line of record and for each source and phase, so a source
    with a flipped sign convention shows up on its own.
    """

    def margin(game_id: str) -> float | None:
        game = schedule.games[game_id]
        if game.home_pts is None or game.away_pts is None:
            return None
        return float(game.home_pts - game.away_pts)

    record: list[tuple[float, float]] = []
    for line in lines:
        if line["market"] == "spread" and line["phase"] == "close":
            m = margin(str(line["game_id"]))
            if m is not None:
                record.append((float(line["value"]), m))
    per_source: dict[str, list[tuple[float, float]]] = defaultdict(list)
    for quote in quotes:
        m = margin(quote.game_id)
        if quote.home_spread is not None and m is not None:
            per_source[f"{quote.source_id}:{quote.phase}"].append((quote.home_spread, m))
    return {
        **_corr(record),
        "by_source": {key: _corr(pairs) for key, pairs in sorted(per_source.items())},
    }


def signs_ok(signs: Mapping[str, Any], min_n: int = 30) -> bool:
    """Every sign check with at least ``min_n`` games must correlate negatively."""
    entries = [signs, *signs.get("by_source", {}).values()]
    return all(e["corr"] is not None and e["corr"] < 0 for e in entries if e["n"] >= min_n)


# ------------------------------------------------------------------------ build

_QUOTE_COLUMNS = (
    ("game_id", "VARCHAR"),
    ("season", "VARCHAR"),
    ("segment", "VARCHAR"),
    ("source_id", "VARCHAR"),
    ("source_key", "VARCHAR"),
    ("espn_derived", "BOOLEAN"),
    ("phase", "VARCHAR"),
    ("home_spread", "DOUBLE"),
    ("total", "DOUBLE"),
    ("ml_home", "DOUBLE"),
    ("ml_away", "DOUBLE"),
    ("home_win_prob", "DOUBLE"),
    ("quote_clock_utc", "VARCHAR"),
    ("reference_clock_utc", "VARCHAR"),
    ("clock_basis", "VARCHAR"),
    ("join_method", "VARCHAR"),
    ("source_ref", "VARCHAR"),
    ("flags", "VARCHAR"),
)
_LINE_COLUMNS = (
    ("game_id", "VARCHAR"),
    ("season", "VARCHAR"),
    ("segment", "VARCHAR"),
    ("market", "VARCHAR"),
    ("phase", "VARCHAR"),
    ("value", "DOUBLE"),
    ("ml_home", "DOUBLE"),
    ("ml_away", "DOUBLE"),
    ("source_id", "VARCHAR"),
    ("source_key", "VARCHAR"),
    ("espn_derived", "BOOLEAN"),
    ("clock_basis", "VARCHAR"),
    ("quote_clock_utc", "VARCHAR"),
    ("n_sources", "INTEGER"),
    ("max_abs_disagreement", "DOUBLE"),
    ("skipped_outliers", "VARCHAR"),
)


def _write_parquet(
    path: Path, columns: Sequence[tuple[str, str]], rows: Sequence[Mapping[str, Any]]
) -> str:
    import duckdb

    staging = path.with_suffix(".jsonl")
    with open(staging, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps({name: row.get(name) for name, _ in columns}) + "\n")
    spec = "{" + ", ".join(f"'{name}': '{kind}'" for name, kind in columns) + "}"
    order = ", ".join(name for name, _ in columns)
    with duckdb.connect() as db:
        db.execute(
            f"COPY (SELECT {order} FROM read_json(?, columns={spec}, format='newline_delimited') "
            f"ORDER BY ALL) TO '{path}' (FORMAT parquet)",
            [str(staging)],
        )
    staging.unlink()
    return sha256(path.read_bytes()).hexdigest()


def build(
    store: Path,
    schedule_root: Path,
    out: Path,
    *,
    sources: Sequence[PinnedSource] = SOURCES,
    end_years: Sequence[int] = tuple(range(FIRST_END_YEAR, LAST_END_YEAR + 1)),
) -> dict[str, Any]:
    if out.exists() and any(out.iterdir()):
        raise FileExistsError(f"refusing to overwrite non-empty build directory {out}")
    out.mkdir(parents=True, exist_ok=True)
    schedule = load_schedule(schedule_root, end_years)
    stats = ParseStats()
    quotes: list[Quote] = []
    tmp = out / ".staging"
    tmp.mkdir()
    for source in sources:
        payload = _load_object(store, source)
        if source.kind == "sbr_xlsx":
            parsed = parse_sbr(payload, source, schedule, stats)
        elif source.kind == "hoopr_parquet":
            parsed = parse_hoopr(payload, source, schedule, stats, tmp)
        elif source.kind == "minmaxxxer_csv":
            parsed = parse_minmaxxxer(payload, source, schedule, stats)
        elif source.kind == "yahoo_csv":
            parsed = parse_yahoo(payload, source, schedule, stats)
        elif source.kind == "llimllib_parquet":
            parsed = parse_llimllib(payload, source, schedule, stats, tmp)
        else:  # pragma: no cover - registry is static
            raise ValueError(source.kind)
        stats.add(f"quotes_{source.key}", len(parsed))
        quotes.extend(parsed)
    tmp.rmdir()
    quotes = _dedupe(quotes, stats)
    for quote in quotes:
        _flag(quote)
        for flag in quote.flags:
            stats.add(f"flag_{flag}_{quote.source_id}")
    lines = select_lines(quotes, stats)

    def season_of(game_id: str) -> tuple[str, str]:
        game = schedule.games[game_id]
        return season_label(game.end_year), game.segment

    quote_rows = []
    for q in quotes:
        season, segment = season_of(q.game_id)
        quote_rows.append(
            {
                **q.__dict__,
                "season": season,
                "segment": segment,
                "espn_derived": q.source_id in ESPN_SOURCE_IDS,
                "flags": ",".join(sorted(set(q.flags))),
            }
        )
    line_rows = []
    for line in lines:
        season, segment = season_of(str(line["game_id"]))
        line_rows.append({**line, "season": season, "segment": segment})
    quotes_sha = _write_parquet(out / "quotes.parquet", _QUOTE_COLUMNS, quote_rows)
    lines_sha = _write_parquet(out / "lines.parquet", _LINE_COLUMNS, line_rows)
    report: dict[str, Any] = {
        "version": VERSION,
        "use": USE,
        "coverage": coverage(schedule, lines, quotes),
        "agreement_close": agreement(quotes),
        "sign_check_close_spread_vs_home_margin": sign_check(schedule, lines, quotes),
        "parse_stats": dict(sorted(stats.counts.items())),
    }
    sign_ok = signs_ok(report["sign_check_close_spread_vs_home_margin"])
    report["sign_ok"] = sign_ok
    (out / "coverage.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    manifest: dict[str, Any] = {
        "version": VERSION,
        "use": USE,
        "built_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "sources": [
            {
                "key": s.key,
                "source_id": s.source_id,
                "sha256": s.sha256,
                "url": s.url,
                "provenance": s.provenance,
                "rights": s.rights,
                "espn_derived": s.espn_derived,
            }
            for s in sources
        ],
        "precedence": {f"{m}:{p}": list(v) for (m, p), v in PRECEDENCE.items()},
        "outlier_tolerance": OUTLIER_TOL,
        "schedule_root": str(schedule_root),
        "end_years": list(end_years),
        "quotes_sha256": quotes_sha,
        "lines_sha256": lines_sha,
        "coverage_sha256": sha256((out / "coverage.json").read_bytes()).hexdigest(),
        "n_quotes": len(quote_rows),
        "n_lines": len(line_rows),
        "ac_pass": report["coverage"]["ac_pass"],
        "sign_ok": sign_ok,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def format_report(build_dir: Path) -> str:
    report = json.loads((build_dir / "coverage.json").read_text(encoding="utf-8"))
    cov = report["coverage"]
    lines = [f"{VERSION} — {build_dir}", "", "season   market     open%   close%"]
    for row in cov["table"]:
        if row["segment"] != "all" or row["phase"] != "close":
            continue
        open_row = next(
            r
            for r in cov["table"]
            if r["season"] == row["season"]
            and r["segment"] == "all"
            and r["market"] == row["market"]
            and r["phase"] == "open"
        )
        lines.append(
            f"{row['season']}  {row['market']:<9} {open_row['pct']:>7} {row['pct']:>8}"
            f"   (n={row['denominator']})"
        )
    lines.append("")
    verdict = "PASS" if cov["ac_pass"] else "FAIL"
    lines.append(
        f"AC (close spread/total/moneyline >= {AC_FLOOR:.0%}, 2021-22..2025-26): {verdict}"
    )
    for row in cov["acceptance"]:
        if not row["pass"]:
            lines.append(f"  below floor: {row['season']} {row['market']} {row['pct']}%")
    signs = report["sign_check_close_spread_vs_home_margin"]
    lines.append(
        f"sign check (corr of home spread with home margin; all must be < 0): {'OK' if report['sign_ok'] else 'FAIL'}"
    )
    lines.append(f"  close line of record: corr={signs['corr']} n={signs['n']}")
    for key, entry in signs["by_source"].items():
        lines.append(f"  {key}: corr={entry['corr']} n={entry['n']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    pin = commands.add_parser("pin", help="pin source files into the eval-only store")
    pin.add_argument("--store", type=Path, default=DEFAULT_STORE)
    pin.add_argument("--from", dest="local", type=Path, action="append", default=[])
    pin.add_argument("--download", action="store_true", help="fetch from allow-listed hosts")
    make = commands.add_parser("build", help="build quotes, lines and coverage")
    make.add_argument("--store", type=Path, default=DEFAULT_STORE)
    make.add_argument("--schedule-root", type=Path, default=DEFAULT_SCHEDULE_ROOT)
    make.add_argument("--out", type=Path, required=True)
    show = commands.add_parser("report", help="print a build's coverage summary")
    show.add_argument("--build", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "pin":
        manifest = pin_sources(args.store, local_dirs=args.local, download=args.download)
        print(json.dumps({"pinned": len(manifest["pinned"]), "missing": manifest["missing"]}))
        return 0 if not manifest["missing"] else 1
    if args.command == "build":
        manifest = build(args.store, args.schedule_root, args.out)
        print(format_report(args.out))
        return 0 if manifest["ac_pass"] and manifest["sign_ok"] else 2
    print(format_report(args.build))
    return 0


if __name__ == "__main__":
    sys.exit(main())
