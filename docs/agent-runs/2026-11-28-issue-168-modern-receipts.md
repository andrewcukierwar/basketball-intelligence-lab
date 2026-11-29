# #168 modern RAPM holdout

The fit producer is `1f5a674686cb65a3f58019074a7f43ab28e1dcd0`, using the frozen #168 protocol and #161 four-arm registration. The scoring command separately checks every checkpoint and label, writes outcome-free predictions and then reads outcomes after verifying the prediction receipt. The #171 event-Parquet hash is now checked before recomputing the ownership exclusions from that archive.

The first 2018–19 closing origin passed the receipt audit across all four arms. Its latest `matched_10`, `expanded_15` and `conditional_16` labels agree to 1e-9 under K365. The `matched_5` fit has a shorter support window at that origin. The first score and remaining fits are pending independent review of the scorer. Ruff, mypy and the nine focused tests passed.
