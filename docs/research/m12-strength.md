# Can v10 be tuned past the closing line? (#831)

**Evidence:** `retrospective_exposed`, `prospective_claim: false`. **Experimental.**
[Protocol](m12-strength-protocol.md), committed before each round was scored.

**Answer: no. None of 26 arms passed, so v10 stays.** v10 already forecasts margins about as well as the closing line, and little
room is left above it.

## Against the closing line

Stored lines were read for scoring only, after the first round. They are not an input (ADR-0084).

| Margin RMSE | Games | Close | v10 | Best mix of the two, fitted in hindsight |
| --- | ---: | ---: | ---: | ---: |
| 2018-19 to 2022-23 | 5,827 | 13.057 | 13.056 | 13.002 |
| 2023-24 to 2025-26 | 3,680 | 13.669 | 13.706 | 13.641 |

- **The room is small.** Even a mix that sees the close and is fitted afterwards beats the close by only 0.03 to 0.05. That is one mix,
  not a proof of the limit, but it makes a large edge over the close look unlikely.
- **v10 adds something of its own.** The best mix gives it about 40–50% of the weight, with an interval above zero in both periods.
- **Picking sides against the close** would have won 51.9% ± 1.6 in later seasons. Break-even at usual prices is 52.4%. Larger
  disagreements did better in the earlier seasons (58.5% ± 4.3 at four points or more), where v10 was built, but not later
  (52.3% ± 6.1).
- **Against the opening line** v10 is far ahead: 13.77 against 14.03 on 2,443 later games. This is not a fair fight, because v10 reads
  injury reports up to 30 minutes before tip.

## Every arm

Change in margin RMSE from v10. Negative is better. Only the choosing column could select an arm, and it needed a 99% interval below zero.
The intervals shown are 95%.

| Arm | Choosing, 2018-19 to 2022-23 | Later, 2023-24 to 2025-26 |
| --- | --- | --- |
| This season's half-life 350 days | −0.0000 [−0.0005, +0.0005] | +0.0008 [+0.0004, +0.0012] |
| … 175 | +0.0001 [−0.0012, +0.0015] | +0.0024 [+0.0012, +0.0036] |
| … 90 | +0.0008 [−0.0020, +0.0037] | +0.0054 [+0.0029, +0.0080] |
| Earlier seasons' half-life 350 days | +0.0013 [−0.0032, +0.0055] | −0.0049 [−0.0086, −0.0011] |
| … 1400 | +0.0006 [−0.0025, +0.0039] | +0.0036 [+0.0008, +0.0063] |
| Weight kept per season 0.65 | +0.0007 [−0.0022, +0.0034] | −0.0033 [−0.0058, −0.0008] |
| … 0.90 | +0.0001 [−0.0018, +0.0022] | +0.0024 [+0.0006, +0.0042] |
| Player ridges halved | +0.0004 [−0.0046, +0.0055] | −0.0008 [−0.0063, +0.0048] |
| … doubled | +0.0017 [−0.0033, +0.0066] | +0.0016 [−0.0034, +0.0066] |
| Team ridge 2,500 | +0.0007 [−0.0070, +0.0080] | −0.0120 [−0.0175, −0.0065] |
| … 40,000 | +0.0011 [−0.0017, +0.0040] | +0.0062 [+0.0040, +0.0085] |
| Playoff weight 0.5 | +0.0001 [−0.0012, +0.0015] | −0.0007 [−0.0019, +0.0004] |
| … 2 | +0.0002 [−0.0021, +0.0026] | +0.0016 [−0.0003, +0.0035] |
| Head training half-life 3 seasons | +0.0034 [−0.0031, +0.0098] | +0.0042 [−0.0036, +0.0122] |
| … 6 | +0.0006 [−0.0030, +0.0041] | +0.0011 [−0.0029, +0.0052] |
| Training margins clipped at 35 | −0.0015 [−0.0056, +0.0026] | +0.0116 [+0.0036, +0.0197] |
| … 25 | +0.0061 [−0.0098, +0.0219] | +0.0580 [+0.0292, +0.0873] |
| Side-column ridge × 0.3 | +0.0073 [+0.0002, +0.0167] | −0.0001 [−0.0028, +0.0032] |
| … × 3 | −0.0017 [−0.0078, +0.0041] | +0.0028 [−0.0013, +0.0067] |
| SDV minus xRAPM column | +0.0009 [−0.0010, +0.0028] | +0.0011 [−0.0017, +0.0039] |
| Team form, 10 games | +0.0019 [−0.0059, +0.0094] | −0.0143 [−0.0226, −0.0064] |
| … 30 games | +0.0011 [−0.0064, +0.0085] | −0.0166 [−0.0252, −0.0081] |
| Fast xRAPM column | +0.0018 [−0.0019, +0.0055] | −0.0011 [−0.0032, +0.0008] |
| Roster shape | +0.0053 [−0.0005, +0.0110] | −0.0014 [−0.0096, +0.0070] |
| Boosted trees on v10's errors | +0.0605 [+0.0278, +0.0935] | +0.0134 [−0.0176, +0.0450] |
| Boosted trees, half and half with v10 | +0.0222 [+0.0012, +0.0438] | +0.0124 [−0.0055, +0.0306] |

- **The settings are flat.** Most rating changes move error by less than 0.002, so v10 is not badly tuned.
- **Trees are worse.** This tree setup did not improve on the small linear model. Other setups were not tried.
- **Three things helped later but not while choosing:** team form, a looser team ridge, and faster forgetting of old seasons. Taking them
  now would be choosing on the answer. All three say recent team results deserve more weight, so they are fair candidates to
  register for a future sealed test.

## Differences from the protocol

- `H4` was meant to let the head move weight between xRAPM and SDV. It adds a raw SDV-minus-xRAPM column instead. From 2021-22 on,
  that is not the same as changing v10's scale-matched family weights.
- `H1` and `H3` change only the head's first stage. The small second stage keeps v10's weights and penalty.

## Limits

- All these seasons had been seen before in this project. The first round's later results were seen before the second was written.
- Before 2021-22, v10 runs without its six older published-model arms.
- v10's own design was chosen partly on 2021-22 and 2022-23, which flatters it there.

## Reproduce

`bil.evaluation.m12_strength.capture` saves v10's solver inputs once, in about 90 seconds. The re-solver matches v10's margins to 1e-12 and
takes 23 seconds for ten seasons. Then `python -m bil.evaluation.m12_strength_run choose`, then `report`, then
`python -m bil.evaluation.m12_strength_learners`.
