# Dated coaching appointment ledger (#524)

The ledger now names a coach for **every one of the 56,684 historical
regular-season and playoff team-games** from 2004–05 through 2025–26, in two
columns (ADR-0075):

- **Pregame coach** (`head_coach_id`, `coach_role` and the tenure and change
  flags) uses only reports public before the game date. It is safe as a
  pregame feature.
- **Game-night coach** (`game_night_coach_*`) is the coach who actually
  coached, from postgame evidence. It is never a pregame feature.

All 684 such team-games in the pinned 2026–27 schedule through December 8 are
covered too. The first pilot (PR #529) covered 10,316 of 56,684 (18.2%), and
PR #533 covered 56,283 (99.3%). All coverage is **retrospective**. Every
appointment and stand-in was researched after the fact from dated public
reports, and none has a prospective capture receipt.

## Evidence and coverage

The [appointment ledger](game-context-coach-appointments.json) contains
282 bounded, dated appointments for all 30 franchises, under these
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
- Source-cited `excluded_dates` mark games the appointed coach did not
  coach. Each has an `acting_coaches` entry naming the stand-in, with its own
  source and the date the stand-in became public (`known_on`).
- A coach ID may be null only with a stated `identity_gap` and a name.

The context manifest pins the exact ledger bytes. The validation audit joins
every team, coach name and numeric coach ID to a SHA-256-verified annual
SportsDataverse coaching file. Cited sources are dated news reports, such as
ESPN, AP, UPI and local newspapers, or archived copies of them. No citation
uses any `nba.com` domain or Sports Reference site, and Wikipedia served only
as a lead (**Documented**: a scan of all 1,185 cited URLs, 767 distinct).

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
- **The other 17 keep the outgoing coach pregame.** In those games the
  incoming coach coached after a same-day announcement. The pregame column
  therefore keeps the coach in place the day before, and the game-night
  column has the incoming coach.

Brooklyn's 2022-11-09 promotion of Vaughn was fixed the same way. That
promotion, and Keefe's post-game firing in Washington on 2026-11-28, came to
light during verification. One same-day game, Brooklyn 2022-11-01, was
not examined and is handled like the other 17.

One date is bounded by evidence rather than the event. Gentry's Phoenix
promotion from interim to permanent was reported in May 2009, but no
fetchable permitted source printed the day. The boundary therefore uses the
earliest dated report found that names him the permanent coach, October 21,
2009. That is before Phoenix's first 2009–10 game, so no game is affected.

### Who coached when the appointed coach was absent

PR #533 left 402 team-games null: 227 documented absences, 157 games under
five interim coaches without a same-team identity row, and 18 games after a
change announced on the game date. Nulling an absence was also a leak. An
absence first reported on the game date changed a pregame column. All three
are now filled:

- **Absences (229).** These are the 227 above plus two Tomjanovich games
  inside an identity gap. One Ember researcher
  per franchise named the stand-in for every absence. A fresh verifier per
  franchise re-fetched every citation and re-checked identities. Verifiers
  passed 12 of 26 files and fixed 14, with 55 corrections. Of those, 54 moved
  a `known_on` later because the cited report did not name the stand-in for
  that specific game before it.
- **Strict recheck.** A random spot-check of 15 entries then found five
  problems in multi-game stretches. A `known_on` came from a bounded or
  single-game notice, or a source did not single out the game. Fifteen more
  Ember checkers re-examined all 145 entries with an earlier `known_on` or a
  shared source, under a written rule. A report before the game date must
  name the stand-in for that game, or make an open-ended assignment with no
  earlier report of the coach's return. A bounded notice covers only the
  games inside its bound. They corrected 92 entries: 83 sources were replaced
  by game-specific reports and 14 `known_on` dates moved later. None moved
  earlier. Sixteen game-night citations still describe the stretch rather
  than the single game. A second random spot-check of 15 other entries
  found no violation of the written rule. Two of its failures were among
  those 16 stretch citations. Two more objected to open-ended assignments,
  such as "while Kidd is out", which the rule accepts as the public
  expectation on the previous day. That is a judgment, labeled
  **Inferred**.
- **People.** 53 people stood in. Seven stand-ins have no
  same-team identity row and keep a null ID: Fizdale for six Lakers games and
  Duncan for one Spurs game.
- **Identity gaps (157).** Five appointments, four of them interim, are now
  in the ledger with their verified dates and a null ID: Tomjanovich LAL
  2004–05, Cooper DEN 2004–05, Corbin SAC 2014–15, Miller NYK 2019–20 and
  Ollie BKN 2023–24.
  The coaching files are end-of-season staff snapshots, so coaches who left
  mid-season can be missing entirely. Corbin also appears under two IDs
  (Ty/Tyrone), so cross-team identity matching was not adopted.
- **Same-day changes (18).** The pregame column keeps the outgoing coach,
  who held the job the day before. The game-night column has the coach who
  coached.

| Pregame role | Game-night role | Team-games, 2004–05 to Dec 8, 2026 |
| --- | --- | ---: |
| Appointed coach | Same appointment | 57,139 |
| Stand-in public before the game date | Stand-in | 129 |
| Appointed coach (absence reported on the game date) | Stand-in | 100 |

The pregame coach differs from the game-night coach on 118 team-games: those
100 absences plus the 18 same-day changes. A leak audit traced each of the
60,680 rows with a pregame coach, in every season, to an appointment or
stand-in whose `known_on` is before the game date. None failed
(**Documented**).

Absence coverage is still a lower bound. During the swarms, web search was
frequently rate-limited. Undocumented single-game absences certainly remain,
such as about 11 of Larry Brown's reported 17 missed games in 2004–05. An
undocumented absence shows the appointed coach in both columns.

The rebuilt ledger has 65,064 rows. It adds five columns to the PR #533
build: `coach_role` and the four `game_night_coach_*` columns. A
bidirectional multiset comparison found zero differences outside the coach
columns. The coaches option (`--coaches`) remains opt-in.

Every season is now fully covered in both columns, including 2004–05
(2,628 team-games), the COVID-affected 2021–22 (2,634) and 2026–27 through
December 8 (684). The validation JSON records every season. Pregame IDs are
present for 56,527 historical team-games, and game-night IDs for 56,522.

## Exploratory pre-2023 replay

The replay specification is unchanged from the pilot:

- It uses only games where both teams' pregame coach is an appointed coach
  with an ID, and both have observed pregame win percentages. Stand-ins have
  no tenure and are left out.
- Each test season trains on earlier seasons.
- The base model uses signed back-to-back and win-percentage differences.
- The added terms are tenure, interim status, the offseason-appointment flag,
  and the first 30 days of a midseason appointment.

Both models score the same 4,816 games across the four test seasons, with
whole-game bootstrap intervals. The pilot scored 407.

| Outcome | Change from base | Game-clustered 95% interval |
| --- | ---: | ---: |
| Margin RMSE (points) | +0.009 | [−0.021, +0.039] |
| Home-win log loss | +0.0012 | [−0.0008, +0.0031] |

With almost twelve times the pilot's sample, both intervals still include zero,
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

The six windows are unchanged from PR #533. Prospective appointment and
stand-in receipts under an approved timestamp contract, and identity sources
for the seven null-ID coaches, are still needed.

## Reproduction

Save the SportsDataverse GitHub API release inventory for
`nba_stats_coaches` locally. The backfill checks the publisher's digest
and size before accepting each Parquet. Keep raw identity files private.

```sh
python -m bil.data.m12_backfill nba_stats_coaches <saved-release-inventory.json> data/raw/m12-coach-identity
coaches=docs/research/game-context-coach-appointments.json
out=data/processed/game-context-v4-coach-two-column
python -m bil.data.game_context --coordinates data/raw/m12-sdv/arena-coordinates.csv --coaches "$coaches" --output "$out"
python scripts/game_context_coach_validate.py --ledger "$out" --coaches "$coaches" --coach-identity data/raw/m12-coach-identity --output "$out/validation.json"
```

The ledger SHA-256 is
`6f1044dad34e52a51b9b984a137615def79f2b73688448cdcf60fd0a1ead2e3b`.
Per-record evidence quotes and verifier reports are kept privately with
the build and are not committed.
