"""Score the registered APEX trial once, after its window has closed (#1008).

Written before the window opens (2027-01-01) so that no outcome can shape it. The registered
thresholds are imported from ``bil.models.apex.preregistration`` and the paired scoring from
``bil.evaluation.m12_preregistration.score_sealed_forecasts``; nothing is set again here.

Two ways to run it:

- ``trial`` reads signed receipts through ``bil.evaluation.apex_admission``. It needs the signed
  enrollment freeze and scores exactly the schedule that freeze pinned. It refuses while the window
  is open, without a written adoption of the receipt rule from before the first tip, or when a
  scheduled game has no final and is not listed as not played. The registered protocol allows no
  interim look. ``preregistration.verify`` also compares the pinned code, so run it from a checkout
  in which those files are unchanged.
- ``rehearsal`` runs the same scoring on an archived replay of earlier games and says so. It refuses
  any game of the window.

Market lines are a diagnostic with no weight in the decision (ADR-0084). They are read from a
separate file and never reach a forecast.

The result is a measurement, not a decision. Promotion still needs an independent replication and the maintainer (#1008).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd  # type: ignore[import-untyped]

from bil.evaluation import apex_admission as admission
from bil.evaluation.m12_preregistration import (
    MAX_ABS_MEAN_MARGIN_ERROR,
    MIN_PAIRED_COVERAGE,
    score_sealed_forecasts,
)
from bil.evaluation.m12_preregistration_v2 import devig_home_prob
from bil.models.apex import preregistration
from bil.models.apex.preregistration import (
    MIN_NONEMPTY_WEEKS,
    MIN_PAIRED_GAMES,
    NON_INFERIORITY,
    WINDOW_END_ET,
    WINDOW_START_ET,
)
from bil.models.m12_frozen_candidate import BOOTSTRAP_DRAWS, BOOTSTRAP_SEED

VERSION = "apex-scorer-v2"
ROOT = Path(__file__).resolve().parents[3]
WINDOW = (date.fromisoformat(WINDOW_START_ET), date.fromisoformat(WINDOW_END_ET))
PRIMARY = ("t30", "apex_ens_v1", "jalen_v1")
# (clock, candidate, control). The first two are registered, in this order. The others are described.
CONTRASTS = (
    PRIMARY,
    ("t30", "apex_h2", "jalen_v1"),
    ("t0", "apex_ens_v1", "jalen_v1"),
    ("t0", "apex_h2", "jalen_v1"),
)
ARMS = ("apex_ens_v1", "apex_h2", "jalen_v1")
CLOCKS = ("t30", "t0")
PASSED = "meets the registered gates"
LINE_CLOCKS = ("open", "t30", "close")
SAME_CLOCK = {("t30", "t30"), ("t0", "close")}  # the closing line is the nearest to T−0
MOVED = 0.25  # points; a game whose blend moved more than this between the clocks had news
SETTLED = timedelta(hours=12)  # after the last tip of the window


class NotYetError(ValueError):
    """The trial may not be scored now."""


# --- The table that is scored -------------------------------------------------------------------------


def from_receipts(folders: Mapping[str, Path], schedule: Mapping[str, admission.Game]) -> Any:
    """One row for each scheduled game, with the forecasts of its admitted receipts."""
    days = sorted({g.day for g in schedule.values()})
    out = pd.DataFrame(
        [(g.game_id, g.day, g.tip) for g in schedule.values()], columns=["game_id", "day", "tip"]
    ).set_index("game_id")
    names = {
        "t30": {
            "apex_ens_v1_margin": "t30_apex_ens_v1_margin",
            "apex_ens_v1_prob": "t30_apex_ens_v1_prob",
            "h2_margin": "t30_apex_h2_margin",
            "h2_win_prob": "t30_apex_h2_prob",
            "jalen_v1_margin": "t30_jalen_v1_margin",
            "jalen_v1_prob": "t30_jalen_v1_prob",
            "apex_total": "t30_apex_total",
            admission.TOTALS: "t30_m12_totals_full",
        },
        "t0": {
            "ens_v1_margin": "t0_apex_ens_v1_margin",
            "ens_v1_prob": "t0_apex_ens_v1_prob",
            "h2_margin": "t0_apex_h2_margin",
            "h2_win_prob": "t0_apex_h2_prob",
            "h2_total": "t0_h2_total",
        },
        "jalen_t0": {"margin": "t0_jalen_v1_margin", "probability": "t0_jalen_v1_prob"},
    }
    for kind, columns in names.items():
        for column in columns.values():
            out[column] = np.nan
        found = [
            c
            for day in days
            if kind in folders
            for c in admission.read(folders[kind] / str(day), kind, schedule)
        ]
        rows = admission.admit(found, schedule, kind)
        out[f"{kind}_status"] = pd.Series({r.game_id: r.status for r in rows})
        out[f"{kind}_receipt"] = pd.Series(
            {
                r.game_id: f"{r.receipt} sha256:"
                + _sha256(folders[kind] / str(r.day) / f"{r.receipt}.json")
                for r in rows
                if r.receipt
            },
            dtype=object,
        )
        for r in rows:
            for name, column in columns.items():
                if r.forecast is not None and name in r.forecast:
                    out.loc[r.game_id, column] = r.forecast[name]
    return out.reset_index()


def from_replay(forecasts: Path, start: date, end: date) -> Any:
    """Archived regular-season forecasts at T−30, with their finals. Never any game of the window."""
    if start > end or end >= WINDOW[0]:
        raise NotYetError("a rehearsal may not include games of the registered window")
    with duckdb.connect() as db:
        return db.execute(
            """SELECT game_id_str AS game_id, game_date::DATE AS day,
                 apex_ens_v1_margin AS t30_apex_ens_v1_margin,
                 apex_ens_v1_prob AS t30_apex_ens_v1_prob,
                 h2_margin AS t30_apex_h2_margin, h2_win_prob AS t30_apex_h2_prob,
                 v1_margin AS t30_jalen_v1_margin, v1_prob AS t30_jalen_v1_prob,
                 apex_total AS t30_apex_total, actual_margin AS margin, actual_total AS total
               FROM read_parquet(?) WHERE NOT is_playoffs AND NOT is_standin
                 AND game_date::DATE BETWEEN ? AND ? ORDER BY game_id_str""",
            [str(forecasts), start, end],
        ).fetchdf()


def with_finals(table: Any, finals: Path, not_played: Mapping[str, str]) -> Any:
    """Add final scores. Every scheduled game has one or a written reason why it was not played."""
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT game_id::VARCHAR, home_points::DOUBLE, away_points::DOUBLE FROM read_parquet(?)",
            [str(finals)],
        ).fetchall()
    if len({r[0] for r in rows}) != len(rows):
        raise ValueError("a game has two finals")
    scores = {g: (h, a) for g, h, a in rows if g in set(table.game_id)}
    if bad := [g for g, (h, a) in scores.items() if not (h > 0 and a > 0) or h == a]:
        raise ValueError(f"not finals: {sorted(bad)}")
    if bad := [g for g, why in not_played.items() if g not in set(table.game_id) or not why]:
        raise ValueError(f"not scheduled, or without a reason: {sorted(bad)}")
    known = set(scores) | set(not_played)
    if missing := sorted(set(table.game_id) - known):
        raise NotYetError(f"{len(missing)} games have no final, such as {missing[:3]}")
    if both := sorted(set(scores) & set(not_played)):
        raise ValueError(f"a final and not played: {both}")
    out = table.copy()
    out["margin"] = [scores[g][0] - scores[g][1] if g in scores else np.nan for g in out.game_id]
    out["total"] = [sum(scores[g]) if g in scores else np.nan for g in out.game_id]
    return out


def ready(
    manifest: Mapping[str, Any],
    pin: Path,
    schedule: Mapping[str, admission.Game],
    adoption: Mapping[str, Any],
    now: datetime,
) -> None:
    """Refuse a trial that was not enrolled, another schedule, or a look before the window closed.

    ``manifest`` is the enrollment freeze, already verified against its signature.
    """
    eve = manifest.get("denominator_eve_repin")
    if manifest["status"] != "enrollable_prospective_frozen" or not eve:
        raise NotYetError(f"the freeze is not an enrollment: {manifest['status']}")
    if _sha256(pin / "schedule.parquet") != eve["schedule_sha256"]:
        raise NotYetError("this is not the schedule that the enrollment pinned")
    if len(schedule) != eve["window_games"] or not schedule:
        raise NotYetError(f"{len(schedule)} games instead of the pinned {eve['window_games']}")
    games = schedule.values()
    if any(not WINDOW[0] <= g.day <= WINDOW[1] for g in games):
        raise NotYetError("the schedule must hold the games of the registered window only")
    if now < max(g.tip for g in games) + SETTLED:
        raise NotYetError("the registered window is still open; it allows no interim look")
    at = datetime.fromisoformat(str(adoption["adopted_at"]))
    if adoption["rule"] != admission.RULE or not adoption["by"] or not adoption["where"]:
        raise NotYetError(f"nobody adopted the receipt rule {admission.RULE}")
    if at.utcoffset() is None or at >= min(g.tip for g in games):
        raise NotYetError("the receipt rule was adopted after the window opened")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- Scores -----------------------------------------------------------------------------------------


def _weeks(days: Any) -> np.ndarray:
    ordinal = np.array([pd.Timestamp(d).toordinal() for d in days], dtype=np.int64)
    return (ordinal - 1) // 7  # Monday to Sunday


def interval(a: Any, b: Any, weeks: Any, how: str = "rmse") -> dict[str, Any]:
    """Error of ``a`` minus that of ``b`` on the same games, resampling whole weeks."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    _, at = np.unique(np.asarray(weeks), return_inverse=True)
    n = len(np.unique(at))
    root = np.sqrt if how == "rmse" else np.asarray
    loss = [np.square(e) if how == "rmse" else np.abs(e) if how == "mae" else e for e in (a, b)]
    out: dict[str, Any] = {"n": len(a), "weeks": n, "difference": None, "ci95": None}
    if len(a):
        out["difference"] = float(root(loss[0].mean()) - root(loss[1].mean()))
    if n >= 2:
        sums = np.stack([np.bincount(at, w, n) for w in (np.ones(len(a)), *loss)], axis=1)
        draws = np.random.default_rng(BOOTSTRAP_SEED).multinomial(
            n, np.full(n, 1 / n), size=BOOTSTRAP_DRAWS
        )
        count, one, two = (draws @ sums).T
        out["ci95"] = np.percentile(root(one / count) - root(two / count), [2.5, 97.5]).tolist()
    return out


def contrast(table: Any, clock: str, candidate: str, control: str) -> dict[str, Any]:
    """One candidate against one control on the games that have both, by the registered gates."""
    columns = [f"{clock}_{arm}_{x}" for arm in (candidate, control) for x in ("margin", "prob")]
    if any(c not in table for c in columns):
        return {"status": "no forecasts"}
    pair = table.dropna(subset=[*columns, "margin"])
    if pair.empty:
        return {"status": "no forecasts"}
    rows = [
        {
            "game_id": r["game_id"], "arm": arm, "day": str(r["day"])[:10],
            "margin_pred": r[f"{clock}_{arm}_margin"], "win_prob": r[f"{clock}_{arm}_prob"],
        }
        for r in pair.to_dict("records")
        for arm in (candidate, control)
    ]  # fmt: skip
    finals = {g: {"margin": m} for g, m in zip(pair.game_id, pair.margin, strict=True)}
    said = score_sealed_forecasts(rows, finals, control_arms=(control,), expected_games=len(table))
    found = said["contrasts_vs_controls"][f"{candidate}_minus_{control}"]
    # That scorer still judges by the gates of an earlier trial. This one has its own (ADR-0146).
    margins = NON_INFERIORITY[candidate]
    low, high = found["delta_rmse_ci95"] or (None, None)
    worst = (found["delta_log_loss_ci95"] or (None, None))[1]
    bias = found["safeguards_on_paired_subset"]["mean_margin_error"]
    gates = {
        "lower_rmse": found["delta_rmse"] < 0,
        "rmse_loss_excluded": high is not None and high < margins["rmse_points"],
        "log_loss_loss_excluded": worst is not None and worst < margins["log_loss"],
        "mean_margin_error": abs(bias) <= MAX_ABS_MEAN_MARGIN_ERROR,
    }
    enough = {
        "weeks": found["n_nonempty_weeks"] >= MIN_NONEMPTY_WEEKS,
        "paired_games": len(pair) >= MIN_PAIRED_GAMES,
    }
    covered = len(pair) / len(table)
    if not all(enough.values()):
        result = "inconclusive: not enough paired games"
    elif all(gates.values()):
        result = PASSED
    elif low is not None and low > 0:
        result = "worse than the control"
    else:
        result = "inconclusive"
    return {
        "status": "scored",
        "result": result,
        "paired_games": len(pair),
        "scheduled_games": len(table),
        "coverage": covered,
        "warnings": [f"coverage below {MIN_PAIRED_COVERAGE:.0%}"]
        if covered < MIN_PAIRED_COVERAGE
        else [],
        "sample_gates": enough,
        "failed_gates": [name for name, held in gates.items() if not held],
        "better_beyond_chance": high is not None and high < 0,
        "rmse_difference": found["delta_rmse"],
        "rmse_ci95": [low, high],
        "margins": margins,
        "log_loss_difference": found["delta_log_loss"],
        "log_loss_ci95": found["delta_log_loss_ci95"],
        "safeguards": found["safeguards_on_paired_subset"],
        "arms": said["arms"],
    }


def totals(table: Any) -> dict[str, Any]:
    """The registered totals arm. Its control is sealed in the same receipt when it was made."""
    have = table.dropna(subset=["t30_apex_total", "total"])
    error = have.t30_apex_total - have.total
    out: dict[str, Any] = {
        "games": len(have),
        "rmse": float(np.sqrt((error**2).mean())) if len(have) else None,
        "mae": float(error.abs().mean()) if len(have) else None,
        "bias": float(error.mean()) if len(have) else None,
        "against_m12_totals_full": "no forecasts of the registered control",
    }
    if "t30_m12_totals_full" in have and have.t30_m12_totals_full.notna().any():
        both = have.dropna(subset=["t30_m12_totals_full"])
        out["against_m12_totals_full"] = interval(
            both.t30_apex_total - both.total,
            both.t30_m12_totals_full - both.total,
            _weeks(both.day),
        )
    return out


def clocks(table: Any) -> dict[str, Any]:
    """What the announced lineups added: the same arm at both clocks, on the same games."""
    out: dict[str, Any] = {}
    for arm in ARMS:
        names = [f"{c}_{arm}_margin" for c in CLOCKS]
        if any(n not in table for n in names):
            continue
        both = table.dropna(subset=[*names, "margin"])
        early, late = (both[n] - both.margin for n in names)
        moved = (both[names[1]] - both[names[0]]).abs() > MOVED
        out[arm] = {
            "all": interval(late, early, _weeks(both.day)),
            "moved": interval(late[moved], early[moved], _weeks(both.day[moved])),
        }
    return out


# --- The market, as a diagnostic --------------------------------------------------------------------


def read_lines(path: Path, table: Any) -> Any:
    """Quotes of one book: game_id, clock, book, home_spread, total, ml_home, ml_away, observed_utc."""
    with duckdb.connect() as db:
        q = db.execute(
            "SELECT game_id::VARCHAR AS game_id, clock, book, home_spread::DOUBLE AS home_spread, "
            "total::DOUBLE AS line_total, ml_home::DOUBLE AS ml_home, ml_away::DOUBLE AS ml_away, "
            "epoch(observed_utc::TIMESTAMPTZ) AS seen FROM read_parquet(?)",
            [str(path)],
        ).fetchdf()
    q = q[q.game_id.isin(table.game_id)]
    if not set(q.clock) <= set(LINE_CLOCKS) or q.duplicated(["game_id", "clock"]).any():
        raise ValueError("each game has at most one quote for each of open, t30 and close")
    if q.book.isna().any() or q.book.nunique() > 1:
        raise ValueError("quotes of several books cannot be compared across clocks")
    q["timed"] = "tip" in table
    if "tip" in table:
        tips = {
            g: pd.Timestamp(t).timestamp() for g, t in zip(table.game_id, table.tip, strict=True)
        }
        lead = (q.game_id.map(tips) - q.seen) / 60
        low, high = (v.total_seconds() / 60 for v in admission.T30_LEAD)
        near = {
            "open": lead > 0,
            "t30": lead.between(low, high),
            "close": (lead > 0) & (lead <= high),
        }
        q["timed"] = np.select([q.clock == c for c in LINE_CLOCKS], list(near.values()), False)
        if (~q.timed & ~(lead > 0)).any():
            raise ValueError("a quote was seen at or after tip")
        q = q[q.timed]  # a quote from another time is missing at its clock
    return q


def market(table: Any, quotes: Any) -> dict[str, Any]:
    """Each model clock against each line clock, always on the same games."""
    out: dict[str, Any] = {"weight_in_the_decision": 0, "comparisons": []}
    out["quotes"] = {
        c: {
            "games": int((quotes.clock == c).sum()),
            "missing": len(table) - int((quotes.clock == c).sum()),
        }
        for c in LINE_CLOCKS
    }
    for line in LINE_CLOCKS:
        have = table.merge(quotes[quotes.clock == line], on="game_id", validate="one_to_one")
        for clock in CLOCKS:
            targets = [(arm, f"{clock}_{arm}_margin", "margin") for arm in ARMS]
            targets += [("apex_total", "t30_apex_total", "total")] if clock == "t30" else []
            for arm, column, actual in targets:
                if column not in have:
                    continue
                have = have.assign(
                    price=-have.home_spread if actual == "margin" else have.line_total
                )
                pair = have.dropna(subset=[column, actual, "price"])
                if pair.empty:
                    continue
                mine, theirs = pair[column] - pair[actual], pair.price - pair[actual]
                edge = np.sign(pair[column] - pair.price)
                won = np.sign(pair[actual] - pair.price) * edge
                weeks = _weeks(pair.day)
                row = {
                    "arm": arm, "forecast_clock": clock, "line_clock": line,
                    "same_clock": (clock, line) in SAME_CLOCK if pair.timed.all() else "not checked",
                    "games": len(pair),
                    "rmse": float(np.sqrt((mine**2).mean())),
                    "line_rmse": float(np.sqrt((theirs**2).mean())),
                    "rmse_difference": interval(mine, theirs, weeks),
                    "mae_difference": interval(mine, theirs, weeks, "mae"),
                    "against_the_line": {
                        "won": int((won > 0).sum()), "lost": int((won < 0).sum()),
                        "push": int(((pair[actual] == pair.price) & (edge != 0)).sum()),
                        "no_side": int((edge == 0).sum()),
                    },
                }  # fmt: skip
                if actual == "margin":
                    row["log_loss_difference"] = _against_moneyline(pair, f"{clock}_{arm}_prob")
                out["comparisons"].append(row)
    return out


def _against_moneyline(pair: Any, column: str) -> dict[str, Any]:
    p = pair.dropna(subset=[column, "ml_home", "ml_away"])
    theirs = np.array([devig_home_prob(h, a) for h, a in zip(p.ml_home, p.ml_away, strict=True)])
    win = p.margin.to_numpy() > 0
    ours, line = (-np.log(np.where(win, x, 1 - x)) for x in (p[column].to_numpy(), theirs))
    return interval(ours, line, _weeks(p.day), "mean")


# --- Everything -------------------------------------------------------------------------------------


def score(table: Any, *, quotes: Any | None = None) -> dict[str, Any]:
    if table.game_id.duplicated().any():
        raise ValueError("a game is listed twice")
    found = {f"{c}:{a}-{b}": contrast(table, c, a, b) for c, a, b in CONTRASTS}
    first = f"{PRIMARY[0]}:{PRIMARY[1]}-{PRIMARY[2]}"
    results, before = {}, True
    for arm in NON_INFERIORITY:  # in the registered order
        said = found[f"{PRIMARY[0]}:{arm}-{PRIMARY[2]}"].get("result", "inconclusive: no forecasts")
        passed = said == PASSED
        if passed and not before:
            said = "meets its gates, but an earlier arm did not, so it does not count"
        results[arm], before = said, before and passed
    out: dict[str, Any] = {
        "version": VERSION,
        "scheduled_games": len(table),
        "finals": int(table.margin.notna().sum()),
        "primary": first,
        "result": results[PRIMARY[1]],
        "results": results,
        "contrasts": found,
        "totals": totals(table),
        "tipoff_against_t30": clocks(table),
        "by_month": {},
    }
    names = [f"{PRIMARY[0]}_{arm}_margin" for arm in PRIMARY[1:]]
    if all(n in table for n in names):
        both = table.dropna(subset=[*names, "margin"])
        month = both.day.map(lambda d: str(d)[:7])
        out["by_month"] = {
            m: interval(g[names[0]] - g.margin, g[names[1]] - g.margin, _weeks(g.day))
            for m, g in both.groupby(month)
        }
    if quotes is not None:
        out["market"] = market(table, quotes)
    return out


def power(table: Any, weeks: int, arm: str = PRIMARY[1], draws: int = 20_000) -> dict[str, Any]:
    """How often ``arm`` would pass for a true gain in RMSE, by resampling whole past weeks.

    A trial is ``weeks`` past weeks drawn with replacement. Its RMSE and log-loss differences are
    shifted so that their means are the ones asked for; the two forecasts stay as close to each other
    as they were. The log-loss gain is taken in the proportion of the two margins. The weekly intervals
    use the linearized standard errors of each drawn trial.
    """
    margins, control = NON_INFERIORITY[arm], PRIMARY[2]
    pair = table.dropna(subset=[f"t30_{arm}_margin", f"t30_{control}_margin", "margin"])
    a, b = (pair[f"t30_{x}_margin"] - pair.margin for x in (arm, control))
    win = (pair.margin > 0).to_numpy()
    p = [pair[f"t30_{x}_prob"].to_numpy() for x in (arm, control)]
    loss = [-np.log(np.where(win, x, 1 - x)) for x in p]
    week = _weeks(pair.day)
    values = np.column_stack([np.ones(len(a)), a**2, b**2, loss[0] - loss[1], a, p[0] - win])
    _, at = np.unique(week, return_inverse=True)
    sums = np.stack([np.bincount(at, v) for v in values.T], axis=1)
    sums = sums[sums[:, 0] >= np.median(sums[:, 0]) / 2]  # not the cut weeks around breaks
    picked = np.random.default_rng(BOOTSTRAP_SEED).integers(len(sums), size=(draws, weeks))
    trial = sums[picked]  # draws, weeks, columns
    total = trial.sum(axis=1)
    n = total[:, 0]
    mean = total / n[:, None]
    ra, rb = np.sqrt(mean[:, 1]), np.sqrt(mean[:, 2])
    pull = [
        (trial[..., k] - mean[:, [k]] * trial[..., 0]) / (scale * n)[:, None]
        for k, scale in ((1, 2 * ra), (2, 2 * rb), (3, np.ones(draws)))
    ]
    wide = [1.959964 * np.sqrt((x**2).sum(axis=1) * weeks / (weeks - 1))
            for x in (pull[0] - pull[1], pull[2])]  # fmt: skip
    level = np.abs(mean[:, 4]) <= MAX_ABS_MEAN_MARGIN_ERROR
    past = interval(a, b, week)
    chance = {}
    for gain in sorted({-0.1, -0.05, 0.0, 0.05, 0.1, 0.15, 0.2, round(-past["difference"], 4)}):
        delta = ra - rb - float((ra - rb).mean()) - gain
        worse = mean[:, 3] - float(mean[:, 3].mean())
        worse -= gain * margins["log_loss"] / margins["rmse_points"]
        rmse = (delta < 0) & (delta + wide[0] < margins["rmse_points"])
        every = rmse & (worse + wide[1] < margins["log_loss"]) & level
        chance[str(gain)] = {"rmse_gates": float(rmse.mean()), "all_gates": float(every.mean())}
    return {
        "past": past,
        "past_log_loss": interval(loss[0], loss[1], week, "mean"),
        "margins": margins,
        "trial_weeks": weeks,
        "trial_games": float(n.mean()),
        "standard_error": {"rmse": float((ra - rb).std()), "log_loss": float(mean[:, 3].std())},
        "chance_of_passing": chance,
        "chance_of_the_mean_margin_gate": float(level.mean()),
        "home_win_bias_beyond_0.02_by_chance": float((np.abs(mean[:, 5]) > 0.02).mean()),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = parser.add_subparsers(dest="mode", required=True)
    t = sub.add_parser("trial")
    for name in ("--freeze", "--t30", "--t0", "--jalen-t0", "--schedule", "--finals", "--adoption"):
        t.add_argument(name, type=Path, required=True)
    t.add_argument("--not-played", type=Path, help="JSON object of game id to reason")
    r = sub.add_parser("rehearsal")
    r.add_argument("--forecasts", type=Path, required=True)
    r.add_argument("--start", type=date.fromisoformat, required=True)
    r.add_argument("--end", type=date.fromisoformat, required=True)
    r.add_argument("--trial-weeks", type=int, default=preregistration.EXPECTED_BASELINE_WEEKS)
    for p in (t, r):
        p.add_argument("--lines", type=Path)
        p.add_argument("--out", type=Path, required=True, help="a new file")
    a = parser.parse_args(argv)
    if a.mode == "trial":
        every = admission.pinned_schedule(a.schedule)
        schedule = {k: g for k, g in every.items() if WINDOW[0] <= g.day <= WINDOW[1]}
        checked = preregistration.verify(a.freeze, ROOT)
        raw = (a.freeze / "manifest.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != checked["manifest_sha256"]:
            raise ValueError("the freeze changed while it was read")
        ready(
            json.loads(raw),
            a.schedule,
            schedule,
            json.loads(a.adoption.read_text()),
            datetime.now(UTC),
        )
        table = from_receipts({"t30": a.t30, "t0": a.t0, "jalen_t0": a.jalen_t0}, schedule)
        skipped = json.loads(a.not_played.read_text()) if a.not_played else {}
        table = with_finals(table, a.finals, skipped)
        said: dict[str, Any] = {"evidence": "prospective", "not_played": skipped, "freeze": checked}
        said["receipts"] = {
            kind: {
                "reasons": table[f"{kind}_status"].value_counts().to_dict(),
                "games": dict(
                    zip(table.game_id, table[f"{kind}_receipt"].fillna(table[f"{kind}_status"]),
                        strict=True)
                ),
            }
            for kind in admission.KINDS
        }  # fmt: skip
        inputs = [a.finals, a.schedule / "schedule.parquet", a.adoption, a.freeze / "manifest.json"]
    else:
        table = from_replay(a.forecasts, a.start, a.end)
        said = {"evidence": "retrospective rehearsal, no prospective claim"}
        said["power"] = {arm: power(table, a.trial_weeks, arm) for arm in NON_INFERIORITY}
        inputs = [a.forecasts]
    quotes = read_lines(a.lines, table) if a.lines else None
    inputs += [a.lines] if a.lines else []
    said |= score(table, quotes=quotes)
    said["inputs"] = {str(p): _sha256(p) for p in inputs}
    said["scorer_sha256"] = _sha256(Path(__file__))
    with a.out.open("x") as handle:
        json.dump(said, handle, indent=1, sort_keys=True, default=str)
    print(json.dumps({k: said[k] for k in ("evidence", "primary", "results")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
