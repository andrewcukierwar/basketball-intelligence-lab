# M15 · Which signed receipts count, and live evidence so far (#932, #934, #1004, #1008, #1013)

Branch feat/m15-receipt-admission from a8ece9c3. Read-only against live output. No enrollment, re-pin, launchd change or edit to the 19 pinned files.

## Built

`bil.evaluation.apex_admission` reads three kinds of evidence against the pinned schedule: APEX T−30 slates (`t30`), APEX T−0 receipts (`t0`) and the live JALEN tip-off receipts (`jalen_t0`). Each scheduled game gets one row, admitted or with a reason. A receipt must have its three files, a name that agrees with its contents, the schedule's tip and teams, usable lineups at T−0, and a signature after it was made and before tip.

- **Several receipts for one game.** The registered protocol does not say which one counts. The module applies a proposal, `m15-proposed-v1`, that looks at clocks only. T−30: the last one signed 25 to 60 minutes before that game's tip. T−0: the last one before tip, which is already the JALEN rule. At both clocks the forecast was made at most 60 minutes before tip, and receipts with equal clocks are ambiguous, so none of them counts. The output says `rule_adopted: false`. **The maintainer must adopt or change it in writing before the first enrolled tip.**
- **Interrupted publishing (#1013).** `keep` links verified sets from a staging folder into a store that never replaces a file. It leaves out partial, changed or late sets, and finishes an interrupted set on the next run. The pinned writers are unchanged. To use it, give a writer a staging `--out-dir`, then run the command on `<out-dir>/sealed` (`t30`) or `<out-dir>/tipoff-live` (`t0`) with `--keep-in STORE`. Nothing runs it yet.

```sh
.venv/bin/python -m bil.evaluation.apex_admission jalen_t0 "/Volumes/Mini SSD/bil-live-865/tipoff" \
  --schedule data/processed/2026-27/schedule-denominator-v1/2026-12-14 --day 2026-12-26 2026-12-27
```

## Live evidence on 2026-12-28

| Check | Result |
|---|---|
| Tip-off receipts, Dec 26–27 (first two full days) | 20 of 20 games, median 18 minutes before tip |
| Dec 25 (launch day) | 3 of 5; the first two games came before the working source |
| Announced fives against the players on the floor at the start, Dec 25–26 (one-off script) | 20 of 20 team-games equal; 2 had no possession data |
| Listed inactive players who played, Dec 25–26 | 0 of 9 (older receipts list none) |
| Quarter-hour injury reports, Dec 26–27 | 112 of 112 held, right and on time; 7 game days are needed |
| #704 burn-in, Dec 21–27 | 53 of 53 sealed before tip with verified receipts |
| `ops-watchdog` | no problems on 2026-12-28 at 09:40 |

The shot report's first weekly run (#936) is due Monday 2026-12-28 at 15:50 ET.

## Open

- Adopt the receipt rule.
- The APEX trial has no scheduled daily run. T−30 receipts for its arms do not exist until someone authorizes one (#1004).
- Four more game days for the injury audit, and a longer sample for the 95% lineup capture gate.
