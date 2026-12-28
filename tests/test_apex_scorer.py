"""The trial scorer on invented games. No real forecast, final or quote."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta

import duckdb
import numpy as np
import pandas as pd
import pytest

from bil.evaluation import apex_scorer as s
from bil.evaluation.apex_admission import RULE, Admission, Game

START = date(2024, 1, 1)


def table(n=700, gain=0.0, seed=1, columns=("t30",)):
    """``gain`` pulls the candidate towards the result, so its error is smaller."""
    rng = np.random.default_rng(seed)
    margin = np.round(rng.normal(0, 13, n)) + 0.5
    control = rng.normal(0, 5, n)
    out = pd.DataFrame(
        {
            "game_id": [f"{i:010d}" for i in range(n)],
            "day": [START + timedelta(days=int(i // 7)) for i in range(n)],
            "margin": margin,
            "total": 220 + rng.normal(0, 18, n),
            "t30_apex_total": np.full(n, 221.0),
        }
    )
    for clock in columns:
        for arm in s.ARMS:
            m = control + (gain * (margin - control) if arm != "jalen_v1" else 0)
            out[f"{clock}_{arm}_margin"] = m
            out[f"{clock}_{arm}_prob"] = 1 / (1 + np.exp(-m / 7))
    return out


def primary(t):
    said = s.score(t)
    return said["result"], said["contrasts"][said["primary"]]


def test_results_follow_the_registered_gates():
    result, found = primary(table(gain=0.1))
    assert result == s.PASSED and found["failed_gates"] == [] and found["better_beyond_chance"]
    result, found = primary(table(gain=0.003))  # far less than the 1% that version 1 asked for
    assert result == s.PASSED
    result, found = primary(table(gain=0.0))  # the same forecast is not better
    assert result == "inconclusive" and found["failed_gates"] == ["lower_rmse"]
    assert primary(table(gain=-0.1))[0] == "worse than the control"
    assert primary(table(n=490, gain=0.1))[0] == "inconclusive: not enough paired games"


def test_a_lower_rmse_is_not_enough_when_a_loss_stays_possible():
    t = table(gain=0.0)  # a very different forecast that did only a little better by luck
    old = t.t30_jalen_v1_margin - t.margin
    t["t30_apex_ens_v1_margin"] = t.margin + 0.998 * np.roll(old, 1)
    result, found = primary(t)
    assert found["rmse_difference"] < 0 and found["rmse_ci95"][1] > 0.05
    assert result == "inconclusive" and "rmse_loss_excluded" in found["failed_gates"]
    t = table(gain=0.1)
    t["t30_apex_ens_v1_prob"] = 0.999  # a good margin with a careless probability
    result, found = primary(t)
    assert result == "inconclusive" and found["failed_gates"] == ["log_loss_loss_excluded"]
    t = table(gain=0.1)
    t[["margin", "t30_jalen_v1_margin"]] -= 2.0
    t["t30_apex_ens_v1_margin"] -= 0.5
    assert "mean_margin_error" in primary(t)[1]["failed_gates"]


def test_h2_counts_only_after_the_blend():
    t = table(gain=0.1)
    assert s.score(t)["results"] == {"apex_ens_v1": s.PASSED, "apex_h2": s.PASSED}
    t["t30_apex_ens_v1_margin"] = t.t30_jalen_v1_margin
    found = s.score(t)["results"]
    assert found["apex_ens_v1"] == "inconclusive" and "does not count" in found["apex_h2"]


def test_missing_forecasts_warn_and_too_few_games_do_not_count():
    t = table(gain=0.1)
    t.loc[:40, "t30_apex_ens_v1_margin"] = np.nan
    result, found = primary(t)
    assert result == s.PASSED and found["warnings"] == ["coverage below 95%"]
    assert (found["scheduled_games"], found["paired_games"]) == (700, 659)
    t["t30_apex_ens_v1_margin"] = np.nan
    assert s.score(t)["result"] == "inconclusive: no forecasts"


def test_games_not_played_count_against_coverage():
    t = table(gain=0.1)
    assert primary(t)[1]["warnings"] == []
    t.loc[:40, ["margin", "total"]] = np.nan
    assert primary(t)[1]["warnings"] == ["coverage below 95%"]


def test_interval_matches_the_registered_bootstrap():
    t = table(gain=0.05)
    found = s.score(t)["contrasts"]["t30:apex_ens_v1-jalen_v1"]
    a, b = (t[f"t30_{x}_margin"] - t.margin for x in ("apex_ens_v1", "jalen_v1"))
    mine = s.interval(a, b, s._weeks(t.day))
    assert mine["difference"] == pytest.approx(found["rmse_difference"])
    assert mine["ci95"] == pytest.approx(found["rmse_ci95"])
    assert s.interval([1.0], [2.0], [5])["ci95"] is None
    assert s.interval([], [], [])["difference"] is None


def test_weeks_run_monday_to_sunday():
    days = [date(2027, 1, 3), date(2027, 1, 4), date(2027, 1, 10), date(2027, 1, 11)]
    got = s._weeks(days)
    assert (got - got[0]).tolist() == [0, 1, 1, 2]


def test_tipoff_comparison_uses_the_same_games():
    t = table(columns=("t30", "t0"))
    t.loc[:99, "t0_apex_ens_v1_margin"] = t.margin[:100]  # news made these right
    t.loc[600:, "t0_apex_ens_v1_margin"] = np.nan
    got = s.clocks(t)["apex_ens_v1"]
    assert got["all"]["n"] == 600 and got["moved"]["n"] >= 95
    assert got["moved"]["difference"] < got["all"]["difference"] < 0


def quotes(t, tmp_path, **change):
    rows = pd.DataFrame(
        {
            "game_id": t.game_id, "clock": "t30", "book": "A", "home_spread": -3.0, "total": 220.0,
            "ml_home": -150.0, "ml_away": 130.0, "observed_utc": "2024-01-01T00:00:00+00:00",
        }
    ).assign(**change)  # fmt: skip
    path = tmp_path / "lines.parquet"
    duckdb.from_df(rows).write_parquet(str(path))
    return path


def test_market_counts_pushes_and_missing_quotes(tmp_path):
    t = table(n=6)
    t["margin"] = [10.0, -1.0, 3.0, 3.0, 5.0, 9.0]
    t["t30_apex_h2_margin"] = [5.0, 5.0, 5.0, 3.0, 1.0, 2.0]
    t.loc[5, "game_id"] = "no quote"
    q = s.read_lines(quotes(table(n=5), tmp_path), t)
    got = s.market(t, q)
    [row] = [r for r in got["comparisons"] if r["arm"] == "apex_h2"]
    assert row["against_the_line"] == {"won": 1, "lost": 2, "push": 1, "no_side": 1}
    assert row["same_clock"] and row["games"] == 5
    assert got["quotes"]["t30"] == {"games": 5, "missing": 1}
    assert got["quotes"]["close"] == {"games": 0, "missing": 6}
    assert got["weight_in_the_decision"] == 0


def test_market_never_changes_the_result(tmp_path):
    t = table(gain=0.1)
    plain = s.score(t)
    said = s.score(t, quotes=s.read_lines(quotes(t, tmp_path), t))
    assert {k: v for k, v in said.items() if k != "market"} == plain


def test_quotes_must_be_of_one_book_and_of_their_clock(tmp_path):
    t = table(n=4)
    with pytest.raises(ValueError, match="several books"):
        s.read_lines(quotes(t, tmp_path, book=["A", "B", "A", "A"]), t)
    with pytest.raises(ValueError, match="at most one quote"):
        s.read_lines(quotes(t, tmp_path, clock="noon"), t)
    with pytest.raises(ValueError, match="several books"):
        s.read_lines(quotes(t, tmp_path, book=["A", None, "A", "A"]), t)
    assert not s.read_lines(quotes(t, tmp_path), t).timed.any()  # without tips nothing is checked
    assert s.market(t, s.read_lines(quotes(t, tmp_path), t))["comparisons"][0]["same_clock"] == (
        "not checked"
    )
    for lead, t30, close in ((10, 0, 4), (30, 4, 4), (600, 0, 0)):
        t["tip"] = datetime(2024, 1, 1, tzinfo=UTC) + timedelta(minutes=lead)
        for clock, kept in (("t30", t30), ("close", close), ("open", 4)):
            assert len(s.read_lines(quotes(t, tmp_path, clock=clock), t)) == kept
    t["tip"] = datetime(2024, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="at or after tip"):
        s.read_lines(quotes(t, tmp_path, clock="close"), t)


def test_totals_need_a_sealed_control():
    t = table(n=30)
    assert isinstance(s.totals(t)["against_m12_totals_full"], str)
    t["t30_m12_totals_full"] = t.total
    t.loc[0, "t30_m12_totals_full"] = np.nan
    found = s.totals(t)["against_m12_totals_full"]
    assert found["n"] == 29 and found["difference"] > 0


def window():
    first, last = s.WINDOW
    tips = [datetime(d.year, d.month, d.day, 23, tzinfo=UTC) for d in (first, last)]
    return {str(i): Game(str(i), t.date(), t, "1", "2") for i, t in enumerate(tips)}


ADOPTED = {"rule": RULE, "by": "x", "where": "url", "adopted_at": "2026-12-31T00:00:00+00:00"}


def test_no_look_before_the_window_has_closed(tmp_path):
    (tmp_path / "schedule.parquet").write_bytes(b"the pinned schedule")
    digest = hashlib.sha256(b"the pinned schedule").hexdigest()
    eve = {"schedule_sha256": digest, "window_games": 2}
    frozen = {"status": "enrollable_prospective_frozen", "denominator_eve_repin": eve}
    after = datetime(2027, 4, 13, tzinfo=UTC)
    s.ready(frozen, tmp_path, window(), ADOPTED, after)
    outside = {**window(), "1": Game("1", date(2027, 4, 12), after - timedelta(days=2), "1", "2")}
    refused = [
        ({**frozen, "status": "spec_frozen_awaiting_eve_repin"}, window(), ADOPTED, after),
        ({**frozen, "denominator_eve_repin": None}, window(), ADOPTED, after),
        ({**frozen, "denominator_eve_repin": {**eve, "schedule_sha256": "x"}}, window(), ADOPTED, after),
        (frozen, {"0": window()["0"]}, ADOPTED, after),  # a game was removed
        (frozen, outside, ADOPTED, after),
        (frozen, window(), ADOPTED, after - timedelta(days=1)),
        (frozen, window(), {**ADOPTED, "adopted_at": "2027-01-02T00:00:00+00:00"}, after),
        (frozen, window(), {**ADOPTED, "adopted_at": "2026-12-31T00:00:00"}, after),
        (frozen, window(), {**ADOPTED, "rule": "another"}, after),
        (frozen, window(), {**ADOPTED, "by": ""}, after),
    ]  # fmt: skip
    for manifest, games, adoption, now in refused:
        with pytest.raises(s.NotYetError):
            s.ready(manifest, tmp_path, games, adoption, now)


def test_a_rehearsal_cannot_reach_the_window(tmp_path):
    with pytest.raises(s.NotYetError):
        s.from_replay(tmp_path / "none", date(2026, 12, 1), date(2027, 1, 1))


def test_finals_are_whole_or_explained(tmp_path):
    t = table(n=3).drop(columns=["margin", "total"])
    path = tmp_path / "finals.parquet"

    def finals(rows):
        frame = pd.DataFrame(rows, columns=["game_id", "home_points", "away_points"])
        duckdb.from_df(frame).write_parquet(str(path))

    a, b, c = t.game_id
    finals([(a, 100, 90), (b, 95, 99)])
    with pytest.raises(s.NotYetError, match="1 games have no final"):
        s.with_finals(t, path, {})
    got = s.with_finals(t, path, {c: "postponed"})
    assert got.margin.tolist()[:2] == [10, -4] and np.isnan(got.margin[2]) and got.total[1] == 194
    with pytest.raises(ValueError, match="a final and not played"):
        s.with_finals(t, path, {a: "postponed", c: "postponed"})
    for wrong in ({c: ""}, {c: "postponed", "another": "postponed"}):
        with pytest.raises(ValueError, match="without a reason"):
            s.with_finals(t, path, wrong)
    finals([(a, 100, 100), (b, 95, 99), (c, 1, 2)])
    with pytest.raises(ValueError, match="not finals"):
        s.with_finals(t, path, {})


def test_receipts_become_columns(monkeypatch, tmp_path):
    games = window()
    seen = {
        "t30": dict(h2_margin=1.0, h2_win_prob=0.5, jalen_v1_margin=2.0, jalen_v1_prob=0.6,
                    apex_ens_v1_margin=1.5, apex_ens_v1_prob=0.55, apex_total=220.0, h2_total=1.0),
        "t0": dict(h2_margin=3.0, h2_win_prob=0.7, h2_total=221.0),
        "jalen_t0": dict(margin=4.0, probability=0.8, t30_margin=9.0, t30_probability=0.9),
    }  # fmt: skip

    def admit(found, schedule, kind):
        good = Admission("0", games["0"].day, games["0"].tip, "admitted", "r", 30, 1, 1, seen[kind])
        none = Admission("1", games["1"].day, games["1"].tip, "no receipt", None, None, 0, 0, None)
        return [good, none]

    monkeypatch.setattr(s.admission, "admit", admit)
    folder = tmp_path / str(games["0"].day)
    folder.mkdir()
    (folder / "r.json").write_text("{}")
    got = s.from_receipts({k: tmp_path for k in seen}, games).set_index("game_id")
    row = got.loc["0"]
    assert (row.t30_jalen_v1_margin, row.t0_jalen_v1_margin, row.t0_apex_h2_prob) == (2.0, 4.0, 0.7)
    assert np.isnan(row.t0_apex_ens_v1_margin)  # no JALEN pair in that receipt
    assert got.loc["1"].t30_status == "no receipt"
    assert row.t0_receipt == "r sha256:" + hashlib.sha256(b"{}").hexdigest()
    assert got.loc["1"].filter(like="margin").isna().all()


def test_power_grows_with_the_gain(tmp_path, capsys):
    t = table(gain=0.02)
    found = s.power(t, 15, draws=2000)
    assert found["trial_games"] == pytest.approx(15 * 49, rel=0.02)
    chance = found["chance_of_passing"]
    assert chance["-0.1"]["rmse_gates"] < 0.05 < 0.9 < chance["0.2"]["rmse_gates"]
    assert all(c["all_gates"] <= c["rmse_gates"] for c in chance.values())
    assert s.power(t, 15, "apex_h2", 2000)["margins"]["rmse_points"] == 0.10
    f = t.assign(
        game_id_str=t.game_id, game_date=pd.to_datetime(t.day), is_playoffs=False, is_standin=False,
        apex_ens_v1_margin=t.t30_apex_ens_v1_margin, apex_ens_v1_prob=t.t30_apex_ens_v1_prob,
        h2_margin=t.t30_apex_h2_margin, h2_win_prob=t.t30_apex_h2_prob,
        v1_margin=t.t30_jalen_v1_margin, v1_prob=t.t30_jalen_v1_prob, apex_total=t.t30_apex_total,
        actual_margin=t.margin, actual_total=t.total,
    ).drop(columns=["margin", "total"])  # fmt: skip
    path, out = tmp_path / "f.parquet", tmp_path / "out.json"
    duckdb.from_df(f).write_parquet(str(path))
    args = ["rehearsal", "--forecasts", str(path), "--start", "2024-01-01", "--end", "2024-12-31",
            "--out", str(out)]  # fmt: skip
    assert s.main(args) == 0
    said = json.loads(out.read_text())
    assert "no prospective claim" in said["evidence"] and str(path) in said["inputs"]
    with pytest.raises(FileExistsError):
        s.main(args)


def test_the_trial_command_runs_once_from_its_folders(monkeypatch, tmp_path):
    """The command itself, with an invented freeze and no receipts. Only the signature is stubbed."""
    pin, freeze = tmp_path / "pin", tmp_path / "freeze"
    pin.mkdir(), freeze.mkdir()
    tips = [datetime(2027, 1, 5, 0, tzinfo=UTC) + timedelta(days=i) for i in range(12)]
    games = pd.DataFrame(
        {
            "game_id": [f"00226{i:05d}" for i in range(12)],
            "game_date": [(t - timedelta(hours=5)).date() for t in tips],
            "start_time": tips,
            "home_team_id": 1,
            "away_team_id": 2,
        }
    )
    duckdb.from_df(games).write_parquet(str(pin / "schedule.parquet"))
    digest = hashlib.sha256((pin / "schedule.parquet").read_bytes()).hexdigest()
    (pin / "pin.json").write_text(json.dumps({"files": {"schedule.parquet": digest}}))
    (freeze / "manifest.json").write_text(
        json.dumps(
            {
                "status": "enrollable_prospective_frozen",
                "denominator_eve_repin": {"schedule_sha256": digest, "window_games": 12},
            }
        )
    )
    sealed = hashlib.sha256((freeze / "manifest.json").read_bytes()).hexdigest()
    monkeypatch.setattr(s.preregistration, "verify", lambda *_: {"manifest_sha256": sealed})
    finals = games[["game_id"]].assign(home_points=110, away_points=100)
    duckdb.from_df(finals).write_parquet(str(tmp_path / "finals.parquet"))
    adopted = {"rule": RULE, "by": "x", "where": "y", "adopted_at": "2026-12-31T00:00:00+00:00"}
    (tmp_path / "adoption.json").write_text(json.dumps(adopted))
    out = tmp_path / "result.json"
    command = ["trial", "--freeze", str(freeze), "--schedule", str(pin), "--out", str(out)]
    command += ["--finals", str(tmp_path / "finals.parquet")]
    command += ["--adoption", str(tmp_path / "adoption.json")]
    for kind in ("t30", "t0", "jalen-t0"):
        (tmp_path / kind).mkdir()
        command += [f"--{kind}", str(tmp_path / kind)]

    class Clock(datetime):
        year_day = 2027, 1, 10

        @classmethod
        def now(cls, tz=None):
            return datetime(*cls.year_day, tzinfo=tz)

    monkeypatch.setattr(s, "datetime", Clock)
    with pytest.raises(s.NotYetError):
        s.main(command)
    assert not out.exists()
    Clock.year_day = 2027, 5, 1
    s.main(command)
    said = json.loads(out.read_text())
    assert said["evidence"] == "prospective" and said["scheduled_games"] == 12
    assert said["receipts"]["t30"]["reasons"] == {"no receipt": 12}
    assert said["result"] == "inconclusive: no forecasts"
    with pytest.raises(FileExistsError):
        s.main(command)
