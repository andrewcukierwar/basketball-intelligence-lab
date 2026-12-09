"""Bottom-up PBP/shot-chart possession-scarcity action valuation (M11c.2 / #364).

Implements ``docs/research/arc-loki-methodology.md`` §3 and ADR-0060:
- Empirical possession-state pricing (``ActionPricing``) directly from canonical PBP and
  ``shotdetail`` across BIL's 19 verified seasons (2004–26).
- Exact telescoping 8-component additive Expected Box Value (EBV) tree:
  O/D Shot Value (Selection + Conversion) + O/D Possession Value (Generation + Retention).
- Exact team-level conservation verification against empirical ORtg/DRtg/NetRtg.
- Single-pass extraction of per-player-game raw counts for the 24 LOKI subskills (#366).

Usage:
    uv run python -m bil.models.arc_loki.action_ev data data/processed/arc_loki/action_ev
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import resource
import tarfile
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from bil.models.lebron.luck import BOX_PINS, SeasonSource, season_sources

CONTRACT = "arc-loki-action-ev-issue-364-v1"
FROZEN_PARENT_YEAR = 2022  # Strictly < 2023-07-01 per ADR-0060
DEFAULT_ALPHA_AST = 0.25
DEFAULT_ALPHA_FOUL = 0.50
CONSERVATION_TOLERANCE_PTS100 = 0.25

ZONES: tuple[str, ...] = (
    "rim",
    "paint",
    "midrange",
    "corner3",
    "atb3",
    "fallback_2pt",
    "fallback_3pt",
)
ZONE_TO_IDX: dict[str, int] = {z: i for i, z in enumerate(ZONES)}
ZONE_PTS: dict[str, float] = {
    "rim": 2.0,
    "paint": 2.0,
    "midrange": 2.0,
    "corner3": 3.0,
    "atb3": 3.0,
    "fallback_2pt": 2.0,
    "fallback_3pt": 3.0,
}
SHOT_ZONE_BASIC_MAP: dict[str, str] = {
    "Restricted Area": "rim",
    "In The Paint (Non-RA)": "paint",
    "Mid-Range": "midrange",
    "Left Corner 3": "corner3",
    "Right Corner 3": "corner3",
    "Above the Break 3": "atb3",
    "Backcourt": "atb3",
}

EBV_LEAF_COLUMNS: tuple[str, ...] = (
    "o_shot_selection",
    "o_shot_conversion",
    "o_poss_generation",
    "o_poss_retention",
    "d_shot_selection",
    "d_shot_conversion",
    "d_poss_generation",
    "d_poss_retention",
)

SUBSKILL_COUNT_COLUMNS: tuple[str, ...] = (
    "o_poss",
    "d_poss",
    "rim_fga",
    "rim_fgm",
    "paint_fga",
    "paint_fgm",
    "mid_fga",
    "mid_fgm",
    "c3_fga",
    "c3_fgm",
    "atb3_fga",
    "atb3_fgm",
    "ft_trips",
    "fta",
    "ftm",
    "ast",
    "live_tov",
    "dead_tov",
    "oreb",
    "stl",
    "blk",
    "dreb",
    "pf",
    "d_team_tov_forced",
    "d_opp_fga",
    "d_opp_fgm",
    "d_opp_fg3m",
    "d_opp_rim_fga",
    "d_opp_3p_fga",
)


@dataclass(frozen=True)
class ActionPricing:
    """Empirical possession-state pricing parameters estimated from a finished season."""

    season: int
    n_possessions: int
    mu: float
    mu_trans: float
    delta_trans: float
    v_oreb: float
    p_ft: float
    p_oreb_ft: float
    v_miss_ft: float
    xpts_ft_trip: dict[str, float]
    xpts_and1: float
    ft_avg_k: float
    ft_and1_share: float
    ft_avg_xpts: float
    p_make: dict[str, float]
    p_oreb: dict[str, float]
    v_miss: dict[str, float]
    xpts: dict[str, float]
    ast_share: dict[str, float]
    v_ast_sel: float
    v_ast_conv: float
    v_miss_avg: float
    p_make_2pt_avg: float
    ft_sel_avg: float
    league_opp_efg: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ActionPricing:
        return cls(
            season=int(data["season"]),
            n_possessions=int(data["n_possessions"]),
            mu=float(data["mu"]),
            mu_trans=float(data["mu_trans"]),
            delta_trans=float(data["delta_trans"]),
            v_oreb=float(data["v_oreb"]),
            p_ft=float(data["p_ft"]),
            p_oreb_ft=float(data["p_oreb_ft"]),
            v_miss_ft=float(data["v_miss_ft"]),
            xpts_ft_trip={str(k): float(v) for k, v in data["xpts_ft_trip"].items()},
            xpts_and1=float(data["xpts_and1"]),
            ft_avg_k=float(data["ft_avg_k"]),
            ft_and1_share=float(data["ft_and1_share"]),
            ft_avg_xpts=float(data["ft_avg_xpts"]),
            p_make={str(k): float(v) for k, v in data["p_make"].items()},
            p_oreb={str(k): float(v) for k, v in data["p_oreb"].items()},
            v_miss={str(k): float(v) for k, v in data["v_miss"].items()},
            xpts={str(k): float(v) for k, v in data["xpts"].items()},
            ast_share={str(k): float(v) for k, v in data["ast_share"].items()},
            v_ast_sel=float(data["v_ast_sel"]),
            v_ast_conv=float(data["v_ast_conv"]),
            v_miss_avg=float(data["v_miss_avg"]),
            p_make_2pt_avg=float(data["p_make_2pt_avg"]),
            ft_sel_avg=float(data["ft_sel_avg"]),
            league_opp_efg=float(data["league_opp_efg"]),
        )


@dataclass(frozen=True)
class PossessionEvent:
    """Normalized PBP event inside a canonical possession."""

    seq: int
    kind: str  # shot, free_throw, rebound, turnover, foul
    team_id: str
    pts: float
    p1: str | None
    p2: str | None
    p3: str | None
    zone: str | None = None


@dataclass(frozen=True)
class PossessionRecord:
    """Canonical possession with 5-man lineups and ordered events."""

    game_id: str
    game_date: date
    season_type: str
    possession_seq: int
    period: int
    offense_team_id: str
    defense_team_id: str
    offense_players: tuple[str, ...]
    defense_players: tuple[str, ...]
    model_points: float
    end_reason: str
    events: tuple[PossessionEvent, ...]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_shotdetail_zones(data_root: Path, source: SeasonSource) -> dict[tuple[str, str], str]:
    """Load (game_id, source_event_id) -> canonical shot zone from raw shotdetail tarballs."""
    box_sub = BOX_PINS[source.year][0]
    raw_dir = data_root / "raw" / source.label / box_sub
    zones: dict[tuple[str, str], str] = {}
    for pat in (f"shotdetail_{source.year}.tar.xz", f"shotdetail_po_{source.year}.tar.xz"):
        tar_path = raw_dir / pat
        if not tar_path.exists():
            continue
        with tarfile.open(tar_path, "r:xz") as tf:
            for member in tf.getmembers():
                if not member.name.endswith(".csv"):
                    continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                reader = csv.DictReader(io.TextIOWrapper(extracted, encoding="utf-8"))
                for row in reader:
                    gid = row["GAME_ID"].zfill(10)
                    eid = row["GAME_EVENT_ID"]
                    basic = row.get("SHOT_ZONE_BASIC", "")
                    z = SHOT_ZONE_BASIC_MAP.get(basic)
                    if z is None:
                        st = row.get("SHOT_TYPE", "")
                        z = "fallback_3pt" if "3PT" in st else "fallback_2pt"
                    zones[(gid, eid)] = z
    return zones


def load_season_possessions(data_root: Path, source: SeasonSource) -> list[PossessionRecord]:
    """Load canonical accepted possessions with ordered events and shot zones for one season."""
    shot_zones = _load_shotdetail_zones(data_root, source)
    pilot_dir = data_root / "processed" / source.label / source.pilot_build
    row_dir = data_root / "processed" / source.label / source.row_set

    with duckdb.connect() as con:
        poss_rows = con.execute(
            f"""
            SELECT m.game_id, m.game_date, m.season_type, m.possession_seq, m.period,
                   m.offense_team_id, m.defense_team_id,
                   m.offense_player_ids, m.defense_player_ids,
                   m.model_points, COALESCE(p.end_reason, 'other') AS end_reason
            FROM read_parquet('{row_dir}/model_row.parquet') m
            LEFT JOIN read_parquet('{pilot_dir}/possession.parquet') p
              USING (game_id, stream_revision, possession_seq)
            ORDER BY m.game_id, m.possession_seq
            """
        ).fetchall()

        ev_rows = con.execute(
            f"""
            WITH actors AS (
                SELECT game_id, stream_revision, seq,
                       MAX(CASE WHEN slot = 1 THEN player_id END) AS p1,
                       MAX(CASE WHEN slot = 2 THEN player_id END) AS p2,
                       MAX(CASE WHEN slot = 3 THEN player_id END) AS p3
                FROM read_parquet('{pilot_dir}/event_actor.parquet')
                GROUP BY 1, 2, 3
            )
            SELECT m.game_id, m.possession_seq, e.seq, e.kind,
                   COALESCE(e.team_id, '') AS team_id,
                   CASE
                       WHEN sa.possession_reason = 'unassigned_dead_ball' THEN 0.0
                       ELSE CAST(e.home_delta + e.away_delta AS DOUBLE)
                   END AS pts,
                   e.source_event_id,
                   a.p1, a.p2, a.p3,
                   COALESCE(sa.possession_reason, '') AS possession_reason
            FROM read_parquet('{row_dir}/model_row.parquet') m
            JOIN read_parquet('{pilot_dir}/event.parquet') e
              ON e.game_id = m.game_id
             AND e.stream_revision = m.stream_revision
             AND e.seq >= m.start_seq AND e.seq < m.end_seq
            LEFT JOIN actors a
              ON a.game_id = e.game_id
             AND a.stream_revision = e.stream_revision
             AND a.seq = e.seq
            LEFT JOIN read_parquet('{pilot_dir}/score_allocation.parquet') sa
              ON sa.game_id = e.game_id
             AND sa.stream_revision = e.stream_revision
             AND sa.seq = e.seq
            WHERE e.kind IN ('shot', 'free_throw', 'rebound', 'turnover', 'foul')
            ORDER BY m.game_id, m.possession_seq, e.seq
            """
        ).fetchall()

    events_by_poss: dict[tuple[str, int], list[PossessionEvent]] = defaultdict(list)
    for gid, pseq, seq, kind, team_id, pts, src_eid, p1, p2, p3, poss_reason in ev_rows:
        if kind == "free_throw" and poss_reason == "unassigned_dead_ball":
            continue
        zone: str | None = None
        if kind == "shot":
            zone = shot_zones.get((gid, str(src_eid)))
            if zone is None:
                zone = "fallback_3pt" if pts >= 2.5 else "fallback_2pt"
        events_by_poss[(gid, int(pseq))].append(
            PossessionEvent(
                seq=int(seq),
                kind=str(kind),
                team_id=str(team_id),
                pts=float(pts),
                p1=str(p1) if p1 is not None else None,
                p2=str(p2) if p2 is not None else None,
                p3=str(p3) if p3 is not None else None,
                zone=zone,
            )
        )

    records: list[PossessionRecord] = []
    for (
        gid,
        gdate,
        stype,
        pseq,
        period,
        off_tid,
        def_tid,
        off_pids,
        def_pids,
        mpts,
        end_reason,
    ) in poss_rows:
        evs = tuple(events_by_poss.get((gid, int(pseq)), ()))
        records.append(
            PossessionRecord(
                game_id=str(gid),
                game_date=gdate,
                season_type=str(stype),
                possession_seq=int(pseq),
                period=int(period),
                offense_team_id=str(off_tid),
                defense_team_id=str(def_tid),
                offense_players=tuple(str(x) for x in off_pids),
                defense_players=tuple(str(x) for x in def_pids),
                model_points=float(mpts),
                end_reason=str(end_reason),
                events=evs,
            )
        )
    return records


def _iter_ft_trips(
    events: Sequence[PossessionEvent], offense_team_id: str
) -> list[tuple[int, int, bool, str | None, list[PossessionEvent]]]:
    """Group offensive free throws belonging to the same trip.

    Skips intervening dead-ball team rebounds (and substitutions/fouls) between
    free throws of the same shooter's trip so a missed 1st FT + dead-ball rebound
    + 2nd FT is treated as one 2-FT trip rather than two 1-FT trips.
    Returns list of (first_idx, last_idx, is_and1, fouler_id, ft_events).
    """
    trips: list[tuple[int, int, bool, str | None, list[PossessionEvent]]] = []
    n = len(events)
    i = 0
    while i < n:
        ev = events[i]
        if ev.kind != "free_throw" or ev.team_id != offense_team_id:
            i += 1
            continue
        shooter = ev.p1
        ft_evs: list[PossessionEvent] = [ev]
        last_ft_idx = i
        j = i + 1
        while j < n:
            nxt = events[j]
            if nxt.kind == "free_throw" and nxt.team_id == offense_team_id and nxt.p1 == shooter:
                ft_evs.append(nxt)
                last_ft_idx = j
                j += 1
                continue
            # Allow a dead-ball team rebound between FTs of the same shooter's trip
            if (
                nxt.kind == "rebound"
                and nxt.team_id == offense_team_id
                and nxt.p1 is None
                and j + 1 < n
                and events[j + 1].kind == "free_throw"
                and events[j + 1].team_id == offense_team_id
                and events[j + 1].p1 == shooter
            ):
                j += 1
                continue
            break

        # Check preceding event(s) for made shot (and-1) and shooting foul
        is_and1 = False
        fouler: str | None = None
        for back in range(i - 1, max(-1, i - 4), -1):
            prev = events[back]
            if prev.kind == "foul" and prev.team_id != offense_team_id and fouler is None:
                fouler = prev.p1
            elif prev.kind == "shot" and prev.team_id == offense_team_id and prev.pts > 0:
                if len(ft_evs) == 1:
                    is_and1 = True
                break
            elif prev.kind in ("rebound", "turnover", "shot"):
                break
        trips.append((i, last_ft_idx, is_and1, fouler, ft_evs))
        i = last_ft_idx + 1
    return trips


def estimate_action_pricing(season: int, possessions: Sequence[PossessionRecord]) -> ActionPricing:
    """Estimate empirical possession-state pricing directly from a season's possessions."""
    if not possessions:
        raise ValueError(f"Cannot estimate pricing on empty possessions for season {season}")

    total_pts = 0.0
    n_poss = len(possessions)
    trans_pts = 0.0
    trans_n = 0

    oreb_rem_pts = 0.0
    oreb_n = 0

    zone_att: dict[str, int] = {z: 0 for z in ZONES}
    zone_make: dict[str, int] = {z: 0 for z in ZONES}
    zone_ast: dict[str, int] = {z: 0 for z in ZONES}
    zone_miss_rebounded: dict[str, int] = {z: 0 for z in ZONES}
    zone_miss_oreb: dict[str, int] = {z: 0 for z in ZONES}

    ft_att = 0
    ft_make = 0
    ft_miss_rebounded = 0
    ft_miss_oreb = 0
    ft_trip_k_sum = 0
    ft_trip_n = 0
    ft_and1_n = 0

    # Track previous possession live-ball steal for transition pricing
    prev_game_id = ""
    prev_period = -1
    prev_steal_team: str | None = None

    for rec in possessions:
        total_pts += rec.model_points
        is_trans = (
            rec.game_id == prev_game_id
            and rec.period == prev_period
            and prev_steal_team == rec.offense_team_id
        )
        if is_trans:
            trans_pts += rec.model_points
            trans_n += 1

        evs = rec.events
        # Precompute suffix offensive points for OReb remaining-points expectation
        off_pts_arr = [
            e.pts
            if (e.kind in ("shot", "free_throw") and e.team_id == rec.offense_team_id)
            else 0.0
            for e in evs
        ]
        suffix_pts = [0.0] * (len(evs) + 1)
        for idx in range(len(evs) - 1, -1, -1):
            suffix_pts[idx] = suffix_pts[idx + 1] + off_pts_arr[idx]

        # FT trips
        trips = _iter_ft_trips(evs, rec.offense_team_id)
        ft_internal_idxs: set[int] = set()
        for first_idx, last_idx, is_and1, _, ft_evs in trips:
            for k in range(first_idx, last_idx + 1):
                ft_internal_idxs.add(k)
            ft_trip_n += 1
            ft_trip_k_sum += len(ft_evs)
            if is_and1:
                ft_and1_n += 1
            for fe in ft_evs:
                ft_att += 1
                if fe.pts > 0:
                    ft_make += 1
            if ft_evs[-1].pts == 0.0:
                # Check next rebound
                for k in range(last_idx + 1, min(len(evs), last_idx + 3)):
                    if evs[k].kind == "rebound":
                        ft_miss_rebounded += 1
                        if evs[k].team_id == rec.offense_team_id:
                            ft_miss_oreb += 1
                        break

        ended_in_steal_team: str | None = None
        for idx, ev in enumerate(evs):
            if ev.kind == "shot" and ev.team_id == rec.offense_team_id:
                z = ev.zone or ("fallback_3pt" if ev.pts >= 2.5 else "fallback_2pt")
                zone_att[z] += 1
                if ev.pts > 0:
                    zone_make[z] += 1
                    if ev.p2 is not None:
                        zone_ast[z] += 1
                else:
                    # Look ahead for rebound
                    for k in range(idx + 1, min(len(evs), idx + 3)):
                        if evs[k].kind == "rebound":
                            zone_miss_rebounded[z] += 1
                            if evs[k].team_id == rec.offense_team_id:
                                zone_miss_oreb[z] += 1
                            break
                        if evs[k].kind in ("shot", "turnover"):
                            break
            elif (
                ev.kind == "rebound"
                and ev.team_id == rec.offense_team_id
                and idx not in ft_internal_idxs
            ):
                oreb_n += 1
                oreb_rem_pts += suffix_pts[idx + 1]
            elif ev.kind == "turnover" and ev.team_id == rec.offense_team_id:
                if ev.p2 is not None:
                    ended_in_steal_team = rec.defense_team_id

        prev_game_id = rec.game_id
        prev_period = rec.period
        prev_steal_team = ended_in_steal_team

    mu = total_pts / n_poss
    mu_trans = (trans_pts / trans_n) if trans_n > 0 else mu
    delta_trans = mu_trans - mu
    v_oreb = (oreb_rem_pts / oreb_n) if oreb_n > 0 else mu

    p_ft = (ft_make / ft_att) if ft_att > 0 else 0.77
    p_oreb_ft = (ft_miss_oreb / ft_miss_rebounded) if ft_miss_rebounded > 0 else 0.12
    v_miss_ft = p_oreb_ft * v_oreb

    xpts_ft_trip = {str(k): k * p_ft + (1.0 - p_ft) * v_miss_ft for k in (1, 2, 3)}
    xpts_and1 = p_ft + (1.0 - p_ft) * v_miss_ft
    ft_avg_k = (ft_trip_k_sum / ft_trip_n) if ft_trip_n > 0 else 2.0
    ft_and1_share = (ft_and1_n / ft_trip_n) if ft_trip_n > 0 else 0.15
    ft_avg_xpts = ft_avg_k * p_ft + (1.0 - p_ft) * v_miss_ft

    # Fallbacks for tiny zones
    all_2_att = sum(zone_att[z] for z in ("rim", "paint", "midrange", "fallback_2pt"))
    all_2_make = sum(zone_make[z] for z in ("rim", "paint", "midrange", "fallback_2pt"))
    all_3_att = sum(zone_att[z] for z in ("corner3", "atb3", "fallback_3pt"))
    all_3_make = sum(zone_make[z] for z in ("corner3", "atb3", "fallback_3pt"))
    default_p2 = (all_2_make / all_2_att) if all_2_att > 0 else 0.50
    default_p3 = (all_3_make / all_3_att) if all_3_att > 0 else 0.36
    tot_miss_reb = sum(zone_miss_rebounded.values())
    tot_miss_oreb = sum(zone_miss_oreb.values())
    default_p_oreb = (tot_miss_oreb / tot_miss_reb) if tot_miss_reb > 0 else 0.25

    p_make: dict[str, float] = {}
    p_oreb: dict[str, float] = {}
    v_miss: dict[str, float] = {}
    xpts: dict[str, float] = {}
    ast_share: dict[str, float] = {}

    for z in ZONES:
        default_pm = default_p3 if ZONE_PTS[z] > 2.5 else default_p2
        pm = (zone_make[z] / zone_att[z]) if zone_att[z] >= 50 else default_pm
        po = (
            (zone_miss_oreb[z] / zone_miss_rebounded[z])
            if zone_miss_rebounded[z] >= 50
            else default_p_oreb
        )
        vm = po * v_oreb
        xp = pm * ZONE_PTS[z] + (1.0 - pm) * vm
        ash = (zone_ast[z] / zone_make[z]) if zone_make[z] >= 20 else 0.55
        p_make[z] = pm
        p_oreb[z] = po
        v_miss[z] = vm
        xpts[z] = xp
        ast_share[z] = ash

    # League-average assisted-make selection and conversion credits (for LOKI §5.1)
    tot_ast = sum(zone_ast.values())
    if tot_ast > 0:
        v_ast_sel = sum(zone_ast[z] * (xpts[z] - mu) for z in ZONES) / tot_ast
        v_ast_conv = sum(zone_ast[z] * (ZONE_PTS[z] - xpts[z]) for z in ZONES) / tot_ast
    else:
        v_ast_sel = 0.0
        v_ast_conv = 0.85

    tot_att = sum(zone_att.values())
    v_miss_avg = (
        sum(zone_miss_rebounded[z] * v_miss[z] for z in ZONES) / tot_miss_reb
        if tot_miss_reb > 0
        else default_p_oreb * v_oreb
    )
    ft_sel_avg = ft_avg_xpts - (1.0 - ft_and1_share) * mu
    league_opp_efg = (all_2_make + 1.5 * all_3_make) / tot_att if tot_att > 0 else 0.52

    return ActionPricing(
        season=season,
        n_possessions=n_poss,
        mu=mu,
        mu_trans=mu_trans,
        delta_trans=delta_trans,
        v_oreb=v_oreb,
        p_ft=p_ft,
        p_oreb_ft=p_oreb_ft,
        v_miss_ft=v_miss_ft,
        xpts_ft_trip=xpts_ft_trip,
        xpts_and1=xpts_and1,
        ft_avg_k=ft_avg_k,
        ft_and1_share=ft_and1_share,
        ft_avg_xpts=ft_avg_xpts,
        p_make=p_make,
        p_oreb=p_oreb,
        v_miss=v_miss,
        xpts=xpts,
        ast_share=ast_share,
        v_ast_sel=v_ast_sel,
        v_ast_conv=v_ast_conv,
        v_miss_avg=v_miss_avg,
        p_make_2pt_avg=default_p2,
        ft_sel_avg=ft_sel_avg,
        league_opp_efg=league_opp_efg,
    )


def score_possessions(
    possessions: Sequence[PossessionRecord],
    pricing: ActionPricing,
    *,
    alpha_ast: float = DEFAULT_ALPHA_AST,
    alpha_foul: float = DEFAULT_ALPHA_FOUL,
    collect_subskills: bool = False,
) -> tuple[
    dict[tuple[str, date, str, str, str], np.ndarray],
    dict[tuple[str, date, str, str, str], np.ndarray],
    dict[str, dict[str, float]],
]:
    """Score every possession into exact telescoping 8-leaf EBV channels and optional subskills.

    Returns:
      - ebv_acc: mapping (game_id, game_date, season_type, team_id, player_id) -> float64[10]
                 [o_poss, d_poss, o_shot_sel, o_shot_conv, o_poss_gen, o_poss_ret,
                  d_shot_sel, d_shot_conv, d_poss_gen, d_poss_ret]
      - sub_acc: mapping (game_id, game_date, season_type, team_id, player_id) -> float64[29]
                 (populated when collect_subskills=True)
      - team_stats: per-team reconciliation totals
    """
    ebv_acc: dict[tuple[str, date, str, str, str], np.ndarray] = {}
    sub_acc: dict[tuple[str, date, str, str, str], np.ndarray] = {}
    team_stats: dict[str, dict[str, float]] = defaultdict(
        lambda: {
            "o_poss": 0.0,
            "d_poss": 0.0,
            "pts_off": 0.0,
            "pts_def": 0.0,
            "o_ebv_sum": 0.0,
            "d_ebv_sum": 0.0,
            "n_live_tov_off": 0.0,
            "n_steal_def": 0.0,
            "n_trans_start_off": 0.0,
            "n_trans_start_def": 0.0,
            "n_period_end_off": 0.0,
            "n_period_end_def": 0.0,
        }
    )

    mu = pricing.mu
    mu_trans = pricing.mu_trans
    delta_trans = pricing.delta_trans
    v_oreb = pricing.v_oreb
    v_miss_ft = pricing.v_miss_ft
    xpts_and1 = pricing.xpts_and1
    xpts_ft_trip = pricing.xpts_ft_trip
    v_miss = pricing.v_miss
    xpts = pricing.xpts

    def _get_ebv(gid: str, gdate: date, stype: str, tid: str, pid: str) -> np.ndarray:
        key = (gid, gdate, stype, tid, pid)
        arr = ebv_acc.get(key)
        if arr is None:
            arr = np.zeros(10, dtype=np.float64)
            ebv_acc[key] = arr
        return arr

    def _get_sub(gid: str, gdate: date, stype: str, tid: str, pid: str) -> np.ndarray:
        key = (gid, gdate, stype, tid, pid)
        arr = sub_acc.get(key)
        if arr is None:
            arr = np.zeros(len(SUBSKILL_COUNT_COLUMNS), dtype=np.float64)
            sub_acc[key] = arr
        return arr

    prev_game_id = ""
    prev_period = -1
    prev_steal_team: str | None = None

    for rec in possessions:
        gid = rec.game_id
        gdate = rec.game_date
        stype = rec.season_type
        off_tid = rec.offense_team_id
        def_tid = rec.defense_team_id
        off_pids = rec.offense_players
        def_pids = rec.defense_players
        n_off_p = len(off_pids)
        n_def_p = len(def_pids)
        if n_off_p == 0 or n_def_p == 0:
            continue

        off_arrs = [_get_ebv(gid, gdate, stype, off_tid, p) for p in off_pids]
        def_arrs = [_get_ebv(gid, gdate, stype, def_tid, p) for p in def_pids]
        off_map = dict(zip(off_pids, off_arrs, strict=True))
        def_map = dict(zip(def_pids, def_arrs, strict=True))

        for a in off_arrs:
            a[0] += 1.0
        for a in def_arrs:
            a[1] += 1.0

        off_sub_map: dict[str, np.ndarray] = {}
        def_sub_arrs: list[np.ndarray] = []
        def_sub_map: dict[str, np.ndarray] = {}
        if collect_subskills:
            for p in off_pids:
                sa = _get_sub(gid, gdate, stype, off_tid, p)
                sa[0] += 1.0
                off_sub_map[p] = sa
            for p in def_pids:
                sa = _get_sub(gid, gdate, stype, def_tid, p)
                sa[1] += 1.0
                def_sub_arrs.append(sa)
                def_sub_map[p] = sa

        is_trans = gid == prev_game_id and rec.period == prev_period and prev_steal_team == off_tid
        v_before = mu_trans if is_trans else mu

        ts_off = team_stats[off_tid]
        ts_def = team_stats[def_tid]
        ts_off["o_poss"] += 1.0
        ts_def["d_poss"] += 1.0
        ts_off["pts_off"] += rec.model_points
        ts_def["pts_def"] += rec.model_points
        if is_trans:
            ts_off["n_trans_start_off"] += 1.0
            ts_def["n_trans_start_def"] += 1.0
        if rec.end_reason == "period_end":
            ts_off["n_period_end_off"] += 1.0
            ts_def["n_period_end_def"] += 1.0

        # Track possession-level EBV sum for reconciliation
        poss_o_sum = 0.0
        poss_d_sum = 0.0

        def _add_o(pid: str | None, col: int, val: float) -> None:
            nonlocal poss_o_sum
            poss_o_sum += val
            if pid is not None and pid in off_map:
                off_map[pid][col] += val
            else:
                share = val / n_off_p
                for a in off_arrs:
                    a[col] += share

        def _add_o_team(col: int, val: float) -> None:
            nonlocal poss_o_sum
            poss_o_sum += val
            share = val / n_off_p
            for a in off_arrs:
                a[col] += share

        def _add_d(pid: str | None, col: int, val: float) -> None:
            nonlocal poss_d_sum
            poss_d_sum += val
            if pid is not None and pid in def_map:
                def_map[pid][col] += val
            else:
                share = val / n_def_p
                for a in def_arrs:
                    a[col] += share

        def _add_d_team(col: int, val: float) -> None:
            nonlocal poss_d_sum
            poss_d_sum += val
            share = val / n_def_p
            for a in def_arrs:
                a[col] += share

        evs = rec.events
        trips = _iter_ft_trips(evs, off_tid)
        trip_by_start = {t[0]: t for t in trips}
        ft_consumed: set[int] = set()
        for first_i, last_i, _, _, _ in trips:
            for k in range(first_i, last_i + 1):
                ft_consumed.add(k)

        pending_miss_v: float | None = None
        ended_in_steal_team: str | None = None
        terminal_reached = False

        idx = 0
        while idx < len(evs):
            if idx in trip_by_start:
                _, last_idx, is_and1, fouler, ft_evs = trip_by_start[idx]
                shooter = ft_evs[0].p1
                k_len = min(len(ft_evs), 3)
                ft_made = sum(1 for fe in ft_evs if fe.pts > 0)
                last_missed = ft_evs[-1].pts == 0.0

                # Detect retained-possession FTs (e.g., flagrant/clear-path/technical):
                # another offensive shot/turnover/FT follows without an intervening rebound.
                retained_poss = False
                if not is_and1:
                    for fwd in range(last_idx + 1, len(evs)):
                        fev = evs[fwd]
                        if fev.kind == "rebound":
                            break
                        if fev.team_id == off_tid and fev.kind in (
                            "shot",
                            "turnover",
                            "free_throw",
                        ):
                            retained_poss = True
                            break

                if is_and1:
                    sel = xpts_and1
                    conv = float(ft_made) + (v_miss_ft if last_missed else 0.0) - xpts_and1
                elif retained_poss:
                    xp_bonus = float(len(ft_evs)) * pricing.p_ft
                    sel = xp_bonus
                    conv = float(ft_made) - xp_bonus
                else:
                    xp_ft = xpts_ft_trip[str(k_len)]
                    sel = xp_ft - v_before
                    conv = float(ft_made) + (v_miss_ft if last_missed else 0.0) - xp_ft

                # Offense
                _add_o(shooter, 2, sel)
                _add_o(shooter, 3, conv)
                # Defense mirror
                if fouler is not None and fouler in def_map:
                    _add_d(fouler, 6, -alpha_foul * sel)
                    _add_d_team(6, -(1.0 - alpha_foul) * sel)
                else:
                    _add_d_team(6, -sel)
                _add_d_team(7, -conv)

                if collect_subskills:
                    if shooter is not None and shooter in off_sub_map:
                        sa = off_sub_map[shooter]
                        sa[12] += 1.0  # ft_trips
                        sa[13] += float(len(ft_evs))  # fta
                        sa[14] += float(ft_made)  # ftm

                if retained_poss:
                    pending_miss_v = None
                elif last_missed:
                    pending_miss_v = v_miss_ft
                else:
                    pending_miss_v = None
                    terminal_reached = True
                idx = last_idx + 1
                continue

            if idx in ft_consumed:
                idx += 1
                continue

            ev = evs[idx]
            if ev.kind == "shot" and ev.team_id == off_tid:
                z = ev.zone or ("fallback_3pt" if ev.pts >= 2.5 else "fallback_2pt")
                vz = ZONE_PTS[z]
                xp_z = xpts[z]
                vm_z = v_miss[z]
                sel = xp_z - v_before
                made = ev.pts > 0

                if made:
                    conv = vz - xp_z
                    if ev.p2 is not None and ev.p2 in off_map:
                        _add_o(ev.p1, 2, (1.0 - alpha_ast) * sel)
                        _add_o(ev.p2, 2, alpha_ast * sel)
                        _add_o(ev.p1, 3, (1.0 - alpha_ast) * conv)
                        _add_o(ev.p2, 3, alpha_ast * conv)
                    else:
                        _add_o(ev.p1, 2, sel)
                        _add_o(ev.p1, 3, conv)
                    _add_d_team(6, -sel)
                    _add_d_team(7, -conv)
                    pending_miss_v = None
                    terminal_reached = True
                else:
                    conv = vm_z - xp_z  # = -pm_z * (vz - vm_z)
                    _add_o(ev.p1, 2, sel)
                    _add_o(ev.p1, 3, conv)
                    _add_d_team(6, -sel)
                    if ev.p3 is not None and ev.p3 in def_map:
                        # Blocker gets exact mirror of shooter's miss conversion debit
                        _add_d(ev.p3, 7, -conv)
                    else:
                        _add_d_team(7, -conv)
                    pending_miss_v = vm_z

                if collect_subskills:
                    if ev.p1 is not None and ev.p1 in off_sub_map:
                        sa = off_sub_map[ev.p1]
                        if z == "rim":
                            sa[2] += 1.0
                            sa[3] += 1.0 if made else 0.0
                        elif z == "paint":
                            sa[4] += 1.0
                            sa[5] += 1.0 if made else 0.0
                        elif z == "midrange" or z == "fallback_2pt":
                            sa[6] += 1.0
                            sa[7] += 1.0 if made else 0.0
                        elif z == "corner3":
                            sa[8] += 1.0
                            sa[9] += 1.0 if made else 0.0
                        else:
                            sa[10] += 1.0
                            sa[11] += 1.0 if made else 0.0
                    if made and ev.p2 is not None and ev.p2 in off_sub_map:
                        off_sub_map[ev.p2][15] += 1.0  # ast
                    if not made and ev.p3 is not None and ev.p3 in def_sub_map:
                        def_sub_map[ev.p3][20] += 1.0  # blk
                    is_3 = vz > 2.5
                    is_rim = z == "rim"
                    for dsa in def_sub_arrs:
                        dsa[24] += 1.0  # d_opp_fga
                        if made:
                            dsa[25] += 1.0  # d_opp_fgm
                            if is_3:
                                dsa[26] += 1.0  # d_opp_fg3m
                        if is_rim:
                            dsa[27] += 1.0  # d_opp_rim_fga
                        if is_3:
                            dsa[28] += 1.0  # d_opp_3p_fga

            elif ev.kind == "rebound" and pending_miss_v is not None:
                vm = pending_miss_v
                if ev.team_id == off_tid:
                    # Offensive rebound: +(v_oreb - vm) to rebounder, mirror to 5 defenders
                    oreb_val = v_oreb - vm
                    _add_o(ev.p1, 4, oreb_val)
                    _add_d_team(9, -oreb_val)
                    v_before = v_oreb
                    pending_miss_v = None
                    terminal_reached = False
                    if collect_subskills and ev.p1 is not None and ev.p1 in off_sub_map:
                        off_sub_map[ev.p1][18] += 1.0  # oreb
                elif ev.team_id == def_tid:
                    # Defensive rebound: -vm to 5 offensive players, +vm to rebounder
                    _add_o_team(4, -vm)
                    _add_d(ev.p1, 9, vm)
                    pending_miss_v = None
                    terminal_reached = True
                    if collect_subskills and ev.p1 is not None and ev.p1 in def_sub_map:
                        def_sub_map[ev.p1][21] += 1.0  # dreb

            elif ev.kind == "turnover" and ev.team_id == off_tid:
                if ev.p2 is not None:
                    tov_val = v_before + delta_trans
                    _add_o(ev.p1, 5, -tov_val)
                    _add_d(ev.p2, 8, tov_val)
                    ended_in_steal_team = def_tid
                    ts_off["n_live_tov_off"] += 1.0
                    ts_def["n_steal_def"] += 1.0
                    if collect_subskills:
                        if ev.p1 is not None and ev.p1 in off_sub_map:
                            off_sub_map[ev.p1][16] += 1.0  # live_tov
                        if ev.p2 in def_sub_map:
                            def_sub_map[ev.p2][19] += 1.0  # stl
                else:
                    tov_val = v_before
                    _add_o(ev.p1, 5, -tov_val)
                    _add_d_team(8, tov_val)
                    if collect_subskills:
                        if ev.p1 is not None and ev.p1 in off_sub_map:
                            off_sub_map[ev.p1][17] += 1.0  # dead_tov
                        for dsa in def_sub_arrs:
                            dsa[23] += 1.0 / n_def_p  # d_team_tov_forced
                pending_miss_v = None
                terminal_reached = True

            elif ev.kind == "foul" and ev.team_id == def_tid:
                if collect_subskills and ev.p1 is not None and ev.p1 in def_sub_map:
                    def_sub_map[ev.p1][22] += 1.0  # pf

            idx += 1

        # Handle un-rebounded period-end miss or scoreless period-end truncation so
        # conservation holds cleanly on every possession.
        if pending_miss_v is not None:
            _add_o_team(4, -pending_miss_v)
            _add_d_team(9, pending_miss_v)
            terminal_reached = True
        elif not terminal_reached and rec.end_reason == "period_end":
            # Clock expired before shot/TOV: possession value -v_before
            _add_o_team(5, -v_before)
            _add_d_team(8, v_before)

        ts_off["o_ebv_sum"] += poss_o_sum
        ts_def["d_ebv_sum"] += poss_d_sum

        prev_game_id = gid
        prev_period = rec.period
        prev_steal_team = ended_in_steal_team

    return ebv_acc, sub_acc, dict(team_stats)


def verify_team_reconciliation(
    team_stats: Mapping[str, Mapping[str, float]],
    pricing: ActionPricing,
) -> dict[str, Any]:
    """Verify exact team-level conservation identities from methodology §3.4."""
    mu = pricing.mu
    delta_trans = pricing.delta_trans
    max_abs_net_err = 0.0
    max_abs_o_err = 0.0
    max_abs_d_err = 0.0
    team_rows: list[dict[str, float | str]] = []

    for tid, s in sorted(team_stats.items()):
        n_off = s["o_poss"]
        n_def = s["d_poss"]
        if n_off <= 0 or n_def <= 0:
            continue
        ortg = 100.0 * s["pts_off"] / n_off
        drtg = 100.0 * s["pts_def"] / n_def
        net_rtg = ortg - drtg

        o_ebv_100 = 100.0 * s["o_ebv_sum"] / n_off
        d_ebv_100 = 100.0 * s["d_ebv_sum"] / n_def

        expected_o_100 = (ortg - 100.0 * mu) - (100.0 * delta_trans / n_off) * (
            s["n_live_tov_off"] + s["n_trans_start_off"]
        )
        expected_d_100 = (100.0 * mu - drtg) + (100.0 * delta_trans / n_def) * (
            s["n_steal_def"] + s["n_trans_start_def"]
        )
        o_err = o_ebv_100 - expected_o_100
        d_err = d_ebv_100 - expected_d_100

        # Standard ORtg - DRtg recovery per §3.4
        trans_imbalance = (
            100.0
            * delta_trans
            * (s["n_steal_def"] + s["n_live_tov_off"])
            * (1.0 / n_def - 1.0 / n_off)
        )
        net_ebv_adj = o_ebv_100 + d_ebv_100 - trans_imbalance
        net_err = net_ebv_adj - net_rtg

        max_abs_o_err = max(max_abs_o_err, abs(o_err))
        max_abs_d_err = max(max_abs_d_err, abs(d_err))
        max_abs_net_err = max(max_abs_net_err, abs(net_err))
        team_rows.append(
            {
                "team_id": tid,
                "o_poss": n_off,
                "d_poss": n_def,
                "ortg": round(ortg, 4),
                "drtg": round(drtg, 4),
                "o_ebv_100": round(o_ebv_100, 4),
                "d_ebv_100": round(d_ebv_100, 4),
                "o_err_100": round(o_err, 4),
                "d_err_100": round(d_err, 4),
                "net_err_100": round(net_err, 4),
            }
        )

    return {
        "season": pricing.season,
        "n_teams": len(team_rows),
        "max_abs_o_err_100": round(max_abs_o_err, 6),
        "max_abs_d_err_100": round(max_abs_d_err, 6),
        "max_abs_net_err_100": round(max_abs_net_err, 6),
        "within_tolerance": max_abs_net_err <= CONSERVATION_TOLERANCE_PTS100,
    }


def _write_ebv_parquet(
    path: Path,
    season: int,
    pricing_season: int,
    acc: Mapping[tuple[str, date, str, str, str], np.ndarray],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[Any, ...]] = []
    for (gid, gdate, stype, tid, pid), arr in sorted(acc.items()):
        o_ebv = float(arr[2] + arr[3] + arr[4] + arr[5])
        d_ebv = float(arr[6] + arr[7] + arr[8] + arr[9])
        rows.append(
            (
                season,
                pricing_season,
                gid,
                gdate,
                stype,
                tid,
                int(pid),
                float(arr[0]),
                float(arr[1]),
                float(arr[2]),
                float(arr[3]),
                float(arr[4]),
                float(arr[5]),
                float(arr[6]),
                float(arr[7]),
                float(arr[8]),
                float(arr[9]),
                o_ebv,
                d_ebv,
            )
        )
    with duckdb.connect() as con:
        con.execute(
            """
            CREATE TABLE ebv (
                season INTEGER,
                pricing_season INTEGER,
                game_id VARCHAR,
                game_date DATE,
                season_type VARCHAR,
                team_id VARCHAR,
                player_id BIGINT,
                o_poss DOUBLE,
                d_poss DOUBLE,
                o_shot_selection DOUBLE,
                o_shot_conversion DOUBLE,
                o_poss_generation DOUBLE,
                o_poss_retention DOUBLE,
                d_shot_selection DOUBLE,
                d_shot_conversion DOUBLE,
                d_poss_generation DOUBLE,
                d_poss_retention DOUBLE,
                o_ebv_raw DOUBLE,
                d_ebv_raw DOUBLE
            )
            """
        )
        if rows:
            con.executemany(
                "INSERT INTO ebv VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        con.execute(f"COPY ebv TO '{path}' (FORMAT PARQUET, COMPRESSION ZSTD)")


def _write_subskills_parquet(
    path: Path,
    season: int,
    acc: Mapping[tuple[str, date, str, str, str], np.ndarray],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[Any, ...]] = []
    for (gid, gdate, stype, tid, pid), arr in sorted(acc.items()):
        rows.append((season, gid, gdate, stype, tid, int(pid), *(float(x) for x in arr)))
    col_defs = ", ".join(f"{c} DOUBLE" for c in SUBSKILL_COUNT_COLUMNS)
    placeholders = ", ".join(["?"] * (6 + len(SUBSKILL_COUNT_COLUMNS)))
    with duckdb.connect() as con:
        con.execute(
            f"""
            CREATE TABLE sub (
                season INTEGER,
                game_id VARCHAR,
                game_date DATE,
                season_type VARCHAR,
                team_id VARCHAR,
                player_id BIGINT,
                {col_defs}
            )
            """
        )
        if rows:
            con.executemany(f"INSERT INTO sub VALUES ({placeholders})", rows)
        con.execute(f"COPY sub TO '{path}' (FORMAT PARQUET, COMPRESSION ZSTD)")


def aggregate_asof_player_ebv(
    asof_dir: Path,
    season: int,
    target_date: date,
    *,
    k_ebv: float = 250.0,
) -> dict[int, dict[str, float]]:
    """Aggregate strict pre-cutoff (game_date < target_date) player EBV per 100 possessions.

    Applies uniform pseudocount shrinkage ``N / (N + k_ebv)`` to every leaf channel so
    exact tree additivity (``O-Shot + O-Poss == O-EBV``, ``D-Shot + D-Poss == D-EBV``)
    is preserved to machine precision (< 1e-12).
    """
    path = asof_dir / f"{season}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"Missing as-of EBV parquet: {path}")
    with duckdb.connect() as con:
        rows = con.execute(
            f"""
            SELECT player_id,
                   SUM(o_poss) AS o_poss,
                   SUM(d_poss) AS d_poss,
                   SUM(o_shot_selection),
                   SUM(o_shot_conversion),
                   SUM(o_poss_generation),
                   SUM(o_poss_retention),
                   SUM(d_shot_selection),
                   SUM(d_shot_conversion),
                   SUM(d_poss_generation),
                   SUM(d_poss_retention),
                   MAX(pricing_season) AS pricing_season
            FROM read_parquet('{path}')
            WHERE game_date < ?
            GROUP BY player_id
            """,
            [target_date],
        ).fetchall()

    out: dict[int, dict[str, float]] = {}
    for row in rows:
        pid = int(row[0])
        o_poss = float(row[1])
        d_poss = float(row[2])
        p_season = int(row[11])
        if p_season >= season:
            raise ValueError(
                f"Temporal leakage: as-of EBV for season {season} uses pricing_season={p_season}"
            )
        o_scale = (100.0 / (o_poss + k_ebv)) if o_poss > 0 else 0.0
        d_scale = (100.0 / (d_poss + k_ebv)) if d_poss > 0 else 0.0
        o_sel = float(row[3]) * o_scale
        o_conv = float(row[4]) * o_scale
        o_gen = float(row[5]) * o_scale
        o_ret = float(row[6]) * o_scale
        d_sel = float(row[7]) * d_scale
        d_conv = float(row[8]) * d_scale
        d_gen = float(row[9]) * d_scale
        d_ret = float(row[10]) * d_scale
        out[pid] = {
            "o_poss": o_poss,
            "d_poss": d_poss,
            "o_shot_selection": o_sel,
            "o_shot_conversion": o_conv,
            "o_poss_generation": o_gen,
            "o_poss_retention": o_ret,
            "o_ebv": o_sel + o_conv + o_gen + o_ret,
            "d_shot_selection": d_sel,
            "d_shot_conversion": d_conv,
            "d_poss_generation": d_gen,
            "d_poss_retention": d_ret,
            "d_ebv": d_sel + d_conv + d_gen + d_ret,
        }
    return out


def build_action_ev(
    data_root: Path,
    out_dir: Path,
    *,
    seasons: Sequence[int] | None = None,
    alpha_ast: float = DEFAULT_ALPHA_AST,
    alpha_foul: float = DEFAULT_ALPHA_FOUL,
) -> dict[str, Any]:
    """Build action-EV pricing, descriptive & as-of EBV tables, and subskill counts."""
    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    canonical_sources = sorted(season_sources(), key=lambda s: s.year)
    earliest_year = canonical_sources[0].year
    prev_year_map = {
        canonical_sources[i].year: canonical_sources[i - 1].year
        for i in range(1, len(canonical_sources))
    }
    if seasons is not None:
        wanted = set(seasons)
        all_sources = [s for s in canonical_sources if s.year in wanted]
    else:
        all_sources = canonical_sources

    pricings: dict[int, ActionPricing] = {}
    reconciliations: list[dict[str, Any]] = []
    asof_reconciliations: list[dict[str, Any]] = []
    artifacts: dict[str, str] = {}

    def _load_or_get_pricing(year: int) -> ActionPricing:
        if year in pricings:
            return pricings[year]
        p_path = out_dir / "pricing" / f"{year}.json"
        if p_path.exists():
            loaded = ActionPricing.from_dict(json.loads(p_path.read_text()))
            if loaded.season != year:
                raise ValueError(
                    f"Cached pricing {p_path} has season={loaded.season}, expected {year}"
                )
            pricings[year] = loaded
            return loaded
        raise ValueError(
            f"Strict as-of pricing parent for season {year} is missing; "
            f"build season {year} before scoring dependent seasons"
        )

    for src in all_sources:
        poss = load_season_possessions(data_root, src)
        desc_pricing = estimate_action_pricing(src.year, poss)
        pricings[src.year] = desc_pricing

        pricing_path = out_dir / "pricing" / f"{src.year}.json"
        pricing_path.parent.mkdir(parents=True, exist_ok=True)
        pricing_path.write_text(json.dumps(desc_pricing.to_dict(), indent=2) + "\n")
        artifacts[f"pricing/{src.year}.json"] = _sha256_file(pricing_path)

        # Score descriptive EBV + collect raw 24-subskill counts
        ebv_desc, sub_acc, team_stats_desc = score_possessions(
            poss,
            desc_pricing,
            alpha_ast=alpha_ast,
            alpha_foul=alpha_foul,
            collect_subskills=True,
        )
        rec_summary = verify_team_reconciliation(team_stats_desc, desc_pricing)
        reconciliations.append(rec_summary)

        desc_path = out_dir / "player_game_ebv_desc" / f"{src.year}.parquet"
        _write_ebv_parquet(desc_path, src.year, src.year, ebv_desc)
        artifacts[f"player_game_ebv_desc/{src.year}.parquet"] = _sha256_file(desc_path)

        sub_path = out_dir / "player_game_subskills" / f"{src.year}.parquet"
        _write_subskills_parquet(sub_path, src.year, sub_acc)
        artifacts[f"player_game_subskills/{src.year}.parquet"] = _sha256_file(sub_path)

        # Strict as-of pricing parent: strictly prior finished season (frozen at 2022 for 2023+).
        # The earliest canonical season (2004) has no prior PBP season and emits descriptive only.
        if src.year == earliest_year:
            continue
        parent_year = FROZEN_PARENT_YEAR if src.year >= 2023 else prev_year_map[src.year]
        asof_pricing = _load_or_get_pricing(parent_year)
        if asof_pricing.season >= src.year:
            raise ValueError(f"Temporal leakage: parent {asof_pricing.season} >= target {src.year}")

        ebv_asof, _, team_stats_asof = score_possessions(
            poss,
            asof_pricing,
            alpha_ast=alpha_ast,
            alpha_foul=alpha_foul,
            collect_subskills=False,
        )
        asof_rec = verify_team_reconciliation(team_stats_asof, asof_pricing)
        asof_rec["target_season"] = src.year
        asof_rec["pricing_season"] = asof_pricing.season
        asof_reconciliations.append(asof_rec)

        asof_path = out_dir / "player_game_ebv_asof" / f"{src.year}.parquet"
        _write_ebv_parquet(asof_path, src.year, asof_pricing.season, ebv_asof)
        artifacts[f"player_game_ebv_asof/{src.year}.parquet"] = _sha256_file(asof_path)

    rec_path = out_dir / "team_reconciliation.json"
    rec_path.write_text(
        json.dumps({"descriptive": reconciliations, "asof": asof_reconciliations}, indent=2) + "\n"
    )
    artifacts["team_reconciliation.json"] = _sha256_file(rec_path)

    elapsed = time.perf_counter() - t0
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
    all_recs = reconciliations + asof_reconciliations
    manifest: dict[str, Any] = {
        "contract": CONTRACT,
        "alpha_ast": alpha_ast,
        "alpha_foul": alpha_foul,
        "frozen_parent_year": FROZEN_PARENT_YEAR,
        "seasons": [s.year for s in all_sources],
        "asof_seasons": [r["target_season"] for r in asof_reconciliations],
        "elapsed_seconds": round(elapsed, 2),
        "peak_rss_mib": round(peak_mb, 1),
        "max_abs_net_err_100": max(r["max_abs_net_err_100"] for r in all_recs),
        "all_within_tolerance": all(r["within_tolerance"] for r in all_recs),
        "artifacts": artifacts,
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build ARC/LOKI action-EV EBV tables (#364).")
    parser.add_argument("data_root", type=Path, help="Path to BIL data/ directory")
    parser.add_argument("out_dir", type=Path, help="Output directory for action-EV artifacts")
    parser.add_argument("--seasons", type=int, nargs="*", default=None, help="Optional season list")
    parser.add_argument("--alpha-ast", type=float, default=DEFAULT_ALPHA_AST)
    parser.add_argument("--alpha-foul", type=float, default=DEFAULT_ALPHA_FOUL)
    args = parser.parse_args(argv)
    manifest = build_action_ev(
        args.data_root,
        args.out_dir,
        seasons=args.seasons,
        alpha_ast=args.alpha_ast,
        alpha_foul=args.alpha_foul,
    )
    print(json.dumps({k: v for k, v in manifest.items() if k != "artifacts"}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
