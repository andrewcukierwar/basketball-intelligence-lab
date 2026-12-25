# Features and possession counts for the recovered seasons

**Evidence class: Original.** Issue #942. 2003-04, 2011-12, 2013-14 and 2017-18 now have the features
and shot counts that every other season since 2004-05 had. They come from the recovery builds of
[ADR-0124](../DECISIONS.md).

## What was built

| Output, under `data/processed/` | Contents |
| --- | --- |
| `<season>/issue-935-recovery-v1-rows` | RAPM rows, with the canonical settings |
| `features-v2-2` | One feature store of 23 seasons |
| `possession-counts-v1` | Shots and free throws per possession for the four seasons |

`docs/research/recovered-seasons-v1.json` pins the builds and rows. To repeat it:

```sh
uv run python -m bil.features.recovered features --output NEW --cutoff 2026-07-01
uv run python -m bil.features.recovered counts --panel PANEL --output NEW
```

## The recovered seasons improve the shot model

Each season's shot model learns from the three seasons before it. The old store had to skip the
missing seasons. `features-v2-2` builds the ten canonical seasons again whose three seasons change, and
links the other nine to the old store. In the ten rebuilt seasons every column is the same as before,
except those that hold the shot model's output.

| Season | Brier, old store | Brier, `features-v2-2` |
| --- | --- | --- |
| 2004-05 | no model | 0.23312 |
| 2005-06 | 0.23426 | 0.23412 |
| 2006-07 | 0.23350 | 0.23348 |
| 2012-13 | 0.22965 | 0.22930 |
| 2014-15 | 0.22782 | 0.22747 |
| 2015-16 | **0.22723** | 0.22733 |
| 2016-17 | **0.22816** | 0.22817 |
| 2018-19 | 0.23084 | **0.22757** |
| 2019-20 | 0.22719 | 0.22702 |
| 2020-21 | 0.23153 | 0.23110 |

Lower is better. Seven of the nine seasons that can be compared improve, and two get worse by 0.0001 or
less. The gain is largest in 2018-19 because the NBA measured shot locations differently from 2017-18.
Shots at the rim are recorded slightly farther out, so a model that never saw 2017-18 gives them 55.6%
instead of 63.0%. 2017-18 itself still has this error, because no earlier season can teach it.

## Four-factor counts

The rating panel numbers its possessions by the builds that it was made from, so the counts use those
builds. All 827,654 panel possessions of the four seasons have counts, and each possession's points
are possible from its shots and free throws. In 2016-17 the same method gives the existing
`xpm-possessions-v3` numbers for all but 134 of 215,884 possessions.

The website refuses counts that were not made from the panel's own build: another build of 2017-18
matches 204,283 of the 204,330 possessions, 7,211 of them with other counts.

The website's four-factor split starts in 2005-06, and had estimated 2011-12, 2013-14 and 2017-18 from
their points. With real counts, the
split for the night of 23 December changes little: every factor and side correlates at 0.994 or more
with the old one, and the largest change is about 0.5 points per 100.

## Limits

- 2003-04 has no earlier season, so its shots have no model value. Its play-by-play does not name the
  fouled player.
- Frozen models still read `features-v2-1-audited` and keep their results.
- **The rating panel has only 1,054 games of 2017-18. The recovery build has 1,305.** A later panel can
  use the rest, but that is a model change with its own protocol.
