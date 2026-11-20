"""Configuration space: flag-combination cube, check against direct recomputation, and alert behaviour.

    python -m recflag.configs RUN_DIR [--top-fields N] [--top-n 100]

For the folds T (text_dup), N (near_dup beyond exact duplicates) and B (burst) there are eight
configurations. The cube stores one count per (district, field, day, flag combination); the daily
counts of a configuration S are the sum over the combinations c with c & S == 0.
Steps (in this order):
  1. build the cube;
  2. for every configuration, compare the cube's daily counts and alerts with a direct recomputation
     from the rows; stop if anything differs;
  3. time both ways (aggregation and alert judgement separately), and report the cube size;
  4. per alert key e: y_e(S) for all S, retention R(e) (share of the eight configurations in which e
     alerts), minimum configuration changes d(e, S0) from S0 = none and S0 = T, and alerts whose
     decision is non-monotone in the folds (off under S, on again under a superset of S);
  5. for the n largest alerts under no folding (ALL slices and field slices): removals per
     configuration, interaction of rules, alerts removed only by a combination.
R is a share of this predefined configuration space, not a probability or a measure of accuracy.
Outputs: cube_counts.parquet, config_alerts.parquet, configs_summary.json in RUN_DIR.
"""
import argparse, json, os, sys, time
from pathlib import Path
import numpy as np, pandas as pd
from .replay import Table, NAMES

YCOLS = [f"y_{n}" for n in NAMES]


def popcount(a, b):
    return bin(a ^ b).count("1")


def dmin(y, s0):
    ds = [popcount(s, s0) for s in range(8) if y[s] != y[s0]]
    return min(ds) if ds else np.nan


def non_monotone(Y):
    nm = np.zeros(len(Y), bool)
    for a in range(8):
        for b in range(8):
            if a != b and (a & b) == a:
                nm |= (~Y[:, a]) & Y[:, b]
    return nm


def summarise_list(tp):
    Yt = tp[YCOLS].to_numpy()
    rem = {NAMES[s]: int((~Yt[:, s]).sum()) for s in range(1, 8)}
    single = (~Yt[:, [1, 2, 4]]).any(1)
    return dict(n=len(tp), removed_by=rem, retained_all=int(Yt.all(1).sum()),
                flip_one_rule=int((tp.d_none == 1).sum()), d_none=dict(tp.d_none.value_counts(dropna=True).sort_index().astype(int).items()),
                only_combination=int(((~Yt.all(1)) & ~single).sum()), non_monotone=int(tp.non_monotone.sum()),
                interaction=dict(TB=rem["TB"] - rem["T"] - rem["B"], TN=rem["TN"] - rem["T"] - rem["N"],
                                 NB=rem["NB"] - rem["N"] - rem["B"], TNB_vs_singles=rem["TNB"] - rem["T"] - rem["N"] - rem["B"]))


def run(run_dir, top_fields=None, top_n=100):
    run = Path(run_dir); t = Table(run / "flags.parquet", top_fields=top_fields); out = {}
    out["flag_rows"] = {k: int(v.sum()) for k, v in t.flag.items()}
    t0 = time.perf_counter()
    C = np.zeros((len(t.keys), len(t.fields), t.D, 8), np.int32)
    np.add.at(C, (t.ki, t.fi, t.di, t.combo), 1)
    out["cube_build_s"] = round(time.perf_counter() - t0, 2)
    nz = np.nonzero(C)
    pd.DataFrame({"district": nz[0].astype(np.int32), "field": nz[1].astype(np.int32), "day": nz[2].astype(np.int32),
                  "combo": nz[3].astype(np.int8), "n": C[nz]}).to_parquet(run / "cube_counts.parquet", index=False)
    out["cube_nonempty_cells"] = int(len(nz[0])); out["cube_parquet_mb"] = round(os.path.getsize(run / "cube_counts.parquet") / 1e6, 2)
    out["cube_dense_mb"] = round(C.nbytes / 1e6, 1)
    checks, perf, Y = [], [], {}
    for s in range(8):
        cfg = NAMES[s]
        t1 = time.perf_counter(); Ad = t.cells(t.keep_mask(cfg)); agg_d = time.perf_counter() - t1
        t1 = time.perf_counter(); yd = t.alerts(t.series(Ad)); jud_d = time.perf_counter() - t1
        t1 = time.perf_counter(); Ac = C[..., [c for c in range(8) if (c & s) == 0]].sum(-1, dtype=np.int32); agg_c = time.perf_counter() - t1
        t1 = time.perf_counter(); yc = t.alerts(t.series(Ac)); jud_c = time.perf_counter() - t1
        ok_counts = bool(np.array_equal(Ad, Ac)); ok_alerts = set(yd) == set(yc) and all(np.array_equal(yd[k], yc[k]) for k in yd)
        checks.append(dict(config=cfg, counts_equal=ok_counts, alerts_equal=ok_alerts, alerts=int(sum(v.sum() for v in yd.values()))))
        perf.append(dict(config=cfg, direct_aggregate_s=round(agg_d, 3), cube_aggregate_s=round(agg_c, 4),
                         direct_judge_s=round(jud_d, 3), cube_judge_s=round(jud_c, 3)))
        Y[s] = yd
        if s == 0:
            S0 = t.series(Ad)
    out["checks"] = checks; out["perf"] = perf
    if not all(c["counts_equal"] and c["alerts_equal"] for c in checks):
        (run / "configs_summary.json").write_text(json.dumps(out, indent=1))
        sys.exit("cube and direct recomputation differ; stopping")
    keys = set().union(*[set(Y[s]) for s in Y]); nw = len(t.sundays); rows = []
    for k in keys:
        m = np.zeros((8, nw), bool)
        for s in range(8):
            if k in Y[s]:
                m[s] = Y[s][k]
        for w in np.where(m.any(0))[0]:
            rows.append((k[0], k[1], t.sunday(w), *m[:, w].tolist()))
    ya = pd.DataFrame(rows, columns=["district", "slice", "asof"] + YCOLS).sort_values(["district", "slice", "asof"]).reset_index(drop=True)
    Yv = ya[YCOLS].to_numpy()
    ya["R"] = Yv.mean(1)
    ya["d_none"] = [dmin(y, 0) for y in Yv]
    ya["d_T"] = [dmin(y, 1) for y in Yv]
    ya["non_monotone"] = non_monotone(Yv)
    ya.to_parquet(run / "config_alerts.parquet", index=False)
    base = ya[ya.y_none]
    out["alert_universe"] = int(len(ya)); out["created_only"] = int((~ya.y_none).sum())
    out["default_alerts"] = dict(n=int(len(base)), retained_all=int((base.R == 1).sum()),
                                 d_none=dict(base.d_none.value_counts(dropna=True).sort_index().astype(int).items()),
                                 removed_by_single={k: int((~base[f"y_{k}"]).sum()) for k in "TNB"},
                                 non_monotone=int(base.non_monotone.sum()))
    bt = ya[ya.y_T]
    out["from_T"] = dict(n=int(len(bt)), d_T=dict(bt.d_T.value_counts(dropna=True).sort_index().astype(int).items()))
    out["non_monotone_all"] = int(ya.non_monotone.sum())
    tops = {}
    for scope in ["ALL", "field"]:
        tp = pd.DataFrame([(k[0], k[1], t.sunday(w)) for k, w in t.top(S0, scope, top_n)], columns=["district", "slice", "asof"])
        tops[scope] = summarise_list(tp.merge(ya, how="left"))
    out[f"largest_{top_n}"] = tops
    (run / "configs_summary.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({k: v for k, v in out.items() if k not in ("checks", "perf")}, indent=1, default=str))
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run_dir"); p.add_argument("--top-fields", type=int); p.add_argument("--top-n", type=int, default=100)
    a = p.parse_args()
    run(a.run_dir, a.top_fields, a.top_n)
