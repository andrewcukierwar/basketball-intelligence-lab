"""Possession sequence models and action values vs short-history controls (#647).

Question: does logged action order carry information beyond the last event
and recent counts?  Small causal models are tested before any transformer,
adapting hockey possession-aware recurrent history and soccer state-value
differences to basketball possession boundaries (VAEP-style
``pts + V(next) - V(current)`` with terminal continuation zero).

Frozen protocol (in code before the scored run):

* **Universe.** Regular-season (``002``) accepted possessions from the
  canonical model-row set (``season_sources`` row sets, issue-93-v1),
  joined to pilot events with ``start_seq <= seq < end_seq`` (the #364/#555
  interval join).  Only core kinds (shot, free_throw, rebound, turnover,
  foul) enter token sequences.  Substitutions, timeouts, replays, jump
  balls, violations, period markers and other non-core events inside an
  interval are counted in the audit and excluded from tokens; they never
  break a free-throw trip (the #555 rule).  No cross-game attention or
  cross-game features exist anywhere in this module: every feature is a
  function of one possession prefix plus its own clock/score context.
* **Vocabulary.** A frozen 24-token vocabulary (BOS + 23 targets incl.
  EOS) mapped from contemporaneous pilot fields only (kind, team relative
  to the possession offense, points on the event, slot-1/slot-2 actor
  presence) plus the structured free-throw class/ordinal evidence imported
  from #555 (``load_ft_evidence``).  Terminal results, final totals and
  free-text descriptions are never read: ``game.home_final/away_final``
  and all description columns are masked (they are not selected by the
  loader queries).  Running credited points inside the possession are
  prefix information computed from score allocation of prefix events.
* **Clocks.** Event order is pilot ``seq`` (stream revision 1).  Clock
  direction is audited (``remaining_ms`` non-increasing within a period in
  seq order; ties are dead-ball clusters sharing a clock, ordered by seq;
  ``revises_seq`` corrections are counted).  Dev fits are fail-closed:
  every training possession date is strictly before the fold origin (the
  earliest test-fold game date) and strictly before 2023-07-01
  (``DEV_CUTOFF`` from #637, imported).  Whole games are blocked: a game
  is entirely in at most one of train/inner/dev/stress.
* **Arms (next-event).** marginal unigram; last-event Markov transition
  table (smoothing pseudo-count 10 x marginal); count-only multinomial
  logistic (prefix token counts + clock context, order-invariant);
  count+last logistic (strongest simple control: counts + last-token
  one-hot + context); short-history boosting (LightGBM on counts +
  last-4 one-hots + context); small recurrent model (multinomial logistic
  on multi-decay recurrent state features + counts + context, a linear
  RNN state in numpy/sklearn: torch is absent in the inspected
  environment, nothing is installed).  ML arms train on every second
  step (deterministic stride 2) and are scored on every test step.
  A causal possession transformer runs only if the predeclared inner
  gate passes on earlier data (train 2019-20, validate 2020-21:
  recurrent log loss at least 0.005 below both count-only and last-event);
  the gate outcome and the torch-absence skip are both recorded.
* **Placebos.** Same-prefix order shuffles (seed 535) destroy prefix
  order while preserving the prefix multiset and every context value.
  Count-only features are exactly invariant (asserted in tests); order
  arms are retrained-free evaluated on shuffled test prefixes only.
  A preserve-last shuffle (earlier positions shuffled, last token fixed)
  isolates order beyond last-event+counts; count+last is exactly invariant
  to it by construction.
* **State value.** V(prefix) predicts realized remaining credited points
  in the possession (terminal continuation 0).  Arms: last-token mean
  table, count ridge, count+last ridge, recurrent ridge, short-history
  LightGBM regressor.  Immediate reward ``r_t = pts_t + V(s_t) -
  V(s_{t-1})`` plus an EOS closure term telescopes exactly to possession
  points minus V(BOS); ownership (event team / slot-1 actor) conservation
  is audited.  Horizon sensitivity refits count+last and recurrent ridge
  on the extended target (current remaining minus signed next-possession
  points).  ARC (#643 retain-none context) enters only as a frozen
  season-opening EBV lineup predictor of possession points at BOS,
  importing the #550 decayed aggregation and frozen scales; it is a
  diagnostic comparator, never a candidate placement, and no #643/#640
  file is modified.  Observed conditional values are expectations under
  the logged behaviour only: no policy-optimization claim is made.
* **Transfer.** Per team-game summaries exported from dev folds are
  dated past-only (each summary uses a model fitted before that season).
  A bounded #640-style diagnostic asks whether trailing summaries improve
  a shrunk trailing turnover-rate control on pilot turnover rate; the
  full #556 margin channel transfer is recorded as skipped (bounded
  compute; #640 already quantified its own channel downstream).
* **Statistics.** Primary next-event log loss.  Declared pooled Holm
  family (4 contrasts vs prespecified controls).  Paired week-cluster
  (Monday-Sunday ET) bootstrap, 10,000 draws, seed 535, plus whole-game
  sensitivity.  Gold/Silver stress, if requested, is exposed
  post-selection only and excluded from every gate and Holm family.

CLI (fail-fast layout-robust repo guard before any input loading;
exclusive-create output outside the repository)::

    python -m bil.models.m12_sequence --data-root "$ROOT/data" \
        --output /private/tmp/bil647/run1/evidence.json
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import math
import resource
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from bil.evaluation.m12_panels import DEV_CUTOFF, holm_family, monday_ord
from bil.models.m12_ablations import (
    ARC_FROZEN_S_D,
    ARC_FROZEN_S_O,
    decayed_ebv_at,
    load_ebv_rows,
)
from bil.models.m12_events import load_ft_evidence, verify_pilot_artifacts

VERSION = "m12-sequence-issue-647-v1"
TIME_BASIS = "retrospective_date_proxy"
BOOTSTRAP_DRAWS = 10_000
BOOTSTRAP_SEED = 535
TRAIN_STRIDE = 2
SHUFFLE_SEED = 535
ROLLOUT_SEED = 535
ROLLOUT_POSSESSIONS_PER_FOLD = 2000
ROLLOUT_MAX_STEPS = 20
V_EXCLUDED_END_REASONS = frozenset({"period_end", "jump_ball", "other"})
GATE_MARGIN = 0.005
LAST_EVENT_PSEUDO = 10.0
V_LAST_PSEUDO = 200.0
RECURRENT_DECAYS: tuple[float, ...] = (0.0, 0.5, 0.85, 0.97)
CORE_KINDS = frozenset({"shot", "free_throw", "rebound", "turnover", "foul"})

TOKENS: tuple[str, ...] = (
    "BOS",
    "SHOT_MISS_O",
    "SHOT_MAKE2_O",
    "SHOT_MAKE3_O",
    "SHOT_OTHER",
    "FT_MAKE_NONFINAL_O",
    "FT_MISS_NONFINAL_O",
    "FT_MAKE_FINAL_O",
    "FT_MISS_FINAL_O",
    "FT_MAKE_TECH_O",
    "FT_MISS_TECH_O",
    "FT_OTHER",
    "REB_O_CRED",
    "REB_O_TEAM",
    "REB_D_CRED",
    "REB_D_TEAM",
    "TOV_O_STEAL",
    "TOV_O_DEAD",
    "TOV_O_TEAM",
    "TOV_OTHER",
    "FOUL_D",
    "FOUL_O",
    "FOUL_OTHER",
    "EOS",
)
TOKEN_INDEX: dict[str, int] = {name: i for i, name in enumerate(TOKENS)}
N_TOKENS = len(TOKENS)
N_TARGETS = N_TOKENS - 1  # targets are tokens 1..23 (BOS is never a target)
VOCAB_SHA256 = hashlib.sha256("\n".join(TOKENS).encode("utf-8")).hexdigest()

BOS = TOKEN_INDEX["BOS"]
EOS = TOKEN_INDEX["EOS"]
TOV_TOKENS: frozenset[int] = frozenset(
    {
        TOKEN_INDEX["TOV_O_STEAL"],
        TOKEN_INDEX["TOV_O_DEAD"],
        TOKEN_INDEX["TOV_O_TEAM"],
        TOKEN_INDEX["TOV_OTHER"],
    }
)
# Token -> credited offense points of the event itself (for rollouts/synthetic
# sequences where credited allocation is unavailable).  Made shots score
# 2/3, made free throws 1; everything else 0 from the offense perspective.
TOKEN_OFFENSE_POINTS: NDArray[np.float64] = np.zeros(N_TOKENS, dtype=np.float64)
TOKEN_OFFENSE_POINTS[TOKEN_INDEX["SHOT_MAKE2_O"]] = 2.0
TOKEN_OFFENSE_POINTS[TOKEN_INDEX["SHOT_MAKE3_O"]] = 3.0
for _name in (
    "FT_MAKE_NONFINAL_O",
    "FT_MAKE_FINAL_O",
    "FT_MAKE_TECH_O",
):
    TOKEN_OFFENSE_POINTS[TOKEN_INDEX[_name]] = 1.0

FloatArray = NDArray[np.float64]
Float32Array = NDArray[np.float32]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]

# STEP-0 prototype constants (computed before this module was written,
# train 2019-20 -> validate 2020-21, full steps; ARC on dev folds).
STEP0_EXPECTED: dict[str, float] = {
    "inner_l9_marginal_logloss": 2.0891433985218124,
    "inner_l9_last_event_logloss": 0.9043364219837701,
    "arc_bos_mse_2021": 1.4161746731856102,
    "arc_bos_mse_2022": 1.4088489875362005,
}
STEP0_TOLERANCE = 1e-6


# --- tokenization (contemporaneous pilot fields + #555 FT evidence only) ---


def tokenize_event(
    kind: str,
    team_rel: str,
    pts_total: int,
    ft_cls: str | None,
    ft_attempt: int | None,
    ft_total: int | None,
    actor1_missing: bool,
    actor2_present: bool,
) -> int:
    """Map one core pilot event to its frozen vocabulary token index.

    ``team_rel`` is ``"O"``/``"D"``/``"X"`` (offense/defense/other team of
    the possession).  Only fields observable at the event itself are used:
    the event's own points, actor presence, and the #555 structured FT
    class/ordinal.  No description text, no future event, no final score.
    """
    if kind == "shot":
        if team_rel != "O":
            return TOKEN_INDEX["SHOT_OTHER"]
        if pts_total == 0:
            return TOKEN_INDEX["SHOT_MISS_O"]
        if pts_total == 2:
            return TOKEN_INDEX["SHOT_MAKE2_O"]
        if pts_total == 3:
            return TOKEN_INDEX["SHOT_MAKE3_O"]
        return TOKEN_INDEX["SHOT_OTHER"]
    if kind == "free_throw":
        if team_rel != "O":
            return TOKEN_INDEX["FT_OTHER"]
        if ft_cls in ("ft_technical", "ft_flagrant"):
            return TOKEN_INDEX["FT_MAKE_TECH_O" if pts_total > 0 else "FT_MISS_TECH_O"]
        if ft_cls != "ft" or ft_attempt is None or ft_total is None:
            return TOKEN_INDEX["FT_OTHER"]
        final = ft_attempt >= ft_total
        if pts_total > 0:
            return TOKEN_INDEX["FT_MAKE_FINAL_O" if final else "FT_MAKE_NONFINAL_O"]
        return TOKEN_INDEX["FT_MISS_FINAL_O" if final else "FT_MISS_NONFINAL_O"]
    if kind == "rebound":
        side = "O" if team_rel == "O" else "D"
        credit = "TEAM" if actor1_missing else "CRED"
        return TOKEN_INDEX[f"REB_{side}_{credit}"]
    if kind == "turnover":
        if team_rel != "O":
            return TOKEN_INDEX["TOV_OTHER"]
        if actor1_missing:
            return TOKEN_INDEX["TOV_O_TEAM"]
        return TOKEN_INDEX["TOV_O_STEAL" if actor2_present else "TOV_O_DEAD"]
    if kind == "foul":
        if team_rel == "D":
            return TOKEN_INDEX["FOUL_D"]
        if team_rel == "O":
            return TOKEN_INDEX["FOUL_O"]
        return TOKEN_INDEX["FOUL_OTHER"]
    raise ValueError(f"non-core event kind cannot be tokenized: {kind!r}")


def token_owner_team(token: int) -> str:
    """Ownership bucket of a token: offense team, defense team, or other."""
    name = TOKENS[token]
    if name in ("BOS", "EOS"):
        return "O" if name == "EOS" else "none"
    if name.endswith("_D") or name in ("REB_D_CRED", "REB_D_TEAM", "FOUL_D"):
        return "D"
    if name.endswith("_OTHER") or name == "FT_OTHER" or name == "SHOT_OTHER":
        return "X"
    return "O"


# --- possession sequences ----------------------------------------------------


@dataclass(frozen=True)
class SeqEvent:
    """One core event inside a possession, in seq order."""

    token: int
    credited_pts: float  # offense-credited points of this event in this possession
    remaining_ms: int
    period: int
    actor1: str | None
    actor2_present: bool
    team_rel: str
    seq: int


@dataclass(frozen=True)
class Possession:
    """One accepted regular-season possession with its core token sequence."""

    game_id: str
    possession_seq: int
    game_date: date
    period: int
    offense_team_id: str
    defense_team_id: str
    offense_players: tuple[str, ...]
    defense_players: tuple[str, ...]
    model_points: float
    end_reason: str
    events: tuple[SeqEvent, ...]
    start_remaining_ms: int
    start_period: int

    @property
    def tokens(self) -> tuple[int, ...]:
        return tuple(e.token for e in self.events)

    @property
    def credited_total(self) -> float:
        return float(sum(e.credited_pts for e in self.events))


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _parse_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


@dataclass(frozen=True)
class LoadedSeason:
    possessions: tuple[Possession, ...]
    audit: dict[str, Any]
    shas: dict[str, Any]


def load_season(data_root: Path, season_year: int) -> LoadedSeason:
    """Load one season of possession core-token sequences (fail-closed pins).

    Verifies the pilot manifest pin and listed artifact hashes via the
    imported #555 verifier before any table is read, resolves raw FT
    evidence by SHA via ``load_ft_evidence``, and hashes the model-row
    table.  Final-score/description columns are never selected.
    """
    import duckdb

    from bil.models.lebron.luck import season_sources

    source = next(s for s in season_sources() if s.year == season_year)
    pilot_dir = data_root / "processed" / source.label / source.pilot_build
    row_dir = data_root / "processed" / source.label / source.row_set
    verify_pilot_artifacts(pilot_dir, source.pilot_manifest_sha256)
    ft_evidence = load_ft_evidence(data_root, source.label, pilot_dir)

    con = duckdb.connect()
    con.execute("SET threads = 2")
    con.execute("SET memory_limit = '2GB'")
    try:
        game_rows = con.execute(
            f"""
            SELECT game_id, game_date FROM read_parquet('{pilot_dir}/game.parquet')
            WHERE substr(game_id, 1, 3) = '002'
            QUALIFY ROW_NUMBER() OVER (PARTITION BY game_id ORDER BY revision DESC) = 1
            """
        ).fetchall()
        game_dates: dict[str, date] = {str(g): _parse_date(d) for g, d in game_rows}
        poss_rows = con.execute(
            f"""
            SELECT m.game_id, m.possession_seq, m.period, m.offense_team_id,
                   m.defense_team_id, m.model_points,
                   m.offense_player_ids, m.defense_player_ids, p.end_reason
            FROM read_parquet('{row_dir}/model_row.parquet') m
            LEFT JOIN read_parquet('{pilot_dir}/possession.parquet') p
              ON p.game_id = m.game_id AND p.stream_revision = m.stream_revision
             AND p.possession_seq = m.possession_seq
            WHERE m.season_type = 'regular' AND substr(m.game_id, 1, 3) = '002'
            ORDER BY m.game_id, m.possession_seq
            """
        ).fetchall()
        start_rows = con.execute(
            f"""
            SELECT m.game_id, m.possession_seq, e.remaining_ms, e.period
            FROM read_parquet('{row_dir}/model_row.parquet') m
            JOIN read_parquet('{pilot_dir}/event.parquet') e
              ON e.game_id = m.game_id AND e.stream_revision = m.stream_revision
             AND e.seq = m.start_seq
            WHERE m.season_type = 'regular' AND substr(m.game_id, 1, 3) = '002'
            """
        ).fetchall()
        starts: dict[tuple[str, int], tuple[int, int]] = {
            (str(g), int(ps)): (int(rem), int(per)) for g, ps, rem, per in start_rows
        }
        event_rows = con.execute(
            f"""
            SELECT e.game_id, m.possession_seq, e.seq, e.period, e.remaining_ms,
                   e.kind, e.team_id, e.home_delta, e.away_delta,
                   e.source_event_id, e.revises_seq, a1.player_id, a2.player_id,
                   sa.points_delta, sa.scoring_team_id
            FROM read_parquet('{row_dir}/model_row.parquet') m
            JOIN read_parquet('{pilot_dir}/event.parquet') e
              ON e.game_id = m.game_id AND e.stream_revision = m.stream_revision
             AND e.seq >= m.start_seq AND e.seq < m.end_seq
            LEFT JOIN read_parquet('{pilot_dir}/event_actor.parquet') a1
              ON a1.game_id = e.game_id AND a1.stream_revision = e.stream_revision
             AND a1.seq = e.seq AND a1.slot = 1
            LEFT JOIN read_parquet('{pilot_dir}/event_actor.parquet') a2
              ON a2.game_id = e.game_id AND a2.stream_revision = e.stream_revision
             AND a2.seq = e.seq AND a2.slot = 2
            LEFT JOIN read_parquet('{pilot_dir}/score_allocation.parquet') sa
              ON sa.game_id = e.game_id AND sa.stream_revision = e.stream_revision
             AND sa.seq = e.seq AND sa.possession_seq = m.possession_seq
            WHERE m.season_type = 'regular' AND substr(m.game_id, 1, 3) = '002'
            ORDER BY m.game_id, m.possession_seq, e.seq
            """
        ).fetchall()
        noncore_rows = con.execute(
            f"""
            SELECT e.kind, count(*)
            FROM read_parquet('{row_dir}/model_row.parquet') m
            JOIN read_parquet('{pilot_dir}/event.parquet') e
              ON e.game_id = m.game_id AND e.stream_revision = m.stream_revision
             AND e.seq >= m.start_seq AND e.seq < m.end_seq
            WHERE m.season_type = 'regular' AND substr(m.game_id, 1, 3) = '002'
              AND e.kind NOT IN ('shot', 'free_throw', 'rebound', 'turnover', 'foul')
            GROUP BY ALL
            """
        ).fetchall()
        clock_rows = con.execute(
            f"""
            WITH ordered AS (
              SELECT game_id, period, remaining_ms,
                     lag(remaining_ms) OVER w AS prev_rem,
                     lag(period) OVER w AS prev_per
              FROM read_parquet('{pilot_dir}/event.parquet')
              WHERE substr(game_id, 1, 3) = '002' AND stream_revision = 1
              WINDOW w AS (PARTITION BY game_id ORDER BY seq)
            )
            SELECT count(*) FILTER (WHERE prev_rem IS NOT NULL AND period = prev_per
                                    AND remaining_ms = prev_rem),
                   count(*) FILTER (WHERE prev_rem IS NOT NULL AND period = prev_per
                                    AND remaining_ms > prev_rem),
                   count(*) FILTER (WHERE prev_per IS NOT NULL AND period < prev_per),
                   count(distinct game_id)
            FROM ordered
            """
        ).fetchone()
        assert clock_rows is not None
        dup_seq_raw = con.execute(
            f"""
            SELECT count(*) FROM (
              SELECT game_id, stream_revision, seq, count(*) AS c
              FROM read_parquet('{pilot_dir}/event.parquet')
              WHERE substr(game_id, 1, 3) = '002'
              GROUP BY ALL HAVING c > 1
            )
            """
        ).fetchone() or (0,)
        dup_seq = int(dup_seq_raw[0])
        revises_n_raw = con.execute(
            f"""
            SELECT count(*)
            FROM read_parquet('{row_dir}/model_row.parquet') m
            JOIN read_parquet('{pilot_dir}/event.parquet') e
              ON e.game_id = m.game_id AND e.stream_revision = m.stream_revision
             AND e.seq >= m.start_seq AND e.seq < m.end_seq
            WHERE m.season_type = 'regular' AND substr(m.game_id, 1, 3) = '002'
              AND e.revises_seq IS NOT NULL
            """
        ).fetchone() or (0,)
        revises_n = int(revises_n_raw[0])
    finally:
        con.close()

    by_poss: dict[tuple[str, int], list[tuple[Any, ...]]] = defaultdict(list)
    token_counter: Counter[str] = Counter()
    ft_other_reasons: Counter[str] = Counter()
    for row in event_rows:
        (
            gid,
            pseq,
            seq,
            per,
            rem,
            kind,
            team_id,
            home_delta,
            away_delta,
            src_id,
            _rev,
            a1,
            a2,
            sa_pts,
            sa_team,
        ) = row
        if kind not in CORE_KINDS:
            continue
        by_poss[(str(gid), int(pseq))].append(tuple(row))
    # Second pass with possession offense/defense known (rows kept raw above).
    poss_meta: dict[tuple[str, int], tuple[str, str]] = {}
    for gid, pseq, _per, off, defe, _mp, _op, _dp, _er in poss_rows:
        poss_meta[(str(gid), int(pseq))] = (str(off), str(defe))
    grouped: dict[tuple[str, int], list[SeqEvent]] = defaultdict(list)
    for key, rows in by_poss.items():
        off, defe = poss_meta[key]
        for row in rows:
            (
                gid,
                pseq,
                seq,
                per,
                rem,
                kind,
                team_id,
                home_delta,
                away_delta,
                src_id,
                _rev,
                a1,
                a2,
                sa_pts,
                sa_team,
            ) = row
            team = None if team_id is None else str(team_id)
            rel = "O" if team == off else "D" if team == defe else "X"
            cls, att, tot = ft_evidence.get((str(gid), str(src_id)), (None, None, None))
            token = tokenize_event(
                str(kind),
                rel,
                int(home_delta) + int(away_delta),
                cls,
                att,
                tot,
                a1 is None,
                a2 is not None,
            )
            if TOKENS[token] == "FT_OTHER":
                if rel != "O":
                    ft_other_reasons["non_offense_team"] += 1
                elif cls != "ft":
                    ft_other_reasons["unknown_or_missing_class"] += 1
                else:
                    ft_other_reasons["missing_ordinal"] += 1
            credited = 0.0
            if sa_pts is not None and sa_team is not None and str(sa_team) == off:
                credited = float(sa_pts)
            grouped[key].append(
                SeqEvent(
                    token=token,
                    credited_pts=credited,
                    remaining_ms=int(rem),
                    period=int(per),
                    actor1=None if a1 is None else str(a1),
                    actor2_present=a2 is not None,
                    team_rel=rel,
                    seq=int(seq),
                )
            )
            token_counter[TOKENS[token]] += 1

    possessions: list[Possession] = []
    mismatch = 0
    max_mismatch = 0.0
    empty_core = 0
    for gid, pseq, per, off, defe, mp, offp, defp, end_reason in poss_rows:
        gid_s, pseq_i = str(gid), int(pseq)
        if gid_s not in game_dates:
            raise ValueError(f"model_row game {gid_s} has no pilot game date")
        events = tuple(grouped.get((gid_s, pseq_i), ()))
        if not events:
            empty_core += 1
        credited_total = float(sum(e.credited_pts for e in events))
        if abs(credited_total - float(mp)) > 1e-9:
            mismatch += 1
            max_mismatch = max(max_mismatch, abs(credited_total - float(mp)))
        start_rem, start_per = starts.get(
            (gid_s, pseq_i),
            (events[0].remaining_ms if events else 720000, int(per)),
        )
        possessions.append(
            Possession(
                game_id=gid_s,
                possession_seq=pseq_i,
                game_date=game_dates[gid_s],
                period=int(per),
                offense_team_id=str(off),
                defense_team_id=str(defe),
                offense_players=tuple(str(x) for x in (offp or ())),
                defense_players=tuple(str(x) for x in (defp or ())),
                model_points=float(mp),
                end_reason=str(end_reason) if end_reason is not None else "other",
                events=events,
                start_remaining_ms=start_rem,
                start_period=start_per,
            )
        )
    manifest = json.loads((pilot_dir / "manifest.json").read_bytes())
    listed = {str(a["filename"]): str(a["sha256"]) for a in manifest.get("output_artifacts", [])}
    shas: dict[str, Any] = {
        "season_label": source.label,
        "pilot_manifest_sha256": source.pilot_manifest_sha256,
        "pilot_listed_sha256": listed,
        "row_manifest_sha256": source.row_manifest_sha256,
        "model_row_parquet_sha256": _sha256_file(row_dir / "model_row.parquet"),
        "score_allocation_parquet_sha256": _sha256_file(pilot_dir / "score_allocation.parquet"),
    }
    audit: dict[str, Any] = {
        "season_year": season_year,
        "possessions": len(possessions),
        "games": len({p.game_id for p in possessions}),
        "empty_core_possessions": empty_core,
        "token_counts": dict(sorted(token_counter.items())),
        "ft_other_reasons": dict(sorted(ft_other_reasons.items())),
        "noncore_inside_possession_intervals": {str(k): int(v) for k, v in sorted(noncore_rows)},
        "substitutions_inside_intervals": int(dict(noncore_rows).get("substitution", 0)),
        "clock_ties_same_period": int(clock_rows[0]),
        "clock_inversions_same_period": int(clock_rows[1]),
        "period_decreases_in_seq": int(clock_rows[2]),
        "duplicate_game_seq_groups": int(dup_seq),
        "revises_seq_nonnull_in_intervals": int(revises_n),
        "credited_points_vs_model_points_mismatch_possessions": mismatch,
        "credited_points_vs_model_points_max_abs_diff": max_mismatch,
        "end_reason_counts": dict(sorted(Counter(p.end_reason for p in possessions).items())),
        "date_min": min(p.game_date for p in possessions).isoformat(),
        "date_max": max(p.game_date for p in possessions).isoformat(),
    }
    return LoadedSeason(possessions=tuple(possessions), audit=audit, shas=shas)


def assert_train_before_origin(train: Sequence[Possession], origin: date, *, label: str) -> None:
    """Fail closed unless every training game is strictly before ``origin``
    and strictly before the 2023-07-01 dev cutoff."""
    if not train:
        raise ValueError(f"{label}: empty training pool")
    latest = max(p.game_date for p in train)
    if latest >= origin:
        raise ValueError(f"{label}: training date {latest} is not strictly before origin {origin}")
    if latest >= DEV_CUTOFF:
        raise ValueError(f"{label}: training date {latest} crosses DEV_CUTOFF {DEV_CUTOFF}")


# --- step blocks and features -------------------------------------------------


@dataclass
class StepBlock:
    prefixes: list[list[int]]
    y_next: IntArray  # target class 0..22 for every step
    remaining: FloatArray  # realized remaining credited points from this prefix
    period: IntArray
    remaining_s: FloatArray
    points_sofar: FloatArray
    prefix_len: IntArray
    is_bos: BoolArray
    week_ord: IntArray
    game_key: list[str]
    poss_index: IntArray


def _shuffled_prefix(
    tokens: Sequence[int], rng: np.random.Generator, *, preserve_last: bool = False
) -> list[int]:
    core = list(tokens[1:])
    if preserve_last and core:
        head, last = core[:-1], core[-1:]
        if len(head) > 1:
            perm = rng.permutation(len(head))
            head = [head[int(i)] for i in perm]
        core = [*head, *last]
    elif len(core) > 1:
        perm = rng.permutation(len(core))
        core = [core[int(i)] for i in perm]
    return [BOS, *core]


def iter_step_blocks(
    possessions: Sequence[Possession],
    *,
    shuffle: bool | str = False,
    seed: int = SHUFFLE_SEED,
    block_size: int = 65536,
    value_filter: Callable[[Possession], bool] | None = None,
) -> list[StepBlock]:
    """Materialize causal prefix steps (BOS step through the EOS step)."""
    rng = np.random.default_rng(int(seed)) if shuffle else None
    blocks: list[StepBlock] = []
    prefixes: list[list[int]] = []
    y_next: list[int] = []
    remaining: list[float] = []
    period_l: list[int] = []
    rem_s: list[float] = []
    pts_l: list[float] = []
    plen_l: list[int] = []
    bos_l: list[bool] = []
    week_l: list[int] = []
    game_l: list[str] = []
    poss_l: list[int] = []

    def flush() -> None:
        if not prefixes:
            return
        blocks.append(
            StepBlock(
                prefixes=list(prefixes),
                y_next=np.asarray(y_next, dtype=np.int64),
                remaining=np.asarray(remaining, dtype=np.float64),
                period=np.asarray(period_l, dtype=np.int64),
                remaining_s=np.asarray(rem_s, dtype=np.float64),
                points_sofar=np.asarray(pts_l, dtype=np.float64),
                prefix_len=np.asarray(plen_l, dtype=np.int64),
                is_bos=np.asarray(bos_l, dtype=bool),
                week_ord=np.asarray(week_l, dtype=np.int64),
                game_key=list(game_l),
                poss_index=np.asarray(poss_l, dtype=np.int64),
            )
        )
        prefixes.clear()
        y_next.clear()
        remaining.clear()
        period_l.clear()
        rem_s.clear()
        pts_l.clear()
        plen_l.clear()
        bos_l.clear()
        week_l.clear()
        game_l.clear()
        poss_l.clear()

    for p_idx, poss in enumerate(possessions):
        if value_filter is not None and not value_filter(poss):
            continue
        toks = poss.tokens
        credited_cum = 0.0
        week = monday_ord(poss.game_date)
        for t in range(len(toks) + 1):
            prefix_core = toks[:t]
            if t > 0:
                credited_cum += poss.events[t - 1].credited_pts
            full_prefix = [BOS, *prefix_core]
            if rng is not None:
                full_prefix = _shuffled_prefix(
                    full_prefix, rng, preserve_last=(shuffle == "preserve_last")
                )
            prefixes.append(full_prefix)
            y_next.append((toks[t] if t < len(toks) else EOS) - 1)
            remaining.append(float(poss.model_points - credited_cum))
            if t > 0:
                period_l.append(poss.events[t - 1].period)
                rem_s.append(poss.events[t - 1].remaining_ms / 1000.0)
            else:
                period_l.append(poss.start_period)
                rem_s.append(poss.start_remaining_ms / 1000.0)
            pts_l.append(float(credited_cum))
            plen_l.append(t)
            bos_l.append(t == 0)
            week_l.append(week)
            game_l.append(poss.game_id)
            poss_l.append(p_idx)
            if len(prefixes) >= block_size:
                flush()
    flush()
    return blocks


def _context_matrix(
    period: NDArray[np.int64],
    remaining_s: NDArray[np.float64],
    points_sofar: NDArray[np.float64],
    prefix_len: NDArray[np.int64],
    is_bos: NDArray[np.bool_],
) -> Float32Array:
    n = int(period.size)
    out = np.zeros((n, 5), dtype=np.float32)
    out[:, 0] = np.minimum(period, 5).astype(np.float32) / 5.0
    out[:, 1] = (np.clip(remaining_s, 0.0, 720.0) / 720.0).astype(np.float32)
    out[:, 2] = (np.clip(points_sofar, 0.0, 12.0) / 6.0).astype(np.float32)
    out[:, 3] = (np.minimum(prefix_len, 16) / 8.0).astype(np.float32)
    out[:, 4] = is_bos.astype(np.float32)
    return out


def build_features(
    prefixes: Sequence[Sequence[int]],
    period: NDArray[np.int64],
    remaining_s: NDArray[np.float64],
    points_sofar: NDArray[np.float64],
    *,
    prefix_len: NDArray[np.int64] | None = None,
    is_bos: NDArray[np.bool_] | None = None,
    arm: str,
) -> Float32Array:
    """Frozen per-arm feature matrix for causal prefixes (BOS included)."""
    n = len(prefixes)
    if prefix_len is None:
        prefix_len = np.asarray([max(0, len(p) - 1) for p in prefixes], dtype=np.int64)
    if is_bos is None:
        is_bos = np.asarray([len(p) <= 1 for p in prefixes], dtype=bool)
    ctx = _context_matrix(period, remaining_s, points_sofar, prefix_len, is_bos)
    counts = np.zeros((n, N_TOKENS), dtype=np.float32)
    last_oh = np.zeros((n, N_TOKENS), dtype=np.float32)
    last4_oh = np.zeros((n, 4 * N_TOKENS), dtype=np.float32)
    decay_feats = np.zeros((n, len(RECURRENT_DECAYS) * N_TOKENS), dtype=np.float32)
    need_decay = arm in ("recurrent_linear", "v_recurrent")
    for i, pref in enumerate(prefixes):
        last_oh[i, int(pref[-1])] = 1.0
        for pos in range(4):
            tok = int(pref[-1 - pos]) if len(pref) > pos else BOS
            last4_oh[i, pos * N_TOKENS + tok] = 1.0
        for tok in pref[1:]:
            counts[i, int(tok)] += 1.0
        if need_decay:
            L = len(pref)
            for tok_pos, tok in enumerate(pref):
                age = L - 1 - tok_pos
                for d_idx, decay in enumerate(RECURRENT_DECAYS):
                    w = 1.0 if age == 0 else float(decay**age)
                    if w:
                        decay_feats[i, d_idx * N_TOKENS + int(tok)] += w
    count_block = counts[:, 1:]  # BOS/EOS never counted as prefix content
    if arm == "count_only":
        return np.hstack([count_block, ctx]).astype(np.float32)
    if arm == "count_last":
        return np.hstack([count_block, last_oh, ctx]).astype(np.float32)
    if arm == "recurrent_linear":
        return np.hstack([decay_feats, count_block, ctx]).astype(np.float32)
    if arm in ("short_history", "v_short_hist"):
        return np.hstack([count_block, last_oh, last4_oh, ctx]).astype(np.float32)
    if arm in ("v_count",):
        return np.hstack([count_block, ctx]).astype(np.float32)
    if arm in ("v_count_last", "v_recurrent_count_last"):
        return np.hstack([count_block, last_oh, ctx]).astype(np.float32)
    if arm == "v_recurrent":
        return np.hstack([decay_feats, count_block, ctx]).astype(np.float32)
    raise ValueError(f"unknown feature arm: {arm!r}")


def block_features(block: StepBlock, arm: str) -> Float32Array:
    return build_features(
        block.prefixes,
        block.period,
        block.remaining_s,
        block.points_sofar,
        prefix_len=block.prefix_len,
        is_bos=block.is_bos,
        arm=arm,
    )


def build_matrix(
    possessions: Sequence[Possession],
    arm: str,
    *,
    stride: int = 1,
    shuffle: bool = False,
    value_filter: Callable[[Possession], bool] | None = None,
    target: str = "next",
) -> tuple[Float32Array, IntArray | FloatArray, list[StepBlock]]:
    """Concatenate feature blocks; returns (X, y, blocks) with stride applied to rows."""
    blocks = iter_step_blocks(possessions, shuffle=shuffle, value_filter=value_filter)
    xs: list[Float32Array] = []
    ys: list[NDArray[np.int64] | FloatArray] = []
    for block in blocks:
        x = block_features(block, arm)
        y = block.y_next if target == "next" else block.remaining
        if stride > 1:
            x = x[::stride]
            y = y[::stride]
        xs.append(x)
        ys.append(y)
    if not xs:
        raise ValueError("build_matrix: no steps")
    x_all = np.vstack(xs)
    if target == "next":
        y_next_all: IntArray | FloatArray = np.concatenate(ys).astype(np.int64)
        return x_all, y_next_all, blocks
    return x_all, np.concatenate(ys).astype(np.float64), blocks


# --- next-event models ---------------------------------------------------------

NEXT_ARMS: tuple[str, ...] = (
    "marginal",
    "last_event",
    "count_only",
    "count_last",
    "short_history",
    "recurrent_linear",
)


@dataclass
class NextModel:
    arm: str
    kind: str  # table | logistic | lgbm
    marginal: FloatArray | None = None
    table: FloatArray | None = None
    clf: Any | None = None
    classes: IntArray | None = None


def _align_probs(raw: NDArray[np.float64], classes: NDArray[np.int64]) -> FloatArray:
    out = np.full((raw.shape[0], N_TARGETS), 1e-12, dtype=np.float64)
    for j, c in enumerate(classes):
        out[:, int(c)] = raw[:, j]
    out /= out.sum(axis=1, keepdims=True)
    return out


def predict_next(model: NextModel, x: Float32Array) -> FloatArray:
    if model.kind == "table":
        assert model.table is not None
        # x unused for tables; caller supplies last-token index via matrix rows
        raise RuntimeError("table models must be predicted via predict_next_table")
    assert model.clf is not None and model.classes is not None
    return _align_probs(np.asarray(model.clf.predict_proba(x), dtype=np.float64), model.classes)


def fit_marginal(train: Sequence[Possession]) -> FloatArray:
    # Laplace +1 per target class (the STEP-0 prototype smoothing).
    counts = np.ones(N_TARGETS, dtype=np.float64)
    for poss in train:
        toks = poss.tokens
        for t in range(len(toks) + 1):
            nxt = toks[t] if t < len(toks) else EOS
            counts[nxt - 1] += 1.0
    return np.asarray(counts / counts.sum(), dtype=np.float64)


def fit_last_event(train: Sequence[Possession], marginal: FloatArray) -> FloatArray:
    table = np.zeros((N_TOKENS, N_TARGETS), dtype=np.float64)
    for poss in train:
        toks = poss.tokens
        seq = (BOS, *toks)
        for i, last in enumerate(seq):
            nxt = seq[i + 1] if i + 1 < len(seq) else EOS
            table[int(last), nxt - 1] += 1.0
    probs = (table + LAST_EVENT_PSEUDO * marginal[None, :]) / (
        table.sum(axis=1, keepdims=True) + LAST_EVENT_PSEUDO
    )
    return np.asarray(probs, dtype=np.float64)


def _fit_logistic(x: Float32Array, y: IntArray) -> Any:
    from sklearn.linear_model import LogisticRegression  # type: ignore[import-untyped]

    clf = LogisticRegression(C=1.0, solver="lbfgs", max_iter=300)
    clf.fit(x, y)
    return clf


def _fit_lgbm_classifier(x: Float32Array, y: IntArray) -> Any:
    import lightgbm as lgb

    clf = lgb.LGBMClassifier(
        n_estimators=150,
        num_leaves=31,
        learning_rate=0.08,
        min_child_samples=100,
        reg_lambda=10.0,
        n_jobs=2,
        verbose=-1,
    )
    clf.fit(x, y)
    return clf


def fit_next_model(
    arm: str, train: Sequence[Possession], marginal: FloatArray | None = None
) -> NextModel:
    if arm == "marginal":
        m = fit_marginal(train) if marginal is None else marginal
        return NextModel(arm=arm, kind="table", marginal=m, table=np.tile(m, (N_TOKENS, 1)))
    if arm == "last_event":
        m = fit_marginal(train) if marginal is None else marginal
        return NextModel(arm=arm, kind="table", marginal=m, table=fit_last_event(train, m))
    x, y_raw, _blocks = build_matrix(train, arm, stride=TRAIN_STRIDE)
    y = np.asarray(y_raw, dtype=np.int64)
    if arm == "short_history":
        clf = _fit_lgbm_classifier(x, y)
    else:
        clf = _fit_logistic(x, y)
    return NextModel(
        arm=arm,
        kind="lgbm" if arm == "short_history" else "logistic",
        clf=clf,
        classes=np.asarray(clf.classes_, dtype=np.int64),
    )


def predict_block(model: NextModel, block: StepBlock) -> FloatArray:
    if model.kind == "table":
        assert model.table is not None
        last = np.asarray([p[-1] for p in block.prefixes], dtype=np.int64)
        return np.asarray(model.table[last], dtype=np.float64)
    return predict_next(model, block_features(block, model.arm))


def _logloss_from_probs(probs: FloatArray, y: IntArray) -> FloatArray:
    p = np.clip(probs[np.arange(y.size), y], 1e-15, 1.0)
    return -np.log(p)


@dataclass
class ArmEval:
    arm: str
    logloss: float
    n_steps: int
    losses: FloatArray | None = None
    ece_top_label: float | None = None
    max_class_calibration_gap: float | None = None


def evaluate_next_arm(
    model: NextModel,
    test: Sequence[Possession],
    *,
    shuffle: bool | str = False,
    keep_losses: bool = False,
) -> ArmEval:
    blocks = iter_step_blocks(test, shuffle=shuffle)
    total_loss = 0.0
    total_n = 0
    losses_all: list[FloatArray] = []
    conf_bins = np.zeros(10, dtype=np.float64)
    corr_bins = np.zeros(10, dtype=np.float64)
    count_bins = np.zeros(10, dtype=np.float64)
    class_pred_sum = np.zeros(N_TARGETS, dtype=np.float64)
    class_obs = np.zeros(N_TARGETS, dtype=np.float64)
    for block in blocks:
        probs = predict_block(model, block)
        losses = _logloss_from_probs(probs, block.y_next)
        total_loss += float(losses.sum())
        total_n += int(losses.size)
        if keep_losses:
            losses_all.append(losses)
        conf = probs.max(axis=1)
        correct = (probs.argmax(axis=1) == block.y_next).astype(np.float64)
        idx = np.minimum((conf * 10).astype(np.int64), 9)
        np.add.at(conf_bins, idx, conf)
        np.add.at(corr_bins, idx, correct)
        np.add.at(count_bins, idx, 1.0)
        class_pred_sum += probs.sum(axis=0)
        np.add.at(class_obs, block.y_next, 1.0)
    seen = count_bins > 0
    ece = (
        float(
            np.sum(
                (count_bins[seen] / max(total_n, 1))
                * np.abs(corr_bins[seen] / count_bins[seen] - conf_bins[seen] / count_bins[seen])
            )
        )
        if total_n
        else 0.0
    )
    gap = float(np.max(np.abs(class_pred_sum / max(total_n, 1) - class_obs / max(total_n, 1))))
    return ArmEval(
        arm=model.arm
        + (
            "_shuffled_preserve_last"
            if shuffle == "preserve_last"
            else "_shuffled"
            if shuffle
            else ""
        ),
        logloss=total_loss / max(total_n, 1),
        n_steps=total_n,
        losses=np.concatenate(losses_all) if keep_losses and losses_all else None,
        ece_top_label=ece,
        max_class_calibration_gap=gap,
    )


# --- cluster bootstrap (paired log-loss deltas) --------------------------------


def cluster_delta_bootstrap(
    losses_cand: NDArray[np.float64],
    losses_ctrl: NDArray[np.float64],
    clusters: NDArray[np.int64],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Paired mean-loss delta bootstrap resampling whole clusters."""
    cand = np.asarray(losses_cand, dtype=np.float64)
    ctrl = np.asarray(losses_ctrl, dtype=np.float64)
    uniq, inverse = np.unique(np.asarray(clusters, dtype=np.int64), return_inverse=True)
    k = int(uniq.size)
    point = float(np.mean(cand - ctrl)) if cand.size else 0.0
    base: dict[str, Any] = {
        "delta_mean_loss": point,
        "ci95": None,
        "p_two_sided": None,
        "n_steps": int(cand.size),
        "n_clusters": k,
        "draws": int(draws),
        "seed": int(seed),
    }
    if draws <= 0 or k < 2 or cand.size == 0:
        return base
    se_c = np.bincount(inverse, weights=cand, minlength=k)
    se_t = np.bincount(inverse, weights=ctrl, minlength=k)
    counts = np.bincount(inverse, minlength=k).astype(np.float64)
    rng = np.random.default_rng(int(seed))
    samples: list[FloatArray] = []
    done = 0
    while done < int(draws):
        take = min(1000, int(draws) - done)
        idx = rng.integers(0, k, size=(take, k))
        samples.append((se_c[idx].sum(axis=1) - se_t[idx].sum(axis=1)) / counts[idx].sum(axis=1))
        done += take
    boot = np.concatenate(samples)
    lo, hi = (float(v) for v in np.percentile(boot, [2.5, 97.5]))
    base["ci95"] = [lo, hi]
    base["p_two_sided"] = float(
        min(1.0, 2.0 * min(float(np.mean(boot <= 0.0)), float(np.mean(boot >= 0.0))))
    )
    return base


def _cluster_ids(blocks: Sequence[StepBlock], *, kind: str, offset: int) -> IntArray:
    parts: list[IntArray] = []
    for block in blocks:
        if kind == "week":
            parts.append(block.week_ord.astype(np.int64))
        else:
            keys = np.asarray(block.game_key)
            uniq, inverse = np.unique(keys, return_inverse=True)
            # offset must be unique per fold; caller passes a fold-unique base
            parts.append(inverse.astype(np.int64) + offset)
            offset += int(uniq.size)
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.int64)


# --- legality (token-level possession state machine) --------------------------

_LIVE: frozenset[int] = frozenset(
    {
        TOKEN_INDEX[s]
        for s in (
            "SHOT_MISS_O",
            "SHOT_MAKE2_O",
            "SHOT_MAKE3_O",
            "SHOT_OTHER",
            "FT_MAKE_NONFINAL_O",
            "FT_MISS_NONFINAL_O",
            "FT_MAKE_FINAL_O",
            "FT_MISS_FINAL_O",
            "FT_MAKE_TECH_O",
            "FT_MISS_TECH_O",
            "FT_OTHER",
            "TOV_O_STEAL",
            "TOV_O_DEAD",
            "TOV_O_TEAM",
            "TOV_OTHER",
            "FOUL_D",
            "FOUL_O",
            "FOUL_OTHER",
        )
    }
)
_REB_ALL: frozenset[int] = frozenset(
    {TOKEN_INDEX[s] for s in ("REB_O_CRED", "REB_O_TEAM", "REB_D_CRED", "REB_D_TEAM")}
)
_FT_ALL: frozenset[int] = frozenset(
    {
        TOKEN_INDEX[s]
        for s in (
            "FT_MAKE_NONFINAL_O",
            "FT_MISS_NONFINAL_O",
            "FT_MAKE_FINAL_O",
            "FT_MISS_FINAL_O",
            "FT_MAKE_TECH_O",
            "FT_MISS_TECH_O",
            "FT_OTHER",
        )
    }
)


def _pending_made_fg(prefix: Sequence[int]) -> bool:
    """A made field goal since the last terminal FT/rebound/turnover token."""
    pending = False
    for tok in prefix[1:]:
        if tok in (TOKEN_INDEX["SHOT_MAKE2_O"], TOKEN_INDEX["SHOT_MAKE3_O"]):
            pending = True
        elif tok in (TOKEN_INDEX["SHOT_MISS_O"], TOKEN_INDEX["SHOT_OTHER"]):
            pending = False
        elif tok in (
            TOKEN_INDEX["FT_MAKE_FINAL_O"],
            TOKEN_INDEX["FT_MISS_FINAL_O"],
            TOKEN_INDEX["FT_MAKE_TECH_O"],
            TOKEN_INDEX["FT_MISS_TECH_O"],
        ):
            pending = False
    return pending


def legal_next_tokens(prefix: Sequence[int]) -> frozenset[int]:
    """Strict legal next core tokens (target indices 1..23) after ``prefix``.

    EOS is legal only in terminal states (BOS empty-possession exception
    included and reported separately in rollouts via the empty rate).
    Rules mirror the #555 stream accounting mapped to tokens; rare PBP
    anomalies in the data (below 0.5% of steps, audited) are illegal here
    by design rather than silently legalized.
    """
    if not prefix:
        return frozenset({BOS + 1})  # unreachable; prefixes always contain BOS
    last = int(prefix[-1])
    name = TOKENS[last]
    if last == BOS:
        return frozenset(_LIVE | {EOS})
    if name in ("SHOT_MISS_O", "SHOT_OTHER"):
        return frozenset(_REB_ALL)
    if name in ("SHOT_MAKE2_O", "SHOT_MAKE3_O"):
        return frozenset(
            {
                EOS,
                TOKEN_INDEX["FOUL_D"],
                TOKEN_INDEX["FT_MAKE_FINAL_O"],
                TOKEN_INDEX["FT_MISS_FINAL_O"],
                TOKEN_INDEX["FT_MAKE_TECH_O"],
                TOKEN_INDEX["FT_MISS_TECH_O"],
            }
        )
    if name == "FT_MAKE_NONFINAL_O":
        return frozenset(
            {
                TOKEN_INDEX["FT_MAKE_FINAL_O"],
                TOKEN_INDEX["FT_MISS_FINAL_O"],
                TOKEN_INDEX["FT_MAKE_NONFINAL_O"],
                TOKEN_INDEX["FT_MISS_NONFINAL_O"],
            }
        )
    if name == "FT_MISS_NONFINAL_O":
        return frozenset({TOKEN_INDEX["REB_O_TEAM"]})
    if name == "FT_MAKE_FINAL_O":
        return frozenset({EOS, TOKEN_INDEX["FT_MAKE_TECH_O"], TOKEN_INDEX["FT_MISS_TECH_O"]})
    if name == "FT_MISS_FINAL_O":
        return frozenset(_REB_ALL)
    if name == "FT_MAKE_TECH_O":
        if _pending_made_fg(prefix[:-1]):
            return frozenset({EOS})
        return frozenset(_LIVE | {EOS})
    if name == "FT_MISS_TECH_O":
        return frozenset({TOKEN_INDEX["REB_O_TEAM"]})
    if name == "FT_OTHER":
        return frozenset(_LIVE | _REB_ALL | {EOS})
    if name == "REB_O_CRED":
        return frozenset(_LIVE | {EOS})
    if name == "REB_O_TEAM":
        prev = int(prefix[-2]) if len(prefix) >= 2 else BOS
        if TOKENS[prev] == "FT_MISS_NONFINAL_O":
            return frozenset(_FT_ALL) | {EOS}
        return frozenset(_LIVE | {EOS})
    if name in ("REB_D_CRED", "REB_D_TEAM"):
        return frozenset({EOS})
    if name.startswith("TOV_"):
        return frozenset({EOS})
    if name == "FOUL_D":
        return frozenset(_LIVE - {TOKEN_INDEX["FOUL_OTHER"]} | {TOKEN_INDEX["FOUL_OTHER"]})
    if name == "FOUL_O":
        return frozenset(
            {
                TOKEN_INDEX["TOV_O_DEAD"],
                TOKEN_INDEX["TOV_O_TEAM"],
                TOKEN_INDEX["TOV_OTHER"],
                TOKEN_INDEX["FT_OTHER"],
                TOKEN_INDEX["SHOT_MISS_O"],
                TOKEN_INDEX["SHOT_MAKE2_O"],
                TOKEN_INDEX["SHOT_MAKE3_O"],
                TOKEN_INDEX["FOUL_D"],
                TOKEN_INDEX["FOUL_O"],
                TOKEN_INDEX["FOUL_OTHER"],
            }
        )
    if name == "FOUL_OTHER":
        return frozenset(_FT_ALL | _LIVE)
    return frozenset({EOS})


def observed_legality(possessions: Sequence[Possession]) -> dict[str, Any]:
    """Fraction of observed steps whose next token is strict-legal."""
    illegal: Counter[tuple[str, str]] = Counter()
    total = 0
    legal = 0
    for poss in possessions:
        seq = [BOS, *poss.tokens, EOS]
        for i in range(len(seq) - 1):
            total += 1
            if seq[i + 1] in legal_next_tokens(seq[: i + 1]):
                legal += 1
            else:
                illegal[(TOKENS[seq[i]], TOKENS[seq[i + 1]])] += 1
    return {
        "steps": total,
        "legal_steps": legal,
        "legal_rate": legal / max(total, 1),
        "top_illegal_observed": [
            {"from": a, "to": b, "count": c} for (a, b), c in illegal.most_common(10)
        ],
    }


def rollout_legality(
    model: NextModel,
    possessions: Sequence[Possession],
    *,
    max_possessions: int = ROLLOUT_POSSESSIONS_PER_FOLD,
    max_steps: int = ROLLOUT_MAX_STEPS,
    seed: int = ROLLOUT_SEED,
) -> dict[str, Any]:
    """Free-running legal-rollout diagnostic (sampled, temperature 1)."""
    sample = list(possessions[:max_possessions])
    rng = np.random.default_rng(int(seed))
    prefixes: list[list[int]] = [[BOS] for _ in sample]
    periods = np.asarray([p.start_period for p in sample], dtype=np.int64)
    rem_s = np.asarray([p.start_remaining_ms / 1000.0 for p in sample], dtype=np.float64)
    points = np.zeros(len(sample), dtype=np.float64)
    active = list(range(len(sample)))
    legal_flags = [True] * len(sample)
    ended_eos = [False] * len(sample)
    illegal_trans: Counter[tuple[str, str]] = Counter()
    lengths = [0] * len(sample)
    for _step in range(max_steps):
        if not active:
            break
        sub_prefixes = [prefixes[i] for i in active]
        sub_period = periods[active]
        sub_rem = rem_s[active]
        sub_pts = points[active]
        x = build_features(
            sub_prefixes,
            sub_period,
            sub_rem,
            sub_pts,
            arm=model.arm if model.kind != "table" else "count_last",
        )
        if model.kind == "table":
            assert model.table is not None
            last = np.asarray([p[-1] for p in sub_prefixes], dtype=np.int64)
            probs = np.asarray(model.table[last], dtype=np.float64)
        else:
            probs = predict_next(model, x)
        cum = np.cumsum(probs, axis=1)
        draws = rng.random(len(active))
        chosen = (cum < draws[:, None]).sum(axis=1)  # class index 0..22
        chosen = np.minimum(chosen, N_TARGETS - 1)
        next_active: list[int] = []
        for j, pi in enumerate(active):
            token = int(chosen[j]) + 1
            if token not in legal_next_tokens(prefixes[pi]):
                legal_flags[pi] = False
                illegal_trans[(TOKENS[prefixes[pi][-1]], TOKENS[token])] += 1
            prefixes[pi].append(token)
            lengths[pi] += 1
            points[pi] += float(TOKEN_OFFENSE_POINTS[token])
            if token == EOS:
                ended_eos[pi] = True
            else:
                next_active.append(pi)
        active = next_active
    n = len(sample)
    return {
        "arm": model.arm,
        "possessions": n,
        "legal_rate": float(np.mean(legal_flags)) if n else 0.0,
        "eos_rate": float(np.mean(ended_eos)) if n else 0.0,
        "empty_rate": float(np.mean([lengths[i] == 1 for i in range(n)])) if n else 0.0,
        "mean_generated_tokens": float(np.mean(lengths)) if n else 0.0,
        "top_illegal_generated": [
            {"from": a, "to": b, "count": c} for (a, b), c in illegal_trans.most_common(10)
        ],
        "max_steps": int(max_steps),
        "seed": int(seed),
        "sampling": "temperature_1_from_predicted_distribution; BOS context frozen",
    }


# --- state-value models ---------------------------------------------------------

VALUE_ARMS: tuple[str, ...] = ("v_last", "v_count", "v_count_last", "v_recurrent", "v_short_hist")
VALUE_FEATURE_ARM: dict[str, str] = {
    "v_count": "v_count",
    "v_count_last": "v_count_last",
    "v_recurrent": "v_recurrent",
    "v_short_hist": "v_short_hist",
}


def value_filter(poss: Possession) -> bool:
    return poss.end_reason not in V_EXCLUDED_END_REASONS and len(poss.events) > 0


@dataclass
class ValueModel:
    arm: str
    kind: str  # table | ridge | lgbm
    table: FloatArray | None = None
    global_mean: float = 0.0
    clf: Any | None = None


def fit_value_model(arm: str, train: Sequence[Possession]) -> ValueModel:
    filtered = [p for p in train if value_filter(p)]
    if arm == "v_last":
        sums = np.zeros(N_TOKENS, dtype=np.float64)
        counts = np.zeros(N_TOKENS, dtype=np.float64)
        total = 0.0
        n = 0
        for poss in filtered:
            cum = 0.0
            seq = [BOS, *poss.tokens]
            for t, last in enumerate(seq):
                if t > 0:
                    cum += poss.events[t - 1].credited_pts
                rem = float(poss.model_points - cum)
                sums[last] += rem
                counts[last] += 1.0
                total += rem
                n += 1
        mu = total / max(n, 1)
        table = (sums + V_LAST_PSEUDO * mu) / (counts + V_LAST_PSEUDO)
        return ValueModel(arm=arm, kind="table", table=table, global_mean=mu)
    feat_arm = VALUE_FEATURE_ARM[arm]
    x, y_raw, _blocks = build_matrix(
        filtered, feat_arm, stride=TRAIN_STRIDE, value_filter=value_filter, target="value"
    )
    y = np.asarray(y_raw, dtype=np.float64)
    if arm == "v_short_hist":
        import lightgbm as lgb

        clf = lgb.LGBMRegressor(
            n_estimators=200,
            num_leaves=31,
            learning_rate=0.06,
            min_child_samples=100,
            reg_lambda=10.0,
            n_jobs=2,
            verbose=-1,
        )
        clf.fit(x, y)
        return ValueModel(arm=arm, kind="lgbm", clf=clf)
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline  # type: ignore[import-untyped]
    from sklearn.preprocessing import StandardScaler  # type: ignore[import-untyped]

    clf = make_pipeline(StandardScaler(), Ridge(alpha=10.0))
    clf.fit(x, y)
    return ValueModel(arm=arm, kind="ridge", clf=clf)


def predict_value_block(model: ValueModel, block: StepBlock) -> FloatArray:
    if model.kind == "table":
        assert model.table is not None
        last = np.asarray([p[-1] for p in block.prefixes], dtype=np.int64)
        return np.asarray(model.table[last], dtype=np.float64)
    feat_arm = VALUE_FEATURE_ARM[model.arm]
    x = block_features(block, feat_arm)
    assert model.clf is not None
    return np.asarray(model.clf.predict(x), dtype=np.float64)


def _predicted_values_for_possession(model: ValueModel, poss: Possession) -> FloatArray:
    """V(s_t) for t = 0..L (BOS state through state after the last token)."""
    blocks = iter_step_blocks([poss])
    assert len(blocks) == 1
    return predict_value_block(model, blocks[0])


def immediate_rewards(
    poss: Possession, values: NDArray[np.float64]
) -> tuple[list[float], list[str], list[str | None]]:
    """Offense-perspective immediate rewards with EOS closure.

    ``values[t]`` is V after ``t`` core events (t = 0 is BOS).  Rewards for
    core events plus a terminal EOS closure ``-V(s_L)`` telescope exactly
    to ``model_points - V(BOS)`` (credited total used for the identity).
    Returns (rewards, owner_team_rel list, actor1 list).
    """
    assert values.size == len(poss.events) + 1
    rewards: list[float] = []
    owners: list[str] = []
    actors: list[str | None] = []
    for t, ev in enumerate(poss.events):
        rewards.append(float(ev.credited_pts + values[t + 1] - values[t]))
        owners.append(token_owner_team(ev.token))
        actors.append(ev.actor1)
    rewards.append(float(-values[-1]))
    owners.append("O")
    actors.append(None)
    return rewards, owners, actors


def evaluate_value_arm(model: ValueModel, test: Sequence[Possession]) -> dict[str, Any]:
    blocks = iter_step_blocks(test, value_filter=value_filter)
    se = 0.0
    ae = 0.0
    n = 0
    se_bos = 0.0
    ae_bos = 0.0
    n_bos = 0
    for block in blocks:
        pred = predict_value_block(model, block)
        err = pred - block.remaining
        se += float(np.sum(err**2))
        ae += float(np.sum(np.abs(err)))
        n += int(err.size)
        bos = block.is_bos
        if np.any(bos):
            se_bos += float(np.sum(err[bos] ** 2))
            ae_bos += float(np.sum(np.abs(err[bos])))
            n_bos += int(np.sum(bos))
    return {
        "arm": model.arm,
        "n_steps": n,
        "mse": se / max(n, 1),
        "rmse": math.sqrt(se / max(n, 1)),
        "mae": ae / max(n, 1),
        "bos_n": n_bos,
        "bos_mse": se_bos / max(n_bos, 1),
        "bos_mae": ae_bos / max(n_bos, 1),
    }


def telescoping_audit(
    model: ValueModel, possessions: Sequence[Possession], *, limit: int = 5000
) -> dict[str, Any]:
    max_err = 0.0
    own_err = 0.0
    checked = 0
    for poss in possessions[:limit]:
        if not value_filter(poss):
            continue
        values = _predicted_values_for_possession(model, poss)
        rewards, owners, _actors = immediate_rewards(poss, values)
        total_r = float(sum(rewards))
        target = float(poss.credited_total - values[0])
        max_err = max(max_err, abs(total_r - target))
        by_owner: dict[str, float] = defaultdict(float)
        for r, o in zip(rewards, owners, strict=True):
            by_owner[o] += r
        own_err = max(own_err, abs(sum(by_owner.values()) - (total_r)))
        checked += 1
    return {
        "arm": model.arm,
        "possessions_checked": checked,
        "max_abs_telescoping_error": max_err,
        "max_abs_ownership_conservation_error": own_err,
    }


def extended_targets(possessions: Sequence[Possession]) -> dict[int, float]:
    """Per-possession signed next-possession points (offense perspective).

    poss_index -> points term subtracted from the current-possession target
    for the frozen next-possession horizon.  Last possession of a game maps
    to NaN (excluded from the sensitivity).
    """
    out: dict[int, float] = {}
    by_game: dict[str, list[int]] = defaultdict(list)
    for i, poss in enumerate(possessions):
        by_game[poss.game_id].append(i)
    for idxs in by_game.values():
        idxs_sorted = sorted(idxs, key=lambda i: possessions[i].possession_seq)
        for pos, i in enumerate(idxs_sorted):
            if pos + 1 >= len(idxs_sorted):
                out[i] = float("nan")
            else:
                nxt = possessions[idxs_sorted[pos + 1]]
                sign = 1.0 if nxt.offense_team_id == possessions[i].offense_team_id else -1.0
                out[i] = sign * float(nxt.credited_total)
    return out


# --- ARC BOS comparator (#550 aggregation, #643 retain-none context) ----------


def arc_bos_predictions(
    test: Sequence[Possession],
    all_players: Sequence[int],
    ebv_rows: Any,
    opening_ord: int,
    train_mean: float,
) -> FloatArray:
    players = [int(p) for p in all_players]
    pidx = {p: i for i, p in enumerate(players)}
    off_ebv, def_ebv = decayed_ebv_at(ebv_rows, players, int(opening_ord))
    out = np.empty(len(test), dtype=np.float64)
    for i, poss in enumerate(test):
        off_vals = [off_ebv[pidx[int(p)]] for p in poss.offense_players if int(p) in pidx]
        def_vals = [def_ebv[pidx[int(p)]] for p in poss.defense_players if int(p) in pidx]
        mo = float(np.mean(off_vals)) if off_vals else 0.0
        md = float(np.mean(def_vals)) if def_vals else 0.0
        out[i] = train_mean + (ARC_FROZEN_S_O * mo - ARC_FROZEN_S_D * md) / 100.0
    return out


def _mse_mae(pred: NDArray[np.float64], y: NDArray[np.float64]) -> dict[str, float]:
    err = np.asarray(pred, dtype=np.float64) - np.asarray(y, dtype=np.float64)
    return {
        "mse": float(np.mean(err**2)),
        "mae": float(np.mean(np.abs(err))),
        "mean_pred": float(np.mean(pred)),
    }


# --- transformer gate ------------------------------------------------------------


def transformer_gate(inner_logloss: Mapping[str, float]) -> dict[str, Any]:
    """Predeclared gate on earlier data only (2019-20 train -> 2020-21)."""
    rec = float(inner_logloss.get("recurrent_linear", float("inf")))
    cnt = float(inner_logloss.get("count_only", float("inf")))
    last = float(inner_logloss.get("last_event", float("inf")))
    passes = bool(rec < cnt - GATE_MARGIN and rec < last - GATE_MARGIN)
    torch_present = importlib.util.find_spec("torch") is not None
    if not passes:
        status = "skipped_gate_fail_on_earlier_data"
        reason = (
            "recurrent_linear did not beat both count_only and last_event by "
            f"the predeclared {GATE_MARGIN} log-loss margin on 2020-21 inner validation"
        )
    elif not torch_present:
        status = "skipped_torch_absent_after_gate_pass"
        reason = (
            "gate passed, but torch is absent from the inspected environment and "
            "no download/install is authorized; a hand-rolled numpy transformer "
            "with manual backprop is recorded infeasible within bounded compute "
            "for this issue (the numpy recurrent-linear arm is the order test)"
        )
    else:
        status = "gate_passed_torch_present_not_run_bounded"
        reason = "gate passed and torch is present, but bounded compute defers the transformer arm"
    short_hist = float(inner_logloss.get("short_history", float("inf")))
    count_last = float(inner_logloss.get("count_last", float("inf")))
    return {
        "passes": passes,
        "revised_best_order_arm_check": {
            "short_history_minus_count_last": short_hist - count_last,
            "recurrent_minus_count_last": rec - count_last,
            "short_history_beats_count_last_by_margin": bool(short_hist < count_last - GATE_MARGIN),
            "note": (
                "post-pilot diagnostic recorded before the sealed run: the "
                "original gate compares recurrent against count-only/last-event; "
                "the beyond-last-and-counts comparison is short_history vs "
                "count_last. Transformer outcome is unchanged (torch absent)."
            ),
        },
        "margin": GATE_MARGIN,
        "inner_logloss": {k: float(v) for k, v in inner_logloss.items()},
        "recurrent_minus_count_only": rec - cnt,
        "recurrent_minus_last_event": rec - last,
        "torch_present": bool(torch_present),
        "status": status,
        "reason": reason,
    }


# --- library availability --------------------------------------------------------


def library_availability() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name in ("numpy", "scipy", "sklearn", "lightgbm", "xgboost", "duckdb", "torch"):
        spec = importlib.util.find_spec(name)
        version: str | None = None
        if spec is not None:
            try:
                mod = __import__(name)
                version = str(getattr(mod, "__version__", "unknown"))
            except Exception as exc:  # recorded, never hidden
                version = f"import_failed:{exc!r}"
        out[name] = {"present": spec is not None, "version": version}
    out["transformer_probe"] = {
        "torch_present": out["torch"]["present"],
        "consequence": (
            "causal transformer arm requires torch; recorded skip with gate "
            "outcome (see transformer_gate) when absent"
        ),
    }
    return out


# --- transfer summaries + bounded turnover-channel diagnostic ---------------------


def team_game_summaries(
    possessions: Sequence[Possession],
    next_model: NextModel,
    v_count_last: ValueModel,
    v_recurrent: ValueModel,
) -> list[dict[str, Any]]:
    """Past-only per team-game summaries from a pre-season-fitted model."""
    blocks = iter_step_blocks(possessions)
    bos_p_tov: dict[int, float] = {}
    for block in blocks:
        probs = predict_block(next_model, block)
        if next_model.arm == "count_last":
            tov_classes = sorted(t - 1 for t in TOV_TOKENS)
            p_tov = probs[:, tov_classes].sum(axis=1)
        else:
            p_tov = np.zeros(probs.shape[0])
        for i in np.nonzero(block.is_bos)[0]:
            bos_p_tov[int(block.poss_index[int(i)])] = float(p_tov[int(i)])
    v0_cl: dict[int, float] = {}
    v0_rec: dict[int, float] = {}
    for model, store in ((v_count_last, v0_cl), (v_recurrent, v0_rec)):
        for block in iter_step_blocks(possessions, value_filter=value_filter):
            pred = predict_value_block(model, block)
            for i in np.nonzero(block.is_bos)[0]:
                store[int(block.poss_index[int(i)])] = float(pred[int(i)])
    agg: dict[tuple[str, str], dict[str, Any]] = {}
    for idx, poss in enumerate(possessions):
        key = (poss.game_id, poss.offense_team_id)
        row = agg.setdefault(
            key,
            {
                "game_id": poss.game_id,
                "game_date": poss.game_date.isoformat(),
                "team_id": poss.offense_team_id,
                "possessions": 0,
                "tov_count": 0,
                "points": 0.0,
                "p_tov_sum": 0.0,
                "v0_count_last_sum": 0.0,
                "v0_recurrent_sum": 0.0,
            },
        )
        row["possessions"] += 1
        row["tov_count"] += int(sum(1 for t in poss.tokens if t in TOV_TOKENS))
        row["points"] += float(poss.credited_total)
        if idx in bos_p_tov:
            row["p_tov_sum"] += bos_p_tov[idx]
            row["p_tov_n"] = int(row.get("p_tov_n", 0)) + 1
        if idx in v0_cl:
            row["v0_count_last_sum"] += v0_cl[idx]
            row["v0_count_last_n"] = int(row.get("v0_count_last_n", 0)) + 1
        if idx in v0_rec:
            row["v0_recurrent_sum"] += v0_rec[idx]
            row["v0_recurrent_n"] = int(row.get("v0_recurrent_n", 0)) + 1
    out: list[dict[str, Any]] = []
    for row in agg.values():
        n = int(row["possessions"])
        out.append(
            {
                "game_id": row["game_id"],
                "game_date": row["game_date"],
                "team_id": row["team_id"],
                "possessions": n,
                "tov_count": int(row["tov_count"]),
                "tov_rate": int(row["tov_count"]) / max(n, 1),
                "points_per_possession": float(row["points"]) / max(n, 1),
                "mean_p_tov_bos_count_last": float(row["p_tov_sum"])
                / max(int(row.get("p_tov_n", n)), 1),
                "mean_v0_count_last": float(row["v0_count_last_sum"])
                / max(int(row.get("v0_count_last_n", 0)), 1),
                "mean_v0_recurrent": float(row["v0_recurrent_sum"])
                / max(int(row.get("v0_recurrent_n", 0)), 1),
            }
        )
    out.sort(key=lambda r: (str(r["game_date"]), str(r["game_id"]), str(r["team_id"])))
    return out


def transfer_diagnostic(
    all_summaries: Sequence[Mapping[str, Any]],
    exported: Sequence[Mapping[str, Any]],
    folds: Sequence[int],
    *,
    draws: int = BOOTSTRAP_DRAWS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Bounded #640-style turnover-rate check (diagnostic, outside Holm).

    Control: shrunk trailing pilot turnover rate (pseudo-count 250, the
    #555 convention) from strictly earlier team-games.  Challenger: weekly
    refit ridge on [control, trailing exported mean p_tov (centered),
    trailing exported mean V0 recurrent (centered)] using only summaries
    dated before the Monday origin.  All-season summaries provide the
    actual pilot turnover counts for every season; exported (dev-fold,
    pre-season-model) summaries provide the sequence features.
    """
    rows: list[dict[str, Any]] = [
        {
            "date": date.fromisoformat(str(r["game_date"])),
            "game_id": str(r["game_id"]),
            "team": str(r["team_id"]),
            "poss": int(r["possessions"]),
            "tov": int(r["tov_count"]),
            "rate": float(r["tov_rate"]),
        }
        for r in all_summaries
    ]
    rows.sort(key=lambda r: (r["date"], r["team"]))
    exp_by_team: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in exported:
        exp_by_team[str(r["team_id"])].append(r)
    preds: list[tuple[date, float, float, float]] = []  # date, actual, ctrl, cand
    for fold in folds:
        season_start = date(int(fold) - 1, 10, 1)
        season_end = date(int(fold), 9, 30)
        season_rows = [r for r in rows if season_start <= r["date"] <= season_end]
        mondays = sorted({monday_ord(r["date"]) for r in season_rows})
        for monday in mondays:
            origin = date.fromordinal(int(monday))
            train = [r for r in rows if r["date"] < origin]
            if len(train) < 200:
                continue
            league = sum(r["tov"] for r in train) / max(sum(r["poss"] for r in train), 1)

            def trailing(team: str, asof: date) -> tuple[float, float]:
                vals = [
                    e
                    for e in exp_by_team.get(team, [])
                    if date.fromisoformat(str(e["game_date"])) < asof
                ]
                if not vals:
                    return float("nan"), float("nan")
                return (
                    float(np.mean([float(e["mean_p_tov_bos_count_last"]) for e in vals[-40:]])),
                    float(np.mean([float(e["mean_v0_recurrent"]) for e in vals[-40:]])),
                )

            def feats(
                team: str, history: list[dict[str, Any]], asof: date
            ) -> tuple[float, float, float]:
                tov = sum(r["tov"] for r in history)
                poss_n = sum(r["poss"] for r in history)
                ctrl = (tov + 250.0 * league) / (poss_n + 250.0)
                p_tov, v0 = trailing(team, asof)
                return ctrl, p_tov, v0

            # Build training matrix (expanding within train rows by date order).
            by_team_hist: dict[str, list[dict[str, Any]]] = defaultdict(list)
            exported_before = [
                e for e in exported if date.fromisoformat(str(e["game_date"])) < origin
            ]
            league_p = (
                float(np.mean([float(e["mean_p_tov_bos_count_last"]) for e in exported_before]))
                if exported_before
                else 0.1
            )
            league_v = (
                float(np.mean([float(e["mean_v0_recurrent"]) for e in exported_before]))
                if exported_before
                else 1.1
            )
            xkeys: list[tuple[float, float, float]] = []
            ykeys: list[float] = []
            for r in train:
                hist = by_team_hist[r["team"]]
                if len(hist) >= 5:
                    c, p_tov, v0 = feats(r["team"], hist, r["date"])
                    xkeys.append(
                        (
                            c,
                            (league_p if math.isnan(p_tov) else p_tov) - league_p,
                            (league_v if math.isnan(v0) else v0) - league_v,
                        )
                    )
                    ykeys.append(r["rate"])
                by_team_hist[r["team"]].append(r)
            test_rows = [
                r for r in season_rows if origin <= r["date"] < date.fromordinal(int(monday) + 7)
            ]
            if len(xkeys) < 100 or not test_rows:
                continue
            from sklearn.linear_model import Ridge

            reg = Ridge(alpha=10.0)
            reg.fit(np.asarray(xkeys, dtype=np.float64), np.asarray(ykeys, dtype=np.float64))
            for r in test_rows:
                hist = [t for t in train if t["team"] == r["team"]]
                c, p_tov, v0 = feats(r["team"], hist, origin)
                cand = float(
                    reg.predict(
                        np.asarray(
                            [
                                [
                                    c,
                                    (league_p if math.isnan(p_tov) else p_tov) - league_p,
                                    (league_v if math.isnan(v0) else v0) - league_v,
                                ]
                            ],
                            dtype=np.float64,
                        )
                    )[0]
                )
                preds.append((r["date"], r["rate"], float(c), cand))
    if not preds:
        return {"status": "skipped_no_predictions", "reason": "insufficient trailing history"}
    actual = np.asarray([p[1] for p in preds], dtype=np.float64)
    ctrl = np.asarray([p[2] for p in preds], dtype=np.float64)
    cand_arr = np.asarray([p[3] for p in preds], dtype=np.float64)
    weeks = np.asarray([monday_ord(p[0]) for p in preds], dtype=np.int64)
    boot = cluster_delta_bootstrap(
        np.abs(cand_arr - actual), np.abs(ctrl - actual), weeks, draws=draws, seed=seed
    )
    return {
        "status": "ran_bounded_diagnostic",
        "label": "diagnostic_only_outside_holm_full_556_margin_channel_skipped_bounded_compute",
        "n_team_games": int(actual.size),
        "control_mae": float(np.mean(np.abs(ctrl - actual))),
        "challenger_mae": float(np.mean(np.abs(cand_arr - actual))),
        "delta_mae": float(np.mean(np.abs(cand_arr - actual)) - np.mean(np.abs(ctrl - actual))),
        "week_bootstrap_abs_error_delta": boot,
        "target": "pilot turnover count / model-row possessions per team-game",
    }


# --- evidence runner -------------------------------------------------------------


def _module_sha256() -> dict[str, str]:
    try:
        return {"m12_sequence.py": _sha256_file(Path(__file__).resolve())}
    except OSError:
        return {}


def _peak_mb() -> float | None:
    try:
        raw = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except (ValueError, OSError):
        return None
    # macOS ru_maxrss is in bytes; Linux/POSIX in kibibytes.
    return raw / (1024.0 * 1024.0) if sys.platform == "darwin" else raw / 1024.0


def _fold_losses(
    models: Mapping[str, NextModel],
    test: Sequence[Possession],
    arms: Sequence[str],
) -> tuple[dict[str, ArmEval], dict[str, ArmEval], IntArray, IntArray, list[StepBlock]]:
    """Evaluate normal + shuffled arms; return (normal, shuffled, week, game, blocks)."""
    normal: dict[str, ArmEval] = {}
    shuffled: dict[str, ArmEval] = {}
    blocks_ref: list[StepBlock] = []
    for arm in arms:
        ev = evaluate_next_arm(models[arm], test, keep_losses=True)
        normal[arm] = ev
    # weekly/game clusters from the unshuffled step order (same step order)
    blocks_ref = iter_step_blocks(test)
    week = (
        np.concatenate([b.week_ord for b in blocks_ref])
        if blocks_ref
        else np.zeros(0, dtype=np.int64)
    )
    game_parts: list[IntArray] = []
    offset = 0
    for block in blocks_ref:
        uniq, inverse = np.unique(np.asarray(block.game_key), return_inverse=True)
        game_parts.append(inverse.astype(np.int64) + offset)
        offset += int(uniq.size)
    game = np.concatenate(game_parts) if game_parts else np.zeros(0, dtype=np.int64)
    for arm in ("recurrent_linear", "short_history", "count_last"):
        if arm in models:
            shuffled[arm] = evaluate_next_arm(models[arm], test, shuffle=True, keep_losses=True)
            shuffled[arm + "_preserve_last"] = evaluate_next_arm(
                models[arm], test, shuffle="preserve_last", keep_losses=True
            )
    return normal, shuffled, week, game, blocks_ref


def run_evidence(
    data_root: Path,
    output: Path,
    *,
    bootstrap_draws: int = BOOTSTRAP_DRAWS,
    stress_season: int | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    libraries = library_availability()
    seasons: dict[int, LoadedSeason] = {}
    for year in (2019, 2020, 2021, 2022):
        seasons[year] = load_season(data_root, year)
    if stress_season is not None:
        seasons[stress_season] = load_season(data_root, stress_season)

    ebv_rows = load_ebv_rows(
        data_root / "processed" / "arc_loki" / "action_ev" / "player_game_ebv_asof",
        list(range(2005, 2023)),
    )

    # ---- STEP 0 / inner gate: train 2019-20 -> validate 2020-21 (earlier only)
    train19 = list(seasons[2019].possessions)
    valid20 = list(seasons[2020].possessions)
    origin20 = min(p.game_date for p in valid20)
    assert_train_before_origin(train19, origin20, label="inner 2019->2020")
    inner_models: dict[str, NextModel] = {}
    inner_marginal = fit_marginal(train19)
    for arm in NEXT_ARMS:
        inner_models[arm] = fit_next_model(arm, train19, marginal=inner_marginal)
    inner_eval: dict[str, ArmEval] = {}
    for arm in NEXT_ARMS:
        inner_eval[arm] = evaluate_next_arm(inner_models[arm], valid20)
    inner_logloss = {arm: float(inner_eval[arm].logloss) for arm in NEXT_ARMS}
    gate = transformer_gate(inner_logloss)

    # ARC step-0 values on dev folds (recomputed through the final loader).
    arc_step0: dict[str, Any] = {}
    for fold in (2021, 2022):
        train_poss = [p for yy in range(2019, fold) for p in seasons[yy].possessions]
        test_poss = list(seasons[fold].possessions)
        players = sorted(
            {
                int(x)
                for p in train_poss + test_poss
                for x in (*p.offense_players, *p.defense_players)
            }
        )
        opening = min(p.game_date for p in test_poss).toordinal()
        mu = float(np.mean([p.model_points for p in train_poss]))
        pred = arc_bos_predictions(test_poss, players, ebv_rows, opening, mu)
        y = np.asarray([p.model_points for p in test_poss], dtype=np.float64)
        arc_step0[str(fold)] = {**_mse_mae(pred, y), "train_mean": mu}

    step0_checks = {
        "inner_marginal_logloss_reproduced": inner_logloss["marginal"],
        "inner_marginal_expected": STEP0_EXPECTED["inner_l9_marginal_logloss"],
        "inner_marginal_abs_delta": abs(
            inner_logloss["marginal"] - STEP0_EXPECTED["inner_l9_marginal_logloss"]
        ),
        "inner_last_event_logloss_reproduced": inner_logloss["last_event"],
        "inner_last_event_expected": STEP0_EXPECTED["inner_l9_last_event_logloss"],
        "inner_last_event_abs_delta": abs(
            inner_logloss["last_event"] - STEP0_EXPECTED["inner_l9_last_event_logloss"]
        ),
        "arc_bos_mse_2021_reproduced": arc_step0["2021"]["mse"],
        "arc_bos_mse_2021_expected": STEP0_EXPECTED["arc_bos_mse_2021"],
        "arc_bos_mse_2021_abs_delta": abs(
            arc_step0["2021"]["mse"] - STEP0_EXPECTED["arc_bos_mse_2021"]
        ),
        "arc_bos_mse_2022_reproduced": arc_step0["2022"]["mse"],
        "arc_bos_mse_2022_expected": STEP0_EXPECTED["arc_bos_mse_2022"],
        "arc_bos_mse_2022_abs_delta": abs(
            arc_step0["2022"]["mse"] - STEP0_EXPECTED["arc_bos_mse_2022"]
        ),
        "tolerance": STEP0_TOLERANCE,
    }
    step0_checks["all_within_tolerance"] = bool(
        all(
            float(step0_checks[k]) <= STEP0_TOLERANCE
            for k in (
                "inner_marginal_abs_delta",
                "inner_last_event_abs_delta",
                "arc_bos_mse_2021_abs_delta",
                "arc_bos_mse_2022_abs_delta",
            )
        )
    )

    # ---- Dev folds 2021-22 / 2022-23 (earlier-only; fits strictly pre-origin)
    fold_results: dict[str, Any] = {}
    pooled_losses: dict[str, list[FloatArray]] = {a: [] for a in NEXT_ARMS}
    pooled_shuffled_losses: dict[str, list[FloatArray]] = {}
    pooled_week: list[IntArray] = []
    pooled_game: list[IntArray] = []
    game_offset = 0
    exported_summaries: list[dict[str, Any]] = []
    all_team_summaries: list[dict[str, Any]] = []
    # Actual pilot team-game summaries for every loaded dev-era season
    # (transfer targets); sequence features come only from exported rows.
    for year in (2019, 2020, 2021, 2022):
        agg: dict[tuple[str, str], dict[str, Any]] = {}
        for poss in seasons[year].possessions:
            key = (poss.game_id, poss.offense_team_id)
            row = agg.setdefault(
                key,
                {
                    "game_id": poss.game_id,
                    "game_date": poss.game_date.isoformat(),
                    "team_id": poss.offense_team_id,
                    "possessions": 0,
                    "tov_count": 0,
                    "tov_rate": 0.0,
                    "mean_p_tov_bos_count_last": 0.0,
                    "mean_v0_recurrent": 0.0,
                },
            )
            row["possessions"] += 1
            row["tov_count"] += int(sum(1 for t in poss.tokens if t in TOV_TOKENS))
        for row in agg.values():
            row["tov_rate"] = float(row["tov_count"]) / max(int(row["possessions"]), 1)
        all_team_summaries.extend(agg.values())

    fold_models_store: dict[int, dict[str, NextModel]] = {}
    fold_value_store: dict[int, dict[str, ValueModel]] = {}
    for fold in (2021, 2022):
        train = [p for yy in range(2019, fold) for p in seasons[yy].possessions]
        test = list(seasons[fold].possessions)
        origin = min(p.game_date for p in test)
        assert_train_before_origin(train, origin, label=f"fold {fold}")
        if max(p.game_date for p in test) >= DEV_CUTOFF:
            raise ValueError(f"fold {fold}: test dates cross DEV_CUTOFF")
        marginal = fit_marginal(train)
        models: dict[str, NextModel] = {}
        for arm in NEXT_ARMS:
            models[arm] = fit_next_model(arm, train, marginal=marginal)
        fold_models_store[fold] = models
        normal, shuffled, week, game, _blocks = _fold_losses(models, test, NEXT_ARMS)
        game = game + game_offset
        game_offset += int(np.max(game)) + 1 if game.size else 0
        pooled_week.append(week)
        pooled_game.append(game)
        for arm in NEXT_ARMS:
            losses_arm = normal[arm].losses
            assert losses_arm is not None
            pooled_losses[arm].append(losses_arm)
        for arm, ev in shuffled.items():
            losses_sh = ev.losses
            assert losses_sh is not None
            pooled_shuffled_losses.setdefault(arm, []).append(losses_sh)
        eces = {arm: float(normal[arm].ece_top_label or 0.0) for arm in NEXT_ARMS}
        rollouts = {
            arm: rollout_legality(models[arm], test)
            for arm in ("last_event", "count_last", "recurrent_linear", "short_history")
        }
        legality_obs = observed_legality(test)

        value_models: dict[str, ValueModel] = {}
        for varm in VALUE_ARMS:
            value_models[varm] = fit_value_model(varm, train)
        fold_value_store[fold] = value_models
        value_eval = {varm: evaluate_value_arm(value_models[varm], test) for varm in VALUE_ARMS}
        tele = {
            varm: telescoping_audit(value_models[varm], test)
            for varm in ("v_count_last", "v_recurrent")
        }
        # Horizon sensitivity (extended target), ridge arms only.
        ext_targets_train = extended_targets(train)
        ext_targets_test = extended_targets(test)
        ext_eval: dict[str, Any] = {}
        for varm, feat_arm in (
            ("v_count_last_ext", "v_count_last"),
            ("v_recurrent_ext", "v_recurrent"),
        ):
            # Refit ridge on extended remaining target via a fresh matrix pass.
            from sklearn.linear_model import Ridge
            from sklearn.pipeline import make_pipeline
            from sklearn.preprocessing import StandardScaler

            def _ext_matrix(
                poss_list: list[Possession], ext_map: dict[int, float]
            ) -> tuple[Float32Array, FloatArray]:
                keep = [
                    (i, p)
                    for i, p in enumerate(poss_list)
                    if value_filter(p) and not math.isnan(ext_map.get(i, float("nan")))
                ]
                xs: list[Float32Array] = []
                ys: list[FloatArray] = []
                # positions in the kept list that map back for ext targets are
                # handled by iterating possessions in original order below.
                blocks = iter_step_blocks([p for _i, p in keep], value_filter=value_filter)
                # ext target per step = remaining - signed_next(possession)
                kept_idx = [i for i, _p in keep]
                for block in blocks:
                    xs.append(block_features(block, feat_arm))
                    adj = np.asarray(
                        [ext_map[kept_idx[int(pi)]] for pi in block.poss_index],
                        dtype=np.float64,
                    )
                    ys.append(block.remaining - adj)
                return np.vstack(xs), np.concatenate(ys)

            xtr, ytr = _ext_matrix(train, ext_targets_train)
            xte, yte = _ext_matrix(test, ext_targets_test)
            reg = make_pipeline(StandardScaler(), Ridge(alpha=10.0))
            reg.fit(xtr[::TRAIN_STRIDE], ytr[::TRAIN_STRIDE])
            pred_ext = np.asarray(reg.predict(xte), dtype=np.float64)
            ext_eval[varm] = {
                "mse": float(np.mean((pred_ext - yte) ** 2)),
                "mae": float(np.mean(np.abs(pred_ext - yte))),
                "n_steps": int(yte.size),
                "feature_arm": feat_arm,
            }

        # ARC BOS comparator (diagnostic only; #643 retain-none context).
        players = sorted(
            {int(x) for p in train + test for x in (*p.offense_players, *p.defense_players)}
        )
        mu = float(np.mean([p.model_points for p in train]))
        arc_pred = arc_bos_predictions(test, players, ebv_rows, origin.toordinal(), mu)
        y_points = np.asarray([p.model_points for p in test], dtype=np.float64)
        arc_metrics = {
            **_mse_mae(arc_pred, y_points),
            "train_mean_mse": float(np.mean((mu - y_points) ** 2)),
            "corr": float(np.corrcoef(arc_pred, y_points)[0, 1]) if y_points.size > 1 else 0.0,
            "scales": {"s_O": ARC_FROZEN_S_O, "s_D": ARC_FROZEN_S_D},
            "opening_ordinal": origin.toordinal(),
            "label": "diagnostic_only_retain_none_per_643_not_a_candidate",
        }

        summaries = team_game_summaries(
            test, models["count_last"], value_models["v_count_last"], value_models["v_recurrent"]
        )
        exported_summaries.extend(summaries)

        fold_results[str(fold)] = {
            "origin": origin.isoformat(),
            "train_possessions": len(train),
            "train_games": len({p.game_id for p in train}),
            "test_possessions": len(test),
            "test_games": len({p.game_id for p in test}),
            "train_max_date": max(p.game_date for p in train).isoformat(),
            "test_date_min": min(p.game_date for p in test).isoformat(),
            "test_date_max": max(p.game_date for p in test).isoformat(),
            "next_event": {
                arm: {
                    "logloss": float(normal[arm].logloss),
                    "n_steps": int(normal[arm].n_steps),
                    "ece_top_label": float(eces[arm]),
                    "max_class_calibration_gap": normal[arm].max_class_calibration_gap,
                }
                for arm in NEXT_ARMS
            },
            "order_shuffle_placebo": {
                arm: {
                    "logloss_shuffled": float(shuffled[arm].logloss),
                    "delta_shuffled_minus_true": float(
                        shuffled[arm].logloss - normal[arm.removesuffix("_preserve_last")].logloss
                    ),
                }
                for arm in shuffled
            },
            "rollout_legality": rollouts,
            "observed_legality": legality_obs,
            "state_value": value_eval,
            "telescoping_ownership_audit": tele,
            "horizon_sensitivity_next_possession": ext_eval,
            "arc_bos_diagnostic": arc_metrics,
            "v_excluded_end_reasons": sorted(V_EXCLUDED_END_REASONS),
        }

    # Pooled contrasts + Holm (declared family).
    week_all = np.concatenate(pooled_week) if pooled_week else np.zeros(0, dtype=np.int64)
    game_all = np.concatenate(pooled_game) if pooled_game else np.zeros(0, dtype=np.int64)
    pooled: dict[str, FloatArray] = {
        arm: np.concatenate(parts) for arm, parts in pooled_losses.items()
    }
    pooled_logloss = {arm: float(np.mean(v)) for arm, v in pooled.items()}
    contrasts_def: tuple[tuple[str, str, str], ...] = (
        ("recurrent_linear_vs_count_last", "recurrent_linear", "count_last"),
        ("short_history_vs_count_last", "short_history", "count_last"),
        ("count_last_vs_count_only", "count_last", "count_only"),
        ("count_only_vs_last_event", "count_only", "last_event"),
    )
    contrasts: dict[str, Any] = {}
    pvals: dict[str, float | None] = {}
    for name, cand, ctrl in contrasts_def:
        week_boot = cluster_delta_bootstrap(
            pooled[cand], pooled[ctrl], week_all, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
        )
        game_boot = cluster_delta_bootstrap(
            pooled[cand], pooled[ctrl], game_all, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
        )
        contrasts[name] = {
            "candidate": cand,
            "control": ctrl,
            "delta_logloss": float(pooled_logloss[cand] - pooled_logloss[ctrl]),
            "week": week_boot,
            "game_sensitivity": game_boot,
        }
        pvals[name] = week_boot["p_two_sided"]
    holm = holm_family(pvals)

    shuffle_pooled: dict[str, Any] = {}
    for arm, parts in pooled_shuffled_losses.items():
        base_arm = arm.removesuffix("_preserve_last")
        sh = np.concatenate(parts)
        shuffle_pooled[arm] = {
            "logloss_true_pooled": pooled_logloss[base_arm],
            "logloss_shuffled_pooled": float(np.mean(sh)),
            "delta_shuffled_minus_true": float(np.mean(sh) - pooled_logloss[base_arm]),
            "week_bootstrap": cluster_delta_bootstrap(
                sh, pooled[base_arm], week_all, draws=bootstrap_draws, seed=BOOTSTRAP_SEED
            ),
        }

    # Per-fold point contrasts for the gate narrative.
    per_fold_delta: dict[str, Any] = {}
    for fold in (2021, 2022):
        ne = fold_results[str(fold)]["next_event"]
        per_fold_delta[str(fold)] = {
            "recurrent_minus_count_last": float(
                ne["recurrent_linear"]["logloss"] - ne["count_last"]["logloss"]
            ),
            "short_history_minus_count_last": float(
                ne["short_history"]["logloss"] - ne["count_last"]["logloss"]
            ),
        }

    order_helps_pooled = bool(
        contrasts["recurrent_linear_vs_count_last"]["week"]["ci95"] is not None
        and contrasts["recurrent_linear_vs_count_last"]["week"]["ci95"][1] < 0
        and holm["recurrent_linear_vs_count_last"]["reject05"]
    )
    both_folds_recurrent = bool(
        all(per_fold_delta[str(f)]["recurrent_minus_count_last"] < 0 for f in (2021, 2022))
    )
    best_rollout = max(
        fold_results[str(f)]["rollout_legality"][a]["legal_rate"]
        for f in (2021, 2022)
        for a in ("recurrent_linear", "short_history")
    )
    stop_flags = {
        "counts_explain_improvement": bool(
            pooled_logloss["count_last"] <= pooled_logloss["recurrent_linear"]
            or not order_helps_pooled
        ),
        "illegal_transitions_persist_best_order_rollout_below_0.90": bool(best_rollout < 0.90),
        "held_out_transfer_fails": None,  # filled after transfer diagnostic
    }

    transfer = transfer_diagnostic(
        all_team_summaries,
        exported_summaries,
        (2021, 2022),
        draws=bootstrap_draws,
        seed=BOOTSTRAP_SEED,
    )
    if transfer.get("status") == "ran_bounded_diagnostic":
        stop_flags["held_out_transfer_fails"] = bool(transfer["delta_mae"] >= 0)
    else:
        stop_flags["held_out_transfer_fails"] = True

    short_helps_pooled = bool(
        contrasts["short_history_vs_count_last"]["week"]["ci95"] is not None
        and contrasts["short_history_vs_count_last"]["week"]["ci95"][1] < 0
        and holm["short_history_vs_count_last"]["reject05"]
    )
    both_folds_short = bool(
        all(per_fold_delta[str(f)]["short_history_minus_count_last"] < 0 for f in (2021, 2022))
    )
    verdict = {
        "order_helps_recurrent_pooled_holm": order_helps_pooled,
        "recurrent_negative_both_folds": both_folds_recurrent,
        "recurrent_increment_over_count_last_pooled": float(
            pooled_logloss["recurrent_linear"] - pooled_logloss["count_last"]
        ),
        "counts_explain_recurrent_increment_below_gate_margin": bool(
            abs(pooled_logloss["recurrent_linear"] - pooled_logloss["count_last"]) < GATE_MARGIN
        ),
        "order_helps_short_history_pooled_holm": short_helps_pooled,
        "short_history_negative_both_folds": both_folds_short,
        "short_history_increment_over_count_last_pooled": float(
            pooled_logloss["short_history"] - pooled_logloss["count_last"]
        ),
        "best_order_arm_rollout_legality": float(best_rollout),
        "stop_rule_flags": stop_flags,
        "advance_transformer": bool(gate["passes"] and libraries["torch"]["present"]),
        "advance_sequence_model": bool(
            (order_helps_pooled or short_helps_pooled)
            and not stop_flags["held_out_transfer_fails"]
            and best_rollout >= 0.90
        ),
        "policy_claim": "none_observed_conditional_values_only",
        "arc_placement": "retain_none_per_643_diagnostic_comparator_only",
    }

    stress: dict[str, Any] = {"status": "not_run"}
    if stress_season is not None:
        stress_test = list(seasons[stress_season].possessions)
        models22 = fold_models_store[2022]
        stress_next = {
            arm: float(evaluate_next_arm(models22[arm], stress_test).logloss) for arm in NEXT_ARMS
        }
        stress_value = {
            varm: evaluate_value_arm(fold_value_store[2022][varm], stress_test)
            for varm in VALUE_ARMS
        }
        stress = {
            "status": "ran_exposed_post_selection_only",
            "season": stress_season,
            "label": "exposed_gold_stress_no_inference_no_holm_no_gate",
            "possessions": len(stress_test),
            "next_event_logloss": stress_next,
            "state_value": stress_value,
        }

    payload: dict[str, Any] = {
        "version": VERSION,
        "time_basis": TIME_BASIS,
        "question": "Does logged action order carry information beyond last event + recent counts?",
        "vocab": {
            "tokens": list(TOKENS),
            "n_tokens": N_TOKENS,
            "n_targets": N_TARGETS,
            "vocab_sha256": VOCAB_SHA256,
            "core_kinds": sorted(CORE_KINDS),
            "masked": ["terminal_results", "final_totals", "description_text"],
            "ft_evidence_source": "bil.models.m12_events.load_ft_evidence (structured class/ordinal only)",
        },
        "protocol": {
            "dev_folds": [2021, 2022],
            "inner_gate": "train 2019-20 -> validate 2020-21",
            "train_stride": TRAIN_STRIDE,
            "bootstrap_draws": int(bootstrap_draws),
            "bootstrap_seed": BOOTSTRAP_SEED,
            "holm_family_pooled": [c[0] for c in contrasts_def],
            "dev_cutoff": DEV_CUTOFF.isoformat(),
            "whole_game_blocked": True,
            "cross_game_attention": "none_by_construction",
            "transformer_gate_margin": GATE_MARGIN,
        },
        "libraries": libraries,
        "module_sha256": _module_sha256(),
        "seasons": {
            str(y): {"audit": seasons[y].audit, "shas": seasons[y].shas} for y in sorted(seasons)
        },
        "step0_reproduction": step0_checks,
        "inner_gate_2019_to_2020": {
            "logloss_by_arm": inner_logloss,
            "transformer_gate": gate,
        },
        "arc_step0_by_fold": arc_step0,
        "folds": fold_results,
        "pooled_next_event_logloss": pooled_logloss,
        "pooled_contrasts": contrasts,
        "pooled_holm": holm,
        "pooled_order_shuffle_placebo": shuffle_pooled,
        "per_fold_order_deltas": per_fold_delta,
        "verdict": verdict,
        "transfer": {
            "diagnostic": transfer,
            "exported_summaries_count": len(exported_summaries),
            "exported_summaries": exported_summaries,
            "export_rule": "dev-fold team-games only; each row's model fitted strictly before that season; summary available only after that game completes",
            "margin_channel_status": "skipped_bounded_compute_single_channel_turnover_diagnostic_only",
        },
        "stress": stress,
        "runtime_seconds": float(time.monotonic() - started),
        "peak_rss_mb_approx": _peak_mb(),
        "compute_note": (
            "2 threads (duckdb/lightgbm caps in code); ML arms train on stride-2 "
            "steps, scored on all steps; rollouts bounded to "
            f"{ROLLOUT_POSSESSIONS_PER_FOLD} possessions/fold/arm"
        ),
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return payload


def _repo_roots() -> list[Path]:
    roots: list[Path] = []
    try:
        roots.append(Path(__file__).resolve().parents[3])
    except (IndexError, OSError):
        pass
    try:
        roots.append(Path(__file__).resolve().parents[2])
    except (IndexError, OSError):
        pass
    cwd = Path.cwd().resolve()
    if (cwd / "pyproject.toml").is_file():
        roots.append(cwd)
    return roots


def _require_outside_repo(path: Path) -> None:
    resolved = path.resolve()
    for root in _repo_roots():
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        raise ValueError(f"output must be outside the repository: {resolved} (under {root})")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--bootstrap-draws", type=int, default=BOOTSTRAP_DRAWS)
    parser.add_argument("--stress-season", type=int, default=None)
    args = parser.parse_args(argv)
    output: Path = args.output.resolve()
    _require_outside_repo(output)  # fail fast, before any input loading
    if output.exists():
        raise SystemExit(f"refusing to overwrite evidence: {args.output}")
    payload = run_evidence(
        data_root=args.data_root,
        output=output,
        bootstrap_draws=int(args.bootstrap_draws),
        stress_season=args.stress_season,
    )
    print(
        json.dumps(
            {
                "output": str(output),
                "output_sha256": _sha256_file(output),
                "version": payload["version"],
                "pooled_logloss": payload["pooled_next_event_logloss"],
                "verdict": payload["verdict"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
