"""M12 v3 Recursive-Kalman Dual-Target Daily Player Impact Model (`v3-xRAPM`, #742).

Strictly causal, fail-closed SHA-256-authenticated player rating engine combining:
1. Direct possession-level multi-horizon `xSPM` prior (K=54 features: slow/fast box,
   shooting efficiency, `shotdetail` spatial shot quality & shot-making above expected,
   `matchups-v2-reviewed` defensive difficulty, `panel-cache-v2` opening-possession
   starter rate, `pie`, `e_net_rating`, `on_off`, prior-completed-season `synergy-673`,
   `player-age-v2` aging curve, rookie-decayed `nba-draft` pick, and `pre-nba-674` NCAA).
2. Weekly dual-target multi-season Cholesky RAPM on `panel-cache-v2` (`y_luck_pp100` and
   `y_pp100`, FT-aware `seg_share`, non-garbage-time leverage weights, `season_decay=0.80`,
   `day_hl=700d`, `lam_o=4000`, `lam_d=5000`).

Strict active-player scoping ensures zero future-player leakage and exact (<1e-9) dev-to-stress
parity when extending history from 2022 to 2025.
"""

from __future__ import annotations

import csv
import io
import json
import math
import tarfile
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
from numpy.typing import NDArray
from scipy import linalg, sparse  # type: ignore[import-untyped]

from bil.evaluation.sub13_rotation import Game
from bil.evaluation.sub13_shotquality import (
    PANEL_CACHE_MANIFEST_SHA256,
    SHOTDETAIL_PATHS,
    SHOTDETAIL_SHA256,
    TEAM_LOG_PATHS,
    TEAM_LOG_SHA256,
    _verify_sha256,
    simplify_action,
)

FloatArray = NDArray[np.float64]

XRAPM_FIRST_SEASON = 2014
XRAPM_SPM_FIRST_TRAIN = 2015
XRAPM_SPM_PENALTY = 50_000.0
XRAPM_LAM_O = 4_000.0
XRAPM_LAM_D = 5_000.0
XRAPM_SEASON_DECAY = 0.80
XRAPM_DAY_HL = 700.0
XRAPM_MAX_SEASON_AGE = 6
XRAPM_FAST_HL = 110.0
XRAPM_SLOW_HL = 450.0

PLAYER_LOG_PATHS: dict[int, str] = {
    yr: TEAM_LOG_PATHS[yr].replace("team_game_logs.parquet", "player_game_logs.parquet")
    for yr in range(2014, 2026)
}

PLAYER_LOG_SHA256: dict[int, str] = {
    2014: "8be6e39f9f7431015b81795c20aada4d475a3967f19ce70b05bf6015377ceb4d",
    2015: "6875ef5245ee653fb0c8cd2257d09eba81d0645a564c5a57b0693d3be52b9c0a",
    2016: "98a0ca9890ea831276059cadc837439372bd7b613c7d6b5a51ca6380554c8827",
    2017: "c85d95c9516468aba14d4afb7de9ba693754d3fb407a529a89ca0ee35af48611",
    2018: "c47e47e027c63271cb5e52d85bb7b5855ab338bc176b71a0327f9870d3d0b844",
    2019: "33b2b4be41b9f26a3e249f572d936a341f2a2165e83461267b1a635e552e7200",
    2020: "e162c06ebf9d1bf19c6cef955142f24213e602c632823f045a39958e76eb95b4",
    2021: "6cea151853bbd901b84ddff93100eb571c6f8ca73d7124bcf0d127d6a06deb0e",
    2022: "5f378f06b35f36bf2aa928d2fb77c4d14ed87a4f43161f43b4e4de30c601638e",
    2023: "73ad4a13099b63e3ba4d3bc3d8b2da0b400aea556b265af5004fc1a17452e851",
    2024: "e974d0e94025b1bbb00af90441f943938230122304c9677c850dc134cff1d3bb",
    2025: "df9cd24ad752c306a08ef2dbd7bd9160335db507b96efa9ce1650d951392f801",
}

MATCHUPS_PATHS: dict[int, str] = {
    yr: f"processed/matchups-v2-reviewed/{yr}.parquet" for yr in range(2017, 2026)
}

MATCHUPS_SHA256: dict[int, str] = {
    2017: "e853a83bbefda44b999e6e2ca26c353e087f96e5d40e376239e5e635f3f6ab61",
    2018: "7a5b7d410f65fded09a8b185515bdd8f555bd288dd52f5187e4a01baf5870100",
    2019: "fe222eb12cba9df303dfc02b9368b9c352b2186798a4870c0025c1cf20a7f254",
    2020: "7e4f36a6b565e8973b21e95d6ec5a27a6596086ae130fc6c0b34f48ab939d8db",
    2021: "c051621c763d3b3133065155e808a31078b00d04e50e5dac0879ad1b37eadb69",
    2022: "6e7c38a69a7312a1c021a2e137748badc69e2f1d65f19d498601823b2d890f42",
    2023: "3db701a9921812963aa715b00aa8eb4981cfd50420a08d47f8df140ac0c5e64d",
    2024: "59befd256ff5cbcabe180fd1ff15bdebc1a7fdfacc11ef28d5dd49cf844996a2",
    2025: "768ec34538f808559f16b852db73183e7f2aaab3cf4ab35efdbff15f1bdf247f",
}

PLAYER_AGE_REL = "processed/player-age-v2-2026-11-29/player_age.parquet"
PLAYER_AGE_SHA256 = "0bdae03bcf8c40354e3bda6b8946b74a0f2d74fdd2674e3667fcfbf0ca80e88a"

PRE_NBA_REL = "processed/pre-nba-674/v1/ncaa_player_season.parquet"
PRE_NBA_SHA256 = "626793cc85eaefd8a887ed137960118fc4e1307769b47e15bb6129588df21a90"

SYNERGY_REL = "processed/synergy-673/v1/synergy_player_profile.parquet"
SYNERGY_SHA256 = "a1cfd634c1e481b94ab0aa24d8709d3bec7a2ba46386d53850532169b553f58b"

DRAFT_SHA256: dict[int, str] = {
    1997: "568b25d471400af4226c39b68d90d3070e3b9940ae8335087aedf9cfef59f6e1",
    1998: "b56b26d387127fab2eb59ae49b65d2c8df7acaaff3c155ae0e82fc846d435da1",
    1999: "4ed407eb4f1698295139314e48945f9a403b584039c9eb4025e03ea8e7ce1adf",
    2000: "4b8197ea461af5493f398f16f1d1e1273ffe4aa438afb10b77a3c0dad35ebbba",
    2001: "0deb8abdb8c005f1733364a16b13aafe3332ad18dce4247b1a93702533fa981d",
    2002: "2d0f2de05af9202384556dc7214ff3aa38d878aec75ab4a093c365f54a19c867",
    2003: "79a0fd86945aad4b2fff3d6a30d012b54b487abc03a90d8cb030fb983e434679",
    2004: "3f2bc74d6c60072e0129e5229918af307c34ba33a5f6172699dd98264a1c7cd3",
    2005: "5a5c24a204d581321d1ecee77c3f810cbf3de270215c6b3b3eaad5d2d7e979e2",
    2006: "5d2c274d7844a4455d91f6a541a1af8c00781b6e8f673605a3f764f620d3d70d",
    2007: "c398ba284f48f182db6cd23b99db291927a640c7dce6aaf7b6ae869543f9e241",
    2008: "0f785034f46b8d3725f4e1797eb7a83f5391754a93c49355603c81223eb25455",
    2009: "4cde0733c0be4f2b414adf8dfb1447cfe9b1af544173a928f493bdee89acc6d2",
    2010: "c43154ef4992755cf50dfe7e48f42c511b5d719b95b422473485d2e41bb3fdfe",
    2011: "8d422f975c9212e7f9b395050643f51a7731737dc9373b83d1efaad6b2e17d1d",
    2012: "f985cb1234495ca15249bd7a72098de60fa0f104b2681a8c1d8f7ef1be32d063",
    2013: "5d5b8138a296ecfda7ae14ac3b58685aee683af5d32050357ae44dc2d1089764",
    2014: "a2a3c4b4abd5b3b6d18c27dbf62067e178552b1dddeb05f553e188b4a9fdab94",
    2015: "64ec1dbdd75570c7f7083434a45d8bf768cb7285513af7a2f9633b5ec1dabfcc",
    2016: "27c410c4be5fb9835f2ef994b7c085cdbf20ee99e09294058d61336094e91894",
    2017: "ef1e00a48910696549e26709012ba844138b36ec279bf22a4430b94f462691e3",
    2018: "80fff62f0abfb7cf901367c690a22e0a4cb11761237f3648258b3ef90f0e2a40",
    2019: "c354952da11e9fd326a6b79206926a9efdaa2897567d28cb44ba62a0674ec070",
    2020: "f1f68f028a7874b20446cb989aaf53982e056fcbbeeffcf4f257296b4b56377b",
    2021: "aaf15c0b5fd0e60f57b87d90705de97e6d3f9fa8b076a81e1e5a63fbfcbe5bc0",
    2022: "4e18020c5bcd94ef8bd22309b6fcf2897e5b5757b406026f7e571d3ca48e0311",
    2023: "69b6c6f02fadf33d1ff3b21c2c5e785adaf804c0a6f15c3ab46c65da40c4e94f",
    2024: "ffb46081f1eacc21f701617f1fe9812ef7fa9a437f01bcc0dda0e9c1edbd8aa6",
    2025: "e3a610fdb0662ab29486443824257180b8c9fd31d8704bf314dc77f9285de0e6",
    2026: "1b1c9ac81564fc832524ee306d250b11923000c401cbd4a1e3d4f950eb7bc64e",
}


def build_player_spatial_shots(
    data_root: Path,
    seasons: Sequence[int],
) -> dict[tuple[int, int], tuple[float, float, float, float, float]]:
    """Compute strictly causal per-(game_id, player_id) spatial shot stats using prior-season xFG%."""
    target = sorted(set(int(s) for s in seasons))
    if not target:
        return {}
    all_yrs = [target[0] - 1, *target]
    target_set = set(target)

    prior_zra_m: dict[tuple[str, str, str], float] = defaultdict(float)
    prior_zra_a: dict[tuple[str, str, str], float] = defaultdict(float)
    prior_zr_m: dict[tuple[str, str], float] = defaultdict(float)
    prior_zr_a: dict[tuple[str, str], float] = defaultdict(float)
    prior_z_m: dict[str, float] = defaultdict(float)
    prior_z_a: dict[str, float] = defaultdict(float)

    out: dict[tuple[int, int], list[float]] = {}

    for yr in all_yrs:
        rel = SHOTDETAIL_PATHS.get(yr)
        sha = SHOTDETAIL_SHA256.get(yr)
        if rel is None or sha is None:
            raise ValueError(f"missing pinned shotdetail for season {yr}")
        path = data_root / rel
        _verify_sha256(path, sha, f"shotdetail_{yr}")

        def exp_fg(z: str, r: str, a: str) -> float:
            pz = (prior_z_m.get(z, 0.0) + 5.0 * 0.45) / (prior_z_a.get(z, 0.0) + 5.0)
            pzr = (prior_zr_m.get((z, r), 0.0) + 30.0 * pz) / (prior_zr_a.get((z, r), 0.0) + 30.0)
            return (prior_zra_m.get((z, r, a), 0.0) + 80.0 * pzr) / (
                prior_zra_a.get((z, r, a), 0.0) + 80.0
            )

        cur_zra_m: dict[tuple[str, str, str], float] = defaultdict(float)
        cur_zra_a: dict[tuple[str, str, str], float] = defaultdict(float)
        cur_zr_m: dict[tuple[str, str], float] = defaultdict(float)
        cur_zr_a: dict[tuple[str, str], float] = defaultdict(float)
        cur_z_m: dict[str, float] = defaultdict(float)
        cur_z_a: dict[str, float] = defaultdict(float)

        with tarfile.open(path, "r:xz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                stream = tf.extractfile(member)
                if stream is None:
                    continue
                reader = csv.DictReader(
                    io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
                )
                for row in reader:
                    gid = int(row["GAME_ID"])
                    if not (20_000_000 <= gid < 30_000_000):
                        continue
                    pid = int(row["PLAYER_ID"])
                    z = row["SHOT_ZONE_BASIC"]
                    r = row["SHOT_ZONE_RANGE"]
                    a = simplify_action(row["ACTION_TYPE"])
                    is3 = 1.0 if "3PT" in row["SHOT_TYPE"] else 0.0
                    val = 3.0 if is3 > 0.5 else 2.0
                    made = float(row["SHOT_MADE_FLAG"])
                    is_rim = 1.0 if z == "Restricted Area" else 0.0
                    if yr in target_set:
                        xp = exp_fg(z, r, a) * val
                        rec = out.get((gid, pid))
                        if rec is None:
                            rec = [0.0, 0.0, 0.0, 0.0, 0.0]
                            out[(gid, pid)] = rec
                        rec[0] += 1.0
                        rec[1] += made * val
                        rec[2] += xp
                        rec[3] += is_rim
                        rec[4] += is3
                    cur_zra_m[(z, r, a)] += made
                    cur_zra_a[(z, r, a)] += 1.0
                    cur_zr_m[(z, r)] += made
                    cur_zr_a[(z, r)] += 1.0
                    cur_z_m[z] += made
                    cur_z_a[z] += 1.0

        for k3 in list(prior_zra_m):
            prior_zra_m[k3] *= 0.80
        for k3 in list(prior_zra_a):
            prior_zra_a[k3] *= 0.80
        for k2 in list(prior_zr_m):
            prior_zr_m[k2] *= 0.80
        for k2 in list(prior_zr_a):
            prior_zr_a[k2] *= 0.80
        for k1 in list(prior_z_m):
            prior_z_m[k1] *= 0.80
        for k1 in list(prior_z_a):
            prior_z_a[k1] *= 0.80
        for k3, v in cur_zra_m.items():
            prior_zra_m[k3] += v
        for k3, v in cur_zra_a.items():
            prior_zra_a[k3] += v
        for k2, v in cur_zr_m.items():
            prior_zr_m[k2] += v
        for k2, v in cur_zr_a.items():
            prior_zr_a[k2] += v
        for k1, v in cur_z_m.items():
            prior_z_m[k1] += v
        for k1, v in cur_z_a.items():
            prior_z_a[k1] += v

    return {k: (v[0], v[1], v[2], v[3], v[4]) for k, v in out.items()}


def _load_panel_blocks(
    panel_cache_dir: Path,
    seasons: Sequence[int],
) -> tuple[
    list[int],
    dict[int, int],
    dict[int, int],
    dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, int]],
    set[tuple[int, int]],
]:
    """Load SHA-256-verified `panel-cache-v2` into weekly Gram blocks and opening-possession starters.

    Also records ``first_seen_mature[pid]`` (earliest ``known_ord + 1`` where player ``pid``
    appeared in a matured regular-season possession) so every cutoff uses strictly causal
    active-player scoping (guaranteeing exact dev-to-stress parity).
    """
    manifest_path = panel_cache_dir / "manifest.json"
    _verify_sha256(manifest_path, PANEL_CACHE_MANIFEST_SHA256, "panel-cache-v2/manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    yrs = sorted(set(int(s) for s in seasons))
    season_paths: dict[int, Path] = {}
    all_pids_set: set[int] = set()
    for yr in yrs:
        entry = manifest["seasons"].get(str(yr))
        if not isinstance(entry, dict) or "file" not in entry or "sha256" not in entry:
            raise ValueError(f"panel-cache-v2 manifest missing season {yr}")
        p = panel_cache_dir / str(entry["file"])
        _verify_sha256(p, str(entry["sha256"]), f"panel-cache-v2/{entry['file']}")
        season_paths[yr] = p
        z = np.load(p, allow_pickle=False)
        all_pids_set.update(int(x) for x in np.unique(z["seg_offense"]))
        all_pids_set.update(int(x) for x in np.unique(z["seg_defense"]))

    all_pids = sorted(all_pids_set)
    pid_to_idx = {p: i for i, p in enumerate(all_pids)}
    n_p = len(all_pids)
    dim = 2 * n_p + 9
    off_base, def_base = 9, 9 + n_p

    max_pid = max(all_pids) + 1 if all_pids else 1
    lut = np.full(max_pid, -1, dtype=np.int64)
    for pid, idx in pid_to_idx.items():
        lut[pid] = idx

    blocks: dict[tuple[int, int], tuple[Any, FloatArray, FloatArray, int]] = {}
    starters: set[tuple[int, int]] = set()
    first_seen_mature: dict[int, int] = {}

    for yr in yrs:
        z = np.load(season_paths[yr], allow_pickle=False)
        reg = z["regular"].astype(bool)
        ko = z["known_ord"][reg].astype(np.int64)
        gc = z["game_code"][reg].astype(np.int64)
        pseq = z["possession_seq"][reg].astype(np.int64)
        y_luck = z["y_luck_pp100"][reg].astype(np.float64)
        y_act = z["y_pp100"][reg].astype(np.float64)
        ctx = z["context"][reg].astype(np.float64)
        mc = np.abs(ctx[:, 1])
        p4 = ctx[:, 4] > 0.5
        ot = ctx[:, 5] > 0.5
        lw = np.where(p4, 1.0 / (1.0 + (mc / 14.0) ** 2), 1.0 / (1.0 + (mc / 22.0) ** 2))
        lw = np.where(ot, 1.0, lw)

        reg_idx = np.flatnonzero(reg)
        old_to_new = np.full(len(reg), -1, dtype=np.int64)
        old_to_new[reg_idx] = np.arange(len(reg_idx), dtype=np.int64)
        sp = old_to_new[z["seg_possession"]]
        keep = sp >= 0
        sp = sp[keep]
        sh = z["seg_share"][keep].astype(np.float64)
        so = z["seg_offense"][keep]
        sd = z["seg_defense"][keep]

        # Record opening-possession starters and earliest matured possession day per player
        first_seg = pseq[sp] == 1
        for g_code, o5, d5 in zip(
            gc[sp[first_seg]].tolist(),
            so[first_seg].tolist(),
            sd[first_seg].tolist(),
            strict=True,
        ):
            for p in o5:
                starters.add((int(g_code), int(p)))
            for p in d5:
                starters.add((int(g_code), int(p)))

        seg_mature = ko[sp] + 1
        for arr_p in (so, sd):
            for j in range(5):
                col_p = arr_p[:, j]
                # Vectorized min mature ord per player in this season
                order = np.argsort(col_p, kind="mergesort")
                sp_sorted = col_p[order]
                sm_sorted = seg_mature[order]
                uniq_p, starts = np.unique(sp_sorted, return_index=True)
                mins = np.minimum.reduceat(sm_sorted, starts)
                for p_val, m_val in zip(uniq_p.tolist(), mins.tolist(), strict=True):
                    prev = first_seen_mature.get(int(p_val))
                    if prev is None or int(m_val) < prev:
                        first_seen_mature[int(p_val)] = int(m_val)

        n_pos = len(y_luck)
        so_i = lut[so]
        sd_i = lut[sd]

        rows_list: list[NDArray[np.int64]] = []
        cols_list: list[NDArray[np.int64]] = []
        vals_list: list[FloatArray] = []
        for j in range(5):
            mo = so_i[:, j] >= 0
            rows_list.append(sp[mo])
            cols_list.append(off_base + so_i[mo, j])
            vals_list.append(sh[mo])
            md = sd_i[:, j] >= 0
            rows_list.append(sp[md])
            cols_list.append(def_base + sd_i[md, j])
            vals_list.append(-sh[md])

        all_r = np.arange(n_pos, dtype=np.int64)
        rows_list.append(all_r)
        cols_list.append(np.zeros(n_pos, dtype=np.int64))
        vals_list.append(np.ones(n_pos, dtype=np.float64))
        for c in range(8):
            nz = ctx[:, c] != 0.0
            rows_list.append(all_r[nz])
            cols_list.append(np.full(int(nz.sum()), 1 + c, dtype=np.int64))
            vals_list.append(ctx[nz, c])

        x_sp = sparse.csr_matrix(
            (np.concatenate(vals_list), (np.concatenate(rows_list), np.concatenate(cols_list))),
            shape=(n_pos, dim),
        )
        wk_ord = ko - ((ko - 1) % 7)
        for wk in np.unique(wk_ord).tolist():
            m = wk_ord == wk
            xw = x_sp[m]
            ww = lw[m]
            xw_sqrt = xw.multiply(np.sqrt(ww)[:, None])
            # Store sparse CSR (~420 KB/week vs ~43 MB dense) so full 2014-2025 stress fits <300 MB
            g_w = (xw_sqrt.T @ xw_sqrt).tocsr()
            hl_w = np.asarray(xw.T @ (ww * y_luck[m])).ravel()
            ha_w = np.asarray(xw.T @ (ww * y_act[m])).ravel()
            blocks[(yr, int(wk))] = (g_w, hl_w, ha_w, int(ko[m].max()) + 1)

    return all_pids, pid_to_idx, first_seen_mature, blocks, starters


def _load_auxiliary_priors(
    data_root: Path,
    last_season: int,
) -> tuple[
    dict[int, int],
    dict[int, tuple[int, int]],
    dict[int, list[tuple[int, float, float, float, float]]],
    dict[tuple[int, int], tuple[float, float, float, float, float]],
    dict[tuple[int, int], tuple[float, float, float, float]],
]:
    """Load SHA-256-verified ages, draft picks, pre-NBA NCAA, Synergy profiles, and matchups."""
    con = duckdb.connect()

    age_p = data_root / PLAYER_AGE_REL
    _verify_sha256(age_p, PLAYER_AGE_SHA256, PLAYER_AGE_REL)
    birth_ord: dict[int, int] = {
        int(p): d.toordinal()
        for p, d in con.execute(
            f"SELECT player_id, birth_date FROM read_parquet('{age_p}') "
            "WHERE birth_date IS NOT NULL"
        ).fetchall()
    }

    # Draft files up to last_season + 1 (e.g., draft_2023 covers June 2022 draft for 2022-23)
    draft_info: dict[int, tuple[int, int]] = {}
    for d_yr in range(1997, min(last_season + 1, 2026) + 1):
        rel = f"raw/nba-draft-2026-12-07/draft_{d_yr}.parquet"
        p = data_root / rel
        _verify_sha256(p, DRAFT_SHA256[d_yr], rel)
        for pid, s_val, pick in con.execute(
            f"SELECT person_id, season, overall_pick FROM read_parquet('{p}') "
            "WHERE person_id IS NOT NULL AND overall_pick IS NOT NULL"
        ).fetchall():
            draft_info[int(pid)] = (int(s_val), int(pick))

    ncaa_p = data_root / PRE_NBA_REL
    _verify_sha256(ncaa_p, PRE_NBA_SHA256, PRE_NBA_REL)
    ncaa_by_pid: dict[int, list[tuple[int, float, float, float, float]]] = defaultdict(list)
    for row in con.execute(
        f"""
        SELECT player_id, ncaa_season_end, mins, pts, ast, stl, blk, fga, fta
        FROM read_parquet('{ncaa_p}')
        ORDER BY ncaa_season_end
        """
    ).fetchall():
        pid = int(row[0])
        mins = float(row[2] or 0.0)
        if mins >= 120.0:
            p40 = 40.0 / mins
            pts, ast, stl, blk, fga, fta = (float(x or 0.0) for x in row[3:])
            ts = pts / max(2.0 * (fga + 0.44 * fta), 1.0)
            ncaa_by_pid[pid].append((int(row[1]), pts * p40, ast * p40, (stl + blk) * p40, ts))

    syn_p = data_root / SYNERGY_REL
    _verify_sha256(syn_p, SYNERGY_SHA256, SYNERGY_REL)
    syn_cols = [
        c[0] for c in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{syn_p}')").fetchall()
    ]
    pts_cols = [c for c in syn_cols if c.endswith("_pts") and c.startswith("off_")]
    wanted = [
        "off_isolation_share",
        "off_prballhandler_share",
        "off_spotup_share",
        "off_transition_share",
    ]
    present = [c for c in wanted if c in syn_cols]
    q = (
        f"SELECT season_end, player_id, off_poss_listed, {', '.join(present)}, "
        f"({' + '.join(f'COALESCE({c},0)' for c in pts_cols)}) AS tot_pts "
        f"FROM read_parquet('{syn_p}') WHERE season_end <= {int(last_season)}"
    )
    syn_by_pid_yr: dict[tuple[int, int], tuple[float, float, float, float, float]] = {}
    for row in con.execute(q).fetchall():
        se, pid, op = int(row[0]), int(row[1]), float(row[2] or 0.0)
        if op >= 50.0:
            shs = [float(x or 0.0) for x in row[3 : 3 + len(present)]]
            while len(shs) < 4:
                shs.append(0.0)
            ppp = float(row[-1] or 0.0) / op
            syn_by_pid_yr[(pid, se)] = (ppp - 0.96, shs[0], shs[1], shs[2], shs[3])

    # Store exact volume numerators and partial-possession denominators:
    # rating_weighted = sum(pp * opp_ortg), usage_weighted = sum(pp * opp_usg).
    matchup_map: dict[tuple[int, int], tuple[float, float, float, float]] = {}
    for yr in range(2017, last_season + 1):
        rel = MATCHUPS_PATHS[yr]
        mp = data_root / rel
        _verify_sha256(mp, MATCHUPS_SHA256[yr], rel)
        for gid, pid, rw, rpp, uw, upp in con.execute(
            f"""
            SELECT CAST(game_id AS BIGINT), player_id,
                   rating_weighted, rating_pp, usage_weighted, usage_pp
            FROM read_parquet('{mp}')
            WHERE CAST(game_id AS BIGINT) BETWEEN 20000000 AND 29999999
              AND (COALESCE(rating_pp, 0) > 0 OR COALESCE(usage_pp, 0) > 0)
            """
        ).fetchall():
            r_pp = float(rpp or 0.0)
            u_pp = float(upp or 0.0)
            r_w = float(rw or 0.0) if r_pp > 0.0 else 0.0
            u_w = float(uw or 0.0) if u_pp > 0.0 else 0.0
            matchup_map[(int(gid), int(pid))] = (r_w, r_pp, u_w, u_pp)

    return birth_ord, draft_info, ncaa_by_pid, syn_by_pid_yr, matchup_map


def _load_player_events(
    data_root: Path,
    seasons: Sequence[int],
    pid_to_idx: Mapping[int, int],
    starters: set[tuple[int, int]],
    p_shots: Mapping[tuple[int, int], tuple[float, float, float, float, float]],
    matchup_map: Mapping[tuple[int, int], tuple[float, float, float, float]],
) -> list[tuple[int, int, int, int, tuple[float, ...]]]:
    """Load SHA-256-verified regular-season player logs paired with team margin, shots & matchups."""
    con = duckdb.connect()
    events: list[tuple[int, int, int, int, tuple[float, ...]]] = []
    for yr in sorted(set(int(s) for s in seasons)):
        t_rel = TEAM_LOG_PATHS[yr]
        t_p = data_root / t_rel
        _verify_sha256(t_p, TEAM_LOG_SHA256[yr], t_rel)
        p_rel = PLAYER_LOG_PATHS[yr]
        p_p = data_root / p_rel
        _verify_sha256(p_p, PLAYER_LOG_SHA256[yr], p_rel)

        t_pm: dict[tuple[int, int], float] = {
            (int(gid), int(tid)): float(pm or 0.0)
            for gid, tid, pm in con.execute(
                f"""
                SELECT CAST(game_id AS BIGINT), team_id, plus_minus
                FROM read_parquet('{t_p}')
                WHERE CAST(game_id AS BIGINT) BETWEEN 20000000 AND 29999999
                """
            ).fetchall()
        }
        rows = con.execute(
            f"""
            SELECT CAST(game_id AS BIGINT) AS gid, player_id, team_id, game_date,
                   min, poss, pts, ast, tov, stl, blk, oreb, dreb, pf,
                   fga, fg3a, fta, fgm, fg3m, ftm, plus_minus, usg_pct, ast_pct,
                   pie, e_net_rating
            FROM read_parquet('{p_p}')
            WHERE CAST(game_id AS BIGINT) BETWEEN 20000000 AND 29999999 AND min > 0
            """
        ).fetchall()
        for r in rows:
            gid, pid, tid, gdate = int(r[0]), int(r[1]), int(r[2]), r[3]
            if pid not in pid_to_idx:
                continue
            mn = float(r[4] or 0.0)
            poss = float(r[5] or (mn * 2.05))
            if poss < 1.0:
                poss = max(mn * 2.05, 1.0)
            pts, ast, tov, stl, blk, oreb, dreb, pf = (float(x or 0.0) for x in r[6:14])
            fga, fg3a, fta, fgm, fg3m, ftm = (float(x or 0.0) for x in r[14:20])
            pm = float(r[20] or 0.0)
            tm_m = t_pm.get((gid, tid), 0.0)
            on_off = pm - tm_m * (mn / 48.0)
            usg = float(r[21] or 0.2)
            astp = float(r[22] or 0.1)
            pie = float(r[23] or 0.08)
            enet = float(r[24] or 0.0)
            is_st = 1.0 if (gid, pid) in starters else 0.0
            sh_fga, sh_pts, sh_xpts, sh_rim, _ = p_shots.get((gid, pid), (0.0, 0.0, 0.0, 0.0, 0.0))
            m_rw, m_rpp, m_uw, m_upp = matchup_map.get((gid, pid), (0.0, 0.0, 0.0, 0.0))
            fg2a = max(0.0, fga - fg3a)
            fg2m = max(0.0, fgm - fg3m)
            events.append(
                (
                    yr,
                    gdate.toordinal() + 1,  # strict day+1 maturation
                    gid,
                    pid,
                    (
                        poss,
                        mn,
                        pts,
                        ast,
                        tov,
                        stl,
                        blk,
                        oreb,
                        dreb,
                        pf,
                        fga,
                        fg3a,
                        fta,
                        fg2a,
                        fg2m,
                        fg3m,
                        ftm,
                        pm,
                        usg * poss,
                        astp * poss,
                        sh_fga,
                        sh_pts,
                        sh_xpts,
                        sh_rim,
                        m_rw,
                        m_uw,
                        m_rpp,
                        1.0,
                        is_st,
                        pie * poss,
                        enet * poss,
                        on_off,
                        m_upp,
                    ),
                )
            )
    events.sort(key=lambda x: (x[1], x[2], x[3]))
    return events


def _build_causal_feature_snapshots(
    all_pids: Sequence[int],
    pid_to_idx: Mapping[int, int],
    first_seen_mature: Mapping[int, int],
    events: Sequence[tuple[int, int, int, int, tuple[float, ...]]],
    cutoffs: Sequence[tuple[int, int]],
    birth_ord: Mapping[int, int],
    draft_info: Mapping[int, tuple[int, int]],
    ncaa_by_pid: Mapping[int, Sequence[tuple[int, float, float, float, float]]],
    syn_by_pid_yr: Mapping[tuple[int, int], tuple[float, float, float, float, float]],
) -> dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]]:
    """Stream player events strictly before each cutoff and emit (F_k, active_mask).

    ``active_mask[i]`` is True iff player ``i`` had a matured possession (``first_seen_mature <= cutoff``)
    or matured box event before ``cutoff``. Restricting league-average centering and prior
    normalization to ``active_mask`` guarantees dev-to-stress parity within 1e-9.
    """
    n_p = len(all_pids)
    s_fast = np.zeros((n_p, 33), dtype=np.float64)
    s_slow = np.zeros((n_p, 33), dtype=np.float64)
    last_ord = np.zeros(n_p, dtype=np.int64)
    tot_poss = np.zeros(n_p, dtype=np.float64)
    first_panel_arr = np.array([first_seen_mature.get(p, 10**9) for p in all_pids], dtype=np.int64)

    ev_i = 0
    n_ev = len(events)
    snaps: dict[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]] = {}

    for season, cutoff in sorted(set(cutoffs)):
        while ev_i < n_ev and events[ev_i][1] < cutoff:
            _yr, ko, _gid, pid, vals = events[ev_i]
            idx = pid_to_idx[pid]
            if last_ord[idx] > 0 and ko > last_ord[idx]:
                dt = ko - last_ord[idx]
                s_fast[idx] *= 2.0 ** (-dt / XRAPM_FAST_HL)
                s_slow[idx] *= 2.0 ** (-dt / XRAPM_SLOW_HL)
            s_fast[idx] += vals
            s_slow[idx] += vals
            tot_poss[idx] += vals[0]
            last_ord[idx] = ko
            ev_i += 1

        active_mask = (first_panel_arr <= cutoff) | (last_ord > 0)
        dt_now = np.maximum(0, cutoff - last_ord)
        sf_arr = (
            s_fast * np.where(last_ord > 0, np.power(2.0, -dt_now / XRAPM_FAST_HL), 0.0)[:, None]
        )
        ss_arr = (
            s_slow * np.where(last_ord > 0, np.power(2.0, -dt_now / XRAPM_SLOW_HL), 0.0)[:, None]
        )

        def blk(s_mat: FloatArray, sc: float) -> list[FloatArray]:
            poss = s_mat[:, 0]
            act = active_mask & (poss > (150.0 * sc))

            def rt(col: int, den: FloatArray, pn: float, mult: float = 100.0) -> FloatArray:
                raw = np.divide(s_mat[:, col] * mult, np.maximum(den, 1.0))
                mu = float(np.average(raw[act], weights=den[act])) if np.any(act) else 0.0
                return (s_mat[:, col] * mult + pn * mu) / (den + pn) - mu

            pts100 = rt(2, poss, 350.0 * sc)
            ast100 = rt(3, poss, 300.0 * sc)
            tov100 = rt(4, poss, 300.0 * sc)
            stl100 = rt(5, poss, 450.0 * sc)
            blk100 = rt(6, poss, 450.0 * sc)
            orb100 = rt(7, poss, 350.0 * sc)
            drb100 = rt(8, poss, 300.0 * sc)
            pf100 = rt(9, poss, 350.0 * sc)
            fga100 = rt(10, poss, 300.0 * sc)
            fg3a100 = rt(11, poss, 250.0 * sc)
            fta100 = rt(12, poss, 300.0 * sc)
            pm100 = rt(17, poss, 600.0 * sc)
            oo100 = rt(31, poss, 600.0 * sc)
            usg = rt(18, poss, 250.0 * sc, 1.0)
            astp = rt(19, poss, 250.0 * sc, 1.0)
            tsa = s_mat[:, 10] + 0.44 * s_mat[:, 12]
            ts_raw = np.divide(s_mat[:, 2], np.maximum(2.0 * tsa, 1.0))
            ts_mu = float(np.average(ts_raw[act], weights=tsa[act])) if np.any(act) else 0.56
            ts_diff = (s_mat[:, 2] + 250.0 * sc * 2.0 * ts_mu) / (2.0 * tsa + 500.0 * sc) - ts_mu
            fg3p = rt(15, s_mat[:, 11], 250.0 * sc, 1.0)
            ftp = rt(16, s_mat[:, 12], 120.0 * sc, 1.0)
            fg2p = rt(14, s_mat[:, 13], 250.0 * sc, 1.0)
            xpts_fga = rt(22, s_mat[:, 20], 200.0 * sc, 1.0)
            shot_make = (s_mat[:, 21] - s_mat[:, 22]) / (s_mat[:, 20] + 300.0 * sc)
            rim_r = rt(23, s_mat[:, 20], 180.0 * sc, 1.0)
            # Matchup per-possession rates: sum(pp*rating)/sum(pp), sum(pp*usage)/sum(pp),
            # centered strictly on active players with matchup coverage and scaled to ~unit SD.
            r_den = s_mat[:, 26]
            u_den = s_mat[:, 32]
            act_r = active_mask & (r_den > (50.0 * sc))
            act_u = active_mask & (u_den > (50.0 * sc))
            if np.any(act_r):
                r_raw = np.divide(s_mat[:, 24], np.maximum(r_den, 1.0))
                mu_r = float(np.average(r_raw[act_r], weights=r_den[act_r]))
                m_rat = ((s_mat[:, 24] + 250.0 * sc * mu_r) / (r_den + 250.0 * sc) - mu_r) / 3.0
            else:
                m_rat = np.zeros(n_p, dtype=np.float64)
            if np.any(act_u):
                u_raw = np.divide(s_mat[:, 25], np.maximum(u_den, 1.0))
                mu_u = float(np.average(u_raw[act_u], weights=u_den[act_u]))
                m_usg = ((s_mat[:, 25] + 250.0 * sc * mu_u) / (u_den + 250.0 * sc) - mu_u) * 20.0
            else:
                m_usg = np.zeros(n_p, dtype=np.float64)
            mpg = (s_mat[:, 1] + 8.0 * sc * 12.0) / (s_mat[:, 27] + 8.0 * sc) - 20.0
            st_rate = (s_mat[:, 28] + 8.0 * sc * 0.25) / (s_mat[:, 27] + 8.0 * sc) - 0.35
            pie_v = rt(29, poss, 350.0 * sc, 10.0)
            enet_v = rt(30, poss, 600.0 * sc, 1.0) / 10.0
            return [
                pts100 / 10.0,
                ast100 / 5.0,
                tov100 / 3.0,
                stl100 / 2.0,
                blk100 / 2.0,
                orb100 / 3.0,
                drb100 / 5.0,
                pf100 / 3.0,
                fga100 / 10.0,
                fg3a100 / 5.0,
                fta100 / 5.0,
                pm100 / 10.0,
                usg * 5.0,
                astp * 5.0,
                ts_diff * 10.0,
                fg3p * 5.0,
                ftp * 5.0,
                fg2p * 5.0,
                xpts_fga * 5.0,
                shot_make * 5.0,
                rim_r * 3.0,
                m_rat,
                m_usg,
                mpg / 10.0,
                st_rate * 2.0,
                pie_v,
                enet_v,
                (pts100 / 10.0) * (ts_diff * 10.0),
                (usg * 5.0) * (astp * 5.0),
                oo100 / 10.0,
            ]

        sf = blk(ss_arr, 1.0)
        ff = blk(sf_arr, 0.5)
        deltas = [ff[i] - sf[i] for i in (0, 1, 2, 9, 11, 12, 14, 23, 24, 25)]
        rook_w = 1.0 / (1.0 + tot_poss / 2500.0)
        ages = np.array(
            [(cutoff - birth_ord.get(p, cutoff - int(25.5 * 365.25))) / 365.25 for p in all_pids],
            dtype=np.float64,
        )
        age_lin = np.clip(ages - 26.0, -8.0, 12.0) / 5.0
        age_sq = (age_lin**2) - 1.0
        log_exp = np.log1p(tot_poss / 1000.0) - 1.5
        d_sc = np.zeros(n_p, dtype=np.float64)
        n_pts = np.zeros(n_p, dtype=np.float64)
        n_ast = np.zeros(n_p, dtype=np.float64)
        n_stk = np.zeros(n_p, dtype=np.float64)
        n_ts = np.zeros(n_p, dtype=np.float64)
        syn_f = np.zeros((n_p, 5), dtype=np.float64)
        for idx, pid in enumerate(all_pids):
            di = draft_info.get(pid)
            # Draft file season = season_end (e.g., draft_2023 = June 2022 draft before 2022-23)
            if di is not None and di[0] <= season + 1:
                d_sc[idx] = math.exp(-di[1] / 14.0) * rook_w[idx]
            n_list = ncaa_by_pid.get(pid)
            # Latest NCAA season_end <= season (April NCAA end precedes October NBA tip)
            if n_list:
                ni = next((item for item in reversed(n_list) if item[0] <= season), None)
                if ni is not None:
                    n_pts[idx] = ((ni[1] - 18.0) / 8.0) * rook_w[idx]
                    n_ast[idx] = ((ni[2] - 3.0) / 3.0) * rook_w[idx]
                    n_stk[idx] = ((ni[3] - 2.5) / 2.0) * rook_w[idx]
                    n_ts[idx] = ((ni[4] - 0.56) * 10.0) * rook_w[idx]
            # Strictly completed prior NBA seasons (season_end <= season)
            for se_try in (season, season - 1):
                sv = syn_by_pid_yr.get((pid, se_try))
                if sv is not None:
                    syn_f[idx] = sv
                    break

        f_mat = np.column_stack(
            [
                np.ones(n_p, dtype=np.float64),
                *sf,
                *deltas,
                age_lin,
                age_sq,
                log_exp,
                d_sc,
                n_pts,
                n_ast,
                n_stk,
                n_ts,
                *(syn_f[:, j] * 5.0 for j in range(5)),
            ]
        )
        snaps[(season, cutoff)] = (f_mat, active_mask)

    return snaps


def _fit_xspm_weights_for_season(
    eval_season: int,
    feat_snaps: Mapping[tuple[int, int], tuple[FloatArray, NDArray[np.bool_]]],
    season_g: Mapping[int, Any],
    season_h: Mapping[int, FloatArray],
    off_base: int,
    def_base: int,
    pen_val: float = XRAPM_SPM_PENALTY,
) -> tuple[FloatArray, FloatArray]:
    """Fit direct possession-level xSPM_O and xSPM_D strictly on seasons < eval_season.

    Slices sparse ``season_g[tr_s]`` strictly onto players appearing in ``tr_s`` so BLAS
    dimensions and floating-point arithmetic are identical across dev and stress runs.
    """
    sample_f = next(iter(feat_snaps.values()))[0]
    k_feat = sample_f.shape[1]
    d_red = 9 + 2 * k_feat
    g_red = np.zeros((d_red, d_red), dtype=np.float64)
    h_red = np.zeros(d_red, dtype=np.float64)

    for tr_s in range(XRAPM_SPM_FIRST_TRAIN, eval_season):
        f_tr_full, _ = feat_snaps[(tr_s, date(tr_s, 10, 1).toordinal())]
        gy = season_g[tr_s]
        hy = season_h[tr_s]
        gy_oo_full = gy[off_base:def_base, off_base:def_base]
        gy_dd_full = gy[def_base:, def_base:]
        seen_tr = np.flatnonzero(
            (np.asarray(gy_oo_full.diagonal()).ravel() > 0.0)
            | (np.asarray(gy_dd_full.diagonal()).ravel() > 0.0)
        )
        f_tr = f_tr_full[seen_tr]
        off_idx = off_base + seen_tr
        def_idx = def_base + seen_tr

        g_cc = gy[:9, :9].toarray()
        g_co = np.asarray(gy[:9, off_idx] @ f_tr)
        g_cd = np.asarray(gy[:9, def_idx] @ f_tr)
        g_oo = np.asarray(f_tr.T @ (gy[off_idx, :][:, off_idx] @ f_tr))
        g_od = np.asarray(f_tr.T @ (gy[off_idx, :][:, def_idx] @ f_tr))
        g_dd = np.asarray(f_tr.T @ (gy[def_idx, :][:, def_idx] @ f_tr))
        g_red += np.block([[g_cc, g_co, g_cd], [g_co.T, g_oo, g_od], [g_cd.T, g_od.T, g_dd]])
        h_red += np.concatenate([hy[:9], f_tr.T @ hy[off_idx], f_tr.T @ hy[def_idx]])

    pen_spm = np.concatenate([np.full(9, 10.0), np.full(2 * k_feat, pen_val)])
    pen_spm[0] = 1e-6
    pen_spm[9] = 1e6
    pen_spm[9 + k_feat] = 1e6
    sol = np.linalg.solve(g_red + np.diag(pen_spm), h_red)
    return sol[9 : 9 + k_feat], sol[9 + k_feat :]


def compute_v3_xrapm_slot_diffs(
    avail_games: Sequence[Game],
    minutes: Mapping[tuple[int, str], Mapping[int, float]],
    data_root: Path,
    panel_cache_dir: Path,
) -> tuple[dict[str, FloatArray], dict[str, object]]:
    """Compute strictly causal dual-target `v3_xrapm_luck` & `v3_xrapm_actual` slot diffs.

    Returns ``({"v3_xrapm_luck": arr_luck, "v3_xrapm_actual": arr_actual}, audit)`` aligned to
    ``avail_games``. Every file is SHA-256 verified before reading, weekly Gram blocks remain
    sparse CSR for low memory footprint, and every solve is restricted strictly to causal active
    players so dev predictions match within 1e-9 when extending to stress.
    """
    if not avail_games:
        return {"v3_xrapm_luck": np.empty(0), "v3_xrapm_actual": np.empty(0)}, {"games": 0}

    eval_seasons = sorted({g.season for g in avail_games})
    last_season = max(eval_seasons)
    seasons = list(range(XRAPM_FIRST_SEASON, last_season + 1))

    all_pids, pid_to_idx, first_seen_mature, blocks, starters = _load_panel_blocks(
        panel_cache_dir, seasons
    )
    p_shots = build_player_spatial_shots(data_root, seasons)
    birth_ord, draft_info, ncaa_by_pid, syn_by_pid_yr, matchup_map = _load_auxiliary_priors(
        data_root, last_season
    )
    events = _load_player_events(data_root, seasons, pid_to_idx, starters, p_shots, matchup_map)

    by_wk: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, g in enumerate(avail_games):
        by_wk[(g.season, g.week_monday_ord)].append(i)
    sorted_eval_wks = sorted(by_wk.items())

    week_cutoffs = [
        (s, min(avail_games[i].day.toordinal() for i in idxs)) for (s, _wk), idxs in sorted_eval_wks
    ]
    train_cutoffs = [
        (yr, date(yr, 10, 1).toordinal()) for yr in range(XRAPM_SPM_FIRST_TRAIN, last_season + 1)
    ]
    feat_snaps = _build_causal_feature_snapshots(
        all_pids,
        pid_to_idx,
        first_seen_mature,
        events,
        train_cutoffs + week_cutoffs,
        birth_ord,
        draft_info,
        ncaa_by_pid,
        syn_by_pid_yr,
    )

    n_p = len(all_pids)
    dim = 2 * n_p + 9
    off_base, def_base = 9, 9 + n_p
    sorted_blocks = sorted(blocks.items())

    # Precompute per-season sparse Gram sums for xSPM training (< eval_season)
    season_g: dict[int, Any] = {}
    season_hl: dict[int, FloatArray] = {}
    season_ha: dict[int, FloatArray] = {}
    for yr in range(XRAPM_SPM_FIRST_TRAIN, last_season):
        gy: Any = sparse.csr_matrix((dim, dim), dtype=np.float64)
        hly = np.zeros(dim, dtype=np.float64)
        hay = np.zeros(dim, dtype=np.float64)
        for (y_, _wk), (gw, hlw, haw, _mm) in sorted_blocks:
            if y_ == yr:
                gy = gy + gw
                hly += hlw
                hay += haw
        season_g[yr] = gy.tocsr()
        season_hl[yr] = hly
        season_ha[yr] = hay

    spm_luck: dict[int, tuple[FloatArray, FloatArray]] = {}
    spm_act: dict[int, tuple[FloatArray, FloatArray]] = {}
    for s in eval_seasons:
        spm_luck[s] = _fit_xspm_weights_for_season(
            s, feat_snaps, season_g, season_hl, off_base, def_base
        )
        spm_act[s] = _fit_xspm_weights_for_season(
            s, feat_snaps, season_g, season_ha, off_base, def_base
        )
    del season_g, season_hl, season_ha

    n_av = len(avail_games)
    diff_luck = np.zeros(n_av, dtype=np.float64)
    diff_act = np.zeros(n_av, dtype=np.float64)

    for (season, _wk), idxs in sorted_eval_wks:
        cutoff = min(avail_games[i].day.toordinal() for i in idxs)
        f_cur, active_mask = feat_snaps[(season, cutoff)]
        act_idx = np.flatnonzero(active_mask)
        n_act = len(act_idx)
        if n_act == 0:
            raise ValueError(f"no active players before cutoff {date.fromordinal(cutoff)}")

        # Project strictly onto causal active players so future-season rookies never enter G or means!
        f_act = f_cur[act_idx]
        po_l = f_act @ spm_luck[season][0]
        pd_l = f_act @ spm_luck[season][1]
        po_a = f_act @ spm_act[season][0]
        pd_a = f_act @ spm_act[season][1]
        po_l = po_l - float(np.mean(po_l))
        pd_l = pd_l - float(np.mean(pd_l))
        po_a = po_a - float(np.mean(po_a))
        pd_a = pd_a - float(np.mean(pd_a))

        keep_cols = np.concatenate(
            [np.arange(9, dtype=np.int64), off_base + act_idx, def_base + act_idx]
        )
        dim_a = len(keep_cols)
        # Accumulate directly into ONE dense (dim_a x dim_a) matrix from sparse CSR blocks (~25 MB)
        g_acc = np.zeros((dim_a, dim_a), dtype=np.float64)
        hl_acc = np.zeros(dim_a, dtype=np.float64)
        ha_acc = np.zeros(dim_a, dtype=np.float64)

        for (yr, _w), (gw, hlw, haw, max_m) in sorted_blocks:
            if max_m > cutoff:
                continue
            age_s = season - yr
            if age_s < 0 or age_s > XRAPM_MAX_SEASON_AGE:
                continue
            w = (XRAPM_SEASON_DECAY**age_s) * (2.0 ** (-max(0, cutoff - max_m) / XRAPM_DAY_HL))
            g_sub = gw[keep_cols, :][:, keep_cols].tocoo()
            g_acc[g_sub.row, g_sub.col] += w * g_sub.data
            hl_acc += w * hlw[keep_cols]
            ha_acc += w * haw[keep_cols]

        pen = np.concatenate(
            [np.full(9, 10.0), np.full(n_act, XRAPM_LAM_O), np.full(n_act, XRAPM_LAM_D)]
        )
        pen[0] = 1e-6
        g_acc[np.diag_indices(dim_a)] += pen
        chol = np.linalg.cholesky(g_acc)
        rhs_l = hl_acc + pen * np.concatenate([np.zeros(9), po_l, pd_l])
        rhs_a = ha_acc + pen * np.concatenate([np.zeros(9), po_a, pd_a])
        y_tmp = linalg.solve_triangular(
            chol, np.column_stack([rhs_l, rhs_a]), lower=True, check_finite=False
        )
        sol = linalg.solve_triangular(chol, y_tmp, lower=True, trans="T", check_finite=False)

        tl_act = sol[9 : 9 + n_act, 0] + sol[9 + n_act :, 0]
        ta_act = sol[9 : 9 + n_act, 1] + sol[9 + n_act :, 1]
        cold_l = float(np.percentile(tl_act, 15))
        cold_a = float(np.percentile(ta_act, 15))

        # Strictly causal active-player lookup; any player with zero prior matured
        # games/possessions receives the 15th-percentile active-player cold prior.
        luck_map = {int(all_pids[act_idx[j]]): float(tl_act[j]) for j in range(n_act)}
        act_map = {int(all_pids[act_idx[j]]): float(ta_act[j]) for j in range(n_act)}

        for i in idxs:
            g = avail_games[i]
            hm = minutes[(g.game_id, g.home_team)]
            am = minutes[(g.game_id, g.away_team)]
            diff_luck[i] = math.fsum(
                (m / 48.0) * luck_map.get(p, cold_l) for p, m in hm.items()
            ) - math.fsum((m / 48.0) * luck_map.get(p, cold_l) for p, m in am.items())
            diff_act[i] = math.fsum(
                (m / 48.0) * act_map.get(p, cold_a) for p, m in hm.items()
            ) - math.fsum((m / 48.0) * act_map.get(p, cold_a) for p, m in am.items())

    if not (np.isfinite(diff_luck).all() and np.isfinite(diff_act).all()):
        raise ValueError("nonfinite v3-xRAPM slot diffs")

    audit = {
        "seasons_loaded": seasons,
        "eval_seasons": eval_seasons,
        "players_total": n_p,
        "events_loaded": len(events),
        "weeks_solved": len(sorted_eval_wks),
        "lam_o": XRAPM_LAM_O,
        "lam_d": XRAPM_LAM_D,
        "season_decay": XRAPM_SEASON_DECAY,
        "day_hl": XRAPM_DAY_HL,
        "spm_penalty": XRAPM_SPM_PENALTY,
    }
    return {"v3_xrapm_luck": diff_luck, "v3_xrapm_actual": diff_act}, audit
