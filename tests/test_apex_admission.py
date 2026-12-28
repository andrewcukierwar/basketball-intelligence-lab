"""Which receipts count, tested on what the real writers write. No network and no real signature."""

import hashlib
import json
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import duckdb
import pytest

from bil.evaluation import apex_admission as adm
from bil.models.apex import tipoff as apex_tipoff
from bil.models.apex.runner import seal_daily_slate
from bil.models.apex.tipoff import TipoffReceipt, write_tipoff_receipt

DAY = datetime(2024, 1, 10).date()
TIP = datetime(2024, 1, 11, 0, tzinfo=UTC)
LATE = TIP + timedelta(hours=2)
A, B = "0022300001", "0022300002"
GAMES = {
    A: adm.Game(A, DAY, TIP, "11", "22"),
    B: adm.Game(B, DAY, LATE, "33", "44"),
}
FIVES = {"11": [1, 2, 3, 4, 5], "22": [6, 7, 8, 9, 10]}


def minutes(n):
    return timedelta(minutes=n)


def signer(at):
    """A stand-in authority: its answer holds the digest and the time it signed."""

    def witness(folder, path):
        stem = path.stem
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (folder / f"{stem}.tsq").write_text(f"request {at.isoformat()}")
        (folder / f"{stem}.tsr").write_text(json.dumps([digest, at.isoformat()]))
        return at, "fake", None

    return witness


def verify(tsr, path):
    digest, at = json.loads(tsr.read_text())
    if digest != hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError("signed other bytes")
    return datetime.fromisoformat(at), "fake"


def seal(folder, at, *, margin=3.0, lead=60.0, games=(A, B), signed=None):
    rows = [
        dict(
            game_id=g, tip_utc=GAMES[g].tip.isoformat(), home_team_id=int(GAMES[g].home),
            away_team_id=int(GAMES[g].away), h2_margin=margin, h2_win_prob=0.6, h2_total=220.0,
            apex_total=221.0, jalen_v1_margin=2.0, jalen_v1_prob=0.55, apex_ens_v1_margin=2.5,
            apex_ens_v1_prob=0.57,
        )
        for g in games
    ]  # fmt: skip
    path, _ = seal_daily_slate(
        str(DAY), rows, folder, now_utc=at, max_lead_minutes=lead,
        sign_rfc3161=True, witness=signer(signed or at + timedelta(seconds=5)),
    )  # fmt: skip
    return path


def tipoff(folder, at, *, margin=4.0, signed=None):
    receipt = TipoffReceipt(
        game_id=A, tip_utc=TIP.isoformat(), observed_utc=(at - minutes(1)).isoformat(),
        made_utc=at.isoformat(), lineup_source="synthetic", lineup_sha256="a" * 64,
        t30_h2_margin=1, t0_h2_margin=margin, delta_h2_margin=1, t30_h2_win_prob=0.5,
        t0_h2_win_prob=0.6, t30_h2_total=210, t0_h2_total=211, t0_ens_v1_margin=None,
        t0_ens_v1_prob=None, t30_closure_err=0, t0_closure_err=0, t30_closure_err_total=0,
        t0_closure_err_total=0, fives=FIVES, inactive={}, minutes_l1_shift=4,
    )  # fmt: skip
    path, _ = write_tipoff_receipt(
        receipt, folder, sign_rfc3161=True, witness=signer(signed or at + timedelta(seconds=5))
    )
    return path


def jalen(folder, at, *, inactive=None, signed=None, old=False):
    fives, out = FIVES, inactive or {"11": [], "22": []}
    said = ["joint_context", "refresh-1", fives] + ([] if old else [out])
    mark = hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()[:12]
    row = dict(
        game_id=A, model="joint_context", tip_utc=TIP.isoformat(), made_utc=at.isoformat(),
        fives=fives, t30=dict(margin=1.0, probability=0.5), **{"pass": "refresh-1"},
        lineups=dict(observed_utc=(at - minutes(1)).isoformat(), source="s", sha256="a"),
        tipoff=dict(margin=1.5, probability=0.55),
    )  # fmt: skip
    if not old:
        row["inactive"] = out
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{A}-{at:%Y%m%dT%H%M%S%fZ}-{mark}.json"
    path.write_text(json.dumps(row))
    signer(signed or at + timedelta(seconds=5))(folder, path)
    return path


def report(folder, kind, games=GAMES):
    found = adm.read(folder, kind, GAMES, verify)
    return {r.game_id: r for r in adm.admit(found, games, kind)}


def test_t30_window_is_each_games_own(tmp_path):
    early = seal(tmp_path, TIP - minutes(50), lead=None, margin=1.0)  # both games in one slate
    seal(tmp_path, TIP - minutes(61), lead=None, signed=TIP - minutes(30))  # made too early
    rows = report(tmp_path / str(DAY), "t30")
    assert rows[A].receipt == early.stem and rows[A].forecast["h2_margin"] == 1.0
    assert rows[B].status == "verified, but outside its window" and rows[B].forecast is None
    late = seal(tmp_path, LATE - minutes(30), games=(B,), margin=2.0)
    assert report(tmp_path / str(DAY), "t30")[B].receipt == late.stem


@pytest.mark.parametrize(("lead", "counts"), [(61, 0), (60, 1), (25, 1), (24, 0)])
def test_t30_edges(tmp_path, lead, counts):
    at = TIP - minutes(lead)
    seal(tmp_path, at, lead=None, games=(A,), signed=at)
    assert (report(tmp_path / str(DAY), "t30")[A].status == "admitted") == bool(counts)


def test_the_last_one_counts_whatever_it_says(tmp_path):
    folder = tmp_path / str(DAY)
    for lead, margin in ((55, 9.0), (28, 1.0), (40, 5.0), (10, 7.0)):
        seal(tmp_path, TIP - minutes(lead), games=(A,), margin=margin)
    row = report(folder, "t30")[A]
    assert (row.forecast["h2_margin"], row.verified, row.candidates) == (1.0, 4, 4)
    for lead in (20, 8, 12):
        tipoff(tmp_path / "t0", TIP - minutes(lead), margin=float(lead))
    assert report(tmp_path / "t0", "t0")[A].forecast["h2_margin"] == 8.0


def test_equal_clocks_are_ambiguous_whatever_they_say(tmp_path):
    for margin in (0.0, 1.0, 2.0, 3.0):
        seal(tmp_path, TIP - minutes(40), games=(A,), margin=margin)
        row = report(tmp_path / str(DAY), "t30")[A]
        assert row.status == ("admitted" if not margin else "several receipts with the same clocks")
    late = seal(tmp_path, TIP - minutes(30), games=(A,), margin=9.0)
    assert report(tmp_path / str(DAY), "t30")[A].receipt == late.stem


def test_an_authority_may_sign_whole_seconds(tmp_path):
    made = TIP - minutes(9) + timedelta(microseconds=400_000)
    tipoff(tmp_path / "a", made, signed=TIP - minutes(9))
    assert report(tmp_path / "a", "t0")[A].status == "admitted"
    tipoff(tmp_path / "b", made, signed=TIP - minutes(9) - timedelta(seconds=1))
    assert report(tmp_path / "b", "t0")[A].status == "signed before it was made"


def test_a_damaged_slate_is_named_for_its_games(tmp_path):
    seal(tmp_path, TIP - minutes(40)).with_suffix(".tsr").unlink()
    assert "damaged slate" in report(tmp_path / str(DAY), "t30")[A].status


def test_missing_games_stay_in_the_count(tmp_path):
    rows = adm.admit([], GAMES, "t30")
    said = adm.summary(rows, [])
    assert (said["scheduled"], said["admitted"], said["coverage"]) == (2, 0, 0.0)
    assert said["days"][str(DAY)]["missing"] == {A: "no receipt", B: "no receipt"}
    assert adm.summary([], [])["coverage"] is None
    assert adm.read(tmp_path / "none", "t0", GAMES, verify) == []


@pytest.mark.parametrize("suffix", adm.SIDECARS)
def test_partial_sets_are_named(tmp_path, suffix):
    tipoff(tmp_path, TIP - minutes(9)).with_suffix(suffix).unlink()
    assert report(tmp_path, "t0")[A].status == "incomplete"


def test_changed_bytes_and_wrong_facts(tmp_path):
    path = tipoff(tmp_path, TIP - minutes(9))
    raw = path.read_bytes()
    path.write_bytes(raw + b" ")
    assert "name differs" in report(tmp_path, "t0")[A].status
    path.write_bytes(raw)
    moved = {A: replace(GAMES[A], tip=TIP + minutes(30))}
    [c] = adm.read(tmp_path, "t0", moved, verify)
    assert c.status == "another tip than the schedule"
    [c] = adm.read(tmp_path, "t0", {A: replace(GAMES[A], home="99")}, verify)
    assert c.status == "other teams than the schedule"
    assert adm.read(tmp_path, "t0", {}, verify)[0].status == "not on the schedule"


def test_signature_must_come_after_it_was_made_and_before_tip(tmp_path):
    jalen(tmp_path / "a", TIP - minutes(9), signed=TIP)
    assert report(tmp_path / "a", "jalen_t0")[A].status == "not before tip"
    jalen(tmp_path / "b", TIP - minutes(9), signed=TIP - minutes(10))
    assert report(tmp_path / "b", "jalen_t0")[A].status == "signed before it was made"


def test_jalen_names_before_and_after_the_inactive_list(tmp_path):
    old = jalen(tmp_path, TIP - minutes(20), old=True)
    assert report(tmp_path, "jalen_t0")[A].receipt == old.stem
    new = jalen(tmp_path, TIP - minutes(9), inactive={"11": [77], "22": []})
    row = report(tmp_path, "jalen_t0")[A]
    assert row.receipt == new.stem and row.forecast["t30_margin"] == 1.0
    doc = json.loads(new.read_text())
    doc["inactive"]["11"] = [78]
    new.write_text(json.dumps(doc))
    signer(TIP - minutes(8))(tmp_path, new)
    assert report(tmp_path, "jalen_t0")[A].receipt == old.stem


def put(staging, store, now):
    return adm.keep(staging, store, "t0", GAMES, verify, lambda: now)


def test_kept_sets_never_change(tmp_path):
    staging, store = tmp_path / "staging", tmp_path / "store"
    now = TIP - minutes(8)
    path = tipoff(staging, TIP - minutes(9))
    assert put(staging, store, now) == {path.stem: "kept"}
    before = {p.name: p.read_bytes() for p in store.iterdir()}
    assert sorted(before) == sorted(path.stem + s for s in adm.SIDECARS)
    # The pinned writer replaces its own finished set when the same forecast is signed again.
    tipoff(staging, TIP - minutes(9), signed=TIP - minutes(2))
    assert put(staging, store, now) == {path.stem: "already kept"}
    path.write_bytes(b"damaged")
    put(staging, store, now)
    assert {p.name: p.read_bytes() for p in store.iterdir()} == before


@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_interrupted_keep_is_completed(tmp_path, monkeypatch, fail_at):
    staging, store = tmp_path / "staging", tmp_path / "store"
    path = tipoff(staging, TIP - minutes(9))
    real, calls = os.link, []

    def link(a, b):
        calls.append(b)
        if len(calls) == fail_at:
            raise OSError("power cut")
        real(a, b)

    monkeypatch.setattr(adm.os, "link", link)
    with pytest.raises(OSError, match="power cut"):
        put(staging, store, TIP - minutes(8))
    assert report(store, "t0")[A].status in {"no receipt", "incomplete"}
    monkeypatch.setattr(adm.os, "link", real)
    # Signed again meanwhile: the request left behind may be older, the evidence is whole.
    tipoff(staging, TIP - minutes(9), signed=TIP - minutes(5))
    assert put(staging, store, TIP - minutes(4)) == {path.stem: "kept"}
    assert report(store, "t0")[A].status == "admitted"


@pytest.mark.parametrize("fail_at", [1, 2, 3])
def test_interrupted_writer_then_retry(tmp_path, monkeypatch, fail_at):
    """Every rename of the pinned writer (#1013): nothing partial is kept, and a retry repairs it."""
    staging, store = tmp_path / "staging", tmp_path / "store"
    real, calls = os.replace, []

    def rename(a, b):
        calls.append(b)
        if len(calls) == fail_at:
            raise OSError("power cut")
        real(a, b)

    monkeypatch.setattr(apex_tipoff.os, "replace", rename)
    with pytest.raises(OSError, match="power cut"):
        tipoff(staging, TIP - minutes(9))
    monkeypatch.setattr(apex_tipoff.os, "replace", real)
    assert "kept" not in put(staging, store, TIP - minutes(8)).values()
    assert report(store, "t0")[A].status == "no receipt"
    with pytest.raises(ValueError, match="after tip"):  # a retry that crosses tip adds nothing
        tipoff(staging, TIP - minutes(9), signed=TIP)
    assert "kept" not in put(staging, store, TIP - minutes(8)).values()
    path = tipoff(staging, TIP - minutes(9), signed=TIP - minutes(3))
    assert put(staging, store, TIP - minutes(2)) == {path.stem: "kept"}


def test_nothing_is_kept_late_or_over_other_contents(tmp_path):
    staging, store = tmp_path / "staging", tmp_path / "store"
    path = tipoff(staging, TIP - minutes(9))
    assert put(staging, store, TIP) == {path.stem: "not kept: a game it covers has begun"}
    assert not list(store.iterdir())
    (store / path.name).write_text("something else")
    assert "other contents" in put(staging, store, TIP - minutes(8))[path.stem]
    assert (store / path.name).read_text() == "something else"


def test_a_slate_is_kept_for_its_good_games(tmp_path):
    moved = {**GAMES, B: replace(GAMES[B], tip=LATE + minutes(30))}
    path = seal(tmp_path, TIP - minutes(40), lead=None)
    store, staging = tmp_path / "store", tmp_path / str(DAY)
    now = TIP - minutes(39)
    assert adm.keep(staging, store, "t30", moved, verify, lambda: now) == {path.stem: "kept"}
    rows = {r.game_id: r for r in adm.admit(adm.read(store, "t30", moved, verify), moved, "t30")}
    assert rows[A].status == "admitted" and rows[B].status == "another tip than the schedule"


def test_a_damaged_store_is_not_called_kept(tmp_path):
    staging, store = tmp_path / "staging", tmp_path / "store"
    path = tipoff(staging, TIP - minutes(9))
    put(staging, store, TIP - minutes(8))
    (store / f"{path.stem}.tsr").write_bytes(b"")
    assert put(staging, store, TIP - minutes(7)) == {path.stem: "damaged in the store"}


def test_tip_can_pass_while_linking(tmp_path):
    staging, store = tmp_path / "staging", tmp_path / "store"
    path = tipoff(staging, TIP - minutes(9))
    times = iter([TIP - minutes(1), TIP - minutes(1), TIP])
    said = adm.keep(staging, store, "t0", GAMES, verify, lambda: next(times))
    assert "has begun" in said[path.stem]
    assert report(store, "t0")[A].status == "incomplete"


def pin(folder):
    folder.mkdir()
    file = folder / "schedule.parquet"
    duckdb.sql(
        f"""COPY (SELECT '{A}' AS game_id, DATE '2024-01-10' AS game_date,
        TIMESTAMPTZ '{TIP.isoformat()}' AS start_time, '11' AS home_team_id, '22' AS away_team_id)
        TO '{file}' (FORMAT parquet)"""
    )
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    (folder / "pin.json").write_text(json.dumps({"files": {"schedule.parquet": digest}}))
    return folder


def test_schedule_and_command(tmp_path, capsys):
    folder = pin(tmp_path / "pin")
    assert adm.pinned_schedule(folder) == {A: GAMES[A]}
    (tmp_path / "store").mkdir()
    args = ["t0", str(tmp_path / "store"), "--schedule", str(folder), "--day", str(DAY), "--rows"]
    assert adm.main(args) == 1
    said = json.loads(capsys.readouterr().out)
    assert said["rows"][0]["status"] == "no receipt" and said["rule_adopted"] is False
    (folder / "schedule.parquet").write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs from its pin"):
        adm.pinned_schedule(folder)
