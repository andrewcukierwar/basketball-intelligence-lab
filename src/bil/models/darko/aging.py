"""Chronological non-linear aging curves and player age loader for DARKO (M9.3 / #298).

Fits smooth quadratic age-delta curves (annual skill change as a function of age) strictly
on pre-cutoff historical season-to-season player transitions using the verified #217 player
age ledger. Zero future leakage and zero DARKO-label training.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import numpy as np

from bil.features.box import FEATURES, Appearance, Feature

DEFAULT_AGE_LEDGER = Path("data/processed/player-age-v2-2026-11-29/player_age.parquet")
PEAK_AGE_REF = 26.0
MIN_SEASON_EXPOSURE_MIN = 250.0  # minimum minutes per season for stable transition fitting
MIN_ATTEMPTS_EXPOSURE = 40.0  # minimum attempts for shooting-percentage transitions
MIN_TRANSITIONS = 30
MAX_ANNUAL_DRIFT_STD = 0.35  # cap extreme extrapolation at tail ages (18 or 42)


@dataclass(frozen=True)
class AgeCurve:
    """Quadratic annual skill-change curve: ``delta(age) = c0 + c1*(a - ref) + c2*(a - ref)^2``."""

    feature_code: str
    c0: float
    c1: float
    c2: float
    ref_age: float
    cap: float
    transitions: int

    def drift(self, age_prev: float | None, age_curr: float | None) -> float:
        """Expected skill drift over ``[age_prev, age_curr]`` (in years)."""
        if age_prev is None or age_curr is None:
            return 0.0
        dt_years = age_curr - age_prev
        if dt_years <= 0.0 or self.transitions < MIN_TRANSITIONS:
            return 0.0
        mid = max(19.0, min(39.0, 0.5 * (age_prev + age_curr)))
        x = mid - self.ref_age
        annual = self.c0 + self.c1 * x + self.c2 * x * x
        annual = max(-self.cap, min(self.cap, annual))
        return annual * min(dt_years, 2.0)


def load_birthdates(age_parquet: Path = DEFAULT_AGE_LEDGER) -> dict[str, date]:
    """Load verified ``player_id -> birth_date`` map from the #217 player age ledger."""
    if not age_parquet.exists():
        return {}
    with duckdb.connect() as conn:
        rows = conn.execute(
            "SELECT CAST(player_id AS VARCHAR), birth_date FROM read_parquet(?) "
            "WHERE birth_date IS NOT NULL",
            [str(age_parquet)],
        ).fetchall()
    return {str(pid): bday for pid, bday in rows if isinstance(bday, date)}


def player_age_years(birth_date: date | None, on_date: date) -> float | None:
    """Exact chronological age in years on ``on_date``."""
    if birth_date is None:
        return None
    return (on_date - birth_date).days / 365.2425


def fit_chronological_aging_curves(
    appearances: Sequence[Appearance],
    birthdates: Mapping[str, date],
    *,
    cutoff_date: date,
    features: Sequence[Feature] = FEATURES,
    ridge: float = 25.0,
) -> dict[str, AgeCurve]:
    """Fit quadratic annual aging-delta curves using only appearances strictly before ``cutoff_date``."""
    # Group player-season totals strictly before cutoff_date.
    # Season start year inferred from NBA game_id digits [3:5].
    totals: dict[tuple[str, int, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    season_mid_dates: dict[tuple[str, int], list[int]] = defaultdict(list)

    for app in appearances:
        if app.game_date >= cutoff_date:
            continue
        if app.player_id not in birthdates:
            continue
        yy = int(app.game_id[3:5])
        season = 1900 + yy if yy >= 90 else 2000 + yy
        season_mid_dates[(app.player_id, season)].append(app.game_date.toordinal())
        for feat in features:
            num = feat.numerator(app)
            den = feat.denominator(app)
            if num is None or den is None or den <= 0:
                continue
            acc = totals[(app.player_id, season, feat.code)]
            acc[0] += float(num)
            acc[1] += float(den)
            acc[2] += 1.0

    mid_date: dict[tuple[str, int], date] = {
        k: date.fromordinal(round(sum(ords) / len(ords))) for k, ords in season_mid_dates.items()
    }

    curves: dict[str, AgeCurve] = {}
    for feat in features:
        min_den = MIN_SEASON_EXPOSURE_MIN * 60_000.0 if feat.scale > 1 else MIN_ATTEMPTS_EXPOSURE
        xs: list[float] = []
        ys: list[float] = []
        ws: list[float] = []
        rates: list[float] = []

        # Collect consecutive season pairs (s -> s + 1) for each player.
        player_seasons: dict[str, list[int]] = defaultdict(list)
        for pid, season, code in totals:
            if code == feat.code:
                player_seasons[pid].append(season)

        for pid, seasons in player_seasons.items():
            bday = birthdates[pid]
            for s in sorted(set(seasons)):
                if (pid, s + 1, feat.code) not in totals:
                    continue
                n0, d0, _ = totals[(pid, s, feat.code)]
                n1, d1, _ = totals[(pid, s + 1, feat.code)]
                if d0 < min_den or d1 < min_den:
                    continue
                r0 = feat.scale * n0 / d0
                r1 = feat.scale * n1 / d1
                a0 = player_age_years(bday, mid_date[(pid, s)])
                a1 = player_age_years(bday, mid_date[(pid, s + 1)])
                if a0 is None or a1 is None or (a1 - a0) <= 0.25:
                    continue
                mid_age = 0.5 * (a0 + a1)
                xs.append(mid_age - PEAK_AGE_REF)
                ys.append((r1 - r0) / (a1 - a0))
                # Harmonic exposure weight gives higher weight to high-minute transitions.
                ws.append((2.0 * d0 * d1 / (d0 + d1)) / min_den)
                rates.extend((r0, r1))

        if len(xs) < MIN_TRANSITIONS:
            curves[feat.code] = AgeCurve(feat.code, 0.0, 0.0, 0.0, PEAK_AGE_REF, 0.0, len(xs))
            continue

        x_arr = np.asarray(xs, dtype=np.float64)
        y_arr = np.asarray(ys, dtype=np.float64)
        w_arr = np.asarray(ws, dtype=np.float64)
        w_arr = w_arr / np.mean(w_arr)

        # Weighted ridge quadratic fit: [1, x, x^2]
        design = np.column_stack([np.ones_like(x_arr), x_arr, x_arr * x_arr])
        sw = np.sqrt(w_arr)[:, None]
        xw = design * sw
        yw = y_arr * np.sqrt(w_arr)
        pen = np.diag([ridge * 0.1, ridge, ridge * 4.0])
        coef = np.linalg.solve(xw.T @ xw + pen, xw.T @ yw)
        std_rate = float(np.std(rates)) if rates else 1.0
        cap = max(1e-6, MAX_ANNUAL_DRIFT_STD * std_rate)
        curves[feat.code] = AgeCurve(
            feature_code=feat.code,
            c0=float(coef[0]),
            c1=float(coef[1]),
            c2=float(coef[2]),
            ref_age=PEAK_AGE_REF,
            cap=cap,
            transitions=len(xs),
        )

    return curves


def summarize_aging_curves(curves: Mapping[str, AgeCurve]) -> dict[str, dict[str, float | int]]:
    """Return a compact JSON-serializable summary of fitted aging curves."""
    out: dict[str, dict[str, float | int]] = {}
    for code, curve in sorted(curves.items()):
        out[code] = {
            "transitions": curve.transitions,
            "drift_age_21": round(curve.drift(20.5, 21.5), 5),
            "drift_age_26": round(curve.drift(25.5, 26.5), 5),
            "drift_age_33": round(curve.drift(32.5, 33.5), 5),
            "c0": round(curve.c0, 6),
            "c1": round(curve.c1, 6),
            "c2": round(curve.c2, 6),
        }
        if not math.isfinite(out[code]["drift_age_26"]):
            raise ValueError(f"non-finite aging curve for {code}")
    return out
