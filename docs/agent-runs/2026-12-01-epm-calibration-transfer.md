# EPM calibration transfer and product verification

**Scope.** #283, base `81eb86a`, branch `codex/epm-calibration-transfer`. The predeclared comparison uses exposed 2024–25 only. It retains the frozen reference and the existing #44 registration.

- Rebuilt 1,225 matched season-locked raw forecasts from the exact October 1, 2024 W2 fit and dated box priors. Early parity for 292 games was within 4.964e-7. Scored four fixed heads and a daily team baseline against the same game keys. The season-lock head improved the calibration slope from 1.1371 to 0.9969, with inconclusive paired loss differences. It trailed daily team ridge by +0.3962 margin RMSE and +0.01575 win log loss.
- A separate SQL key join and independent probability and logistic calculation reproduced point estimates within 1e-10. Rebuilt rows and score JSON repeated byte for byte. The private output, protocol, and replay scripts are under `data/processed/team_outcomes/issue-283-transfer-dev-v1`. [Results](../research/epm-checked-calibration-protocol.md#fixed-head-transfer-replay-on-exposed-202425)
- The separate pre-tip product check layers exact parent and witness checks over computation of the claimed margin and both probability tails. Independent review found an absolute-tolerance edge that admitted a grossly understated tail probability. Repaired it using the shared clipping domain and relative checks on both (p) and (1-p), reran regressions, and obtained focused independent re-review. No existing forecast producer, receipt, frozen threshold, or running collector changed.

The score pipeline has a stricter product check. The prospective study still needs its own fixed parent, denominator and independently verified witness path before evaluation can start.

While CI ran, sampled four pinned historical #257 files from two seasons and independently reconciled tracking ID and exposure counts against official box keys. Adjusted rebound conversion is observable. Contested conversion lacks a split chance denominator. Speed and distance are almost universally populated and carry only retrospective season-type timing. [Tracking preflight](../research/tracking-aggregate-preflight.md)

Expanded #257 to all eight eligible historical seasons, with all 16 exact publisher assets and box parents verified. Player, game and exposure joins reran independently. Adjusted total conversion reconciles on all 5,992 recorded rows. Both full aggregate outputs replayed byte for byte. The archives provide no strict historical clock.
