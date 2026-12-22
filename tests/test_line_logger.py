from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime
from http.client import IncompleteRead
from pathlib import Path
from urllib.error import HTTPError, URLError

import pytest

from bil.data import line_logger as ll

ROOT = Path(__file__).resolve().parents[1]
BOOK = "BookA"
DAY = date(2027, 2, 10)
TIP = datetime(2027, 2, 11, 0, 10, tzinfo=UTC)  # 19:10 ET
STAMP = datetime(2027, 2, 10, 1, 50, tzinfo=UTC)  # 20:50 ET the evening before


def et(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 2, day, hour, minute, tzinfo=ll.EASTERN).astimezone(UTC)


def odds(line="-3.5", away="+3.5", spread=-3.5, price="-110", book=BOOK):
    return {
        "provider": {"name": book},
        "spread": spread,
        "pointSpread": {
            "home": {"open": {"line": "-99"}, "close": {"line": line, "odds": price}},
            "away": {"open": {"line": "+99"}, "close": {"line": away, "odds": price}},
        },
    }


def event(id="1", home="10", away="20", tip=TIP, state="pre", quotes=(), season=2, name="S"):
    return {
        "id": id,
        "date": tip.strftime("%Y-%m-%dT%H:%MZ"),
        "season": {"type": season},
        "competitions": [
            {
                "status": {"type": {"state": state, "name": name}},
                "competitors": [{"team": {"id": home}}, {"team": {"id": away}}],
                "odds": list(quotes),
            }
        ],
    }


def body(*events):
    return json.dumps({"events": list(events)}).encode()


def snap(at, *events, day=DAY, date_header=None, age=None, ok=True):
    return ll.Snapshot(
        poll_id=at.isoformat(),
        day=day,
        requested_at=at,
        received_at=at + timedelta(seconds=1) if ok else None,
        server_date=(date_header or at + timedelta(seconds=1)) if ok else None,
        age_seconds=age,
        listings=ll.read_listings(body(*events), day, BOOK) if ok else None,
    )


def lined(**kwargs):
    return event(quotes=[odds(**kwargs)])


def pick(snapshots, stamp=STAMP, tip=TIP):
    return ll.select_lines(snapshots, "1", DAY, stamped_at=stamp, actual_tip=tip)


# --- Quotes ---


@pytest.mark.parametrize(
    ("quotes", "state", "spread"),
    [
        ([odds()], "line", -3.5),
        ([odds("+2", "-2", 2)], "line", 2.0),
        ([odds("PK", "PK", 0)], "line", 0.0),
        ([odds(price=None)], "line", -3.5),
        ([], "none", None),
        ([None], "none", None),
        ([odds(book="BookB")], "none", None),
        ([{"provider": {"name": BOOK}}], "none", None),
        ([odds("OFF", "OFF")], "off", None),
        ([odds(price="OFF")], "off", None),
        ([odds("-3.5", "+4")], "unreadable", None),
        ([odds(spread=3.5)], "unreadable", None),
        ([odds("nan", "nan")], "unreadable", None),
        ([odds(spread="odd")], "unreadable", None),
        ([odds(), odds()], "unreadable", None),
        (["odd"], "unreadable", None),
    ],
)
def test_quote_states(quotes, state, spread):
    quote = ll.read_listings(body(event(quotes=quotes)), DAY, BOOK)["1"].quote
    assert (quote.state, quote.home_spread) == (state, spread)


def test_a_started_game_has_no_pregame_line():
    started = event(state="in", quotes=[odds()])
    assert ll.read_listings(body(started), DAY, BOOK)["1"].quote.state == "none"


def test_listing_uses_the_eastern_date():
    late = event(tip=datetime(2027, 2, 11, 6, tzinfo=UTC))  # 01:00 ET on the 11th
    assert ll.read_listings(body(late), DAY, BOOK) == {}


# --- Line rules ---


def test_first_paired_and_closing_lines():
    lines = pick(
        [
            snap(et(9, 9), event()),
            snap(et(9, 9, 10), lined()),
            snap(et(9, 20, 40), lined()),
            snap(et(9, 21), lined(line="-4", away="+4", spread=-4)),
            snap(et(10, 18, 58), lined()),
            snap(et(10, 19, 8), lined(line="-5", away="+5", spread=-5)),
            snap(et(10, 19, 18), lined()),
        ]
    )
    assert lines.first.received_at == et(9, 9, 10) + timedelta(seconds=1)
    assert lines.first_is_opening
    assert lines.paired.quote.home_spread == -4
    assert lines.closing.quote.home_spread == -5
    assert lines.complete


def test_first_line_after_the_stamp_is_also_the_paired_line():
    lines = pick([snap(et(9, 23), event()), snap(et(9, 23, 10), lined())])
    assert lines.first_is_opening and lines.first == lines.paired


@pytest.mark.parametrize(
    "before",
    [
        [],
        [snap(et(9, 9), ok=False)],
        [snap(et(9, 9), event(), age=600)],
        [snap(et(9, 9))],
        [snap(et(9, 8, 40), event())],
        [snap(et(9, 9), lined(price="OFF"))],
        [snap(et(9, 9), lined(spread=1))],
    ],
    ids=["no poll", "failed", "stale", "game not listed", "skipped poll", "off", "unreadable"],
)
def test_opening_needs_a_witnessed_empty_poll(before):
    lines = pick([*before, snap(et(9, 9, 10), lined())])
    assert lines.first is not None and not lines.first_is_opening


def test_paired_line_must_be_requested_after_the_stamp():
    during = snap(STAMP - timedelta(seconds=1), lined(), date_header=STAMP + timedelta(seconds=1))
    at = snap(STAMP, lined())
    assert pick([during, at]).paired is None
    assert pick([during, at, snap(STAMP + timedelta(seconds=1), lined())]).paired is not None


def test_paired_line_must_arrive_by_ten():
    assert pick([snap(et(10, 9, 59), lined())]).paired is not None
    assert pick([snap(et(10, 10), lined())]).paired is None


@pytest.mark.parametrize("stamp", [None, et(9, 21) + timedelta(seconds=1)])
def test_no_pair_without_a_timely_stamp(stamp):
    lines = pick([snap(et(9, 22), lined()), snap(et(10, 19), lined())], stamp=stamp)
    assert lines.first is not None and lines.paired is None and lines.closing is None


def test_invalid_replies_fall_through_to_the_next_poll():
    good = snap(et(9, 23), lined())
    bad = [
        snap(et(9, 22), ok=False),
        snap(et(9, 22, 10), lined(), age=120),
        snap(et(9, 22, 20), lined(), date_header=et(9, 22, 17)),
        snap(et(9, 22, 30), lined(price="OFF")),
    ]
    assert pick([*bad, good]).paired.poll_id == good.poll_id


def test_undated_reply_is_not_a_line():
    undated = ll.Snapshot("p", DAY, et(9, 22), et(9, 22), None, None, {})
    assert not undated.on_time()


def test_the_last_reply_before_tip_decides_the_closing_line():
    paired = snap(et(9, 22), lined())
    near = snap(et(10, 18, 58), lined())
    after = snap(et(10, 19, 10), lined())
    assert pick([paired, near, after]).closing.poll_id == near.poll_id
    assert pick([paired, near], tip=None).closing is None
    no_reply = snap(et(10, 19, 8), ok=False)
    assert pick([paired, near, no_reply, after]).closing.poll_id == near.poll_id
    for last in (
        snap(et(10, 19, 8), lined(price="OFF")),
        snap(et(10, 19, 8), event()),
        snap(et(10, 19, 8), lined(), age=600),
    ):
        assert pick([paired, near, last, after]).closing is None


def test_exact_limits_are_allowed():
    second = timedelta(seconds=1)  # snap() receives one second after the request
    paired = snap(et(10, 10) - second, lined())
    closing = snap(TIP - timedelta(minutes=15) - second, lined())
    assert pick([paired, closing]).complete
    assert pick([paired, snap(TIP - timedelta(minutes=15) - 2 * second, lined())]).closing is None
    at = et(9, 22)
    limit = at + second + timedelta(minutes=2)
    assert snap(at, lined(), date_header=limit).on_time()
    assert not snap(at, lined(), date_header=limit + second).on_time()


@pytest.mark.parametrize(
    ("day", "stamp_by", "pair_by"),
    [
        (date(2027, 3, 14), (3, 14, 2), (3, 14, 14)),  # clocks go forward overnight
        (date(2027, 11, 7), (11, 7, 1), (11, 7, 15)),  # clocks go back overnight
    ],
)
def test_deadlines_follow_eastern_time_when_clocks_change(day, stamp_by, pair_by):
    stamp, deadline = (datetime(2027, *at, tzinfo=UTC) for at in (stamp_by, pair_by))
    game = event(tip=deadline + timedelta(hours=9), quotes=[odds()])

    def paired(received, stamped):
        snapshot = snap(received - timedelta(seconds=1), game, day=day)
        return ll.select_lines([snapshot], "1", day, stamped_at=stamped, actual_tip=None).paired

    assert paired(deadline, stamp) is not None
    assert paired(deadline + timedelta(seconds=1), stamp) is None
    assert paired(deadline, stamp + timedelta(seconds=1)) is None


@pytest.mark.parametrize("price", ["N/A", "--", ""])
def test_a_placeholder_is_not_a_price(price):
    quote = ll.read_listings(body(lined(price=price)), DAY, BOOK)["1"].quote
    assert (quote.state, quote.home_price) == ("line", None)


def test_paired_and_closing_must_be_different_polls():
    tip = et(10, 9, 5)
    only = snap(et(10, 9), lined())
    lines = pick([only], tip=tip)
    assert lines.paired is not None and lines.closing is None and not lines.complete


# --- Polling and storage ---


class Clock:
    def __init__(self, at):
        self.at = at

    def __call__(self):
        self.at += timedelta(milliseconds=1)
        return self.at


def server(clock, payload, status=200, **headers):
    def get(url):
        return ll.Reply(
            status, {"date": format_datetime(clock.at), "x-other": "1", **headers}, payload
        )

    return get


def test_poll_saves_three_dates_and_reads_back(tmp_path):
    clock = Clock(et(8, 12))
    record = ll.poll(
        tmp_path, start=DAY, end=DAY + timedelta(days=9), clock=clock, fetcher=server(clock, body())
    )
    assert [row["day"] for row in record] == ["2027-02-10"]
    clock.at = et(10, 12)
    record = ll.poll(
        tmp_path,
        start=DAY,
        end=DAY + timedelta(days=9),
        clock=clock,
        fetcher=server(clock, body(lined()), age="5"),
    )
    assert [row["day"][-2:] for row in record] == ["10", "11", "12"]
    assert set(record[0]["headers"]) == {"date", "age"}
    assert len(list((tmp_path / "objects").rglob("*.gz"))) == 2
    assert all(p.stat().st_mode & 0o222 == 0 for p in tmp_path.rglob("*.json*"))
    snapshot = ll.load_snapshots(tmp_path, BOOK)[DAY][-1]
    assert snapshot.on_time() and snapshot.quote("1").state == "line"


def test_nothing_is_sent_outside_the_dates(tmp_path):
    def refuse(url):
        raise AssertionError("no request expected")

    for at in (et(7, 23), et(11, 0)):
        assert ll.poll(tmp_path, start=DAY, end=DAY, clock=Clock(at), fetcher=refuse) is None


def test_failures_are_recorded_and_do_not_stop_the_other_dates(tmp_path):
    clock = Clock(et(10, 12))
    good = server(clock, body())

    def flaky(url):
        if url.endswith("0210"):
            raise URLError("down")
        return ll.Reply(503, {}, b"busy") if url.endswith("0211") else good(url)

    code = ll.main(
        ["poll", "--store", str(tmp_path), "--start", "2027-02-10", "--end", "2027-02-12"],
        fetcher=flaky,
        clock=clock,
    )
    assert code == 1
    by_day = ll.load_snapshots(tmp_path, BOOK)
    assert [s[0].on_time() for s in by_day.values()] == [False, False, True]


def test_malformed_reply_is_kept_but_not_used(tmp_path):
    clock = Clock(et(10, 12))
    ll.poll(tmp_path, start=DAY, end=DAY, clock=clock, fetcher=server(clock, b"<html>"))
    assert not ll.load_snapshots(tmp_path, BOOK)[DAY][0].on_time()


def test_overlapping_poll_is_skipped(tmp_path):
    with ll._only_one(tmp_path) as mine:
        assert mine
        clock = Clock(et(10, 12))
        assert (
            ll.poll(tmp_path, start=DAY, end=DAY, clock=clock, fetcher=server(clock, b"")) is None
        )


def test_damaged_files_are_refused_without_losing_the_poll(tmp_path):
    clock = Clock(et(10, 12))
    get = server(clock, body())
    ll.poll(tmp_path, start=DAY, end=DAY, clock=clock, fetcher=get)
    saved = next((tmp_path / "objects").rglob("*.gz"))
    with pytest.raises(FileExistsError):
        ll._write_once(saved, b"x")
    os.chmod(saved, 0o600)
    saved.write_bytes(b"x")
    rows = ll.poll(tmp_path, start=DAY, end=date(2027, 2, 12), clock=clock, fetcher=get)
    assert [row["error"] for row in rows] == ["save failed: LineLoggerError"] * 3
    assert len(list((tmp_path / "polls").rglob("*.reply.json"))) == 4
    with pytest.raises(ll.LineLoggerError):
        ll.load_snapshots(tmp_path, BOOK)


def test_a_poll_cut_off_mid_request_keeps_what_came_before(tmp_path):
    clock = Clock(et(10, 12))
    good = server(clock, body())

    def cut_off(url):
        if url.endswith("0211"):
            raise KeyboardInterrupt
        return good(url)

    with pytest.raises(KeyboardInterrupt):
        ll.poll(tmp_path, start=DAY, end=date(2027, 2, 12), clock=clock, fetcher=cut_off)
    first, second = ll.load_snapshots(tmp_path, BOOK).values()
    assert first[0].on_time()
    assert second[0].received_at is None and not second[0].on_time()


class Response:
    def __init__(self, *chunks, length=None):
        self.chunks = list(chunks)
        self.headers = {"Date": "x"} | ({"Content-Length": str(length)} if length else {})

    def read1(self, size):
        chunk = self.chunks.pop(0) if self.chunks else b""
        if isinstance(chunk, Exception):
            raise chunk
        return chunk


def test_a_broken_reply_keeps_its_status_headers_and_partial_body(monkeypatch):
    broken = ll._reply(503, Response(b"ab", IncompleteRead(b"c")))
    assert broken == ll.Reply(503, {"date": "x"}, b"abc", "IncompleteRead")
    assert ll._reply(200, Response(b"ab", length=5)).error == "IncompleteBody"
    assert ll._reply(200, Response(b"ab", length=2)).error is None
    monkeypatch.setattr(ll, "MAX_BODY_BYTES", 1)
    assert ll._reply(200, Response(b"ab")).error == "TooLarge"


def test_a_stalled_connection_keeps_what_arrived(monkeypatch):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
        monkeypatch.setattr(ll, "SCOREBOARD_URL", url)
        monkeypatch.setattr(ll, "TIMEOUT_SECONDS", 0.3)
        done = threading.Event()

        def serve():
            connection, _ = listener.accept()
            with connection:
                connection.recv(4096)
                connection.sendall(b"HTTP/1.1 503 Busy\r\nAge: 7\r\nContent-Length: 99\r\n\r\nabc")
                done.wait(10)

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            reply = ll.fetch(ll.scoreboard_url(DAY))
        finally:
            done.set()
            thread.join()
    assert (reply.status, reply.headers["age"], reply.body) == (503, "7", b"abc")
    assert reply.error == "TimeoutError"


def test_an_incomplete_reply_is_never_used(tmp_path):
    clock = Clock(et(10, 12))

    def get(url):
        return ll.Reply(200, {"date": format_datetime(clock.at)}, body(lined()), "IncompleteBody")

    ll.poll(tmp_path, start=DAY, end=DAY, clock=clock, fetcher=get)
    assert not ll.load_snapshots(tmp_path, BOOK)[DAY][0].on_time()


def test_fetch_is_limited_to_the_scoreboard_and_refuses_redirects(monkeypatch):
    with pytest.raises(ll.LineLoggerError):
        ll.fetch("https://example.com/scoreboard?dates=20270210")
    assert ll._NoRedirect().redirect_request(None, None, 302, "", {}, "https://e.com") is None

    class Opener:
        def open(self, request, timeout):
            raise HTTPError(request.full_url, 302, "moved", {"Date": "x"}, io.BytesIO(b"b"))

    monkeypatch.setattr(ll, "build_opener", lambda handler: Opener())
    assert ll.fetch(ll.scoreboard_url(DAY)) == ll.Reply(302, {"date": "x"}, b"b")


# --- Delivery counts ---


def history(*today, before=()):
    listed = [snap(et(9, 20), *before, day=date(2027, 2, 9))]
    return {date(2027, 2, 9): listed, DAY: [snap(et(9, 20), event()), *today]}


def counted(by_day, start=DAY, end=DAY, **kwargs):
    return ll.delivery_counts(by_day, start=start, end=end, **kwargs)


def full_day():
    return [
        snap(et(9, 21, 3), lined()),
        snap(et(10, 19, 3), lined(line="-9", away="+9", spread=-9)),
    ]


def test_counts_a_complete_game():
    counts = counted(history(*full_day()), now=et(11, 0), tips={"1": TIP}, rehearsal=True)
    for name in ("games", "first_line", "paired_line", "closing_line", "both_lines"):
        assert counts[name] == 1
    assert counts["both_lines_priced"] == 1
    assert counts["closing_from_listed_start"] == 0
    assert counts["first_line_hours_before_game_date"] == {"2": 1}


def test_a_game_on_the_day_before_removes_the_team():
    yesterday = event(id="0", home="20", away="30", tip=et(9, 19), state="post")
    assert counted(history(*full_day(), before=[yesterday]), now=et(11, 0))["games"] == 0


def test_a_called_off_game_leaves_but_a_dropped_one_counts_as_a_miss():
    off = snap(et(10, 12), event(state="post", name="STATUS_POSTPONED"))
    counts = counted(history(off), now=et(11, 0))
    assert (counts["games"], counts["games_called_off"]) == (0, 1)
    counts = counted(history(snap(et(10, 12))), now=et(11, 0))
    assert (counts["games"], counts["both_lines"]) == (1, 0)
    assert counts["games_dropped_from_the_scoreboard"] == ["1"]


def test_a_game_moved_to_another_date_leaves_its_old_one():
    later = date(2027, 2, 12)
    by_day = history(snap(et(10, 12)))
    by_day[later] = [snap(et(10, 12), event(tip=TIP + timedelta(days=2)), day=later)]
    counts = counted(by_day, now=et(11, 0))
    assert (counts["games"], counts["games_moved"]) == (0, 1)
    assert counts["games_dropped_from_the_scoreboard"] == []


def test_dates_with_no_polls_are_reported():
    counts = counted(
        history(*full_day()), start=date(2027, 2, 9), end=date(2027, 2, 12), now=et(12, 0)
    )
    assert counts["dates_not_assessable"] == ["2027-02-09", "2027-02-11", "2027-02-12"]
    assert counts["games"] == 1


def test_a_date_without_an_evening_schedule_is_reported():
    by_day = history(*full_day())
    by_day[DAY] = full_day()
    counts = counted(by_day, now=et(11, 0))
    assert counts["dates_not_assessable"] == ["2027-02-10"]


def test_unplayed_games_wait():
    assert counted(history(*full_day()), now=et(10, 19, 5))["games"] == 0


def test_status_never_prints_a_line(tmp_path, capsys):
    clock = Clock(et(9, 20))
    for at, listing in (
        (et(9, 20), event()),
        (et(9, 21, 3), lined(line="-47.5", away="+47.5", spread=-47.5, price="-7331")),
        (et(10, 19, 3), lined(line="-48.5", away="+48.5", spread=-48.5, price="-7332")),
    ):
        clock.at = at
        ll.poll(
            tmp_path,
            start=date(2027, 2, 9),
            end=DAY,
            clock=clock,
            fetcher=server(clock, body(listing)),
        )
    capsys.readouterr()
    clock.at = et(11, 0)
    window = ["--start", "2027-02-10", "--end", "2027-02-10"]
    command = ["status", "--store", str(tmp_path), "--book", BOOK, "--rehearsal", *window]
    assert ll.main(command, clock=clock) == 0
    out = capsys.readouterr().out
    assert json.loads(out)["both_lines"] == 1
    assert not any(text in out for text in ("47.5", "48.5", "733"))


# --- Installer (dry run only) ---


def install(tmp_path, *args, **extra_env):
    command = [
        "bash",
        str(ROOT / "scripts/install_line_logger_783_launchd.sh"),
        *("--python", sys.executable, "--render-dir", str(tmp_path / "render")),
        *("--support-dir", str(tmp_path / "support dir line-logger"), *args),
    ]
    env = {**os.environ, "HOME": str(tmp_path), **extra_env}
    return subprocess.run(command, capture_output=True, text=True, env=env)


def test_installer_dry_run_renders_and_installs_nothing(tmp_path):
    result = install(tmp_path, "--start", "2027-02-01", "--end", "2027-02-15")
    assert result.returncode == 0, result.stderr
    text = next((tmp_path / "render").iterdir()).read_text()
    assert "2027-02-15" in text and "support dir line-logger/store" in text
    assert [p.name for p in tmp_path.iterdir()] == ["render"]


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--start", "2027-02-02", "--end", "2027-02-01"],
        ["--start", "2027-02-01", "--end", "2027-02-02", "--store", str(ROOT / "data/line-logger")],
        ["--start", "2027-02-01", "--end", "2027-02-02", "--store", "relative"],
        ["--start", "2027-02-01", "--end", "2027-02-02", "--store", "/tmp/market783"],
    ],
)
def test_installer_refuses_bad_arguments(tmp_path, args):
    assert install(tmp_path, *args).returncode != 0
    assert not (tmp_path / "render").exists()


def test_install_runs_a_frozen_copy_and_refuses_to_repeat(tmp_path):
    """The whole install path, with a stand-in for launchctl so that nothing is loaded."""
    stub = tmp_path / "bin" / "launchctl"
    stub.parent.mkdir()
    stub.write_text(f'#!/bin/sh\necho "$1" >> "{tmp_path}/calls"\n')
    stub.chmod(0o755)
    args = ("--start", "2027-02-01", "--end", "2027-02-15", "--install")
    path = f"{stub.parent}:{os.environ['PATH']}"
    result = install(tmp_path, *args, PATH=path)
    assert result.returncode == 0, result.stderr
    support = tmp_path / "support dir line-logger"
    assert len((support / "runtime/REVISION").read_text().strip()) == 40
    python, logger = support / "venv/bin/python", support / "runtime/line_logger.py"
    command = [python, "-I", "-B", logger, "poll", "--store", support / "store"]
    dates = ["--start", "2020-01-01", "--end", "2020-01-02"]
    ran = subprocess.run([*command, *dates], capture_output=True, text=True)
    assert (ran.returncode, ran.stdout.split(",")[0]) == (0, "nothing due")
    again = install(tmp_path, *args, "--render-dir", str(tmp_path / "render2"), PATH=path)
    assert again.returncode == 73 and "already installed" in again.stderr
    agents = tmp_path / "Library/LaunchAgents"
    live = next(agents.iterdir()).read_text()
    other = ("--start", "2030-01-01", "--end", "2030-01-02", "--render-dir", str(agents))
    assert install(tmp_path, *other).returncode == 73
    assert next(agents.iterdir()).read_text() == live
    assert (tmp_path / "calls").read_text() == "bootstrap\n"
