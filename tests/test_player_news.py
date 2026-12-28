"""What was known at a cutoff, on invented bulletins."""

from datetime import UTC, datetime, timedelta

import pytest

from bil.data.player_news import Bulletin, Entry, changes, known, withdraw

TIP = datetime(2026, 12, 28, 0, tzinfo=UTC)


def at(minutes: float) -> datetime:
    return TIP - timedelta(minutes=minutes)


def says(state="listed", *, before=60, saved=None, source="NBA", rank="official", kind="status",
         entries=(Entry("A", 1, "out"),)):  # fmt: skip
    """``saved=None`` means one minute after it was published."""
    return Bulletin("g", 7, kind, state, source, rank, at(before),
                    at(before - 1) if saved is None else saved or None,
                    entries if state == "listed" else ())  # fmt: skip


def ask(news, minutes=0.0, kind="status", **more):
    return known(news, "g", 7, kind, at(minutes), **more)


def test_nothing_said_pending_and_nobody_out_are_three_answers():
    assert ask([]).state == "missing"
    assert ask([says("pending")]).state == "pending"
    assert ask([says("empty")]).state == "empty"
    assert ask([says()], kind="inactive").state == "missing"  # another kind of news says nothing
    assert known([says()], "g", 8, "status", TIP).state == "missing"


def test_only_what_was_saved_before_the_cutoff_counts():
    late = says(before=40, saved=at(20))
    assert ask([late], 30).state == "missing"
    assert ask([late], 20).state == "missing"  # not at the very moment either
    assert ask([late], 19).state == "listed"
    never = says(saved=False)
    assert ask([never]).state == "missing"
    old = ask([never], proof="published")
    assert (old.state, old.proof) == ("listed", "published")


def test_a_later_bulletin_replaces_the_whole_earlier_one():
    first = says(before=90, entries=(Entry("A", 1, "out"), Entry("B", 2, "questionable")))
    second = says(before=30, entries=(Entry("B", 2, "available"),))
    assert [e.player_id for e in ask([second, first]).entries] == [2]
    assert changes(ask([first]), ask([first, second])) == {
        "1": ("out", "-"),
        "2": ("questionable", "available"),
    }
    # An older report that arrives late does not undo a newer one.
    assert ask([second, says(before=90, saved=at(5))]).entries == second.entries


def test_a_withdrawn_bulletin_does_not_bring_back_the_one_before():
    news = [says(before=90), says(before=60)]
    news.append(withdraw(news[1], at(20), at(19)))
    assert ask(news, 30).state == "listed"
    found = ask(news)
    assert found.state == "withdrawn" and found.entries == ()


def test_sources_that_disagree():
    official = says(before=60)
    rumour = says(before=5, source="B", rank="reporter", entries=(Entry("A", 1, "available"),))
    found = ask([rumour, official])
    assert found.bulletin == official and found.others == (rumour,)
    agrees = says(before=5, source="B", rank="reporter")
    assert ask([agrees, official]).others == ()
    clash = says(before=60, source="C", entries=(Entry("A", 1, "doubtful"),))
    for news in ([official, clash], [clash, official]):
        assert ask(news).state == "conflict" and ask(news).entries == ()
    assert ask([official, says(before=60, source="C")]).state == "listed"  # the same words


def test_one_source_cannot_take_back_the_word_of_another():
    official = says(before=60)
    other = says(before=50, source="C", entries=(Entry("A", 1, "available"),))
    gone = withdraw(other, at(30), at(29))
    found = ask([official, other, gone])
    assert found.bulletin == official and found.others == (gone,)
    rumour = says(before=70, source="B", rank="reporter")
    assert ask([rumour, says(), withdraw(says(), at(9), at(8))]).bulletin == rumour


def test_a_source_of_two_ranks_counts_as_two():
    rumour = says(before=5, rank="reporter", entries=(Entry("A", 1, "available"),))
    found = ask([says(), rumour])
    assert found.bulletin == says() and found.others == (rumour,)


def test_a_conflict_does_not_depend_on_who_was_saved_first():
    one = says(before=60, saved=at(58))
    two = says(before=60, saved=at(57), source="C", entries=(Entry("A", 1, "available"),))
    assert ask([one, two]).state == "conflict"
    assert ask([one, two], 57.5).bulletin == one  # the other was not saved yet


def test_only_lists_can_be_compared():
    for other in (ask([]), ask([says("pending")]), ask([withdraw(says(), at(9), at(8))])):
        with pytest.raises(ValueError, match="no list"):
            changes(ask([says()]), other)
    assert changes(ask([says()]), ask([says("empty")])) == {"1": ("out", "-")}


def test_a_name_that_fits_nobody_is_shown():
    assert ask([says(entries=(Entry("X", None, "out"),))]).unresolved == ("X",)


def test_a_cap_needs_a_stated_number():
    stated = Entry("A", 1, cap=24.0)
    said = says(kind="minutes", rank="team", entries=(stated,))
    assert ask([said], kind="minutes").entries[0].cap == 24
    for wrong in ({"rank": "inferred", "kind": "minutes"}, {"kind": "inactive"}):
        with pytest.raises(ValueError, match="cap"):
            says(entries=(stated,), **wrong)
    limited = says(kind="minutes", rank="inferred", entries=(Entry("A", 1, "limited"),))
    assert ask([limited], kind="minutes").entries[0].cap is None


@pytest.mark.parametrize(
    ("change", "match"),
    [
        ({"saved": at(61)}, "before it was published"),
        ({"rank": "friend"}, "rank"),
        ({"entries": ()}, "listed with 0"),
        ({"entries": (Entry("A", 1, "out"), Entry("B", 1, "out"))}, "twice"),
        ({"entries": (Entry("A", 1, "maybe"),)}, "status"),
        ({"kind": "fives"}, "five"),
    ],
)
def test_a_malformed_bulletin_is_refused(change, match):
    with pytest.raises(ValueError, match=match):
        says(**change)


def test_clocks_need_a_time_zone():
    with pytest.raises(ValueError, match="time zone"):
        known([], "g", 7, "status", TIP.replace(tzinfo=None))
    with pytest.raises(ValueError, match="clock"):
        Bulletin("g", 7, "status", "empty", "NBA", "official", None, None)
