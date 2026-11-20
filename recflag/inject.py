"""Injection harness: insert synthetic records into real series and measure whether RecFlag (a) lets the
injection raise an alert, (b) traces the alert to the injected rows, (c) removes it under the matching
fold, and where this breaks. It measures sensitivity and traceability, not detection accuracy
(an exact copy being found by text_dup is true by definition).

    python -m recflag.inject RUN_DIR [--sites 200] [--seed 1] [--from YYYY-MM-DD] [--to YYYY-MM-DD] [--conditions TF1 BU25 ...]

Needs RUN_DIR/flags.parquet, reports.parquet, gap_days.parquet (recflag.flags) and builds
RUN_DIR/recflag.duckdb for the trace queries if missing.

Sites: (district, field, Sunday) with no alert under none/T/B/TB/TN, baseline mean > 0, no gap day in
the 13-week window and >= 30 real points in the past year, drawn in equal numbers from the terciles of
the baseline mean. k* = smallest number of injected rows that raises the alert under no folding
(binary search; all injections fall in the alert week). Flags of the injected rows are recomputed with
the same definitions, against the real rows of the same district-days; injected uids sort after the
real ones, so the real rows' flags do not change.

Conditions (name: text, place, days -> matching fold):
  TF1 / TF7      same text hash, points from the series' real points, one day / spread over 7 days -> T
  TFn1 / TFn6    near-identical synthetic texts (1 / 6 of 200 characters changed)                -> T+N
  BU12/BU25/BUd50/BUd100  distinct texts, uniform in a disc of 12.5/25/50/100 m around a real point -> T+B
  BUc30/50/100   distinct texts on a grid with 30/50/100 m spacing, one day                      -> T+B
  BU7            BU25 spread over 7 days                                                         -> T+B
  NC1 / NC7      negative control: distinct texts, real points + 5 m jitter, 1 / 7 days     (must not be removed)
Output RUN_DIR/inject_sites.parquet (one row per site and condition) and RUN_DIR/inject_summary.json.
"""
import argparse, json, string, time
from pathlib import Path
import duckdb, numpy as np, pandas as pd
from . import minhash as MH, trace as TR
from .replay import Table, stats as rule_stats, WINDOW, BASE_WEEKS
from .flags import M_PER_DEG_LAT, M_PER_DEG_LON_EQ

CFGS = {"none": (0, 0, 0), "T": (1, 0, 0), "B": (0, 0, 1), "TB": (1, 0, 1), "TN": (1, 1, 0)}
COND = {"TF1": ("same", "pool", 1), "TF7": ("same", "pool", 7), "TFn1": ("near1", "pool", 1), "TFn6": ("near6", "pool", 1),
        "BU12": ("distinct", "disc12.5", 1), "BU25": ("distinct", "disc25", 1), "BUd50": ("distinct", "disc50", 1),
        "BUd100": ("distinct", "disc100", 1), "BUc30": ("distinct", "grid30", 1), "BUc50": ("distinct", "grid50", 1),
        "BUc100": ("distinct", "grid100", 1), "BU7": ("distinct", "disc25", 7), "NC1": ("distinct", "pool", 1), "NC7": ("distinct", "pool", 7)}
MATCH = {c: ("T" if c.startswith("TF") and not c.startswith("TFn") else "TN" if c.startswith("TFn") else "TB") for c in COND}
PREFIX = "zINJ"
TEXT_LEN = 200


def bsearch(pred, K):
    if not pred(K):
        return K + 1
    lo, hi = 1, K
    while lo < hi:
        mid = (lo + hi) // 2
        if pred(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def spiral(n):
    r = int(np.ceil(np.sqrt(n))) // 2 + 2
    g = [(a, b) for a in range(-r, r + 1) for b in range(-r, r + 1)]
    g.sort(key=lambda p: (max(abs(p[0]), abs(p[1])), np.arctan2(p[1], p[0])))
    return np.array(g[:n], float)


def near_fold(sigs, days, td):
    """MinHash near-duplicate fold among the injected rows only (same constants as minhash.py)."""
    n = len(sigs); M = np.stack(sigs); ok = np.ones(n, bool)
    cl = MH.clusters(M, ok, np.zeros(n, int))
    return pd.DataFrame({"d": days, "cl": cl}).duplicated().to_numpy() & ~td


def run(run_dir, n_sites=200, seed=1, date_from=None, date_to=None, conditions=None):
    t_all = time.time(); run = Path(run_dir); rng = np.random.default_rng(seed)
    t = Table(run / "flags.parquet"); F = t.F; S = t.sundays; cal = t.cal; D = t.D
    if (F.uid.astype(str) >= PREFIX).any():
        raise SystemExit(f"some real uids sort after '{PREFIX}'; change PREFIX so injected rows come last")
    nK, nF = len(t.keys), len(t.fields)
    A = {c: t.cells(~((bool(v[0]) & t.flag["T"]) | (bool(v[1]) & t.flag["N"]) | (bool(v[2]) & t.flag["B"]))) for c, v in CFGS.items()}
    sig = lambda v: rule_stats(v, S)[5]
    SIGF = {c: np.zeros((nK, nF, len(S)), bool) for c in CFGS}
    for c in CFGS:
        for i in range(nK):
            for j in range(nF):
                if A[c][i, j].any():
                    SIGF[c][i, j] = sig(A[c][i, j])
    anyal = np.any([SIGF[c] for c in CFGS], 0)
    v = A["none"]; cs = np.concatenate([np.zeros((nK, nF, 1), np.int64), np.cumsum(v, 2)], 2)
    MEAN = np.stack([cs[:, :, S - WINDOW * i + 1] - cs[:, :, S - WINDOW * i - (WINDOW - 1)] for i in range(1, BASE_WEEKS + 1)], -1).mean(-1)
    gd = pd.read_parquet(run / "gap_days.parquet"); gd["day"] = pd.to_datetime(gd.day)
    gap = gd.set_index("day").gap_day.reindex(cal, fill_value=False).to_numpy().astype(bool)
    gcs = np.concatenate([[0], np.cumsum(gap)])
    win_gap = np.array([gcs[e + 1] - gcs[e - (WINDOW * (BASE_WEEKS + 1) - 1)] > 0 for e in S])
    okw = ~win_gap
    if date_from:
        okw &= cal[S] >= pd.Timestamp(date_from)
    if date_to:
        okw &= cal[S] <= pd.Timestamp(date_to)
    elig = (~anyal) & (MEAN > 0) & okw[None, None, :]
    # coordinates of the real rows (metres), aligned with the table rows
    rp = pd.read_parquet(run / "reports.parquet", columns=["uid", "lat", "lon", "lat0"]).set_index("uid").reindex(F.uid)
    lat0 = float(rp.lat0.dropna().iloc[0])
    X = rp.lon.to_numpy() * M_PER_DEG_LON_EQ * np.cos(np.radians(lat0)); Y = rp.lat.to_numpy() * M_PER_DEG_LAT
    KI, FI, DI = t.ki, t.fi, t.di; FT = ~t.flag["T"]; okxy = FT & np.isfinite(X) & np.isfinite(Y)
    order = np.lexsort((DI, FI, KI)); pk = (KI * nF + FI)[order]
    starts = np.searchsorted(pk, np.arange(nK * nF)); ends = np.searchsorted(pk, np.arange(nK * nF), "right")

    def pool(i, j, e):
        o = order[starts[i * nF + j]:ends[i * nF + j]]
        return o[okxy[o] & (DI[o] > e - 365) & (DI[o] <= e - 7)]
    cand = np.argwhere(elig); m = MEAN[elig]
    if len(cand) == 0:
        raise SystemExit("no eligible site weeks")
    cut = np.quantile(m, [1 / 3, 2 / 3]); strat = np.digitize(m, cut)
    SITES = []
    per = [n_sites // 3 + (1 if s < n_sites % 3 else 0) for s in range(3)]
    for s, n in zip(range(3), per):
        got = 0
        for q in rng.permutation(np.where(strat == s)[0]):
            i, j, w = cand[q]
            if len(pool(i, j, S[w])) < 30:
                continue
            SITES.append(dict(i=int(i), j=int(j), w=int(w), stratum=["low", "mid", "high"][s])); got += 1
            if got == n:
                break

    def alert_with(vec, w, days, counts):
        v2 = vec.copy(); np.add.at(v2, days, counts); return bool(sig(v2)[w])
    for s in SITES:
        e = S[s["w"]]; vec = A["none"][s["i"], s["j"]]
        s["kmin0"] = bsearch(lambda k: alert_with(vec, s["w"], [e], [k]), 20000)
        s["K"] = int(min(max(3 * s["kmin0"], 200), 3000)); s["base_mean"] = float(MEAN[s["i"], s["j"], s["w"]])
    letters = np.array(list(string.ascii_lowercase))

    def gen(s, cname, sid):
        tx, pl, nd = COND[cname]; K = s["K"]; i, j, e = s["i"], s["j"], S[s["w"]]; r = np.random.default_rng([seed, sid])
        d0 = e - int(r.integers(0, 7)); off = int(r.integers(0, 7))
        days = np.full(K, d0) if nd == 1 else e - 6 + (off + np.arange(K)) % 7
        P = pool(i, j, e); sd = P[r.integers(len(P))]; sx, sy = X[sd], Y[sd]
        if pl == "pool":
            q = P[r.integers(0, len(P), K)]; x = X[q] + r.normal(0, 5, K); y = Y[q] + r.normal(0, 5, K)
        elif pl.startswith("disc"):
            R = float(pl[4:]); rr = R * np.sqrt(r.random(K)); th = 2 * np.pi * r.random(K); x = sx + rr * np.cos(th); y = sy + rr * np.sin(th)
        else:
            g = spiral(K) * float(pl[4:]); th = r.random() * np.pi / 2; c_, s_ = np.cos(th), np.sin(th)
            x = sx + g[:, 0] * c_ - g[:, 1] * s_; y = sy + g[:, 0] * s_ + g[:, 1] * c_
        sigs = None
        if tx == "same":
            h = np.array([f"inj-same-{sid}"] * K)
        elif tx.startswith("near"):
            mm = int(tx[4:]); base = letters[r.integers(0, 26, TEXT_LEN)]; texts = []
            for _ in range(K):
                tt = base.copy(); tt[r.choice(TEXT_LEN, mm, replace=False)] = letters[r.integers(0, 26, mm)]; texts.append("".join(tt))
            h = np.array([f"inj-near-{sid}-{q}" for q in range(K)]); sigs = [MH.signature(tt) for tt in texts]
        else:
            h = np.array([f"inj-distinct-{sid}-{q}" for q in range(K)])
        df = pd.DataFrame({"scen": sid, "uid": [f"{PREFIX}{sid:05d}_{q:06d}" for q in range(K)], "ki": i, "fi": j,
                           "d": days.astype(int), "h": h, "x": x, "y": y})
        return df, sigs
    con = duckdb.connect()
    fs = json.loads((run / "flags_summary.json").read_text()); r2 = float(fs["radius"]) ** 2
    fcond = "and a.fi=b.fi" if fs.get("field_condition", True) else ""

    def flags_for(INJ):
        """text_dup among injected rows (hashes cannot collide with real ones), burst against injected and real rows."""
        con.register("inj", INJ)
        kd = pd.MultiIndex.from_frame(INJ[["ki", "fi", "d"]].drop_duplicates())
        sel = np.where(okxy & pd.MultiIndex.from_arrays([KI, FI, DI]).isin(kd))[0]
        con.register("rc", pd.DataFrame({"ki": KI[sel], "fi": FI[sel], "d": DI[sel], "x": X[sel], "y": Y[sel]}))
        out = con.execute(f"""with t as (select *, row_number() over (partition by scen,ki,d,h order by uid)>1 td from inj),
            c as (select * from t where not td),
            b1 as (select distinct b.scen,b.uid from c a join c b on a.scen=b.scen and a.ki=b.ki {fcond} and a.d=b.d and a.uid<b.uid
                   and (a.x-b.x)^2+(a.y-b.y)^2<={r2}),
            b2 as (select distinct c.scen,c.uid from c join rc r on c.ki=r.ki {fcond.replace('a.', 'c.').replace('b.', 'r.')} and c.d=r.d and (c.x-r.x)^2+(c.y-r.y)^2<={r2})
            select t.scen,t.uid,t.td, (b1.uid is not null or b2.uid is not null) bd, (b2.uid is not null) bd_real
            from t left join b1 using(scen,uid) left join b2 using(scen,uid) order by t.scen,t.uid""").df()
        con.unregister("inj"); con.unregister("rc"); return out
    conds = conditions or list(COND)
    jobs = [(s, c) for s in SITES for c in conds]
    GEN = {}
    for cname in conds:
        js = [(s, sid) for sid, (s, c) in enumerate(jobs) if c == cname]
        dfs, SG = [], {}
        for s, sid in js:
            df, sg = gen(s, cname, sid); dfs.append(df); SG[sid] = sg
        INJ = pd.concat(dfs, ignore_index=True)
        INJ = INJ.merge(flags_for(INJ), on=["scen", "uid"]).sort_values(["scen", "uid"])
        for s, sid in js:
            GEN[sid] = (INJ[INJ.scen == sid], SG[sid])
    TRC = duckdb.connect(); TRC.execute(f"attach '{TR.build_db(run)}' as rf (read_only)")
    TRACE = {"T": "T", "B": "B", "TB": "TB", "TN": "TN"}
    ROWS = []
    for sid, (s, cname) in enumerate(jobs):
        g, sg = GEN[sid]; i, j, w = s["i"], s["j"], s["w"]; e = S[w]; K = s["K"]
        days = g.d.to_numpy(); td = g.td.to_numpy(); bd = g.bd.to_numpy()
        nd_at = (lambda k: near_fold(sg[:k], days[:k], td[:k])) if sg is not None else (lambda k: np.zeros(k, bool))

        def keep(c, k, nd):
            tt, nn, bb = CFGS[c]; return ~((bool(tt) & td[:k]) | (bool(nn) & nd) | (bool(bb) & bd[:k]))
        rec = dict(site=sid, cond=cname, match=MATCH[cname], stratum=s["stratum"], base_mean=s["base_mean"], K=K)
        for c in CFGS:
            vec = A[c][i, j]

            def pred(k, c=c, vec=vec):
                kp = keep(c, k, nd_at(k) if CFGS[c][1] else np.zeros(k, bool))
                dd, cn = np.unique(days[:k][kp], return_counts=True); return alert_with(vec, w, dd, cn)
            rec[f"kmin_{c}"] = bsearch(pred, K)
        k = rec["kmin_none"]; rec["kstar"] = k
        if k <= K:
            nd = nd_at(k)
            for c in CFGS:
                kp = keep(c, k, nd); dd, cn = np.unique(days[:k][kp], return_counts=True)
                rec[f"inj_folded_{c}"] = int((~kp).sum()); rec[f"alert_at_kstar_{c}"] = alert_with(A[c][i, j], w, dd, cn)
            rec["inj_burst_real_neighbour"] = int(g.bd_real.to_numpy()[:k].sum())
            dist, fld, asof = t.keys[i], t.fields[j], str(cal[e].date())
            TRC.execute("create or replace temp table rows as select * from rf.rows where district=? and day between ?::date - 90 and ?::date", [dist, asof, asof])
            ins = pd.DataFrame({"uid": g.uid.to_numpy()[:k], "district": dist, "field": fld, "day": cal[days[:k]].date,
                                "text_dup": td[:k], "near_dup": nd, "burst": bd[:k]})
            TRC.register("ins", ins); TRC.execute("insert into rows select uid, district, field, day, text_dup, near_dup, burst from ins"); TRC.unregister("ins")
            for c, tc in TRACE.items():
                t1 = time.perf_counter(); tr = TR.trace(TRC, (dist, fld, asof), tc); dt = time.perf_counter() - t1
                ninj = sum(1 for f_ in tr["folded"] if f_["uid"].startswith(PREFIX))
                rec[f"tr_folded_{c}"] = len(tr["folded"]); rec[f"tr_inj_{c}"] = ninj
                rec[f"tr_precision_{c}"] = ninj / len(tr["folded"]) if tr["folded"] else np.nan; rec[f"tr_recall_{c}"] = ninj / k
                rec[f"tr_ms_{c}"] = 1000 * dt
                rec[f"tr_consistent_{c}"] = bool(tr["before"]["alert"]) and (tr["after"]["alert"] == rec[f"alert_at_kstar_{c}"]) and ninj == rec[f"inj_folded_{c}"]
        ROWS.append(rec)
    R = pd.DataFrame(ROWS); R.to_parquet(run / "inject_sites.parquet", index=False)
    summ = {}
    for cname, g in R.groupby("cond", sort=False):
        a = g[g.kstar <= g.K]; mc = MATCH[cname]
        summ[cname] = dict(sites=len(g), alert_raised=len(a), kstar_median=float(a.kstar.median()) if len(a) else None,
                           removed_by_match=round(float((~a[f"alert_at_kstar_{mc}"].astype(bool)).mean()), 3) if len(a) else None,
                           removed_by={c: round(float((~a[f"alert_at_kstar_{c}"].astype(bool)).mean()), 3) for c in CFGS if c != "none"} if len(a) else None,
                           trace_precision=round(float(a[f"tr_precision_{mc}"].mean()), 3) if len(a) else None,
                           trace_recall=round(float(a[f"tr_recall_{mc}"].mean()), 3) if len(a) else None,
                           trace_consistent=round(float(a[f"tr_consistent_{mc}"].mean()), 3) if len(a) else None)
    out = dict(sites=len(SITES), eligible_site_weeks=int(len(cand)), tercile_cut=[float(x) for x in cut], seed=seed,
               conditions=summ, seconds=round(time.time() - t_all, 1))
    (run / "inject_summary.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run_dir"); p.add_argument("--sites", type=int, default=200); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--from", dest="date_from"); p.add_argument("--to", dest="date_to"); p.add_argument("--conditions", nargs="*")
    a = p.parse_args()
    run(a.run_dir, a.sites, a.seed, a.date_from, a.date_to, a.conditions)
