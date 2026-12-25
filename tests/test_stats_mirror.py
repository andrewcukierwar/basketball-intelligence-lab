"""Tests of the pinned NBA Stats mirror tables (#936)."""

from __future__ import annotations

import pytest

from bil.data.stats_mirror import _minutes_ms


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("34:15", 2_055_000),
        ("0:07.5", 7_500),
        ("21", 1_260_000),
        ("", 0),
        (None, 0),
        ("0-45", None),
    ],
)
def test_minutes(text: str | None, expected: int | None) -> None:
    assert _minutes_ms(text) == expected
