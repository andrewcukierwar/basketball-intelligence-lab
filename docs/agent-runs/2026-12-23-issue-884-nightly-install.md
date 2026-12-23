# 2026-12-23: Nightly runner, signatures and site rebuild (#884)

- **Objective.** The maintainer approved installing #865's runner on this Mac at around 5:00 New York time with clear logs, and RFC 3161 signatures on its exports.
- **Done.** Tries start at 5:08. `live.log` tells the day in plain lines. Each export of the day is signed and then shown on the local site; a tick repeats whichever failed. The Track Record says which forecasts were signed before the scheduled tip-off. Decision: ADR-0112. Guide: `docs/refresh.md`.
- **Tradeoff.** The sources update between 7:30 and 13:50, so a build at 5:00 mostly waits and finishes later in the morning. It never publishes with yesterday's games missing.
- **Review.** GPT-6.3 Astra (medium, Freehand) found four blockers, all fixed with tests: a new run could take the last chance to sign the export before it; a crash while signing could leave a damaged receipt that counted as done; a tick with a set clock could ask for a real signature; and any failure of the first step before 14:00 was free, not only a failed download.
- **Verified.** Focused runner and site tests, API and browser tests, ruff, mypy, prettier and CI.
- **Limits.** Old runs are not deleted automatically (about 7 GB on a busy day; an alert comes under 40 GB free). The job runs only while the maintainer is logged in.
- **Next.** Install from the merged commit and watch one real run; the result goes on the issue.
