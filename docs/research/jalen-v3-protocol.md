# JALEN v3: protocol, fixed before any 2025-26 or 2026-27 score (#909)

**Date** 2026-12-24 · **Status** private shadow; JALEN v1 stays live · **Evidence class** Experimental

## The model

1. JALEN v2's ratings (its corrected box prior, three lab filters averaged).
2. JALEN v1's lab ratings plus a correction from boosted trees. The trees see box, age, role, teammate and rating-history features from earlier days, and are fitted to five-on-five possessions. No tracking inputs, because none are live. Season N uses trees trained on 2008-09 to N−1.
3. The plain average of the two, then v2's three talent-overlap terms, the usual game head at T−30, and v1's fixed seeding and rotation adjustment.

Starting fives are left out until a pregame source works. The version was picked after about 25 variants on 2018-19 to 2024-25, so the design gain (13.191 against 13.207 for v1) is optimistic.

## What is frozen

Code, trees and rules in `bil-m14-out/v3`, hash list `6be42c2fa95dba85d7cb9ad1cac69e530355a800f2740e87a681cd5e687ed60f`. The first forecast file is `8586b3268056b8ad010e6a25fc6812eca890b323a2571d77ccbc31a1729ab3ee`. It was written before any score was computed.

## The tests

- **2026-27 through December 23, replayed.** Nothing about v3 was chosen with these games. They are a fair look, but not forecasts made in advance.
- **Games from December 25 on.** Forecasts written before tip. This is the test that counts.
- 2025-26 is secondary only: ADR-0117 already used it on v2.

Report RMSE against v1 and v2 with week-resampled intervals, plus MAE, log loss and winners. v3's forecasts correlate 0.995 with v1's this season, so 450 games cannot separate them reliably; a small lead either way decides nothing. EPM and closing lines are yardsticks. Results do not feed v3, and v4 may not be tuned on them.

## After freezing

**Correction (#975, 2026-12-25).** The 2026–27 replay below is superseded: the last 15 margins were placeholders. [Corrected finals and M15 replay](pressure-974.md#correction-to-the-previous-shadow-results). On the original night, v1 scored 14.227, v2 14.195, v3 14.218 and the readable model 14.152. The original figures are retained for audit.

**Scored once, 2026-12-24.** 2026-27 through December 23, 451 games replayed: v1 13.991, v2 13.956, v3 13.984 (v3 minus v1 −0.007 [−0.072, +0.058]). 2025-26: v1 13.859, v2 13.872, v3 13.885. **v3 is not an upgrade on this evidence.** It is recorded only because the maintainer asked for the comparison.

Recording runs as a private launchd job beside the live runner (`jalen-v3-shadow`, :20 and :50). It reads finished runner folders and writes only to `bil-m14-out/v3/recorded/`. The hash list is now `5d0b2f598e8b496d07350db1a8f4c024e18ec2af2c7924898bb1de30332f0b07`: scoring, audit and recording scripts were added; the model files did not change. The job refuses to run if any of them changes.
