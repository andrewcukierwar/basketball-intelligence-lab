"""Live T-0 confirmed starting-fives & inactive-list re-scorer for APEX (#996 / #932).

Reuses the repository's existing confirmed-lineup primitives (``bil.models.starting_fives.Fives``,
``bil.live.tipoff.fives``, ``bil.live.tipoff.inactives``) and RFC 3161 signing
(``bil.evaluation.rfc3161_receipts.timestamp_with_fallback``).

Strictly pre-tip and market-free:
  - Refuses any lineup whose ``observed_utc >= tip_utc``.
  - In live mode, refuses stale lineups older than ``FRESH`` (20 min) or games already tipped.
  - Preserves exact algebraic player + context margin & total closure (enforced to ``< 1e-8``;
    empirically ``< 1e-14``) on re-scored T-0 forecasts without overwriting T-30 receipts.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd  # type: ignore[import-untyped]
from numpy.typing import NDArray
from scipy.special import expit  # type: ignore[import-untyped]

from bil.evaluation import rfc3161_receipts
from bil.live import tipoff as live_tipoff
from bil.models.apex.config import (
    APEX_VERSION,
    FOUR_FACTOR_NAMES,
    PLAYOFF_WIN_LOGIT_SCALE,
)
from bil.models.apex.head import (
    H2SeasonState,
    combine_two_arm_rs,
    score_diagonal_matchup_single,
)
from bil.models.starting_fives import Fives

FloatArray = NDArray[np.float64]

FACTORS: tuple[str, ...] = tuple(
    f"{side}_{name}" for side in ("o", "d") for name in FOUR_FACTOR_NAMES
)
OFF_SK: tuple[str, ...] = (
    "iso_o",
    "drives_creation",
    "catch_shoot",
    "corner_3",
    "orb",
    "o_turnovers",
    "pull_up",
    "passing_gravity",
    "shot_pressure_late",
)
DEF_SK: tuple[str, ...] = (
    "iso_d",
    "rim_d",
    "perim_3pt_d",
    "perim_3pt_d",
    "drb",
    "deflections",
    "d_shooting",
    "d_turnovers",
    "deflections",
)
PRESS_SK: tuple[str, ...] = (
    "shot_pressure_load",
    "shot_pressure_screens",
    "shot_pressure_late",
    "shot_pressure_threes",
)
PLAYER_FEATURE_NAMES: frozenset[str] = frozenset(
    list(FACTORS)
    + [
        "pace_impact",
        "uncertainty",
        "extra_load",
        *PRESS_SK,
        "star_max",
        "crowding",
        "o_clutch",
        "d_clutch",
    ]
)

UNKNOWN_PLAYER_DEFAULTS: dict[str, float] = {
    "o_rating": -1.5,
    "d_rating": -1.0,
    "o_shooting": -1.5,
    "d_shooting": -1.0,
    "net_sd": 2.0,
}


@dataclass(frozen=True)
class GameFeatureFrame:
    """Single-game pre-tip T-30 state required to re-score H2 at T-0 with exact closure."""

    game_id: str
    season_end: int
    game_date: str
    tip_utc: datetime
    home_team_id: int
    away_team_id: int
    is_playoffs: bool
    q_tempo: float
    ctx_margin_base: float
    ctx_total_base: float
    players_df: pd.DataFrame  # columns: player_id, team_id, minutes, plus ratings/skills


@dataclass(frozen=True)
class RescoredGame:
    """Exact T-0 (or T-30) scored H2 forecast and closing player attribution."""

    game_id: str
    h2_lin_margin: float
    h2_margin: float
    h2_total: float
    h2_win_prob: float
    h2_sigma: float
    closure_err_margin: float
    closure_err_total: float
    player_margin_attribution: dict[int, float]
    player_total_attribution: dict[int, float]
    minutes_by_team: dict[int, dict[int, float]]


@dataclass(frozen=True)
class TipoffReceipt:
    """Auditable T-0 confirmed-lineups receipt standing beside (never replacing) T-30."""

    game_id: str
    tip_utc: str
    observed_utc: str
    lineup_source: str
    lineup_sha256: str
    made_utc: str
    t30_h2_margin: float
    t0_h2_margin: float
    delta_h2_margin: float
    t30_h2_win_prob: float
    t0_h2_win_prob: float
    t30_h2_total: float
    t0_h2_total: float
    t0_ens_v1_margin: float | None
    t0_ens_v1_prob: float | None
    t30_closure_err: float
    t0_closure_err: float
    t30_closure_err_total: float
    t0_closure_err_total: float
    fives: dict[str, list[int]]
    inactive: dict[str, list[int]]
    minutes_l1_shift: float


def _cap_and_normalize_minutes(minutes: FloatArray) -> FloatArray:
    """Cap per-player minutes at 48.0 and scale remaining players so total equals 240.0."""
    m = np.asarray(minutes, dtype=np.float64).copy()
    if m.size == 0 or float(m.sum()) <= 0.0:
        raise ValueError("Team minutes must be non-empty and sum to > 0")
    m *= 240.0 / float(m.sum())
    while float(np.max(m)) > 48.0 + 1e-12:
        free = m < 48.0
        if not free.any():
            raise ValueError("Fewer than 5 players cannot sum to 240 minutes under 48-min cap")
        m[m > 48.0] = 48.0
        m[free] *= (240.0 - float(m[~free].sum())) / float(m[free].sum())
    return m


def score_h2_game_from_state(
    frame: GameFeatureFrame,
    state: H2SeasonState,
    minutes_override: Mapping[int, Mapping[int, float]] | None = None,
    player_lookup: Mapping[int, Mapping[str, float]] | None = None,
) -> RescoredGame:
    """Score one game's exact H2 margin, total, win prob, and closing player ledger.

    When ``minutes_override`` is None, scores the frame's T-30 minutes identically to
    ``fit_h2_head`` (exact match within ``1e-12``). When supplied, substitutes the updated
    T-0 minutes per ``team_id -> {player_id: minutes}`` and adds any newly listed starters from
    ``player_lookup`` (or conservative ``UNKNOWN_PLAYER_DEFAULTS`` if unseen).
    """
    base_df = frame.players_df.copy()
    needed_cols = list(
        dict.fromkeys(
            list(FACTORS)
            + list(OFF_SK)
            + list(DEF_SK)
            + list(PRESS_SK)
            + ["o_rating", "d_rating", "net_sd", "pace_impact", "clutch_o", "clutch_d"]
        )
    )
    for col in needed_cols:
        if col not in base_df.columns:
            base_df[col] = UNKNOWN_PLAYER_DEFAULTS.get(col, 0.0)

    sides_dfs: list[pd.DataFrame] = []
    minutes_out: dict[int, dict[int, float]] = {}

    for tid in (frame.home_team_id, frame.away_team_id):
        sub = base_df[base_df["team_id"] == tid].copy().reset_index(drop=True)
        if minutes_override is not None and tid in minutes_override:
            ov = {int(pid): float(val) for pid, val in minutes_override[tid].items() if val > 0.0}
            existing_map = {int(r.player_id): idx for idx, r in enumerate(sub.itertuples())}
            rows: list[dict[str, Any]] = []
            for pid, mins in sorted(ov.items()):
                if pid in existing_map:
                    row_d = sub.iloc[existing_map[pid]].to_dict()
                    row_d["minutes"] = mins
                else:
                    row_d = {col: 0.0 for col in needed_cols}
                    row_d.update(UNKNOWN_PLAYER_DEFAULTS)
                    if player_lookup is not None and pid in player_lookup:
                        for k, v in player_lookup[pid].items():
                            if k in row_d and np.isfinite(float(v)):
                                row_d[k] = float(v)
                    row_d["player_id"] = pid
                    row_d["team_id"] = tid
                    row_d["minutes"] = mins
                rows.append(row_d)
            sub = pd.DataFrame(rows)
        sub = sub[sub["minutes"] > 0.0].sort_values("player_id").reset_index(drop=True)
        capped = _cap_and_normalize_minutes(sub["minutes"].to_numpy(dtype=np.float64))
        sub["minutes"] = capped
        minutes_out[tid] = {
            int(pid): float(mv)
            for pid, mv in zip(sub["player_id"].tolist(), capped.tolist(), strict=True)
        }
        sides_dfs.append(sub)

    h_df, a_df = sides_dfs
    comb = pd.concat([h_df, a_df], ignore_index=True)
    n_h = len(h_df)
    n_all = len(comb)
    m_all = comb["minutes"].to_numpy(dtype=np.float64)
    share = m_all / 240.0
    sign_p = np.where(np.arange(n_all) < n_h, 1.0, -1.0)
    is_home_mask = np.arange(n_all) < n_h

    # Build player-level raw contributions matching stage43 / fit_h2_head identically
    p_raw: dict[str, tuple[FloatArray, FloatArray]] = {}

    def _add_player(nm: str, xx: FloatArray) -> None:
        x1 = xx * sign_p
        x2 = -xx if nm.startswith("d_") else xx
        if nm == "pace_impact":
            x1 = np.zeros_like(x1)
        p_raw[nm] = (x1, x2)

    q = float(frame.q_tempo)
    for k in FACTORS:
        _add_player(k, 5.0 * share * comb[k].to_numpy(dtype=np.float64) * q)
    _add_player("pace_impact", share * comb["pace_impact"].to_numpy(dtype=np.float64))
    _add_player("uncertainty", share * (comb["net_sd"].to_numpy(dtype=np.float64) - 1.6))
    _add_player(
        "extra_load",
        share * np.maximum(m_all - comb["shot_pressure_load"].to_numpy(dtype=np.float64), 0.0),
    )
    for k in PRESS_SK:
        _add_player(k, share * comb[k].to_numpy(dtype=np.float64))

    z_star = share * 5.0 * np.maximum(0.0, comb["o_rating"].to_numpy(dtype=np.float64) - 1.0)
    star_max_v = np.zeros(n_all, dtype=np.float64)
    crowd_v = np.zeros(n_all, dtype=np.float64)
    for mask in (is_home_mask, ~is_home_mask):
        zs = z_star[mask]
        mx = float(zs.max())
        is_top = zs == mx
        star_max_v[mask] = zs * is_top / float(is_top.sum())
        crowd_v[mask] = 0.5 * zs * (float(zs.sum()) - zs)
    _add_player("star_max", star_max_v)
    _add_player("crowding", crowd_v)
    _add_player("o_clutch", share * comb["clutch_o"].to_numpy(dtype=np.float64))
    _add_player("d_clutch", share * comb["clutch_d"].to_numpy(dtype=np.float64))

    # Linear player contributions + context base
    p_m = np.zeros(n_all, dtype=np.float64)
    p_t = np.zeros(n_all, dtype=np.float64)
    for idx, nm in enumerate(state.names):
        if nm in p_raw:
            p_m += p_raw[nm][0] * state.coeff[0, idx]
            p_t += p_raw[nm][1] * state.coeff[1, idx]

    lin_margin = float(frame.ctx_margin_base + p_m.sum())
    lin_total = float(frame.ctx_total_base + p_t.sum())

    # Diagonal 9-pair Offense x Defense matchup layer with exact 50/50 Shapley closure
    off_p = comb[list(OFF_SK)].to_numpy(dtype=np.float64)
    def_p = comb[list(DEF_SK)].to_numpy(dtype=np.float64)
    off_h = (share[:n_h, None] * off_p[:n_h]).sum(axis=0)
    def_h = (share[:n_h, None] * def_p[:n_h]).sum(axis=0)
    off_a = (share[n_h:, None] * off_p[n_h:]).sum(axis=0)
    def_a = (share[n_h:, None] * def_p[n_h:]).sum(axis=0)

    diag_pred, off_w, def_w = score_diagonal_matchup_single(off_h, def_h, off_a, def_a, state)
    side_local = np.where(is_home_mask, 0, 1)
    z_match = (
        (off_p - state.match_mx)[:, :, None] * off_w[side_local]
        + (def_p - state.match_mz)[:, :, None] * def_w[side_local]
    ) * share[:, None, None]  # (n_all, K, 2)

    p_m_total = p_m + z_match[:, :, 0].sum(axis=1)
    p_t_total = p_t + z_match[:, :, 1].sum(axis=1)

    h2_margin = float(lin_margin + diag_pred[0])
    h2_total = float(lin_total + diag_pred[1])
    sigma = state.sigma_po if frame.is_playoffs else state.sigma_rs
    h2_prob = float(expit(PLAYOFF_WIN_LOGIT_SCALE * h2_margin / max(sigma, 1e-6)))

    err_m = abs(float(frame.ctx_margin_base + p_m_total.sum()) - h2_margin)
    err_t = abs(float(frame.ctx_total_base + p_t_total.sum()) - h2_total)
    if err_m >= 1e-8 or err_t >= 1e-8:
        raise ValueError(f"Tipoff H2 ledger closure failed: err_m={err_m:.3e}, err_t={err_t:.3e}")

    pids = comb["player_id"].astype(int).tolist()
    return RescoredGame(
        game_id=frame.game_id,
        h2_lin_margin=lin_margin,
        h2_margin=h2_margin,
        h2_total=h2_total,
        h2_win_prob=h2_prob,
        h2_sigma=sigma,
        closure_err_margin=err_m,
        closure_err_total=err_t,
        player_margin_attribution={pid: float(v) for pid, v in zip(pids, p_m_total, strict=True)},
        player_total_attribution={pid: float(v) for pid, v in zip(pids, p_t_total, strict=True)},
        minutes_by_team=minutes_out,
    )


def fit_fives_prior_from_panels(
    panels_dir: Path,
    projected_minutes: Mapping[tuple[int, int], Mapping[int, float]],
    before_day: date,
    *,
    first_season_start: int = 2017,
) -> Fives:
    """Train ``Fives`` starter history strictly on regular-season games with ``day < before_day``.

    Mirrors ``bil.live.tipoff.taught`` using APEX ``panels/<year>.npz`` files: for each
    regular-season game strictly before ``before_day``, the first segment gives each team's
    actual opening five and the union across segments gives everyone who appeared.
    """
    before_ord = before_day.toordinal()
    state = Fives()
    last_start = before_day.year if before_day.month >= 10 else before_day.year - 1
    records: list[tuple[int, int, int, set[int], set[int]]] = []
    for y in range(first_season_start, last_start + 1):
        p_path = panels_dir / f"{y}.npz"
        if not p_path.is_file():
            continue
        with np.load(p_path, allow_pickle=False) as z:
            day = z["day"].astype(np.int64)
            gid = z["gid"].astype(np.int64)
            reg = z["reg"].astype(bool)
            ot = z["ot"].astype(np.int64)
            dt_ = z["dt"].astype(np.int64)
            seg_p = z["idx"].astype(np.int64)
            soff = z["off"].astype(np.int64)
            sdef = z["defn"].astype(np.int64)
        use_p = reg & (day < before_ord)
        if not use_p.any():
            continue
        seg_use = np.flatnonzero(use_p[seg_p])
        per_side: dict[tuple[int, int], tuple[int, set[int], set[int]]] = {}
        for i in seg_use.tolist():
            k = int(seg_p[i])
            g_val = int(gid[k])
            d_val = int(day[k])
            for tid, ids in ((int(ot[k]), soff[i]), (int(dt_[k]), sdef[i])):
                on = {int(p) for p in ids.tolist() if int(p) > 0}
                held = per_side.get((g_val, tid))
                if held is None:
                    per_side[(g_val, tid)] = (d_val, set(on), set(on))
                else:
                    held[2].update(on)
        for (g_val, tid), (d_val, first_five, seen) in per_side.items():
            records.append((d_val, g_val, tid, first_five, seen))

    records.sort(key=lambda r: (r[0], r[1], r[2]))
    for _d_val, g_val, tid, first_five, seen in records:
        proj = projected_minutes.get((g_val, tid), {})
        state.learn(str(tid), proj, first_five, seen)
    return state


def rescore_game_tipoff(
    frame: GameFeatureFrame,
    state: H2SeasonState,
    fives_model: Fives,
    confirmed_fives_raw: Any,
    inactive_raw: Any,
    observed_utc: datetime,
    lineup_source: str,
    lineup_sha256: str,
    *,
    now_utc: datetime | None = None,
    enforce_live_freshness: bool = True,
    player_lookup: Mapping[int, Mapping[str, float]] | None = None,
    jalen_v1_t0_margin: float | None = None,
    jalen_v1_t0_prob: float | None = None,
) -> TipoffReceipt:
    """Re-score one game at T-0 using confirmed starting fives and inactive lists.

    Enforces strict pre-tip ordering (``observed_utc < tip_utc`` always; when
    ``enforce_live_freshness=True``, also checks ``now_utc < tip_utc`` and
    ``0 <= now_utc - observed_utc <= FRESH``).
    """
    if observed_utc.tzinfo is None or frame.tip_utc.tzinfo is None:
        raise ValueError("observed_utc and tip_utc must be timezone-aware")
    if observed_utc >= frame.tip_utc:
        raise ValueError(
            f"Refusing post-tip lineup for {frame.game_id}: "
            f"observed_utc={observed_utc.isoformat()} >= tip_utc={frame.tip_utc.isoformat()}"
        )
    now = datetime.now(UTC) if now_utc is None else now_utc
    if now.tzinfo is None:
        raise ValueError("now_utc must be timezone-aware")
    if enforce_live_freshness:
        if now >= frame.tip_utc:
            raise ValueError(
                f"Game {frame.game_id} has already tipped at {frame.tip_utc.isoformat()}"
            )
        age = now - observed_utc
        if not timedelta(0) <= age <= live_tipoff.FRESH:
            raise ValueError(
                f"Stale or future lineup for {frame.game_id}: age={age} (FRESH={live_tipoff.FRESH})"
            )

    home_s, away_s = str(frame.home_team_id), str(frame.away_team_id)
    both = live_tipoff.fives(confirmed_fives_raw, home_s, away_s)
    if both is None:
        raise ValueError(f"Invalid confirmed starting fives for {frame.game_id}")
    inact = live_tipoff.inactives(inactive_raw, home_s, away_s, both)
    if inact is None:
        raise ValueError(f"Invalid or conflicting inactive list for {frame.game_id}")

    t30_res = score_h2_game_from_state(frame, state)
    t0_minutes: dict[int, dict[int, float]] = {}
    l1_shift = 0.0
    for tid, t_str in ((frame.home_team_id, home_s), (frame.away_team_id, away_s)):
        proj = t30_res.minutes_by_team[tid]
        upd = fives_model.minutes(t_str, proj, both[t_str], inact[t_str])
        t0_minutes[tid] = upd
        all_p = set(proj) | set(upd)
        l1_shift += 0.5 * sum(abs(upd.get(p, 0.0) - proj.get(p, 0.0)) for p in all_p)

    t0_res = score_h2_game_from_state(
        frame, state, minutes_override=t0_minutes, player_lookup=player_lookup
    )

    ens_m: float | None = None
    ens_p: float | None = None
    if jalen_v1_t0_margin is not None and jalen_v1_t0_prob is not None:
        em_arr, ep_arr = combine_two_arm_rs(
            np.array([t0_res.h2_margin], dtype=np.float64),
            np.array([float(jalen_v1_t0_margin)], dtype=np.float64),
            np.array([float(jalen_v1_t0_prob)], dtype=np.float64),
        )
        ens_m, ens_p = float(em_arr[0]), float(ep_arr[0])

    return TipoffReceipt(
        game_id=frame.game_id,
        tip_utc=frame.tip_utc.isoformat(),
        observed_utc=observed_utc.isoformat(),
        lineup_source=lineup_source,
        lineup_sha256=lineup_sha256,
        made_utc=now.isoformat(),
        t30_h2_margin=t30_res.h2_margin,
        t0_h2_margin=t0_res.h2_margin,
        delta_h2_margin=t0_res.h2_margin - t30_res.h2_margin,
        t30_h2_win_prob=t30_res.h2_win_prob,
        t0_h2_win_prob=t0_res.h2_win_prob,
        t30_h2_total=t30_res.h2_total,
        t0_h2_total=t0_res.h2_total,
        t0_ens_v1_margin=ens_m,
        t0_ens_v1_prob=ens_p,
        t30_closure_err=t30_res.closure_err_margin,
        t0_closure_err=t0_res.closure_err_margin,
        t30_closure_err_total=t30_res.closure_err_total,
        t0_closure_err_total=t0_res.closure_err_total,
        fives={t: list(both[t]) for t in (home_s, away_s)},
        inactive={t: list(inact[t]) for t in (home_s, away_s)},
        minutes_l1_shift=float(l1_shift),
    )


def write_tipoff_receipt(
    receipt: TipoffReceipt,
    out_dir: Path,
    *,
    sign_rfc3161: bool = False,
    witness: Callable[..., Any] = rfc3161_receipts.timestamp_with_fallback,
) -> tuple[Path, dict[str, Any]]:
    """Atomically write a standalone T-0 receipt JSON and optional pre-tip RFC 3161 signature.

    When ``sign_rfc3161=True``, writes and signs inside a temporary directory and checks
    ``signed_at < tip_utc`` BEFORE moving ``.json``, ``.tsq``, and ``.tsr`` into ``out_dir``,
    so a late or failed signature never leaves an unsigned receipt behind.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "version": APEX_VERSION,
        "clock": "T-0_confirmed_lineups",
        "game_id": receipt.game_id,
        "tip_utc": receipt.tip_utc,
        "observed_utc": receipt.observed_utc,
        "made_utc": receipt.made_utc,
        "lineups": {
            "source": receipt.lineup_source,
            "sha256": receipt.lineup_sha256,
            "fives": receipt.fives,
            "inactive": receipt.inactive,
        },
        "t30": {
            "h2_margin": receipt.t30_h2_margin,
            "h2_win_prob": receipt.t30_h2_win_prob,
            "h2_total": receipt.t30_h2_total,
            "closure_err": receipt.t30_closure_err,
            "closure_err_total": receipt.t30_closure_err_total,
        },
        "t0": {
            "h2_margin": receipt.t0_h2_margin,
            "h2_win_prob": receipt.t0_h2_win_prob,
            "h2_total": receipt.t0_h2_total,
            "delta_h2_margin": receipt.delta_h2_margin,
            "ens_v1_margin": receipt.t0_ens_v1_margin,
            "ens_v1_prob": receipt.t0_ens_v1_prob,
            "closure_err": receipt.t0_closure_err,
            "closure_err_total": receipt.t0_closure_err_total,
            "minutes_l1_shift": receipt.minutes_l1_shift,
        },
    }
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    filename = f"{receipt.game_id}-t0-{digest[:12]}.json"
    path = out_dir / filename

    meta: dict[str, Any] = {"path": str(path), "sha256": digest, "signed": False}
    with tempfile.TemporaryDirectory(prefix=".apex-sign-", dir=out_dir) as name:
        tmp_dir = Path(name)
        tmp_json = tmp_dir / filename
        tmp_json.write_bytes(raw)
        if sign_rfc3161:
            tip_dt = datetime.fromisoformat(receipt.tip_utc)
            at, authority, _ = witness(tmp_dir, tmp_json)
            if at >= tip_dt:
                raise ValueError(
                    f"RFC 3161 signature arrived after tip: {at.isoformat()} >= {tip_dt.isoformat()}"
                )
            os.replace(tmp_json, path)
            for sfx in (".tsq", ".tsr"):
                os.replace(tmp_dir / f"{path.stem}{sfx}", path.with_suffix(sfx))
            meta["signed"] = True
            meta["tsa_authority"] = authority
            meta["signed_at_utc"] = at.isoformat()
        else:
            os.replace(tmp_json, path)
    return path, meta
