# Agent run: issue-board review and close-out

- **Date:** 2026-12-14
- **Status:** Completed (closures done; #483 docs in PR #665).
- **Related issues:** #483, #524, #212, #159, #133, #165, #266; reviewed all 21 open issues
- **Branch / commit / PR:** `claude/issue-483-collector-closeout`, PR #665

## Objective and authorized scope

The maintainer asked for a review of every open issue and what would close it. An
independent Gemini 4 Neon (High) advisor reviewed the recommendations through Paseo. The
maintainer then authorized:

- closing #524, #212 and #159 with corrected comments;
- closing #133, #165 and #266 as not planned;
- updating the #483 docs and closing #483.

The maintainer kept #48 open and put #486 on hold.

## Work completed

- Closed #524 (completed with limitations under ADR-0075) and #212 (completed; the EPM
  game-forecast comparison is recorded as `UNAVAILABLE` per #225, not redirected to #489).
- Closed #159 as not planned (superseded), with a coverage table of work since the #171
  audit and a handoff of #44, #55 and #170.
- Closed #133, #165 and #266 as not planned. The comments preserve the ADR-0033 and
  ADR-0044 verdicts, keep modern seasons at silver, and note that `v3-native-2` was never
  built.
- `docs/refresh.md`: added a #483 section on the expanded mirror runtime. It records the
  Dec 11 reinstall, the verified first expanded receipt and the expired latency-monitor
  window.
- `docs/data-sources.md`: points the LeagueDash inventory at the first expanded receipt.

## Key decisions and discoveries

- The advisor found that #486's "no 2026–27 matchups on disk" claim is false. Every
  tracking receipt since Nov 30 holds `game_matchups_2027.parquet` (68,303 rows on Dec 11).
  `defensive_tracking_v2.py` still reads the fixed `defensive-tracking-refresh-2026-11-29`
  snapshot. #486 is on hold by maintainer choice and was not edited.
- No scheduled job produces sealed #170 forecasts, so the #170, #240 and #283 cohorts will
  not accumulate passively.
- The `pregame-lineups` job (#489) is not installed. The installed local-capture runtime
  dates from Dec 3, before PR #519.
- The latency monitor's 14-date window (ADR-0049) ended on 2026-12-13 as planned.
  ADR-0051 had already activated next-day finality without waiting for it, so its
  report gates nothing.
- The #44 shadow plist runs through 2027-01-15. The Dec 7–8 days are missing after
  freetsa rejected the requests. Since Dec 9, freetsa has returned HTTP 500 on every
  run, and the approved Sectigo fallback published the receipts.

## Verification performed

| Check | Actual result |
| --- | --- |
| `load_mirror_capture` on `20261211T193143Z-tracking+shufinskiy-p55395` | Pass: 22 assets, 0 failures, 14/14 expansion keys, all `0444` |
| `load_mirror_capture` on the first scheduled expanded runs (`20261214T203505Z-roster-p11902`, `20261214T205005Z-tracking+shufinskiy-p13474`) | Pass: 0 failures each; tracking 22 assets, 14/14 expansion keys; all `0444` |
| `cmp` of the installed runtime `mirror_capture.py` against the repository copy | Identical |
| Independent advisor review of the recommendations (Gemini 4 Neon, read-only) | Approve with changes; the changes were applied to the closure comments |

## Blockers and remaining risks

Open maintainer decisions (posted to the maintainer on 2026-12-14): #48 revisions, #170
forecast job, #489 install, #283 priority, #44 rollback drill, #55 end date, #501 and the
#502 pilot.

## Next actions

- Resume #486 after the maintainer decisions. Repoint the builder at the mirror receipts
  or close it as a completed negative result.
