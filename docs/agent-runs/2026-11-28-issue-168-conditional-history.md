# #168 conditional history contrast

- **Objective.** Verify the contribution of the conditional 2012–13 rows in the independently registered 2014–15 target and keep the 2015–16 evaluation subsequent to that fit. Branch `codex/issue-168-conditional-history`.
- **Fits.** At `1f5a674`, trained 1,664,976 expanded-primary and 1,871,704 conditional rows, all before the 2015-06-17 cutoff. The 2014–15 primary target uses 211,889 rows. The conditional counterpart uses 418,617, including all 206,728 considered 2012–13 rows with positive K365 weights. Both sets converged in every target (LSQR stop 2) in 20.5 and 23.7 seconds, at up to 3,109 MiB peak RSS.
- **Input pins.** Private checkpoints are under `data/processed/rapm_targets/issue-168-history-origin-2014-1f5a674/`. The scorer validates the exact digests and rejects unregistered arms and unexpected kernel support.
- **Remaining.** The result is a sensitivity for 2012–13. Its chronologically later evaluation starts after independent review, using the prediction-only stage and separately hashed forecast receipt. The 2015–16 outcome vector has not been opened by this contrast.
