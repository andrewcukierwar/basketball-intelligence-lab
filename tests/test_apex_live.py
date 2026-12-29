"""The timer that seals APEX: what is due, from which inputs, and what a failure leaves behind."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from bil.evaluation.apex_admission import Game
from bil.models.apex.head import H2SeasonState
from bil.models.apex.tipoff import OFF_SK, GameFeatureFrame
from bil.models.apex_upstream import live
from bil.models.starting_fives import LAST, Fives

DAY = date(2026, 12, 30)
TIP = datetime(2026, 12, 31, 0, 0, tzinfo=UTC)  # 19:00 Eastern
A, B = "0022600461", "0022600462"


@pytest.fixture
def cfg(tmp_path: Path) -> live.Config:
    names = ("root", "live", "lineups", "snapshots", "panels", "coaches", "newcomers", "schedule")
    file = tmp_path / "config.json"
    said = {n: str(tmp_path / n) for n in (*names, "out")}
    file.write_text(json.dumps(said | {"sign": False}))
    return live.Config.read(file)


def _pass(cfg: live.Config, started: datetime, done: bool = True) -> Path:
    folder = cfg.live / "runs" / str(DAY) / f"refresh-{started:%Y%m%dT%H%M%SZ}"
    (folder / "season").mkdir(parents=True)
    tips = {A: TIP, B: TIP + timedelta(hours=2)}
    slate = {"games": [{"game_id": g, "tip": t.isoformat()} for g, t in tips.items()]}
    (folder / "season/extension.json").write_text(json.dumps({"slate": slate}))
    for name in ("joint.json", "shared.pkl", *(["done.json"] if done else [])):
        (folder / name).write_text("{}")
    return folder


@pytest.fixture
def games(monkeypatch: pytest.MonkeyPatch) -> dict[str, Game]:
    """The pinned schedule of the day."""
    found = {
        A: Game(A, DAY, TIP, "1", "2"),
        B: Game(B, DAY, TIP + timedelta(hours=2), "3", "4"),
    }
    monkeypatch.setattr(live.admission, "pinned_schedule", lambda *a: found)
    return found


@pytest.fixture
def ran(cfg: live.Config, games: object, monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """What a tick did, with the slow parts replaced."""
    out: list[object] = []

    def morning(self: live.Day, now: live.Pass) -> Path:
        out.append("morning")
        base = self.home / f"base-{len(self.bases())}"
        base.mkdir(parents=True)
        (base / "upstream.json").write_text(
            json.dumps({"games_known": live.games_known(now.folder)})
        )
        return base

    monkeypatch.setattr(live.Day, "morning", morning)
    monkeypatch.setattr(live.Day, "wave", lambda s, now, base, due: out.append(due))
    monkeypatch.setattr(live.Day, "tipoff", lambda s, at: out.append("tipoff"))
    monkeypatch.setattr(live, "games_known", lambda folder: "same")
    return out


def _at(minutes: float) -> datetime:
    return TIP - timedelta(minutes=minutes)


def _problems(cfg: live.Config) -> list[str]:
    path = cfg.out / "days" / str(DAY) / "problems.json"
    return list(json.loads(path.read_text())) if path.is_file() else []


def test_each_wave_seals_only_its_own_games(cfg, ran):
    _pass(cfg, _at(610))
    live.tick(cfg, lambda: _at(600))
    assert ran == ["morning", "tipoff"]
    ran.clear()
    _pass(cfg, _at(52))
    live.tick(cfg, lambda: _at(46))
    assert ran == ["tipoff"]
    live.tick(cfg, lambda: _at(45))
    assert ran[1] == {A}
    ran.clear()
    live.tick(cfg, lambda: _at(28))  # too late for A, too early for B
    assert ran == ["tipoff"]
    _pass(cfg, _at(-68))
    live.tick(cfg, lambda: _at(-80))
    assert ran[1] == {B}


@pytest.mark.parametrize("phase", range(5))
@pytest.mark.parametrize("minute", [0, 10, 30, 40])
def test_a_failed_first_try_leaves_two_more_whatever_the_minute_of_the_tip(minute, phase):
    """Live passes start at :08 and take six minutes. A wave takes four."""
    tip = datetime(2027, 1, 5, 0, minute, tzinfo=UTC)
    tries = []
    for k in range(20):
        at = tip - timedelta(minutes=60 + phase) + timedelta(minutes=5 * k)
        running = 8 <= at.minute < 14
        if live.due_games({A: tip.isoformat()}, set(), at, running):
            tries.append(tip - at - timedelta(minutes=4))
    assert len(tries) >= 3
    assert all(timedelta(minutes=25) <= t <= timedelta(minutes=60) for t in tries)


def test_a_sealed_game_is_not_due_again(cfg, ran):
    _pass(cfg, _at(50))
    folder = cfg.out / "staging/t30" / str(DAY)
    folder.mkdir(parents=True)
    (folder / "t30-slate-x.json").write_text(json.dumps({"games": [{"game_id": A}]}))
    live.tick(cfg, lambda: _at(40))
    assert ran == ["morning", "tipoff"]


def test_a_wave_waits_only_for_a_pass_that_is_being_made(cfg):
    tips = {A: TIP.isoformat()}
    assert live.due_games(tips, set(), _at(44), True) == set()
    assert live.due_games(tips, set(), _at(35), True) == {A}
    assert live.due_games(tips, set(), _at(44), False) == {A}
    assert live.due_games(tips, set(), _at(28.5), False) == set()
    _pass(cfg, _at(48), done=False)
    assert live.pass_is_running(cfg.live, DAY, _at(44))
    assert not live.pass_is_running(cfg.live, DAY, _at(30))  # it has failed
    _pass(cfg, _at(47))
    assert not live.pass_is_running(cfg.live, DAY, _at(30))


def test_an_unfinished_pass_is_not_read(cfg):
    whole = _pass(cfg, _at(82))
    _pass(cfg, _at(52), done=False)
    found = live.newest_pass(cfg.live, DAY)
    assert found is not None and found.folder == whole and found.started == _at(82)


def test_a_late_result_is_rated_again_when_no_tip_is_near(cfg, ran, monkeypatch):
    _pass(cfg, _at(610))
    live.tick(cfg, lambda: _at(600))
    monkeypatch.setattr(live, "games_known", lambda folder: "one more")
    folder = cfg.out / "staging/t30" / str(DAY)
    folder.mkdir(parents=True)
    (folder / "t30-slate-x.json").write_text(json.dumps({"games": [{"game_id": A}]}))
    live.tick(cfg, lambda: _at(25))  # A is sealed, but its tip still needs this job
    assert ran.count("morning") == 1 and "a result came in" in _problems(cfg)[0]
    live.tick(cfg, lambda: _at(300))
    assert ran.count("morning") == 2


def test_a_failed_wave_still_reaches_tipoff_and_is_reported(cfg, ran, monkeypatch, tmp_path):
    _pass(cfg, _at(50))

    def broken(*args: object) -> None:
        raise RuntimeError("no minutes")

    monkeypatch.setattr(live.Day, "wave", broken)
    with pytest.raises(RuntimeError):
        live.tick(cfg, lambda: _at(40))
    assert ran == ["morning", "tipoff"]
    monkeypatch.setattr(live, "tick", broken)
    assert live.main([str(tmp_path / "config.json")]) == 1
    assert "no minutes" in json.loads((cfg.out / "status.json").read_text())["error"]


def test_a_game_that_tips_without_a_tipoff_forecast_is_named(cfg, ran):
    folder = cfg.out / "staging/t30" / str(DAY)
    folder.mkdir(parents=True)
    (folder / "t30-slate-x.json").write_text(json.dumps({"games": [{"game_id": A}]}))
    (cfg.out / "days" / str(DAY) / "base-0").mkdir(parents=True)
    (cfg.out / "days" / str(DAY) / "base-0/upstream.json").write_text("{}")
    live.tick(cfg, lambda: _at(1))
    assert _problems(cfg) == []
    live.tick(cfg, lambda: _at(-1))
    assert _problems(cfg) == [f"{A} has no T-0 receipt"]
    (cfg.out / "days" / str(DAY) / "problems.json").unlink()
    (cfg.out / "days" / str(DAY) / "tipoff-done.json").write_text(json.dumps({A: {}}))
    live.tick(cfg, lambda: _at(-2))
    assert _problems(cfg) == []


def test_a_day_without_a_live_pass_is_reported_once(cfg, ran, capsys):
    live.tick(cfg, lambda: _at(180))
    assert _problems(cfg) == [] and ran == ["tipoff"]
    live.tick(cfg, lambda: _at(119))
    live.tick(cfg, lambda: _at(20))
    live.tick(cfg, lambda: _at(15))
    assert _problems(cfg) == [
        "there is no bundle two hours before the first tip",
        f"{A} has no T-30 receipt",
    ]
    assert capsys.readouterr().err.count("T-30 receipt") == 1


def _state() -> H2SeasonState:
    k = len(OFF_SK)
    return H2SeasonState(
        live.SEASON, ("o_shooting", "d_shooting"), np.array([[1.0, 1.0], [0.8, 0.8]]),
        np.zeros(k), np.ones(k), np.zeros(k), np.ones(k), np.zeros((k, 2)), 13.0, 13.5,
    )  # fmt: skip


def _frame(game: Game) -> GameFeatureFrame:
    """Teams 1 and 2 with players 11-18 and 21-28; 11 is the best of them."""
    ids = [*range(11, 19), *range(21, 29)]
    players = pd.DataFrame(
        {"player_id": ids, "team_id": [1] * 8 + [2] * 8, "minutes": 30.0, "net_sd": 1.6}
        | dict.fromkeys(("o_rating", "d_rating", "d_shooting", *OFF_SK), 0.0)
        | {"o_shooting": [6.0] + [0.0] * 15}
    )
    return GameFeatureFrame(
        game.game_id, live.SEASON, str(DAY), game.tip, 1, 2, False, 1.0, 2.5, 220.0, players
    )


def _learned() -> Fives:
    fives = Fives()
    fives.learn("1", [7], [1, 2, 3, 4, 5], [1, 2, 3, 4, 5, 7])
    return fives


@pytest.fixture
def real_wave(cfg, games, monkeypatch) -> dict[str, float | None]:
    """A wave whose forecasts are invented. Sealing, staging and tidying are the real ones."""
    chance: dict[str, float | None] = {A: 0.6, B: 0.6}

    def build(bundle, cache, **rest):
        bundle.out.mkdir(parents=True)
        (bundle.out / "upstream.json").write_text("{}")
        pd.DataFrame(
            {"game_id": [A], "game_date": [DAY], "team_id": [1], "player_id": [7], "min_t30": [9.0]}
        ).to_parquet(bundle.out / "minutes_v2_2027.parquet")

    def replay(paths, **rest):
        paths.out_dir.mkdir()
        row = {"game_date": pd.Timestamp(DAY), "home_team_id": 1, "away_team_id": 2, **dict.fromkeys(
            ("h2_margin", "h2_win_prob", "h2_total", "apex_total", "v1_margin", "apex_ens_v1_margin",
             "apex_ens_v1_prob"), 0.5)}  # fmt: skip
        table = pd.DataFrame([row | {"game_id_str": g, "v1_prob": p} for g, p in chance.items()])
        return table, {live.SEASON: _state()}, {g: _frame(t) for g, t in games.items()}, {}

    def seal(**said):
        return live_seal(**said, now_utc=_at(40))

    live_seal = live.seal_daily_slate
    monkeypatch.setattr(live, "build", build)
    monkeypatch.setattr(live, "run_full_replay", replay)
    monkeypatch.setattr(live, "seal_daily_slate", seal)
    # The real training function, on no games: only its result's shape matters here.
    monkeypatch.setattr(live, "fit_fives_prior_from_panels", lambda *a, **k: _learned())
    monkeypatch.setattr(live, "load_day_player_lookup", lambda *a: {})
    return chance


def _wave(cfg: live.Config, due: set[str]) -> live.Day:
    now = live.Pass(_pass(cfg, _at(50)), _at(50))
    day = live.Day(cfg, DAY)
    day.wave(now, cfg.out, due)
    return day


def test_a_wave_seals_its_games_and_leaves_only_small_files(cfg, real_wave):
    day = _wave(cfg, {A})
    assert day.sealed() == {A} and set(day.waves()) == {A}
    [room] = day.home.glob("wave-*")
    assert {p.name for p in room.iterdir()} == {"minutes.parquet", "tipoff.pkl", "upstream.json"}


def test_a_game_without_a_jalen_forecast_does_not_hold_up_the_others(cfg, games, real_wave):
    games[B] = live.admission.Game(B, DAY, TIP, "3", "4")
    real_wave[B] = None
    real = live.read_live_slate
    try:
        live.read_live_slate = lambda f: ({A, B}, {A: TIP.isoformat(), B: TIP.isoformat()})
        day = _wave(cfg, {A, B})
    finally:
        live.read_live_slate = real
    assert day.sealed() == {A} and B in _problems(cfg)[0]


def test_a_wave_that_fails_after_the_build_leaves_no_bundle(cfg, real_wave, monkeypatch):
    def broken(*args, **rest):
        raise RuntimeError("replay")

    monkeypatch.setattr(live, "run_full_replay", broken)
    with pytest.raises(RuntimeError):
        _wave(cfg, {A})
    assert not list(cfg.out.glob("days/*/wave-*/bundle"))


def test_a_receipt_that_was_not_published_is_tried_on_every_run(cfg, ran, monkeypatch):
    cfg = replace(cfg, sign=True)
    folder = cfg.out / "staging/t0" / str(DAY)
    folder.mkdir(parents=True)
    (folder / "x.tsr").write_text("signed")
    tries: list[str] = []

    def keep(staging, store, kind, every):
        tries.append(kind)
        if len(tries) == 1:
            raise OSError("disk")
        store.mkdir(parents=True)
        (store / "x.tsr").write_text("signed")
        return {"x": "kept", "y": "not kept: incomplete"}

    monkeypatch.setattr(live.admission, "keep", keep)
    _pass(cfg, _at(600))
    for minutes in (500, 495, 490):
        live.tick(cfg, lambda m=minutes: _at(m))
    assert tries == ["t0", "t0"]
    assert "receipts wait in staging" in _problems(cfg)[0]
    assert _problems(cfg)[1] == "y: not kept: incomplete"
    assert ran.count("morning") == 1  # the first failure did not stop the day


def test_slate_rows_carry_the_totals_control_only_when_it_exists():
    row = {"game_date": pd.Timestamp(DAY), "home_team_id": 1, "away_team_id": 2}
    row |= dict.fromkeys(
        ("h2_margin", "h2_win_prob", "h2_total", "apex_total", "v1_margin", "v1_prob"), 0.5
    )
    row |= {"apex_ens_v1_margin": 0.5, "apex_ens_v1_prob": float("nan")}
    table = pd.DataFrame([row | {"game_id_str": A}, row | {"game_id_str": B}])
    tips = {A: TIP.isoformat(), B: TIP.isoformat()}
    first, second = live.slate_rows(table, tips, str(DAY), {A: 220.0})
    assert first[live.TOTALS] == 220.0 and live.TOTALS not in second
    assert first["jalen_v1_margin"] == 0.5 and first["apex_ens_v1_prob"] is None
    with pytest.raises(ValueError, match="no tip_utc"):
        live.slate_rows(table, {A: tips[A]}, str(DAY), {})


def test_the_newest_jalen_forecast_is_paired(tmp_path):
    for i, (made, margin) in enumerate((("2026-12-30T23:50", 2), ("2026-12-30T23:40", 1))):
        said = {"game_id": A, "made_utc": made, "tipoff": {"margin": margin, "probability": 0.5}}
        (tmp_path / f"{i}.json").write_text(json.dumps(said))
    assert live.jalen_t0(tmp_path) == {A: (2.0, 0.5)}


def test_old_bundles_go_and_receipts_stay(cfg):
    for day in ("2026-12-20", "2026-12-29"):
        for name in ("base-1", "games-1", "wave-1"):
            (cfg.out / "days" / day / name).mkdir(parents=True)
        (cfg.out / "days" / day / "wave-1/tipoff.pkl").touch()
    live.tidy(cfg, DAY)
    left = {str(p.relative_to(cfg.out / "days")) for p in cfg.out.glob("days/*/*")}
    assert left == {
        "2026-12-20/wave-1", "2026-12-29/base-1", "2026-12-29/games-1", "2026-12-29/wave-1",
    }  # fmt: skip
    assert len(list(cfg.out.glob("days/*/wave-1/tipoff.pkl"))) == 1


@pytest.fixture
def lineups(cfg, monkeypatch):
    """Two waves: the first was made for A, the second for B. Both hold frames of both games."""
    day = live.Day(cfg, DAY)
    cfg.lineups.mkdir()
    (cfg.lineups / f"{DAY}.json").write_text("{}")
    frames = {A: SimpleNamespace(tip_utc=TIP), B: SimpleNamespace(tip_utc=TIP)}
    for n, game in ((1, A), (2, B)):
        (day.home / f"wave-{n}").mkdir(parents=True)
        ready = {"games": [game], "frames": frames, "state": n, "fives": 0, "lookup": {}}
        (day.home / f"wave-{n}/tipoff.pkl").write_bytes(live.pickle.dumps(ready))
    sent = SimpleNamespace(games={A: {"1": [1]}}, inactive={}, observed=_at(21))
    monkeypatch.setattr(live.Lineups, "read", lambda path: sent)
    calls: list[tuple[int, list[str]]] = []

    def rescore(*, frames, state, **rest):
        calls.append((state, sorted(frames)))
        return [SimpleNamespace(game_id=g) for g in frames], {}

    monkeypatch.setattr(live, "rescore_live_lineups_file", rescore)
    return day, sent, calls


def test_tipoff_is_made_again_only_when_something_changed(lineups):
    day, sent, calls = lineups
    day.tipoff(_at(20))
    day.tipoff(_at(15))
    assert calls == [(1, [A])]
    sent.inactive = {A: {"1": [7]}}
    day.tipoff(_at(10))
    day.tipoff(_at(-1))
    assert calls == [(1, [A]), (1, [A])]


def test_tipoff_uses_the_wave_made_for_the_game_and_fresh_lineups(lineups):
    day, sent, calls = lineups
    sent.games[B] = {"3": [3]}
    day.tipoff(_at(0.5))  # observed 20.5 minutes ago
    assert calls == []
    day.tipoff(_at(5))
    assert sorted(calls) == [(1, [A]), (2, [B])]
    done = json.loads((day.home / "tipoff-done.json").read_text())
    assert done[B]["wave"] == "wave-2"
    live.shutil.rmtree(day.home / "wave-2")  # B's own wave failed
    sent.inactive = {B: {"3": [9]}}
    day.tipoff(_at(4))
    assert len(calls) == 2


def test_a_tipoff_that_could_not_be_signed_is_reported(cfg, lineups, monkeypatch):
    day, _, _ = lineups
    monkeypatch.setattr(
        live, "rescore_live_lineups_file", lambda **k: ([], {A: "invalid: no signature"})
    )
    day.tipoff(_at(10))
    assert _problems(cfg) == [f"{A} at T-0: invalid: no signature"]


def test_the_saved_wave_can_still_learn_and_forgets_as_before(cfg, real_wave):
    day = _wave(cfg, {A})
    [(_, ready)] = day.waves().values()
    saved, fresh = ready["fives"], _learned()
    assert saved == fresh
    for fives in (saved, fresh):
        for _ in range(LAST + 5):  # an old and a new player; only the last games count
            fives.learn("1", [1, 9], [1, 2, 3, 4, 9], [1, 9])
    assert saved == fresh and len(saved.history["1", 9]) == LAST


def test_a_real_wave_leads_to_a_real_tipoff_receipt(cfg, real_wave, monkeypatch):
    """From the saved file to the receipt nothing is replaced but the clock and the forecasts."""
    day = _wave(cfg, {A})
    cfg.lineups.mkdir()
    sent = {
        "observed_utc": _at(20).isoformat(),
        "source": "invented",
        "games": {A: {"1": [12, 13, 14, 15, 16], "2": [21, 22, 23, 24, 25]}},
        "inactive": {A: {"1": [11], "2": []}},
    }
    (cfg.lineups / f"{DAY}.json").write_text(json.dumps(sent))
    rescore = live.rescore_live_lineups_file
    monkeypatch.setattr(
        live, "rescore_live_lineups_file", lambda **k: rescore(**k, now_utc=_at(15))
    )
    day.tipoff(_at(15))
    assert day.waves()[A][0] == json.loads((day.home / "tipoff-done.json").read_text())[A]["wave"]
    [receipt] = (cfg.out / "staging/t0" / str(DAY)).glob("*.json")
    said = json.loads(receipt.read_text())
    assert said["t0"]["h2_margin"] < said["t30"]["h2_margin"] - 1  # their best player is out


def test_a_receipt_is_published_even_if_the_saved_state_fails(cfg, real_wave, monkeypatch):
    published = []
    monkeypatch.setattr(live.Day, "publish", lambda self: published.append(self.sealed()))
    monkeypatch.setattr(live, "load_day_player_lookup", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        _wave(cfg, {A})
    assert published == [{A}]
