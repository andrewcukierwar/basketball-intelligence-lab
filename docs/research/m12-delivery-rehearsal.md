# Offline delivery rehearsal (#540)

Run `PYTHONPATH=src python -m bil.evaluation.m12_rehearsal` with Python and
the OpenSSL command-line tool on PATH (EC P-256, SHA-256). The entry point
creates and discards a new temporary root and fixture key. It has no data
arguments, networking, collector, persistent service, live write or #44 path.

## What is being tested

The registration is a trusted grader input containing the expected games,
schedule revisions and arm pins. The synthetic model digests bind the control
and fixture, delivery, snapshot, report and box source files, arm, strict mode and one-minute fixture setting.
The schedule is signed before the first origin, after the schedule evidence
is available. A fresh witness process for each request receives a slot and
bytes. Its clock is sampled after hashing the complete bytes. This is the
freeze time of the commitment. Acknowledgement follows signing and durable
publication. The separate reader uses the public key retained at setup.

For each game the [#539 snapshot](m12-pregame-input-snapshot-539.md) must
have two strictly usable teams. The rehearsal builds the existing #170
rolling baseline and proportional control with a single absence, plus a
distinct fixture that transfers one minute between two eligible players.
It records completion after all three predictions. Input evidence binds
the snapshot (including roster, schedule and report parents) and prior box
digests. Missing or inconsistent parents prevent submission in this fixture.
This exercises the supported path only. #544 needs explicit treatment of
fallback predictions and usable coverage on the full schedule.

One slot per game atomically seals all three forecasts. Each ID commits
to its arm and model/configuration, minutes, input digest, schedule,
origin, completion and registered denominator receipt. Every arm shares
the same signed envelope so no partial set can qualify. The grader rebuilds
the expected input pins in a separate pass using the same fixture, input and
ID helpers. This detects drift from those inputs but shares implementation
risk with the writer. It verifies signatures,
IDs, team budgets, arm membership, scheduled deadline and actual tip.
Grading checks origin ≤ generation ≤ freeze ≤ scheduled tip − 25 minutes
and freeze < independently supplied actual tip. Missing actual tip withholds
the game. A later tip cannot rescue a late delivery. All clocks here,
including the simulated actual tips, are rehearsal evidence only.

The trusted schedule fixes membership. The reader supports one supplied
same-ID correction known by both old and new origins if the registration
predates both. This fixture withholds team or orientation changes. Extra
delivery keys raise a warning and stay outside the denominator. A post-origin change invalidates the game without reopening
the slot. Missing, cancelled or unseen inputs cannot shrink the denominator.
A real multi-revision timeline, cancellations and window boundaries still
require the #539 audit and #544 enrollment rules.

## Recovery and limits

As in #44, stage and sync before publication. Here an atomic hard link
within the same filesystem prevents replacement, including racing writers.
Sync the directory before returning. A pre-link failure leaves no committed
slot and any retry receives a fresh clock. After publication, retry only
identical bytes. A caller without the original payload can recover the
receipt by slot with the public key. A missing or unverifiable slot gives
no recovery credit. Never regenerate the payload with a new timestamp. A duplicate entry in the grading feed fails. Unverifiable
receipts count as failures. Halt any prospective use if recovery ever
changes a sealed prediction.

In one local run, 15 simultaneous starts (30 synthetic teams queued
serially, 45 predictions) reached the last acknowledgement in 0.526 s,
with 299.485 s minimum signed slack. A fresh-process identical retry took
0.027 s. Parent plus largest child peak RSS was 94.92 MiB (sum of
getrusage high-water marks, an estimate rather than simultaneous sampling
of the process tree). Partial input and conflicting retry were rejected.
The separate fault run admitted 11/15, with one missing, one duplicate,
one truncated receipt and one invalid correction. Boundary cases including
late freezes and early actual tips are deterministic tests.

The measured fixture fits the 240 s delivery and 4 GiB budgets on this host.
It omits cold daily builds, real data volumes, model fitting, remote service
latency and outages. It cannot establish live resource compliance.

## Maintainer boundary

The offline operation is to run the temporary rehearsal or tests and inspect
counts. There is no installation or live enrollment here. The independent
process verifies the receipt mechanics only. The local operator owns the
clock, key and filesystem and could replace them. Before prospective use,
require separately controlled append-only slots, independently pinned public
key and clock evidence, an external denominator and receipts, verified
#538 actual tips, current rolling history and independent #544 review.
Keep any authorized monitoring to receipt counts, preserve the first sealed
bytes on retries and record missed deadlines. Never backfill a prediction,
move the origin or edit the #44 series.
