"""Placebos for a fold: is the effect of folding the flagged rows larger than that of removing rows that
carry no record-processing signal?

    python -m recflag.placebos RUN_DIR --fold B --base T [--draws 20] [--seed 1] [--swap] [--top-n 100]

The real effect: alerts under the base configuration that vanish under base + fold.
Placebos (each repeated --draws times):
  thinning     : the same number of rows removed at random within each (district, field) series
                 (binomial thinning at the share the real fold keeps);
  concentrated : per series, the same number of rows removed at the share the fold removes in the weeks
                 where it acts, but in weeks drawn at random;
  swap (--swap, spatial folds only): coordinates swapped within district, field and year among the
                 burst candidates, the burst flag recomputed with the same SQL, then folded; this keeps
                 how often records meet by chance.
Removals are counted among (a) the top-n alerts by current count under no folding (ALL slices and field
slices; fixed lists, alive under the base) and (b) all alerts under the base.
Output RUN_DIR/placebo_<base>_<fold>.json
"""
import argparse, json, time
from pathlib import Path
import duckdb, numpy as np, pandas as pd
from .replay import Table, thin, concentrated
from .flags import burst_sql, M_PER_DEG_LAT, M_PER_DEG_LON_EQ


def removed(lists, sb, sT, nw):
    zero = np.zeros(nw, bool); out = {}
    for nm, lst in lists.items():
        alive = rem = 0
        for k, w in lst:
            if not sb.get(k, zero)[w]:
                continue
            alive += 1; rem += int(not sT.get(k, zero)[w])
        out[nm] = dict(alive=alive, removed=rem)
    return out


def summ(draws):
    o = {}
    for nm in draws[0]:
        v = np.array([d[nm]["removed"] for d in draws], float)
        o[nm] = dict(mean=round(float(v.mean()), 2), lo=float(np.percentile(v, 2.5)), hi=float(np.percentile(v, 97.5)),
                     alive=draws[0][nm]["alive"], n=len(v))
    return o


def swapped_burst(run, t, rng, radius, field=True):
    """Burst uids after swapping coordinates within district x field x year among burst candidates."""
    con = duckdb.connect()
    c = con.execute(f"""select p.uid, f.district, f.field, f.day, year(f.day) yr,
          p.lon*{M_PER_DEG_LON_EQ}*cos(radians(p.lat0)) x, p.lat*{M_PER_DEG_LAT} y
        from '{run}/reports.parquet' p join '{run}/flags.parquet' f using(uid)
        where not f.text_dup and f.district is not null and p.lat is not null""").df()
    c = c.sort_values(["district", "field", "yr", "uid"]).reset_index(drop=True)
    g = c.groupby(["district", "field", "yr"], sort=False).indices
    perm = np.arange(len(c))
    for ix in g.values():
        perm[ix] = ix[rng.permutation(len(ix))]
    c["x"] = c.x.to_numpy()[perm]; c["y"] = c.y.to_numpy()[perm]
    con.register("cand", c[["uid", "district", "field", "day", "x", "y"]])
    return set(con.execute(burst_sql(radius, field)).df().uid)


def run(run_dir, fold, base="none", draws=20, seed=1, swap=False, top_n=100, radius=25.0, top_fields=None):
    run = Path(run_dir); t = Table(run / "flags.parquet", top_fields=top_fields); nw = len(t.sundays); t0 = time.time()
    sig = lambda A: t.alerts(t.series(A))
    A_none = t.cells(t.keep_mask("none"))
    s_none = sig(A_none) if base == "none" else None
    S_none = t.series(A_none)
    lists = {f"top{top_n}_ALL": t.top(S_none, "ALL", top_n), f"top{top_n}_field": t.top(S_none, "field", top_n)}
    bcfg = base if base != "none" else ""
    keep_b = t.keep_mask(base); keep_bf = t.keep_mask(bcfg + fold)
    A0 = t.cells(keep_b); At = t.cells(keep_bf)
    sb = s_none if s_none is not None else sig(A0)
    lists["all_base_alerts"] = [(k, int(w)) for k, v in sb.items() for w in np.where(v)[0]]
    out = dict(fold=fold, base=base, draws=draws, seed=seed, rows_folded=int((A0 - At).sum()),
               real=removed(lists, sb, sig(At), nw))
    rng = np.random.default_rng(seed)
    out["thinning"] = summ([removed(lists, sb, sig(thin(A0, At, rng)), nw) for _ in range(draws)])
    rng = np.random.default_rng(seed + 1); R = A0 - At
    out["concentrated"] = summ([removed(lists, sb, sig(concentrated(A0, R, rng)), nw) for _ in range(draws)])
    if swap:
        if "B" not in fold:
            raise SystemExit("--swap applies to a fold that includes B")
        rng = np.random.default_rng(seed + 2); dr = []; nrows = []
        uid = t.F.uid.to_numpy()
        other = (bcfg + fold).replace("B", "") or "none"      # the folds other than burst stay as they are
        keep_o = t.keep_mask(other)
        for _ in range(draws):
            u = swapped_burst(run, t, rng, radius)
            m = keep_o & ~np.isin(uid, list(u))
            nrows.append(int((keep_b & ~m).sum())); dr.append(removed(lists, sb, sig(t.cells(m)), nw))
        out["swap"] = summ(dr); out["swap_rows_folded_mean"] = float(np.mean(nrows))
    out["seconds"] = round(time.time() - t0, 1)
    p = run / f"placebo_{base}_{fold}.json"
    p.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run_dir"); p.add_argument("--fold", required=True); p.add_argument("--base", default="none")
    p.add_argument("--draws", type=int, default=20); p.add_argument("--seed", type=int, default=1)
    p.add_argument("--swap", action="store_true"); p.add_argument("--top-n", type=int, default=100)
    p.add_argument("--radius", type=float, default=25.0); p.add_argument("--top-fields", type=int)
    a = p.parse_args()
    run(a.run_dir, a.fold, a.base, a.draws, a.seed, a.swap, a.top_n, a.radius, a.top_fields)
