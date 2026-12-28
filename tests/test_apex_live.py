"""The timer that seals APEX: what is due, from which inputs, and what a failure leaves behind."""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from bil.models.apex_upstream import live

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
def ran(cfg: live.Config, monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """What a tick did, with the slow parts replaced."""
    out: list[object] = []

    def morning(self: live.Day, now: live.Pass) -> Path:
        out.append("morning")
        base = self.home / f"base-{len(out)}"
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


def test_each_wave_seals_only_its_own_games(cfg, ran):
    live.tick(cfg, lambda: _at(600))
    assert ran == []  # no pass yet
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
    live.tick(cfg, lambda: _at(25))  # too late for A, too early for B
    assert ran == ["tipoff"]
    _pass(cfg, _at(-68))
    live.tick(cfg, lambda: _at(-80))
    assert ran[1] == {B}


def test_a_sealed_game_is_not_due_again(cfg, ran):
    _pass(cfg, _at(50))
    folder = cfg.out / "staging/t30" / str(DAY)
    folder.mkdir(parents=True)
    (folder / "t30-slate-x.json").write_text(json.dumps({"games": [{"game_id": A}]}))
    live.tick(cfg, lambda: _at(40))
    assert ran == ["morning", "tipoff"]


def test_a_wave_waits_for_a_fresh_pass_but_not_forever():
    tips = {A: TIP.isoformat()}
    old = _at(75)
    assert live.due_games(tips, set(), _at(44), old) == set()
    assert live.due_games(tips, set(), _at(35), old) == {A}
    assert live.due_games(tips, set(), _at(44), _at(52)) == {A}
    assert live.due_games(tips, set(), _at(25.5), _at(52)) == set()


def test_an_unfinished_pass_is_not_read(cfg):
    whole = _pass(cfg, _at(82))
    _pass(cfg, _at(52), done=False)
    found = live.newest_pass(cfg.live, DAY)
    assert found is not None and found.folder == whole and found.started == _at(82)


def test_a_late_result_is_rated_again_when_there_is_time(cfg, ran, monkeypatch):
    _pass(cfg, _at(610))
    live.tick(cfg, lambda: _at(600))
    monkeypatch.setattr(live, "games_known", lambda folder: "one more")
    live.tick(cfg, lambda: _at(70))
    assert ran.count("morning") == 1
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
    live.tidy(cfg, DAY)
    left = {str(p.relative_to(cfg.out / "days")) for p in cfg.out.glob("days/*/*")}
    assert left == {
        "2026-12-20/wave-1", "2026-12-29/base-1", "2026-12-29/games-1", "2026-12-29/wave-1",
    }  # fmt: skip


def test_tipoff_is_made_again_only_when_something_changed(cfg, monkeypatch):
    day = live.Day(cfg, DAY)
    day.home.mkdir(parents=True)
    cfg.lineups.mkdir()
    (cfg.lineups / f"{DAY}.json").write_text("{}")
    (day.home / "tipoff.pkl").write_bytes(
        live.pickle.dumps(
            {"wave": "1", "state": 0, "fives": 0, "lookup": {},
             "frames": {A: SimpleNamespace(tip_utc=TIP), B: SimpleNamespace(tip_utc=TIP)}}
        )
    )  # fmt: skip
    sent = SimpleNamespace(games={A: {"1": [1]}}, inactive={})
    monkeypatch.setattr(live.Lineups, "read", lambda path: sent)
    calls: list[list[str]] = []

    def rescore(*, frames, **rest):
        calls.append(sorted(frames))
        return [SimpleNamespace(game_id=g) for g in frames], {}

    monkeypatch.setattr(live, "rescore_live_lineups_file", rescore)
    day.tipoff(_at(20))
    day.tipoff(_at(15))
    assert calls == [[A]]
    sent.inactive = {A: {"1": [7]}}
    day.tipoff(_at(10))
    day.tipoff(_at(-1))
    assert calls == [[A], [A]]
