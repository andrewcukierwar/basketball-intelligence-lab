# V2-free event path: revision 4, staged qualification on 2026–27

**Registration:** [#191](https://github.com/andrewcukierwar/basketball-intelligence-lab/issues/191) under [ADR-0044](../DECISIONS.md#adr-0044--tiered-evidence-policy-and-semantic-validation-for-v2-free-sources) and [ADR-0047](../DECISIONS.md#adr-0047--staged-qualification-of-in-season-v2-free-sources-by-season-type). This protocol is committed and independently reviewed before any 2026–27 event, liveData, shot or corroboration value is read. No 2026–27 file had been downloaded when it was written. Only file listings, sizes and update times had been seen.

- **Registration commit.** The squash merge of the pull request that adds this file. Every run starts from that commit, or from the pin commit of §3.3, with a clean tracked tree. The run log records the commit hash and this file's SHA-256.
- **Frozen files.**
  - This file and `src/bil/data/pilot_v3_events.py`, which is unchanged since revision 2 (`v3-live-events-2`).
  - The other adapter modules: `pilot_v3_heave.py`, `pilot_v3_native.py` and `pilot_v3_r4.py`.
  - The build and its checks: `pilot.py`, `pilot_normalize.py`, `pilot_parser.py`, `pilot_check.py` and `pilot_sources.py`. The data-table additions of §3.3 are the only permitted change.
  - Rows and quality: `rapm_rows.py`, `season_quality.py` and `scripts/season_quality.py`.
  - The scripts: `scripts/v3_semantic_flopping.py`, `scripts/v3_corroboration.py`, `scripts/v3_r3_verdict.py`, `scripts/v3_r4_verdict.py` and `scripts/v3_r4_cohort.py`.
  - A later change to any of them is a deviation and is reported with the result.

**Classification.**
- **Evidence.** This is a new, Experimental evaluation of a data-pipeline component, and it produces source-validation evidence only.
- **Not a model holdout.** It computes no model output and is not a model-outcome holdout (§7).
- **Development data.** Every rule was developed on 2023–24, 2024–25 and 2025–26, which were already exposed.

## 1. The adapter (`--event-source v3r4`)

The parser version is `v3-live-events-2+v3-heave-1+v3-native-1-fallback+v3-r4-1`. Each rule runs ahead of the frozen `rebuild_game`, and anything a rule cannot resolve quarantines the game.

| Rule | What it does | Developed in |
| --- | --- | --- |
| Team heaves (`v3-heave-1`) | Each V3 `('Heave', 'Team Field Goal Attempt')` becomes a team missed shot. The team comes from the description's nickname, matched against the game's own team rows. | [heave development](v3-heave-development.md) |
| liveData fallback (`v3-native-1`) | A game with no liveData takes its secondary players from V3 text and carries the `no_livedata` and `v3_native_fallback` strata. Rule D1 leaves an ambiguous assister empty. | [V3-native slots](v3-native-slots-development.md) |
| Blank jump balls (D3) | In a fallback game, a blank V3 jump ball takes as its recovering team the team of the next field-goal attempt. That attempt must be in the same period, at a strictly later clock, with only substitutions, timeouts, replays, stoppages or untyped rows between. It is written in the V2 form for a ball tipped out of bounds. Anything else quarantines. | §2 |
| Bench technicals | V3 `('Foul', 'Bench')` with the text `… Non-Unsportsmanlike Tech Foul - Bench` becomes a team non-unsportsmanlike technical `(6, 12)`. Other `Bench` text stays unmapped. | §2 |
| liveData clocks, retry only | The rule tries one more stream, as the build's last resort. It runs only after every other order and opt-in retry has failed, and only when the first failure was `unsupported_reorder`. In that stream, each action other than a jump ball whose V3 and liveData clocks differ by at most 24 s takes liveData's clock. Every check applies to that stream. A game accepted this way carries the `v3_livedata_clock` stratum and a warning that lists each change. | §2 |

Each accepted game's strata record which rules touched it (`game_review.strata`): `v3_team_heave`, `v3_bench_technical`, `v3_native_fallback`, `v3_blank_jump_rule` and `v3_livedata_clock`. The build options are otherwise the defaults of revision 3.

## 2. Development evidence (exposed seasons)

All builds below are development builds with the placeholder commit, in private scratch storage. The evidence is Experimental.

| `v3r4` build | 2023–24 | 2024–25 | 2025–26 |
| --- | ---: | ---: | ---: |
| Regular season accepted | 1,221 / 1,230 | 1,202 / 1,230 | 1,220 / 1,230 |
| Playoffs accepted | 81 / 82 | 84 / 84 | 84 / 85 |
| Previous source | 1,220 and 81 (revision 2) | 1,199 and 84 (revision 2) | 1,219 and 81 (`v3heavefb`) |
| `pilot check` | 27 of 27 | 27 of 27 | 27 of 27 |
| Games accepted by both builds with identical event, actor, possession and stint tables | 1,301 of 1,301 | 1,283 of 1,283 | 1,300 of 1,300 |

- **Bench technicals.**
  - There are five in 2023–26: one in 2023–24, three in 2024–25 and one in 2025–26.
  - **How the sources code them.**
    - V2 codes each one as foul action 33, which pbpstats does not classify. This is the same situation as flopping (ADR-0044).
    - The NBA penalty is the same as for flopping: one opponent free throw, with possession retained.
  - **Results.**
    - All five pass every semantic check of `v3_semantic_flopping.py --subtype Bench`: four standard and one with a concurrent foul.
    - In the four 2023–25 games, possession offense sequences and stint lineups are identical to the canonical V2 builds (`issue-52-v1`).
  - **Remaining unmapped action.** One team foul with no subtype (`76ERS FOUL`, 2024–25) stays unmapped.
- **Rule D3.**
  - **Agreement with liveData.** On all 2023–26 jump balls that have liveData, the rule's team agrees with the recovering team liveData records for 4,813 and disagrees for 2.
    - In both disagreements, the other team shoots next with no turnover recorded, so the V3 reading is the consistent one.
    - All 140 blank jump balls the rule resolves agree.
  - **Weaker variants rejected.** Accepting a turnover, or a shot at the same clock, gave about 20% disagreement.
  - **Rebuild test.** Every 2023–25 game was rebuilt through the fallback with D3 on.
    - The rule accepts 80 more games than `v3-native-1`: 42 in 2023–24 and 38 in 2024–25.
    - On every game it accepts, event, possession and stint tables are identical to the liveData builds: 1,141 of 1,141 and 1,130 of 1,130.
    - Games without blank jump balls are unchanged.
  - **2025–26.** It recovers 2 of the 3 blank-jump-ball playoff games that have no liveData. The third has a loose-ball foul first.
- **liveData clocks.**
  - **How often they differ.** V3 and liveData clocks differ on about 30 actions per season other than jump balls. So liveData clocks are not adopted wholesale.
  - **The one recovery.** In 2025–26 game 0042500103, V3 clocks an offensive rebound at 4:49, after the 4:56 putback, while liveData clocks it at 4:56. The retry recovers this game.
  - **A different failure.** The one 2023–24 `unsupported_reorder` is a 0:00 rebound placed before a 0:01 instant replay. V3 and liveData agree on its clocks, so it stays quarantined.
- **Staged rehearsal on 2025–26.** §4's runs 2–9 were run with each stage's cohort rule (§3.4). The registered evaluation will use `pilot capture`; this rehearsal reused the existing private revision-3 snapshot in place of run 1.

  | Limit | Regular stage (1,215 games, cutoff 2026-04-11) | Playoff stage (85 games) |
  | --- | --- | --- |
  | R1 `check` | 27 of 27 | 27 of 27 |
  | R2 accepted; unresolved | 1,205 / 1,215 (99.2%); 70 possessions | 84 / 85 (98.8%) |
  | R3 control conflicts | 1 (0.0004%) | 0 |
  | R4 semantic failures | 0 (20 flops, 1 bench technical) | 0 |
  | R5 C1 compared; agreement | 99.998%; 99.995% | 100%; 100% |
  | R6 C2 matched; ownership; lineups | 95.1%; 99.996%; 99.9996% | 94.7%; 100%; 100% |
  | R7 possessions per game; single-lineup share | 199.3; 86.4% | 192.1; 84.8% |
  | R8 T2 games | 1,205 (99.2%) | 84 (98.8%) |
  | Verdict script | PASS | PASS |

  - **Provenance of the accepted playoff games.**
    - 24 used the liveData fallback.
    - 2 used rule D3.
    - 1 used the liveData-clock retry.
  - **Not evidence for 2026–27.** 2025–26 shaped the adapter, so this rehearsal is not evidence for it. It shows that the runs, the cohort rule and the verdict script work end to end.
- **Limits.** Every quantitative limit is revision 3's, set from 2023–25 before 2025–26 was read. None was changed after the results above.

## 3. Cohorts and inputs

### 3.1 Stage R: the 2026–27 regular season

- **Archive commit.** The first `shufinskiy/nba_data` commit after the registration commit that meets both conditions:
  - `datasets/` holds `nbastatsv3_2026.tar.xz`, `cdnnba_2026.tar.xz` and `shotdetail_2026.tar.xz`;
  - its cohort (§3.4) has at least 300 games.

  If a commit's cohort is smaller, the next qualifying commit is used. The provider has published in-season NBA snapshots every 2 to 6 weeks; its first 2025–26 batch arrived on 2025-11-13.
- **Box logs.** Bill Mill `team_game_logs` and `player_game_logs`, season 2027. They are downloaded once, on or after the archive commit's date, hashed, and then used only as local copies.
- **Corroboration.** Downloaded after the box logs, and hashed:
  - Bill Mill `game_rotations`, season 2027;
  - the Bentes `pbp_regular_2027` release asset, in its first version updated (`updated_at`) at least one day after the cohort cutoff. Stage R waits for that version.

### 3.2 Stage P: the 2027 playoffs (pending)

- **Archive commit.** The first archive commit holding `nbastatsv3_po_2026.tar.xz`, `cdnnba_po_2026.tar.xz` and `shotdetail_po_2026.tar.xz` whose playoff archive covers every playoff game in a box log. That box log must be downloaded at least 7 days after its last playoff game.
- **Corroboration.**
  - Bill Mill `game_rotations` from the same day.
  - Bentes `pbp_playoffs_2027`, in its first version updated at least one day after the last playoff game.
- **Independence.** Stage P runs separately from Stage R. Its verdict changes nothing about Stage R.

### 3.3 Exposure control and the pin commit

- **Reads permitted before run 2.**
  - File listings and release metadata: names, sizes and update times.
  - SHA-256 digests and byte counts computed while streaming.
  - The box log's `game_id` and `game_date`.
  - The `gameId` field of the stage's V3 archive, read through `scripts/v3_r4_cohort.py`.
  - The parquet schemas of the corroboration files.

  No other field of any 2026–27 file is read before run 2.
- **Pin commit.** One commit after registration and before run 1 adds the stage's pins. It changes only data in `pilot_sources.py`:
  - 2026 in `CONDITIONAL_YEARS`;
  - the archive revision in `_CONDITIONAL_REVISIONS`;
  - the archive digests and sizes in `_CONDITIONAL_ARCHIVE_PINS`;
  - the box-log digests in `_CONDITIONAL_BOX_PINS`.

  It also adds a run record that names the cohort file's SHA-256 and the corroboration digests. Under ADR-0047 it is not a deviation.
  - **Review.** A fresh-context reviewer, independent of the implementer, confirms before merge that the diff changes only those literals. In particular, adding 2026 to the `CONDITIONAL_YEARS` tuple must be the only change to how `is_conditional` and `pinned_season` behave.

### 3.4 The cohort rule (`scripts/v3_r4_cohort.py`)

- **Regular season.**
  - The cutoff `C` is the latest box-log date of any game the archive contains, minus one day. A partly archived last day therefore drops out.
  - The cohort is every box-log regular-season game dated on or before `C`.
  - Fewer than 300 games: the script exits with code 2 and Stage R waits.
- **Playoffs.** The cohort is every playoff game in the box log. `C` is the latest archived date, and every box-log playoff game must be on or before it.
- **Missing games.** A cohort game the archive lacks stays in the cohort. It quarantines and counts against coverage.
- **Unexposed remainder.** 2026–27 regular-season games after Stage R's cutoff are not read by Stage R. They stay unexposed.

## 4. Runs and limits

For each stage, in new directories, from the registration commit or the pin commit:

1. `pilot capture --season 2026 --conditional-v3 --from-local DOWNLOADS` as snapshot `issue-191-r4-{stage}-v1`, from the files downloaded for the pin commit. The pins must verify.
2. `scripts/v3_r4_cohort.py` on the snapshot for the stage. Its game list and digests must equal the pin commit's run record.
3. `pilot build --event-source v3r4 --conditional-v3 --game-ids-file COHORT.txt`, with default flags otherwise, as build `issue-191-r4-{stage}-v1`.
4. `pilot check` on that build.
5. `rapm_rows` in the canonical variant, with the conditional opt-in.
6. `scripts/season_quality.py --run-checks --conditional-v3` on the build.
7. `scripts/v3_semantic_flopping.py` on the build and the stage's V3 archive, run twice: once by default (flopping) and once with `--subtype Bench`.
8. `scripts/v3_corroboration.py` on the build, the row set and the pinned corroboration files.
9. `scripts/v3_r4_verdict.py --stage regular` (or `playoffs`). The script encodes the limits, and its verdict is the result. Where this table and the script differ, the script decides, and the difference is reported.

The limits are revision 3's, unchanged in value. They are computed on the stage's games alone; the verdict script refuses a row set containing games of the other season type.

| ID | Limit |
| --- | --- |
| R1 | Every `check` invariant passes. |
| R2 | No ADR-0022 hard failure: at least 97% of the stage's expected games accepted, and at most 0.1% unresolved possessions. |
| R3 | #138 decisive-control conflicts are at most 0.01% of accepted possessions. Every modeled conflict is quarantined. |
| R4 | Zero semantic failures for flopping and for bench technicals in accepted games. Every such V3 action in an accepted game matches a build event. |
| R5 | C1 compares at least 99% of accepted positive-span single-lineup possessions, with lineup agreement of at least 99.9%. |
| R6 | C2 matches at least 90% of unique decisive-event keys, with ownership and event-lineup agreement each at least 99.9%. |
| R7 | Accepted possessions per game within 187.2–207.0. Single-lineup share within 80–92%. |
| R8 | ADR-0044 T2 games are at least 97% of the stage's expected games. |

**Tiering and quarantine.**
- **Tiers.** T4, T3 and T2 are defined as in revision 3 §4. Fallback games can be T2 under the same corroboration rules, and their strata are reported.
- **Quarantined possessions.** Every possession that C1 or C2 contradicts is quarantined, and so is every modeled #138 conflict. The verdict output lists them and pins their digest.
- **T1.** No game reaches T1.

## 5. Outcome rules

- **Stage R passes.** The frozen adapter is accepted for NBA regular-season games in the conditional research pipeline, at evidence tier `conditional_t2`. It admits:
  - the Stage R cohort's T2 games, minus the quarantined possessions;
  - later 2026–27 regular-season games, under the operating gates of §6.

  **Pending maintainer sign-off, not adopted by this registration.** The 2025–26 regular season could also be rebuilt with the accepted adapter, for #166.
  - **Why it needs sign-off.** 2025–26 shaped the adapter, and revision 3 failed on it. Passing would be an application of an accepted source, not evidence for it.
  - **Conditions it would carry.** It would admit only games that pass, from the §3.4 cohort of 1,215 games, not all 1,230. It would need every R1–R8 limit as a regular-season stage at the registration commit. Its rows would carry `development_exposed` provenance.
  - **Until then.** #166 waits.

  Playoff games of every season stay excluded until Stage P passes. Canonical promotion and any change to #42 or #44 need separate review and approval.
- **A stage fails.**
  - The failure is reported, the stage's games are not admitted, and the adapter is not retuned on that stage's cohort.
  - A further attempt needs a new registration. For the regular season it can use 2026–27 games after the failed cohort's cutoff, which stay unexposed.
- **Single shot per stage.**
  - **The first run stands.** The verdict of a stage's first complete run stands.
  - **Crashes.** A crash before an output file is written allows one rerun at the same commit, which is reported.
  - **Failed checks.** A failed `check` is a result (R1), not a crash.
- **Earlier verdicts.** ADR-0033 and the failed revision 1–3 verdicts stand.

## 6. Operation after Stage R passes (#167)

- **The adapter stays frozen.** A later archive revision or box-log capture needs only new pins. A change to any frozen file's behavior needs a new registration.
- **Batch limits.** Each new batch of 2026–27 regular-season games is built as in §4, runs 1–9, on the batch's new games. A batch is admitted only if all of the following hold:
  - R1, R2 (including the unresolved-possession limit), R3, R4 and R8, each exactly as in a stage;
  - R5 and R6. A batch that the corroboration files do not yet cover waits until they do. It is not admitted without them.
  - R7, applied to all admitted 2026–27 regular-season games together with the batch rather than to a small batch alone, so that it cannot fail on noise.
- **Suspension.**
  - A batch that fails is not admitted, and admission stops until a report on the failure has had independent review.
  - **Adapter fault.** A failure traced to the adapter needs a new registration. Admitted games are withdrawn if the same fault reaches them.
  - **Upstream fault.** If the reviewed report confines the failure to upstream data, the affected games quarantine and admission resumes. The batch's other games are rebuilt, and must again pass every limit above.
- **Provenance.** Every admitted game keeps:
  - its archive revision and snapshot digest;
  - the adapter version;
  - its strata;
  - its batch.

## 7. Separation from model outcomes

- **No model outputs.** The stage runs compute no RAPM, SPM, EI, team rating or other model output, and they read no model artifact.
- **Ordinary box-log use.** The cohort's box-log scores are already public reconciliation inputs, used as in every earlier build.
- **#44 shadow.** The box-only prospective shadow (#44) is untouched: its registration, denominator, receipts and refresh path. Source-validation outputs never feed it.
- **Model use.** Any model use of admitted 2026–27 rows is a separate registration made before its outcomes, for example the possession-informed shadow of #167.
- **Prospective counting.** A game already played when such a registration is made cannot count as prospective for it. That includes every Stage R cohort game.
- **#42 holdout.** The concluded #42 holdout and its verdict are unchanged.

## Residual risks (Inferred)

- **Shared lineage.** All corroborating sources derive from NBA feeds. They catch implementation errors in BIL's reconstruction, but not errors in the NBA upstream (T2, not T1).
- **Early-season cohort.** Stage R sees only the first part of the season. Late-season patterns, such as rest days and late-season lineups, are covered only by the §6 batch gates.
- **Provider cadence.** If the archive does not publish 2026–27 files, Stage R cannot start. There is no fallback to direct NBA capture under this protocol.
- **Mutable assets.** Bill Mill and Bentes replace files in place, so the protocol pins bytes rather than URLs.
- **New vocabulary.** A V3 action that first appears in 2026–27 quarantines its game. That counts against coverage, and the adapter is not changed within a stage.
