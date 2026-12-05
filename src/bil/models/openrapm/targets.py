"""Pinned canonical event ownership and played-date OpenRAPM response proxies."""

from __future__ import annotations

import csv
import io
import re
import tarfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models.lebron.luck import _artifact, _verified_tables, classify_v2, classify_v3
from bil.models.lebron.roles import _csv_rows

DISTANCE = re.compile(r"\b(\d+)\s*['’]")
RIM = re.compile(r"layup|dunk|tip (?:shot|in)|alley oop", re.IGNORECASE)
KEY = ["game_id", "stream_revision", "possession_seq"]
SHOTS = ("fg2", "fg3", "ft", "ft_flagrant", "ft_technical")
ZONES = ("rim", "short_mid", "long_mid", "zone_three", "long_three")


# Exact V2 event-ID pairs audited on regular season and playoff attempts.
SHOT_DETAIL_PINS = {
    2004: (
        "4159f7e2308f7924757241d125ddfd8784ac8b17626acf08de5d1bb7960aa776",
        "4b62555d2317e5eba817e5a59579f2fdb1a7a67b08de3ba4d8761686be899fd8",
    ),
    2005: (
        "b6b10669e731b8f97f9596d5f07afbf1b11c76e3997d5f65d260c2f3e7bacc3f",
        "41f72620ef3be30df63a839955b8c80d7258ec559ef4b47b0dfd8fdd7604855a",
    ),
    2006: (
        "7c238aee908a59bb707b34da321fafcb63d677fc10349997ba7c1fb7ded96ecf",
        "67c6c9b506289157564665c382a4e01207a8c4d73df7fa07d106750103988772",
    ),
    2007: (
        "067489fce1075f51cbce32f7b59a2f5e2c406a95d8f46f830a0a492677d0ceea",
        "364decea7800b75b7f5ebad7cd1cb996835ed08f4759f05e9613a6f0952ff27e",
    ),
    2008: (
        "4cb881e5393893bce7c672c6f2d2839a6f19de478b6ce27fcf8cf75718ffbe3a",
        "82a8411664c2a5d160f7bada314a03986dc0716d88d766e0fc01de492a838e47",
    ),
    2009: (
        "4f8613a0a4842acc6363a9f64360738e212ec2ca1f8f9423412e8f4e69cd134a",
        "ba7d05942040bbba056dc37add61ba9a3bb5cf625c1694ccb058108595a0e9ca",
    ),
    2010: (
        "e8a42d4fede746bb30abcb9df99e489af12f90499475554fdd821c3bd9fe6f2c",
        "0f553e2c0923003803b9717431531ec0315037a60477a2aada971745559a6ae5",
    ),
    2012: (
        "c626b0c04e6dc425fce11514a7a86e60dc1261565a1fa8b289f9bb31ff62c5a4",
        "cbe6de451cc739a65f3ba4344606dc72c61738d66c98dacceb0c4f2243ae523f",
    ),
    2014: (
        "e2bf753050854e1eb99f6d5c5d690cdcfed4adae216726d330ef6adb3cd21513",
        "31f550c654d8ebf84c07ff6ebd7c3a9b1a229c725f6358ea247565e79e0c2931",
    ),
    2015: (
        "ac48fad67cabf79f8a5a726aa55ea4a8c793a85eaa3835d38b46f2d0e37495a3",
        "013c10bdb44f668c8cda755079a967d25aa5714532b77dc70401e5f4bf14e333",
    ),
    2016: (
        "0681285a0bf08a1ef84b24895d2a4bb709f2d192ba9134e3600567c593dacd96",
        "36606843e458f2e4bf631cdd877b57592cf27b7b395598bac5dcacda1d1e974d",
    ),
    2018: (
        "c658890976559b69dff44ed08352baf64b935514506e726d21f34950ad5bfe9d",
        "78e544cafb228c8d198fd6c55f16617ac746c7a343f14bb6df47a233028aaace",
    ),
    2019: (
        "0c6002cbc8bc379ecc0a2e0f57defb2e9804be8240aa0234242002ec5dd124fe",
        "9d2a6772c09012033101e3e70d6584cc3d97894b156bbb3c5979dfa66a045411",
    ),
    2020: (
        "02916ac0a4a0c8dcb1e115ed08ddb49b360305f98f4882c8933a2998b747487d",
        "d57f0075849a208ae2dc10e88016e0c7196c348d525929063dc07f2908dc4aa6",
    ),
    2021: (
        "5b56b6833d179fdef9c76223064c7923717b1add83570becf494a3f1d0a785f2",
        "ca4b2fbecd3f7de3a9a7c80798cb21146fd78e4da03eabcc85de743197015fc4",
    ),
    2022: (
        "62533f4e444ef0fc3354cdf6bbc04e249eb14ba9f444e6cd247c3e95d235e46d",
        "9e3137fd28b590d8c7a446c286500fc01d786e483b51fcc85f461d5a89cdbe37",
    ),
    2023: (
        "303e71f967c199568b345cd73a75e595f1f99532cca3e6ce59afb286b63f840d",
        "36d6a1794c2003ae7ca4a27978956fd0385aa2619d4e35f2b32637554191fdb4",
    ),
    2024: (
        "950100f9c84fe750ae2ac8eaeb82d24cdfb9f60a9ed04ceaa66f64789d7c216e",
        "2a972625db433504486d837c38c917146da269939e6d984b8024f148d3d79507",
    ),
}
# Unaffected seasons retain the original event cache schema and content.
BASE_EVENT_REVISION = "2dadf5f96b12"


def _events(path: Path) -> Iterator[tuple[str, str, str, float | None]]:
    with tarfile.open(path, "r:xz") as archive:
        entries = [entry for entry in archive if entry.isfile() and entry.name.endswith(".csv")]
        if len(entries) != 1 or (handle := archive.extractfile(entries[0])) is None:
            raise ValueError(f"Expected exactly one readable event CSV in {path}")
        reader = csv.DictReader(io.TextIOWrapper(handle, encoding="utf-8"))
        modern = "actionNumber" in (reader.fieldnames or ())
        for row in reader:
            cls = classify_v3(row) if modern else classify_v2(row)
            if cls not in SHOTS:
                continue
            if modern:
                raw = row.get("shotDistance")
                distance = float(raw) if raw else None
                game, event = row["gameId"], row["actionNumber"]
            else:
                description = " ".join(
                    row.get(name) or "" for name in ("HOMEDESCRIPTION", "VISITORDESCRIPTION")
                )
                match = DISTANCE.search(description)
                distance = float(match[1]) if match else (0.0 if RIM.search(description) else None)
                game, event = row["GAME_ID"], row["EVENTNUM"]
            yield game.zfill(10), event, cls, distance


EVENT_SQL = """
WITH alloc AS (
    SELECT game_id, stream_revision, seq,
           CASE WHEN count(DISTINCT possession_seq)=1 THEN any_value(possession_seq) END owner
    FROM scores WHERE possession_seq IS NOT NULL GROUP BY ALL
), attempts AS (
    SELECT e.game_id, e.stream_revision, e.seq, e.period, e.remaining_ms, e.team_id, c.cls,
           c.distance, try_cast(actor.player_id AS BIGINT) shooter,
           abs(e.home_delta + e.away_delta) > 0 AS made, alloc.owner
    FROM events e JOIN classes c USING (game_id, source_event_id)
    LEFT JOIN shooters actor USING (game_id, stream_revision, seq)
    LEFT JOIN alloc USING (game_id, stream_revision, seq)
    WHERE e.kind IN ('shot','free_throw')
), regular AS (
    SELECT a.*, coalesce(a.owner, CASE WHEN NOT a.made THEN p.possession_seq END) possession_seq
    FROM attempts a
    LEFT JOIN LATERAL (
        SELECT CASE WHEN count(*)=1 THEN any_value(p.possession_seq) END possession_seq
        FROM possessions p
        WHERE p.game_id=a.game_id AND p.stream_revision=a.stream_revision
          AND p.offense_team_id=a.team_id AND a.seq BETWEEN p.start_seq AND p.end_seq
    ) p ON true
    WHERE a.cls NOT IN ('ft_technical','ft_flagrant')
), special AS (
    SELECT a.*, p.possession_seq
    FROM attempts a
    LEFT JOIN possessions p ON p.game_id=a.game_id AND p.stream_revision=a.stream_revision
      AND p.period=a.period AND p.offense_team_id=a.team_id
      AND (a.cls='ft_technical' OR a.seq BETWEEN p.start_seq AND p.end_seq)
    WHERE a.cls IN ('ft_technical','ft_flagrant')
    QUALIFY row_number() OVER (
        PARTITION BY a.game_id,a.stream_revision,a.seq
        ORDER BY CASE WHEN a.seq BETWEEN p.start_seq AND p.end_seq THEN 0
                      WHEN a.seq < p.start_seq THEN 1 ELSE 2 END,
                 CASE WHEN a.seq <= p.end_seq THEN p.start_seq ELSE -p.start_seq END,
                 p.possession_seq
    )=1
), events_owned AS (
    SELECT * FROM regular UNION ALL SELECT * FROM special
), turnovers AS (
    SELECT e.game_id,e.stream_revision,e.seq,e.period,e.remaining_ms,e.team_id,
           e.kind cls, NULL distance, NULL shooter, false made, NULL owner, p.possession_seq
    FROM events e JOIN possessions p ON p.game_id=e.game_id AND p.stream_revision=e.stream_revision
      AND p.offense_team_id=e.team_id AND e.seq BETWEEN p.start_seq AND p.end_seq
    WHERE e.kind IN ('turnover','rebound')
    QUALIFY count(*) OVER (PARTITION BY e.game_id,e.stream_revision,e.seq)=1
)
SELECT a.*, m.possession_seq IS NOT NULL AS stable, m.game_date
FROM (SELECT * FROM events_owned UNION ALL SELECT * FROM turnovers) a
LEFT JOIN model_rows m USING (game_id,stream_revision,possession_seq)
ORDER BY a.game_id,a.stream_revision,a.seq
"""


DISTANCE_SQL = """
WITH unique_detail AS (
    SELECT * FROM detail QUALIFY count(*) OVER (PARTITION BY game_id, source_event_id)=1
)
SELECT a.*, CASE WHEN a.cls='fg3' AND a.distance IS NULL THEN d.detail_distance END recovered
FROM owned a
JOIN events e USING (game_id,stream_revision,seq)
LEFT JOIN unique_detail d
  ON e.game_id=d.game_id AND e.source_event_id=d.source_event_id
 AND a.shooter=d.shooter AND a.team_id=d.detail_team AND a.made=d.detail_made
WHERE a.cls='fg3' AND a.distance IS NULL AND d.detail_distance IS NOT NULL
"""


def _recover_distance(db: Any, attempts: Any, source: Any, data: Path, pd: Any) -> dict[str, Any]:
    if source.year not in SHOT_DETAIL_PINS:
        return {}
    pins = [
        f"shotdetail_{phase}{source.year}.tar.xz@{digest}"
        for phase, digest in zip(("", "po_"), SHOT_DETAIL_PINS[source.year], strict=True)
    ]
    records = []
    for pin in pins:
        for row in _csv_rows(_artifact(data / "raw", source.label, pin)):
            if row["SHOT_TYPE"].startswith("3") and row["SHOT_DISTANCE"]:
                distance = float(row["SHOT_DISTANCE"])
                if np.isfinite(distance) and distance >= 0:
                    records.append(
                        (
                            row["GAME_ID"].zfill(10),
                            str(int(row["GAME_EVENT_ID"])),
                            int(row["PLAYER_ID"]),
                            row["TEAM_ID"],
                            row["SHOT_MADE_FLAG"] == "1",
                            distance,
                        )
                    )
    db.register(
        "detail",
        pd.DataFrame(
            records,
            columns=[
                "game_id",
                "source_event_id",
                "shooter",
                "detail_team",
                "detail_made",
                "detail_distance",
            ],
        ),
    )
    db.register("owned", attempts)
    hits = db.sql(DISTANCE_SQL).df().set_index(["game_id", "stream_revision", "seq"])
    joined = hits.recovered.reindex(
        pd.MultiIndex.from_frame(attempts[["game_id", "stream_revision", "seq"]])
    )
    before = (attempts.cls == "fg3") & attempts.stable & attempts.distance.isna()
    attempts["distance"] = attempts.distance.fillna(
        pd.Series(joined.to_numpy(), index=attempts.index)
    )
    return {
        "shot_detail_artifacts": pins,
        "stable_fg3_distance_missing_before": int(before.sum()),
        "stable_fg3_distance_recovered": int((before & attempts.distance.notna()).sum()),
        "stable_fg3_distance_unresolved": int((before & attempts.distance.isna()).sum()),
    }


def event_inputs(source: Any, data: Path, pd: Any) -> tuple[Any, dict[str, Any]]:
    tables = _verified_tables(source, data / "processed")
    names = {
        "events": "event",
        "actors": "event_actor",
        "scores": "score_allocation",
        "possessions": "possession",
        "model_rows": "model_row",
    }
    with duckdb.connect() as db:
        db.execute("SET threads=2")
        for view, name in names.items():
            db.read_parquet(str(tables[name])).create_view(view)
        db.execute("CREATE TEMP VIEW shooters AS SELECT * FROM actors WHERE role='shooter'")
        artifacts = db.sql(
            """SELECT DISTINCT source_refs[1].artifact_id FROM events
               WHERE kind IN ('shot','free_throw') ORDER BY 1"""
        ).fetchall()
        classes: dict[tuple[str, str], tuple[str, float | None]] = {}
        for (pin,) in artifacts:
            src = _artifact(data / "raw", source.label, pin)
            for game, event, cls, distance in _events(src):
                key = (game, event)
                if classes.setdefault(key, (cls, distance)) != (cls, distance):
                    raise ValueError(f"Conflicting shot classification for {source.label} {key}")
        db.register(
            "classes",
            pd.DataFrame(
                [(g, e, cls, distance) for (g, e), (cls, distance) in classes.items()],
                columns=["game_id", "source_event_id", "cls", "distance"],
            ),
        )
        attempts = db.sql(EVENT_SQL).df()
        if attempts.duplicated(["game_id", "stream_revision", "seq"]).any():
            raise ValueError(f"Duplicate events in OpenRAPM bridge {source.label}")
        receipt = {
            "raw_stream_artifacts": [p for (p,) in artifacts],
            "events": {name: int(n) for name, n in attempts.groupby("cls").size().items()},
            "stable_events": {
                name: int(n) for name, n in attempts[attempts.stable].groupby("cls").size().items()
            },
            **_recover_distance(db, attempts, source, data, pd),
            "distance_known": int(attempts.distance.notna().sum()),
        }
        return attempts, receipt


@dataclass
class Responses:
    offense: np.ndarray
    defense: np.ndarray


class ShotTargets:
    """Compute expectations exclusively from the provided fit games and their events."""

    def __init__(self, loaded: Any, attempts: Any, stints: Any, pd: Any):
        data = loaded.data
        self.points = data["model_points"].astype(float)
        row_keys = pd.MultiIndex.from_arrays([data[name] for name in KEY], names=KEY)
        self.row = row_keys.get_indexer(pd.MultiIndex.from_frame(attempts[KEY]))
        self.game_ids = np.unique(stints.game_id.to_numpy(dtype=str))
        self.games = np.searchsorted(self.game_ids, stints.game_id.to_numpy(dtype=str))
        matched = attempts.game_id.isin(self.game_ids).to_numpy()
        self.events = attempts[matched].reset_index(drop=True)
        self.row = self.row[matched]
        self.event_game = np.searchsorted(self.game_ids, self.events.game_id.to_numpy(dtype=str))
        self.shooter, shooters = pd.factorize(self.events.shooter.fillna(0), sort=True)
        self.n_shooters = len(shooters)
        _, self.shooter_game = np.unique(
            self.event_game * self.n_shooters + self.shooter, return_inverse=True
        )
        self.n_shooter_games = int(np.max(self.shooter_game)) + 1 if len(self.shooter_game) else 0
        self.made = self.events.made.to_numpy(float)
        self.cls = self.events.cls.to_numpy(str)
        self.late = self.events.remaining_ms.fillna(1e6).to_numpy(float) <= 2000
        ordered = stints[["game_id", "game_date", "phase"]].drop_duplicates()
        ordered = ordered.sort_values(["game_date", "game_id"])
        rs = ordered.phase == "RS"
        ordered["half"] = 0
        ordered.loc[rs, "half"] = np.arange(rs.sum()) % 2
        self.half = ordered.set_index("game_id").half.loc[self.game_ids].to_numpy(np.int64)

    def _count(
        self, group: np.ndarray, use: np.ndarray, size: int
    ) -> tuple[np.ndarray, np.ndarray]:
        return (
            np.bincount(group[use], weights=self.made[use], minlength=size),
            np.bincount(group[use], minlength=size),
        )

    def for_games(self, fit_games: set[str], weights: np.ndarray, mom_k: Any) -> Responses:
        keep_games = np.isin(self.game_ids, sorted(fit_games))
        in_fit = keep_games[self.event_game]
        stable = (self.row >= 0) & in_fit
        n = self.n_shooters
        free_throws = np.isin(self.cls, ("ft", "ft_flagrant", "ft_technical"))
        ft = in_fit & free_throws
        ftm, fta = self._count(self.shooter, ft, n)
        league, pad = mom_k(ftm, fta, min_att=20, fallback_rate=0.75)
        # Use fit totals excluding the current game. Group only observed shooter-games.
        group = self.shooter_game
        gm, ga = self._count(group, ft, self.n_shooter_games)
        ft_ix = stable & free_throws
        ft_p = (ftm[self.shooter[ft_ix]] - gm[group[ft_ix]] + pad * league) / (
            fta[self.shooter[ft_ix]] - ga[group[ft_ix]] + pad
        )
        off_delta = np.zeros(len(self.points))
        # Canonical model points already include regular FTs. Special FTs are restored
        # through their expected points on a stable candidate; uncovered ones stay absent.
        is_regular = self.cls[ft_ix] == "ft"
        np.add.at(off_delta, self.row[ft_ix], ft_p - self.made[ft_ix] * is_regular)
        threes = self.cls == "fg3"
        halves = self.half[self.event_game]
        m3, a3 = self._count(self.shooter + halves * n, in_fit & threes, 2 * n)
        p3 = float(m3.sum()) / float(a3.sum()) if a3.sum() else 0.35
        three_ix = stable & threes & ~self.late
        other = self.shooter[three_ix] + (1 - halves[three_ix]) * n
        expected = (m3[other] + 450.0 * p3) / (a3[other] + 450.0)
        def_delta = off_delta.copy()
        np.add.at(def_delta, self.row[three_ix], 2.25 * (expected - self.made[three_ix]))
        # Match the source's multiplicative alignment on fit rows only.
        fit_weight = weights * keep_games[self.games]
        defense = self.points + def_delta
        adjusted = float(defense @ fit_weight)
        if adjusted > 0:
            defense *= float(self.points @ fit_weight) / adjusted
        return Responses(self.points + off_delta, defense)

    def counts(self) -> dict[str, np.ndarray]:
        """Per-possession team shot, rebound and turnover counts for the Box Adj line."""
        frame = self.events
        cls = self.cls
        distance = frame.distance.fillna(-1).to_numpy(float)
        fg2, fg3 = cls == "fg2", cls == "fg3"
        kinds = {
            "twos": fg2,
            "threes": fg3,
            "free_throws": np.isin(cls, ("ft", "ft_flagrant", "ft_technical")),
            "rim": fg2 & (distance >= 0) & (distance <= 3),
            "short_mid": fg2 & (distance > 3) & (distance <= 13),
            "long_mid": fg2 & (distance > 13),
            "zone_three": fg3 & (distance >= 0) & (distance <= 26),
            "long_three": fg3 & (distance > 26),
        }

        def counts(use: np.ndarray) -> np.ndarray:
            selected = use & (self.row >= 0)
            return np.bincount(self.row[selected], minlength=len(self.points))

        result = {
            f"{name}_{outcome}": counts(selected & (self.made == made))
            for name, selected in kinds.items()
            for outcome, made in (("made", 1), ("missed", 0))
        }
        result.update(off_rebounds=counts(cls == "rebound"), turnovers=counts(cls == "turnover"))
        return result
