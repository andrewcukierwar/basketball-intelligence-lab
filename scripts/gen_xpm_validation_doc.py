"""Generate docs/research/xpm-validation.md from docs/research/xpm-validation-v1.json."""

import json

J = json.load(open("docs/research/xpm-validation-v1.json"))
N = J["native"]["results"]
S = J["shared"]
G, V = "outer_gold_2023_25", "silver_2025_26"
FZ = json.load(open("docs/research/xpm-freeze-v1.json"))


def sg(x, d=2):
    return f"{x:+,.{d}f}"


def ci(c, d=2):
    return f"[{sg(c[0], d)}, {sg(c[1], d)}]"


def f(x, d=2):
    return f"{x:,.{d}f}"


def vd(v):
    return {"better": "better", "worse": "worse", "inconclusive": "inconclusive"}[v]


def delta_cell(p, key="game", d=2):
    v = p.get("verdict") or (
        "better" if p["ci95_game"][1] < 0 else "worse" if p["ci95_game"][0] > 0 else "inconclusive"
    )
    mark = "**" if v in ("better", "worse") else ""
    return f"{mark}{sg(p['delta'], d)} {ci(p['ci95_game'], d)}{mark} {v}"


def gdelta_cell(p, d=2):
    v = p["verdict_game"]
    mark = "**" if v in ("better", "worse") else ""
    return f"{mark}{sg(p['mse_delta'], d)} {ci(p['mse_ci95_game'], d)}{mark} {v}"


def week_cell(p, d=2):
    return f"{sg(p['mse_delta'], d)} {ci(p['mse_ci95_week'], d)} {p['verdict_week']}"


P = lambda c: N[c]["possession"]  # noqa: E731
GM = lambda c: N[c]["game"]  # noqa: E731

out = []
w = out.append

arms = ["w2-0", "w2-50", "raw", "ctx-base", "prior-box", "static", "stack-poss"]
variants = ["overlap-off", "overlap-cos", "b2b-refit", "b2b-off"]
gold_all, silv_all = P(G)["all"], P(V)["all"]
gm_g, gm_s = GM(G), GM(V)

w("# xPM validation on the M11 harness (#355)\n")
w(
    f"This is the preregistered validation of [specification §7](xpm-methodology.md#7-preregistered-evaluation-for-355), run on the M11 harness. The ratings are the private `xpm-stack-v2` build ([xpm-stack.md](xpm-stack.md)). The freeze record is [xpm-freeze-v1.json](xpm-freeze-v1.json), committed at `f294cf0` before any outcome dated 2023-07-01 or later was scored. The run used that commit's source tree and freeze hash `{J['freeze_sha256'][:8]}…{J['freeze_sha256'][-4:]}`. The machine-readable results are in [xpm-validation-v1.json](xpm-validation-v1.json), built by `bil.models.xpm.report` from the private run outputs.\n"
)
w("**Evidence class.** Every result is **Experimental**:")
w("- Gold 2023–25 was previously inspected and Silver 2025–26 is development-exposed (ADR-0051).")
w(
    "- Every fitted quantity (RAPM hyperparameters, prior α, stack weights, h, b̂, the stability ridge) uses data before 2023-07-01. γ, γ′, the ridge strength and the native game-view margin heads were fit on games that include 2021–23, so they carry the development-period label."
)
w(
    "- Every arm except `b2b-refit` and `b2b-off` scores its native game view with the forecast-layer B2B coefficient −1.70 and carries the overlapping-external-constant label: X2 fit that constant on 2016–17 to 2025–26, which overlaps both evaluation cohorts."
)
w(
    "- No published xPM, EPM or other output was used. The optional post-freeze agreement diagnostic against published XPM ratings was **not done**."
)
w(
    '- Nothing was tuned on Gold or Silver. Any "better" verdict is a statement about these two cohorts only.\n'
)

w("## Design\n")
w("| Item | Value |")
w("| --- | --- |")
w(
    "| Arms | `xpm` (primary), `w2-0`, `w2-50`, `raw`, `ctx-base`, `prior-box`, `stack-poss`, `static`. Game-layer variants of `xpm`: `overlap-off`, `overlap-cos`, `b2b-refit`, `b2b-off`. |"
)
w("| Not run | `gt-weight` and `foul-wide` (see [Not done](#not-done)). |")
w(
    "| Native possession predictor (decides luck, game state, prior, refresh) | level + ΣoXPM(offense) − ΣdXPM(defense), per 100. The level is M11's lag-1 LEBRON v2 `classic_A` `recent:30` head, reused without reselection. No context or home term. Unrated players get 0. |"
)
w(
    "| Native game view (decides stack objective, overlap, B2B, external claim) | The #354 forecast table's team-game signal, (pace/100)·(T_home − T_away) + home edge, with T = core − γ·penalty + b·B2B and unrated projected minutes at −2 per 100. An OLS margin head with Gaussian scale per scored layer, fit on the 2021–22 and 2022–23 regular-season games on the b̂ layer. Scored on M11's projected-minutes game keys. The heads are in-sample on 2021–23 signals, whose pre-2023 parents were shrunk onto the 2022–23 weights by the stability ridge, so the 2021–23 fit is optimistic and the head carries the development label. |"
)
w(
    "| Shared M11 views (secondary) | `bil.evaluation.m11_run.run` on canonical exports, with `xpm*` unrated minutes at −2 through a wrapper of the canonical loader (no harness edit). |"
)
w(
    f"| Scored | DARKO's exact possessions and games. Gold: {gold_all['possessions']:,} possessions in {gold_all['games']:,} games, {gm_g['games']:,} game keys. Silver: {silv_all['possessions']:,} possessions in {silv_all['games']:,} games, {gm_s['games']:,} game keys. Unrated player slots in the native view: {P(G)['cold_slots']['xpm']:,} (Gold) and {P(V)['cold_slots']['xpm']:,} (Silver) for `xpm`. |"
)
w(
    "| Decision rule | An arm improves only if the game-clustered 95% interval (2,000 resamples, seed 2023) of the paired difference (arm − `xpm` or model − reference) lies entirely below 0. No multiplicity correction. |"
)
w(
    f"| Run | Native: {f(J['native']['runtime_seconds'], 0)} s, {f(J['native']['peak_memory_mib'] / 1024, 1)} GiB peak. Shared: {f(S['runtime_seconds'], 0)} s, {f(S['peak_memory_mib'] / 1024, 1)} GiB peak (from the run outputs). |"
)
w("")
w(
    '**Reading the ablation tables.** Every delta is *arm minus `xpm`*, so a negative delta means the arm predicts better than the primary. An arm is "better" only if its whole game-clustered interval is below 0, "worse" if the whole interval is above 0. An `xpm` mechanism counts as a gain only if the ablation arm is **worse** on the decision metric in Gold (an Original reading of §7\'s "improve their decision metric in Gold"). `xpm` keeps its registered design regardless (project plan rule 3).\n'
)

# --- Decision table ----------------------------------------------------------------
w("## Decision summary (Gold decides; Silver reported alongside)\n")
w(
    "Possession-MSE deltas are points² per 100 possessions in the native view (all regular-season possessions). Game deltas are margin MSE in points² per game in the native game view, game-clustered 95% interval. Bold marks an interval that excludes 0.\n"
)
w(
    "| Mechanism | Arm | Decision metric | Gold Δ vs `xpm` | Silver Δ vs `xpm` | `xpm` mechanism in Gold |"
)
w("| --- | --- | --- | --- | --- | --- |")


def mech(name, arm, metric, gp, sp):
    v = gp["verdict"] if "verdict" in gp else gp["verdict_game"]
    if arm == "overlap-off":
        res = "no gain (identical to `xpm`: γ = 0)"
    elif v == "worse":
        res = "gain (arm is worse)"
    elif v == "better":
        res = "no gain (arm is better)"
    else:
        res = "no gain shown (inconclusive)"
    cell = delta_cell if "verdict" in gp else gdelta_cell
    scell = delta_cell if "verdict" in sp else gdelta_cell
    w(f"| {name} | `{arm}` | {metric} | {cell(gp)} | {scell(sp)} | {res} |")


A = lambda c, a, view="all": P(c)[view]["ablations"][a]  # noqa: E731
GP = lambda c, a: GM(c)["paired"][a]  # noqa: E731
mech("2PA luck 25% vs 0%", "w2-0", "possession MSE", A(G, "w2-0"), A(V, "w2-0"))
mech("2PA luck 25% vs 50%", "w2-50", "possession MSE", A(G, "w2-50"), A(V, "w2-50"))
mech("Luck adjustment vs raw", "raw", "possession MSE", A(G, "raw"), A(V, "raw"))
mech("Full game-state controls", "ctx-base", "possession MSE", A(G, "ctx-base"), A(V, "ctx-base"))
mech(
    "Demographic, draft, height prior",
    "prior-box",
    "possession MSE",
    A(G, "prior-box"),
    A(V, "prior-box"),
)
mech("In-season refresh", "static", "possession MSE", A(G, "static"), A(V, "static"))
mech(
    "Future-margin vs possession tuning",
    "stack-poss",
    "game margin MSE",
    GP(G, "stack-poss"),
    GP(V, "stack-poss"),
)
mech(
    "Overlap penalty (load)",
    "overlap-off",
    "game margin MSE",
    GP(G, "overlap-off"),
    GP(V, "overlap-off"),
)
mech(
    "Overlap penalty (cosine, experimental)",
    "overlap-cos",
    "game margin MSE",
    GP(G, "overlap-cos"),
    GP(V, "overlap-cos"),
)
mech("B2B −1.70 vs b̂", "b2b-refit", "game margin MSE", GP(G, "b2b-refit"), GP(V, "b2b-refit"))
mech("B2B −1.70 vs off", "b2b-off", "game margin MSE", GP(G, "b2b-off"), GP(V, "b2b-off"))
w("")
sp_g, sp_s = A(G, "stack-poss"), A(V, "stack-poss")
w(
    f"Two direction reversals worth stating plainly. First, `stack-poss` is **better** than `xpm` on possession MSE in Gold ({sg(sp_g['delta'])} {ci(sp_g['ci95_game'])}) and Silver ({sg(sp_s['delta'])} {ci(sp_s['ci95_game'])}), which is its own objective, but worse on the decision metric for the stack objective, game margin MSE. So future-margin tuning shows a Gold gain on its own metric and loses on possession prediction. Second, `prior-box` and `w2-0` are **better** than `xpm` on Gold game margin MSE ({sg(GP(G, 'prior-box')['mse_delta'])} {ci(GP(G, 'prior-box')['mse_ci95_game'])} and {sg(GP(G, 'w2-0')['mse_delta'])} {ci(GP(G, 'w2-0')['mse_ci95_game'])}), which is not their decision metric (§7 assigns them to possession MSE, where they are inconclusive), and neither is better on Silver game MSE. They are reported as secondary readings, not as reasons to change the primary.\n"
)

w("### Baselines, external claim and falsification checks\n")
b = lambda c, n: GM(c)["paired"][n]  # noqa: E731
w("| Check | Gold | Silver | Reading |")
w("| --- | --- | --- | --- |")
shm = lambda c: S["cohorts"][c]["possessions"]["context_matched"]["paired"]  # noqa: E731
w(
    f"| `xpm` − `hca`, possession MSE (shared matched view) | {delta_cell(shm(G)['xpm_minus_hca'])} | {delta_cell(shm(V)['xpm_minus_hca'])} | `xpm` beats `hca` |"
)
w(
    f"| `xpm` − `hca`, game margin MSE | {gdelta_cell(b(G, 'xpm_vs_hca'))} | {gdelta_cell(b(V, 'xpm_vs_hca'))} | `xpm` beats `hca` |"
)
w(
    f"| `xpm` − `team_daily`, game margin MSE | {gdelta_cell(b(G, 'xpm_vs_team_daily'))} | {gdelta_cell(b(V, 'xpm_vs_team_daily'))} | beats it in Gold; inconclusive in Silver |"
)
w(
    f"| `xpm` − `darko_dpm`, game margin MSE (external claim) | {gdelta_cell(b(G, 'xpm_vs_darko_dpm'))} | {gdelta_cell(b(V, 'xpm_vs_darko_dpm'))} | native view only: better in both cohorts. In the shared ratings-only view the Gold difference is not significant (see below) |"
)
w(
    f"| `xpm` − `ei_daily`, game margin MSE | {gdelta_cell(b(G, 'xpm_vs_ei_daily'))} | {gdelta_cell(b(V, 'xpm_vs_ei_daily'))} | better than BIL's R1 EPM replication (`ei_daily`), which says nothing about published EPM |"
)
w(
    f"| `xpm` − `lebron`, possession MSE (native) | {delta_cell(gold_all['structural']['xpm_vs_lebron'])} | {delta_cell(silv_all['structural']['xpm_vs_lebron'])} | better in Gold, inconclusive in Silver |"
)
dr = J["luck_drift_per_100"]
w(
    f"| Luck drift, `w25` (max abs over 2023–24 to 2025–26) | {f(max(abs(dr[s]['w25']) for s in dr), 3)} per 100 | | below 0.2 in every season and weight; nothing flagged |"
)
w(
    "| Stack instability (§3.6) | in-season margin-tuned stack tripped the rule before the freeze | | both weight sets are in [xpm-stack-v2.json](xpm-stack-v2.json) and the freeze record |"
)
w("")
w(
    "The luck rows read as follows: the 25% 2PA weight does not count as an xPM gain over FT+3PA-only (`w2-0` is inconclusive on possession MSE and better on Gold game MSE). The luck adjustment as a whole beats raw targets in Gold, and 25% beats 50%.\n"
)
w(
    f"Caveats on the external-claim row. `xpm`'s native game view uses the forecast layer with B2B −1.70 (an external constant fit on overlapping seasons), #39 projected minutes and its own margin head fit on 2021–23; `darko_dpm` and `ei_daily` go through M11's shared game view, which has no B2B term. The shared ratings-only comparison in [Shared M11 views](#shared-m11-views) removes that layer: the projected-minutes `xpm` − `darko_dpm` RMSE difference is {sg(S['cohorts'][G]['games']['projected']['paired']['xpm_minus_darko_dpm']['rmse_delta'], 3)} {ci(S['cohorts'][G]['games']['projected']['paired']['xpm_minus_darko_dpm']['rmse_ci95_game'], 3)} in Gold (includes 0) and {sg(S['cohorts'][V]['games']['projected']['paired']['xpm_minus_darko_dpm']['rmse_delta'], 3)} {ci(S['cohorts'][V]['games']['projected']['paired']['xpm_minus_darko_dpm']['rmse_ci95_game'], 3)} in Silver. Since `b2b-refit` is indistinguishable from `xpm` in Gold, the native advantage is not attributable to the −1.70 constant (the native and shared views also differ in heads and minutes source). This is a statement about BIL's replication, not about xPM itself.\n"
)

# --- Native possession ----------------------------------------------------------------
w("## Native possession view\n")
w(
    "Possession MSE against unadjusted actual points, lower is better. DARKO and EI native heads include a fitted context term, so they are shown without a verdict.\n"
)
order = sorted(gold_all["mse"], key=lambda m: gold_all["mse"][m])
w(
    "| Model | Gold all | Gold days 0–14 | Gold after day 14 | Silver all | Silver days 0–14 | Silver after day 14 |"
)
w("| --- | --- | --- | --- | --- | --- | --- |")
for m in order:
    row = [
        f(P(c)[v]["mse"][m]) if m in P(c)[v]["mse"] else "n/a"
        for c in (G, V)
        for v in ("all", "days_0_14", "after_day_14")
    ]
    bold = "**" if m == "xpm" else ""
    w(f"| {bold}`{m}`{bold} | " + " | ".join(row) + " |")
w("")
w(
    f"Gold has {gold_all['possessions']:,} possessions in {gold_all['games']:,} games ({P(G)['days_0_14']['possessions']:,} in {P(G)['days_0_14']['games']:,} games in days 0–14). Silver has {silv_all['possessions']:,} in {silv_all['games']:,} ({P(V)['days_0_14']['possessions']:,} in {P(V)['days_0_14']['games']:,} in days 0–14).\n"
)
w("### Ablations, arm minus `xpm`\n")
w(
    "| Arm | Gold all | Gold days 0–14 | Gold after day 14 | Silver all | Silver days 0–14 | Silver after day 14 |"
)
w("| --- | --- | --- | --- | --- | --- | --- |")
for a in arms:
    w(
        f"| `{a}` | "
        + " | ".join(
            delta_cell(A(c, a, v)) for c in (G, V) for v in ("all", "days_0_14", "after_day_14")
        )
        + " |"
    )
w("")
w("Days 0–14 and after day 14 are reported and do not decide.\n")
w("### Structural head-to-heads, `xpm` minus comparator\n")
w("| Pair | Gold all | Gold days 0–14 | Gold after day 14 | Silver all |")
w("| --- | --- | --- | --- | --- |")
for name, label in (
    ("xpm_vs_lebron", "`lebron` (lag-1)"),
    ("xpm_vs_lebron_same_day", "`lebron_native` (same-day)"),
    ("xpm_vs_openrapm", "`openrapm`"),
    ("xpm_vs_bpm2", "`bpm_bpm2`"),
    ("xpm_vs_pipm_classic", "`pipm_classic`"),
):
    cells = [
        delta_cell(P(G)[v]["structural"][name]) for v in ("all", "days_0_14", "after_day_14")
    ] + [delta_cell(P(V)["all"]["structural"][name])]
    w(f"| {label} | " + " | ".join(cells) + " |")
w("")
w("### Rookie, low-minute, established and traded slices (native)\n")
w(
    "Possession MSE on the slices from the M11 harness's segment rule. `rookie` is a possession with any rookie on the floor, `low_minute` any player who averaged under 15 minutes the previous season, `traded` any player after a mid-season team change. `xpm` minus `lebron` in the last columns.\n"
)
w(
    "| Slice | Gold possessions | Gold `xpm` | Gold `lebron` | Gold `xpm` − `lebron` | Silver possessions | Silver `xpm` | Silver `lebron` | Silver `xpm` − `lebron` |"
)
w("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
for seg in ("rookie", "low_minute", "established", "traded"):
    cells = []
    for c in (G, V):
        s = P(c)["segments"][seg]
        cells += [
            f"{s['possessions']:,}",
            f(s["mse"]["xpm"]),
            f(s["mse"]["lebron"]),
            delta_cell(s["structural"]["xpm_vs_lebron"]),
        ]
    w(f"| {seg} | " + " | ".join(cells) + " |")
w("")
w("Arm ablations on the rookie and low-minute slices (arm minus `xpm`):\n")
w("| Arm | Gold rookie Δ | Gold low-minute Δ | Silver rookie Δ | Silver low-minute Δ |")
w("| --- | --- | --- | --- | --- |")
for a in arms:
    cells = [
        delta_cell(P(c)["segments"][seg]["ablations"][a])
        for c in (G, V)
        for seg in ("rookie", "low_minute")
    ]
    w(f"| `{a}` | " + " | ".join(cells) + " |")
w("")
w(
    "Shared-view slices (context matched, `xpm` minus reference) are in [Shared M11 views](#shared-m11-views).\n"
)
w("### By season\n")
w("| Season | `xpm` | `lebron` | `darko_dpm` | `ei_daily` | `xpm` − `lebron` |")
w("| --- | --- | --- | --- | --- | --- |")
for c in (G, V):
    for s, blk in P(c)["by_season"].items():
        yr = f"{s}-{(int(s) + 1) % 100:02d}"
        w(
            f"| {yr} | {f(blk['mse']['xpm'])} | {f(blk['mse']['lebron'])} | {f(blk['mse']['darko_dpm'])} | {f(blk['mse']['ei_daily'])} | {delta_cell(blk['structural']['xpm_vs_lebron'])} |"
        )
w("")

# --- Native game ----------------------------------------------------------------
w("## Native game view (projected minutes)\n")
w(
    "Margin MSE in points² per game on M11's projected-minutes game keys, lower is better. The `xpm` row is the primary. Log loss, Brier and calibration come from the same predictions. Calibration is a logistic fit of outcomes on the predicted log-odds: the ideal intercept is 0 and slope 1.\n"
)
gorder = sorted(gm_g["arms"], key=lambda m: gm_g["arms"][m]["margin_mse"])
w(
    "| Model | Gold MSE | Gold RMSE | Gold log loss | Gold Brier | Gold cal. intercept | Gold cal. slope | Silver MSE | Silver RMSE | Silver log loss | Silver Brier |"
)
w("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
for m in gorder:
    a, s = gm_g["arms"][m], gm_s["arms"][m]
    bold = "**" if m == "xpm" else ""
    w(
        f"| {bold}`{m}`{bold} | {f(a['margin_mse'])} | {f(a['margin_rmse'], 3)} | {f(a['log_loss'], 4)} | {f(a['brier'], 4)} | {sg(a['calibration']['intercept'], 3)} | {f(a['calibration']['slope'], 3)} | {f(s['margin_mse'])} | {f(s['margin_rmse'], 3)} | {f(s['log_loss'], 4)} | {f(s['brier'], 4)} |"
    )
w("")
w(
    f"Gold has {gm_g['games']:,} games and Silver {gm_s['games']:,}. The `xpm-` variants share `xpm`'s ratings and differ only in the forecast layer. `overlap-off` equals `xpm` exactly because γ for `overlap-load` fit to 0.\n"
)
w("### Game ablations and head-to-heads, model minus reference\n")
w(
    "Margin MSE delta with game-clustered (decides) and week-clustered intervals. References are `xpm` for the arms and variants, and the named comparator otherwise.\n"
)
w(
    "| Pair | Gold, game-clustered | Gold, week-clustered | Silver, game-clustered | Silver, week-clustered |"
)
w("| --- | --- | --- | --- | --- |")
names = [*arms, *variants]
labels = {n: f"`xpm-{n}` − `xpm`" for n in names}
for n in names:
    key = n
    w(
        f"| {labels[n]} | {gdelta_cell(GP(G, key))} | {week_cell(GP(G, key))} | {gdelta_cell(GP(V, key))} | {week_cell(GP(V, key))} |"
    )
for n in (
    "hca",
    "team_daily",
    "ei_daily",
    "darko_dpm",
    "lebron",
    "openrapm",
    "bpm_bpm2",
    "pipm_classic",
):
    key = f"xpm_vs_{n}"
    w(
        f"| `xpm` − `{n}` | {gdelta_cell(GP(G, key))} | {week_cell(GP(G, key))} | {gdelta_cell(GP(V, key))} | {week_cell(GP(V, key))} |"
    )
w("")
w(
    "RMSE and log-loss deltas with their intervals are in the JSON (`native.results.<cohort>.game.paired`).\n"
)

# --- Shared ------------------------------------------------------------------------
w("## Shared M11 views\n")
w(
    "`m11_run.run` on the same snapshots: shared context head plus mean-centered ratings, matched daily margin heads fit on 2021–23 with minutes and pace fixed. These views contain player ratings only, so they cannot test overlap or B2B. `xpm*` unrated minutes carry −2 here.\n"
)
w("### Possession MSE, context-matched view, `xpm` minus reference\n")
w("| Reference | Gold | Silver |")
w("| --- | --- | --- |")
for r in ("hca", "team_daily", "ei_daily", "darko_dpm"):
    w(
        f"| `{r}` | {delta_cell(shm(G)[f'xpm_minus_{r}'])} | {delta_cell(shm(V)[f'xpm_minus_{r}'])} |"
    )
w("")
mm = lambda c: S["cohorts"][c]["possessions"]["context_matched"]["mse"]  # noqa: E731
mf = lambda c: S["cohorts"][c]["possessions"]["context_free"]["mse"]  # noqa: E731
w("| Model | Gold matched | Gold free | Silver matched | Silver free |")
w("| --- | --- | --- | --- | --- |")
for m in sorted(mm(G), key=lambda k: mm(G)[k]):
    w(f"| `{m}` | {f(mm(G)[m])} | {f(mf(G)[m])} | {f(mm(V)[m])} | {f(mf(V)[m])} |")
w("")
w(
    "### Rookie, low-minute, established and traded slices (shared matched view), `xpm` minus reference\n"
)
w("| Slice | Reference | Gold | Silver |")
w("| --- | --- | --- | --- |")
for seg in ("rookie", "low_minute", "established", "traded"):
    for r in ("hca", "ei_daily", "darko_dpm"):
        gs = S["cohorts"][G]["possessions"]["context_matched"]["segments"][seg]["paired"][
            f"xpm_minus_{r}"
        ]
        ss = S["cohorts"][V]["possessions"]["context_matched"]["segments"][seg]["paired"][
            f"xpm_minus_{r}"
        ]
        w(f"| {seg} | `{r}` | {delta_cell(gs, d=1)} | {delta_cell(ss, d=1)} |")
w("")
w("### Game views, margin RMSE and `xpm` minus reference\n")
w(
    "RMSE deltas in points with game-clustered 95% intervals. The shared views use the harness heads, not `xpm`'s native heads.\n"
)
w(
    "| View | Cohort | `xpm` RMSE | `darko_dpm` RMSE | `ei_daily` RMSE | `team_daily` RMSE | `hca` RMSE | `xpm` − `darko_dpm` | `xpm` − `ei_daily` | `xpm` − `team_daily` |"
)
w("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
for slot in ("projected", "actual", "actual_established"):
    for c, label in ((G, "Gold"), (V, "Silver")):
        g = S["cohorts"][c]["games"][slot]

        def pr(r, g=g):
            p = g["paired"][f"xpm_minus_{r}"]
            return f"{sg(p['rmse_delta'], 3)} {ci(p['rmse_ci95_game'], 3)}"

        w(
            f"| {slot} | {label} | {f(g['arms']['xpm']['margin_rmse'], 3)} | {f(g['arms']['darko_dpm']['margin_rmse'], 3)} | {f(g['arms']['ei_daily']['margin_rmse'], 3)} | {f(g['arms']['team_daily']['margin_rmse'], 3)} | {f(g['arms']['hca']['margin_rmse'], 3)} | {pr('darko_dpm')} | {pr('ei_daily')} | {pr('team_daily')} |"
        )
w("")
w("### Playoffs (held regular-season checkpoint)\n")
w(
    "Context-matched possession MSE, `xpm` minus reference. Playoff game-view results are in the JSON (`shared.cohorts.<cohort>_playoffs.games`). Playoff samples are small and every interval is wide; none of this decides anything.\n"
)
w(
    "| Cohort | `xpm` − `hca` possession | `xpm` − `team_daily` possession | `xpm` − `ei_daily` possession | `xpm` − `darko_dpm` possession |"
)
w("| --- | --- | --- | --- | --- |")
for c, label in ((G + "_playoffs", "Gold playoffs"), (V + "_playoffs", "Silver playoffs")):
    pp = S["cohorts"][c]["possessions"]["context_matched"]["paired"]
    w(
        f"| {label} | "
        + " | ".join(
            delta_cell(pp[f"xpm_minus_{r}"], d=1)
            for r in ("hca", "team_daily", "ei_daily", "darko_dpm")
        )
        + " |"
    )
w("")

# --- Stability -------------------------------------------------------------------
w("## Year-to-year stability and next-season RAPM\n")
w(
    "Both come from the M11 shared scorer on end-of-regular-season snapshots. Year-to-year is the Pearson correlation of total rating between consecutive seasons on the players rated in both; next-season RAPM is the correlation of total rating with the #28 independent RAPM of the following season (≥ 250 possessions per role) on the players in common. These are descriptive; they do not decide.\n"
)
y2y = S["year_to_year"]
nsr = S["next_season_rapm"]
models = [
    "xpm",
    "xpm-w2-0",
    "xpm-w2-50",
    "xpm-raw",
    "xpm-ctx-base",
    "xpm-prior-box",
    "xpm-stack-poss",
    "xpm-static",
    "lebron",
    "darko_dpm",
    "ei_daily",
    "openrapm",
    "bpm_bpm2",
    "pipm_classic",
]
w(
    "| Model | Year-to-year 2023→24 | Year-to-year 2024→25 | Next-season RAPM, 2023 | Next-season RAPM, 2024 |"
)
w("| --- | --- | --- | --- | --- |")
for m in models:
    w(
        f"| `{m}` | {f(y2y['2024'][m]['total'], 3)} | {f(y2y['2025'][m]['total'], 3)} | {f(nsr['2023']['pearson'][m]['total'], 3)} | {f(nsr['2024']['pearson'][m]['total'], 3)} |"
    )
w("")
w(
    "Player counts for year-to-year 2023→24 and 2024→25: "
    + "; ".join(
        f"`{m}` {y2y['2024'][m]['players']:,} and {y2y['2025'][m]['players']:,}" for m in models
    )
    + ".\n"
)
w(
    f"Players in common (xpm): year-to-year {y2y['2024']['xpm']['players']} and {y2y['2025']['xpm']['players']}; next-season RAPM {nsr['2023']['players']} and {nsr['2024']['players']}. Offense and defense correlations are in the JSON. Player sets differ by model (each correlation uses the players that model rates in both seasons; counts above), so cross-model year-to-year comparisons are only indicative, and no common-set recomputation was done (it would be a new post-freeze analysis). `xpm` has lower year-to-year correlations than `darko_dpm` and `lebron` on those sets, and `static` (season-ahead only) predicts next-season RAPM worse than the in-season arms in both years.\n"
)

# --- Parameters -------------------------------------------------------------------
w("## Frozen parameters and the overlap and B2B layer\n")
fp = J["frozen_parameters"]
sp = J["selected_parameters"]
w(
    f"Selected before 2023-07-01: RAPM half-life {int(sp['rapm_half_life_days'])} days, offense ridge {int(sp['rapm_offense_ridge']):,}, defense ridge {int(sp['rapm_defense_ridge']):,}; prior α {sp['prior_alpha']['ahead/off']:g} (offense) and {sp['prior_alpha']['ahead/def']:g} (defense). The 2022 parent drives every 2023+ output. The ridge on the in-season stack leaves the 2022 parent's weights, h and b̂ unchanged, so the unregularized and regularized final weights coincide (both are in the freeze record).\n"
)
w(
    "| Arm | γ (`overlap-load`) | unconstrained γ | γ′ (`overlap-cos`, ridge parents) | γ′ (plain parents) | b̂ in-season | b̂ season-ahead | h in-season |"
)
w("| --- | --- | --- | --- | --- | --- | --- | --- |")
for arm in ("xpm", "w2-0", "w2-50", "raw", "ctx-base", "prior-box", "stack-poss", "static"):
    e = fp[arm]
    ins = e.get("inseason", {}).get("plain") if isinstance(e.get("inseason"), dict) else None
    ah = (
        e["ahead"]["plain"]
        if isinstance(e.get("ahead"), dict)
        else {"b_hat": fp["xpm"]["ahead"]["plain"]["b_hat"]}
    )
    gl = {"b": ins["b_hat"] if ins else None, "h": ins["h"] if ins else None}
    w(
        f"| `{arm}` | {f(e['gamma_load'], 3)} | {f(e['gamma_load_unconstrained'], 2)} | {f(e['gamma_cos'], 2)} | {f(e['plain_parents']['gamma_cos'], 2)} | {f(gl['b'], 3) if gl['b'] is not None else 'see note'} | {f(ah['b_hat'], 3) if ah['b_hat'] is not None else 'see note'} | {f(gl['h'], 3) if gl['h'] is not None else 'see note'} |"
    )
w("")
w(
    "`stack-poss` b̂ and h are in its `game_layer` block in the freeze record (its stack has no h or b̂ of its own). `static` has no in-season stack and uses `xpm`'s season-ahead parents, so its season-ahead b̂ is `xpm`'s. In-season final-parent weights for `xpm` (offense, defense): "
    + ", ".join(f"{k} {f(v, 3)}" for k, v in fp["xpm"]["inseason"]["plain"]["weights"].items())
    + ".\n"
)
w(
    "The primary `overlap-load` penalty fit to γ = 0 in every arm (the unconstrained estimate is negative), so `xpm` and `overlap-off` are the same predictor and the `overlap-cos` arm carries the only overlap test.\n"
)

# --- Drift -------------------------------------------------------------------------
w("## Luck drift, 2023–24 to 2025–26\n")
w(
    "League-mean adjusted minus actual points per 100 possessions, regular season, from `xpm-possessions-v2` (computed after the freeze). The #352 criterion is |drift| ≤ 0.2.\n"
)
w("| Season | Possessions | `w0` | `w25` | `w50` | Exceeds 0.2 |")
w("| --- | --- | --- | --- | --- | --- |")
for s, e in dr.items():
    w(
        f"| {s}-{(int(s) + 1) % 100:02d} | {e['possessions']:,} | {sg(e['w0'], 3)} | {sg(e['w25'], 3)} | {sg(e['w50'], 3)} | {', '.join(e['exceeds_0_2']) or 'none'} |"
    )
w("")

# --- Gaps -------------------------------------------------------------------------
w("## Architectural gaps against xpmhoops.com\n")
w(
    "Every **Original** or **Inferred** point in BIL's xPM reference where the published description is silent or ambiguous. X1 is the [method page](https://xpmhoops.com/method/) and X2 the [live-test protocol](https://xpmhoops.com/live/protocol.html), both as read on 2026-12-07 ([specification §1](xpm-methodology.md#1-sources)). Sources: [xpm-methodology.md](xpm-methodology.md), [xpm-possessions.md](xpm-possessions.md), [xpm-features.md](xpm-features.md), [xpm-stack.md](xpm-stack.md). No gap was closed by looking at published xPM values.\n"
)
w("| Area | X1 / X2 says | BIL does | Label |")
w("| --- | --- | --- | --- |")
gaps = [
    (
        "Possession panel",
        "7.6 million possession segments with all ten players on the floor, 2000-01 to 2025-26",
        "Canonical model rows (2004-05 onward, registered cohort, no rows for four seasons). Rows with mid-possession substitutions are absent, not split into segments. About 1% of games unparsed in X1; BIL drops whatever the canonical build drops",
        "Original (panel); Inferred (segments split at substitutions)",
    ),
    (
        "Luck adjustment scope",
        "Each made free throw and three, and a quarter of each two, replaced by the shooter's expected make",
        "Every attempt (made or missed) is replaced, so the form is points + Σ(p̂ − made); misses are owned by the unique same-team possession containing the event; technical and flagrant free throws and team heaves are not adjusted; offensive rebounds and later points are not adjusted",
        "Inferred; Original (ownership)",
    ),
    (
        "Shooter p̂",
        "Expected make of the shooter; model not published",
        "As-of padded shooter rates (S7 constants, X_2P = 127.33), prior-season box-log prior, strictly before the possession's date, plus an as-of league recentering by shot class with a 500-attempt minimum. The recentering was added after v1's drift failed, before any 2023+ outcome",
        "Original",
    ),
    (
        "Opponent shooting",
        '"Opponents\' hot or cold shooting stops being charged to defenders"',
        "The defense uses the opposing shooters' p̂, with no team-opponent rate",
        "Inferred",
    ),
    (
        "Game-state controls",
        "Controls for score margin, late-game margin, garbage time and end-of-game fouling",
        "Home, clipped margin, margin × late, period and clock flags, a garbage flag (period ≥ 4, absolute margin ≥ 20) and a pre-possession foul-state flag (period ≥ 4, ≤ 60 s, offense up 1 to 10). Entered as unpenalized covariates, not as weights",
        "Original (definitions); Inferred (controls, not weights)",
    ),
    (
        "Ridge form and time decay",
        "A time-decayed ridge regression on every possession",
        "One-pass coordinate search over half-life {90, 180, 365, 730} days and λ_O, λ_D on pre-2023 blocks; the selected values are 730 days, 2,000 and 1,000. Separate offense and defense columns with two penalties",
        "Original hyperparameters; Inferred form",
    ),
    (
        "Month intercepts",
        "Not mentioned",
        "One unpenalized intercept per season, calendar month and regular or playoff status, to absorb the luck target's within-season drift",
        "Original (added after #352's drift finding)",
    ),
    (
        "Twenty box-score rates",
        '"Twenty box-score rates" are not listed',
        "13 box-v1 rates plus seven new ones (points, 3PA, usage, TS%, FTA rate, minutes per game, starts share), padded with S7 constants",
        "Original",
    ),
    (
        "Demographic prior and aging",
        "Age, height, draft slot and experience set the starting estimate and aging path; harder on players past 34",
        "Two dated ridge mappings (`prior-ahead`, `box-now`) on #28 independent RAPM labels, with age, age², an age-34 hinge, height, draft slot and experience; α chosen on 2021–23 folds. Draft slots from SportsDataverse history with `known_as_of` dating. Birth dates and roster `exp` fields were recorded later than the dates they describe",
        "Original; Inferred (hinge)",
    ),
    (
        "How the prior enters",
        "Not stated",
        "As stack inputs (P, B90), not as a ridge prior on the RAPM",
        "Inferred",
    ),
    (
        "In-season refresh windows",
        "Ratings refresh every morning from the in-season model; detail is a runtime value",
        "R refit weekly in tuning seasons; B90 (90-day box) and M60 (60-day zero-prior ridge) recomputed daily in evaluation seasons but, in the #354 build, carried from the latest cutoff snapshot after #353's daily cutoffs end (about 168 days into a season), so late-season days use a snapshot a few days old",
        "Original (windows from #350); Original (stale snapshots)",
    ),
    (
        "Stack form",
        '"Every weight is fit to predict the next season\'s game margins from earlier seasons only, with players weighted by expected minutes"',
        "Nonnegative per-side weights on P, R, B90, M60 (R, P for season-ahead), fit by NNLS jointly with h and b̂ on pre-2023 games, with #39 projected minutes and box-log Npos. A preregistered ridge toward the 2022–23 parent was applied to the in-season stack after it tripped the stability rule",
        "Inferred form; Original details",
    ),
    (
        "Npos",
        "X2: per-possession margin using the game's possessions",
        "Box-log mean possessions for every season, not canonical-row counts (which are 0.85 to 0.86 of box possessions)",
        "Original (amended in #354)",
    ),
    (
        "Centering",
        "Possession-weighted average player is 0 on offense and on defense, per season",
        "Each component is centered per side with this season's possessions before the cutoff, last season's on opening day, applied at every as-of day",
        "Original (as-of rule)",
    ),
    (
        "Team rating and replacement",
        "Σ XPM·minutes/48 with end-of-bench players at −2 per 100",
        "−2 per 100 for any projected minutes held by a player without a rating, which is wider than X1's use",
        "Original",
    ),
    (
        "Minutes",
        "Expected minutes; listed-out players' minutes redistributed (caps 6 and 38) using the injury list",
        "#39 projected minutes (mean of the last 10 team games). The injury-list redistribution is not built: no historical pregame availability exists",
        "Original reuse; Documented, not built",
    ),
    (
        "Overlap penalty",
        '"A small penalty for lineups whose players overlap in what they do"; form and size unpublished',
        "`overlap-load` on usage, assist and rebound load above a league-typical team; `overlap-cos` experimental. γ fit by constrained least squares on pre-2023 residuals; it fit to 0 for `overlap-load`",
        "Original",
    ),
    (
        "Back-to-back",
        "X2: −1.70 per 100, fit on 2016-17 to 2025-26",
        "−1.70 in the forecast layer of `xpm` only; b̂ from pre-2023 games (about −2.05 in-season, −1.99 season-ahead) for every fit and the margin head. The constant overlaps the evaluation seasons",
        "Documented constant; Original use",
    ),
    (
        "Home edge and margin mapping",
        'X1\'s game-odds mixture with a team "margin rating" Kalman filter, pace, home edge and spread are runtime values',
        "Not built. M11's margin head (OLS with Gaussian scale on 2021–23 games) supplies the home edge and win probability; h from the stack parent is added to the signal. `team_daily` stands in as the team-only comparator",
        "Original (mapping); out of scope (mixture)",
    ),
    (
        "Expected-share rule",
        "X2: mean possession share over a player's previous 10 games",
        "#39 minute shares; no same-day appearances",
        "Original reuse",
    ),
    (
        "Uncertainty, simulators, trade machine, schedule table, starting-five diagnostics, playoff re-rating, career projections",
        "Published features",
        "Not built",
        "Out of scope",
    ),
    (
        "Published values",
        "XPM publishes ratings, forecasts and downloads",
        "Never used for fitting, selection, tuning or arm choice (ADR-0056). The optional post-freeze aggregate diagnostic was not run",
        "Policy",
    ),
    (
        "Selection seasons",
        "X1 chose settings on 2013-14 to 2016-17 and tests 2017-18 onward",
        "BIL selects on its own pre-2023 folds; X1's settings are unknown",
        "Unknown / Original",
    ),
    (
        "Which quantities are future-tuned",
        '"Every weight" is fit to predict future margins (§5 item 7)',
        "Only the stack weights, γ, γ′, h and b̂ are tuned on future margins. λ, half-life and the box coefficients are tuned on possession MSE or label folds, not future margins",
        "Original (§5 item 7)",
    ),
    (
        "Historical restatement",
        "Whether xPM's historical ratings were restated by later model versions (§5 item 12)",
        "Unknown. BIL's ratings are strict as-of and never restated",
        "Unknown",
    ),
    (
        "Game to cutoff, ratings schedule and season-ahead centering",
        "n/a",
        "A game is rated at the latest cutoff at or before its date (weekly through 2022-23, daily after); seasons without in-season components get weekly snapshots; season-ahead ratings are re-centered per cutoff using box-log weights when the previous season has no canonical rows (#354 Original decisions 5, 12 and 16). Known limitation: in the box-only seasons 2011-12, 2013-14 and 2017-18 the fallback is centered on the previous season's canonical weights, offsetting means by up to about -0.17 per 100 (pre-2023 output only)",
        "Original",
    ),
    (
        "#355 shared-view replacement and heads",
        "n/a",
        "The -2 game replacement in the shared views is a wrapper of the canonical loader, and the native game head is fit per scored layer on the b-hat layer (see the decisions above)",
        "Original",
    ),
    (
        "Sub-form sensitivities",
        "n/a",
        "`gt-weight` (garbage down-weighting) and `foul-wide` (wider foul window) were registered but not run",
        "Original (omitted)",
    ),
]
for area, says, does, label in gaps:
    w(f"| {area} | {says} | {does} | {label} |")
w("")

# --- Not done ---------------------------------------------------------------------
w("## Pre-freeze deviation and post-freeze errata\n")
w(
    '- **Pre-freeze deviation from the preregistration.** Specification §7 registers `gt-weight` and `foul-wide` as sensitivities. They were dropped before the freeze for the reasons in [Not done](#not-done), which removes two registered sensitivities. §7.1 of the specification lists the omission among decisions that "fill gaps" and says they add no new arm; that wording is inaccurate. It is a deviation, not a gap fill, and the specification is left unedited because the freeze hashes it. Building them later needs a new issue and a v2 freeze.'
)
w(
    '- **Erratum, `validation.py` docstring.** The module docstring (lines 17-18) says `dry` "never loads a 2023+ outcome". It loads the box and game logs for all seasons through the harness loader but scores nothing dated 2023-07-01 or later; it should read "never scores". The file is hashed by the freeze, so the text is left unchanged.\n'
)
w("## Not done\n")
w(
    "- **`gt-weight` and `foul-wide`.** Both are registered sensitivities that substitute fresh RAPM and M60 fits into `xpm`'s frozen stack. #353 built neither arm (each RAPM arm took about 25 minutes of ridge fits on the full schedule, plus rolling M60 fits), and the #354 driver has no fixed-weight substitution mode. Building them needs new fits, a new build directory and a substitution driver, so the freeze records them as omitted. They are reported here as not run, with no result."
)
w("- **Optional external diagnostic** against published XPM ratings: not run (specification §6).")
w(
    "- **Wrapper, not harness change.** The −2 shared-view replacement is a wrapper of `m11_inputs.canonical_parquet` inside the xPM module. `bil.evaluation` is unchanged. The BPM and PIPM comparators in the shared views keep the canonical default 0 for unrated minutes (as in their own validations), and in the native game view they use the same default."
)
w(
    "- **A native playoff game view and `xpm` overlap/B2B in playoffs** were not scored; the playoff rows above are the harness's shared views only."
)
w(
    "- **Scored but not decisive.** Days 0–14 and after day 14 possession splits, week-clustered intervals, Silver, playoffs and the shared views decide nothing; the decision metrics are overall Gold possession MSE and overall Gold projected-minutes margin MSE.\n"
)

w("## Reproduction\n")
w(
    "```sh\npython -m bil.models.xpm.validation freeze --data data\n# commit the freeze record, then:\npython -m bil.models.xpm.validation score  --data data --output data/processed/xpm-validation-v1/native\npython -m bil.models.xpm.validation shared --data data --exports data/processed/xpm-validation-v1/native --output data/processed/xpm-validation-v1/shared\npython -m bil.models.xpm.report --output docs/research/xpm-validation-v1.json\npython scripts/gen_xpm_validation_doc.py   # writes docs/research/xpm-validation.md from the JSON\n```\n"
)
w(
    "`score` and `shared` refuse to run unless the freeze record is committed and every hashed input and source file still matches it."
)

open("docs/research/xpm-validation.md", "w").write("\n".join(out) + "\n")
print(len(out))
