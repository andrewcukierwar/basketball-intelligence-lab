# Dated coaching appointment ledger (#524)

The ledger now covers **56,283 of 56,684 historical regular-season and
playoff team-games (99.3%)** from 2004–05 through 2025–26. It also covers
683 of 684 such team-games in the pinned 2026–27 schedule through
December 8. The first pilot (PR #529) covered 10,316 of 56,684 (18.2%).
All coverage is **retrospective**. Every appointment was researched after
the fact from dated public reports, and none has a prospective capture
receipt.

## Evidence and coverage

The [appointment ledger](game-context-coach-appointments.json) contains
277 bounded, dated appointments for all 30 franchises, under unchanged
rules:

- Each record cites a report of the appointment and a report of its end.
- An ongoing appointment is instead cited to a late-November or
  early-December 2026 report that the coach still holds the job, with an
  explicit `coverage_bound`. A change after that report and before the
  December 8 pin would not be detected.
- A row is eligible only when the game date falls inside the half-open
  effective interval.
- The appointment must have been known before the game date.
- Intervals for each team must be disjoint.
- Tenure carries through an interim-to-permanent promotion of the same
  coach.
- Source-cited `excluded_dates` suppress the appointment on games the
  appointed coach did not coach.

The context manifest pins the exact ledger bytes. The validation audit joins
every team, coach name and numeric coach ID to a SHA-256-verified annual
SportsDataverse coaching file. Cited sources are dated news reports, such as
ESPN, AP, UPI and local newspapers, or archived copies of them. No citation
uses any `nba.com` domain or Sports Reference site, and Wikipedia served only
as a lead (**Documented**: a scan of all 781 cited URLs).

The 39 previously reviewed pilot records keep their dates and sources. The
only change to them is added `excluded_dates`, each with a fetched source:

- Kidd, 17 games during his 2015–16 hip-surgery recovery
- Finch, March 8, 2024
- Billups, December 26 and 28, 2024
- Spoelstra, two paternity absences

### How the records were produced

The records were researched by a swarm of independent agents, one per
franchise. A second agent per franchise then verified each franchise's file
adversarially, in a fresh context:

- re-fetched every new citation and checked its quote;
- re-derived each date, flag and identity;
- checked for missing coaches.

Verifiers rejected 16 of 30 first drafts, with 23 blocking findings:

- 11 documented absences missing, including playoff games coached by
  assistants;
- seven appointment dates whose cited source did not print the day;
- one wrong coach ID (Blatt);
- one wrong identity year;
- three interim coaches with no identity row.

All but the identity gaps were corrected with fetched sources before the
merge. A separate pass
examined 21 single games left uncovered by a change announced on the
game day:

- **Four boundaries move by one day, with evidence.** In two (Atlanta
  2023-02-26, Milwaukee 2024-01-26) the outgoing coach coached and the
  successor was announced afterwards. In two more (Cleveland 2018-11-05,
  Oklahoma City 2009-04-15) the same coach was promoted from interim to
  permanent, so he coached either way.
- **The other 17 stay null.** In those games the incoming coach coached after a
  same-day announcement, so the strict known-before-game-day rule applies.

Brooklyn's 2022-11-09 promotion of Vaughn was fixed the same way. That
promotion, and Keefe's post-game firing in Washington on 2026-11-28, came to
light during verification. One same-day game, Brooklyn 2022-11-01, was
not examined and stays null.

One date is bounded by evidence rather than the event. Gentry's Phoenix
promotion from interim to permanent was reported in May 2009, but no
fetchable permitted source printed the day. The boundary therefore uses the
earliest dated report found that names him the permanent coach, October 21,
2009. That is before Phoenix's first 2009–10 game, so no game is affected.

### What remains uncovered

| Cause | Team-games (2004–05 to Dec 8, 2026) |
| --- | ---: |
| Documented absences (`excluded_dates`) | 227 |
| Interim coaches with no same-team SportsDataverse identity row (Tomjanovich LAL 2004–05, Cooper DEN 2004–05, Corbin SAC 2014–15, Miller NYK 2019–20, Ollie BKN 2023–24) | 157 |
| Same-day announcements under the strict rule | 18 |

The coaching files are end-of-season staff snapshots. Coaches who left
mid-season can be missing entirely. One coach also appears under two IDs
(Ty/Tyrone Corbin), so cross-team identity matching was not adopted.
Absence coverage is the weakest part of the ledger. During the swarm, web
search was frequently rate-limited. Undocumented single-game absences
certainly remain, such as about 11 of Larry Brown's reported 17 missed
games in 2004–05. So `excluded_dates` is a lower bound.

The rebuilt ledger has 65,064 rows. Its ordered column names and types
are identical to the venue-only v3 release. A bidirectional multiset
comparison found zero differences outside the six coach columns. The
coaches option (`--coaches`) remains opt-in.

| Season | Team-games with an appointment | Eligible team-games |
| --- | ---: | ---: |
| 2004–05 | 2,551 | 2,628 |
| 2019–20 | 2,237 | 2,284 |
| 2021–22 | 2,578 | 2,634 |
| 2022–23 | 2,619 | 2,628 |
| 2023–24 | 2,591 | 2,624 |
| 2024–25 | 2,624 | 2,628 |
| 2025–26 | 2,627 | 2,630 |
| 2026–27 through December 8 | 683 | 684 |

The validation JSON records every season. 2021–22 is lowest among recent
seasons because of COVID health-and-safety absences.

## Exploratory pre-2023 replay

The replay specification is unchanged from the pilot:

- It uses only games with appointment evidence for both teams and observed
  pregame win percentages.
- Each test season trains on earlier seasons.
- The base model uses signed back-to-back and win-percentage differences.
- The added terms are tenure, interim status, the offseason-appointment flag,
  and the first 30 days of a midseason appointment.

Both models score the same 4,767 games across the four test seasons, with
whole-game bootstrap intervals. The pilot scored 407.

| Outcome | Change from base | Game-clustered 95% interval |
| --- | ---: | ---: |
| Margin RMSE (points) | +0.007 | [−0.023, +0.038] |
| Home-win log loss | +0.0012 | [−0.0007, +0.0031] |

With nearly twelve times the pilot's sample, both intervals still include zero,
and both point estimates are slightly worse than the base. The coaching
terms show no detectable pregame predictive value on these folds
(**Experimental**).

Pinned team-box metrics now support six ten-game windows on each side of a
midseason change. Pace is the box-score pace field, and 3PA share is 3PA as a
percentage of FGA. These comparisons are descriptive and can reflect roster,
schedule and era changes.

| Change | Pace difference [95% CI] | 3PA share difference [95% CI] |
| --- | --- | --- |
| Hoiberg to Boylen, CHI, Dec 2018 | −6.15 [−10.05, −1.90] | −4.77 [−9.06, −0.20] |
| Thibodeau to Saunders, MIN, Jan 2019 | +2.07 [−0.42, +4.59] | +2.71 [−2.16, +7.93] |
| Beilein to Bickerstaff, CLE, Feb 2020 | −2.20 [−4.72, +0.74] | +0.54 [−4.83, +5.61] |
| Atkinson to Vaughn, BKN, Mar 2020 | +3.00 [−0.26, +6.09] | +0.16 [−5.85, +5.99] |
| Saunders to Finch, MIN, Feb 2021 | +4.84 [+1.56, +8.25] | −1.43 [−6.25, +4.01] |
| Walton to Gentry, SAC, Nov 2021 | +1.22 [−2.40, +4.50] | −1.01 [−5.40, +3.20] |

Two of six windows show a pace change whose interval excludes zero, in
opposite directions. This is consistent with coach-specific style rather
than a uniform coaching-change effect. Six windows cannot separate that
from roster or schedule change.

Day-of evidence under an approved timestamp contract, prospective
appointment receipts and identity sources for the missing interim coaches
are still needed for full game-night assignment.

## Reproduction

Save the SportsDataverse GitHub API release inventory for
`nba_stats_coaches` locally. The backfill checks the publisher's digest
and size before accepting each Parquet. Keep raw identity files private.

```sh
python -m bil.data.m12_backfill nba_stats_coaches <saved-release-inventory.json> data/raw/m12-coach-identity
coaches=docs/research/game-context-coach-appointments.json
out=data/processed/game-context-v3-coach-full-v3
python -m bil.data.game_context --coordinates data/raw/m12-sdv/arena-coordinates.csv --coaches "$coaches" --output "$out"
python scripts/game_context_coach_validate.py --ledger "$out" --coaches "$coaches" --coach-identity data/raw/m12-coach-identity --output "$out/validation.json"
```

The ledger SHA-256 is
`bbe4b601e2441d16492019cb04d93b53f9b7e56b22b491cd6bdac831e96c3208`.
Per-record evidence quotes and verifier reports are kept privately with
the build and are not committed.
