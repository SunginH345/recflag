"""Trace an alert under a configuration: the rule's statistics with and without the folds, and the
identifiers of the folded reports in the current window with the rule(s) that fold them.

    python -m recflag.trace RUN_DIR DISTRICT SLICE ASOF CONFIG       # SLICE = ALL or a field, ASOF = a Sunday
    python -m recflag.trace RUN_DIR --latency 200 [--config TB]      # timing on alerts the config removes

The first call builds RUN_DIR/recflag.duckdb, a persistent table rows(uid, district, field, day,
text_dup, near_dup, burst) indexed on (district, day); later calls query it.
Any DuckDB connection holding such a table (named rows) can be passed to stats(), folded(), trace().
"""
import argparse, json, time
from pathlib import Path
import duckdb, numpy as np, pandas as pd
from .replay import RULE, FLAGS, WINDOW, BASE_WEEKS, MIN_COUNT, Z_MIN, RATIO_MIN, SPARSE_MEAN, SPARSE_COUNT


def build_db(run_dir):
    db = Path(run_dir) / "recflag.duckdb"
    if db.exists():
        return db
    con = duckdb.connect(str(db))
    con.execute(f"""create table rows as select uid, district, coalesce(field,'?') field, day::date AS day,
        coalesce(text_dup,false) text_dup, coalesce(near_dup,false) near_dup, coalesce(burst,false) burst
        from '{Path(run_dir) / 'flags.parquet'}' where district is not null""")
    con.execute("create index ix_district_day on rows(district, day)")
    con.close()
    return db


def keep_expr(config):
    folded = " or ".join(FLAGS[c] for c in config if c in FLAGS) if config != "none" else ""
    return f"not ({folded})" if folded else "true"


def _where(sl, days_back):
    return f"district=? and day between ?::date - {days_back} and ?::date" + ("" if sl == "ALL" else " and field=?")


def stats(con, key, keep="true"):
    district, sl, asof = key
    p = [district, asof, asof] + ([] if sl == "ALL" else [sl])
    n = dict(con.execute(f"select floor((?::date - day)/{WINDOW})::int k, count(*) from rows where {_where(sl, WINDOW * (BASE_WEEKS + 1) - 1)} and {keep} group by 1",
                         [asof] + p).fetchall())
    cur = n.get(0, 0); base = np.array([n.get(i, 0) for i in range(1, BASE_WEEKS + 1)], float)
    mean, std = base.mean(), base.std(ddof=1)
    z = (cur - mean) / std if std > 0 else float("nan")
    ratio = cur / mean if mean > 0 else (float("inf") if cur > 0 else float("nan"))
    alert = bool((mean < SPARSE_MEAN and cur >= SPARSE_COUNT) or (cur >= MIN_COUNT and ((std > 0 and z >= Z_MIN) or ratio >= RATIO_MIN)))
    return dict(count=int(cur), base_mean=round(mean, 2), base_sd=round(std, 2), z=round(z, 2), ratio=round(ratio, 2), alert=alert)


def folded(con, key, config):
    district, sl, asof = key
    p = [district, asof, asof] + ([] if sl == "ALL" else [sl])
    return con.execute(f"""select uid, concat_ws('+', case when text_dup then 'text_dup' end, case when near_dup then 'near_dup' end,
        case when burst then 'burst' end) rules from rows where {_where(sl, WINDOW - 1)} and not ({keep_expr(config)})""", p).fetchall()


def trace(con, key, config):
    return dict(alert=dict(district=key[0], slice=key[1], asof=key[2], rule=RULE), config=config,
                before=stats(con, key), after=stats(con, key, keep_expr(config)),
                folded=[dict(uid=u, rules=r) for u, r in folded(con, key, config)])


def latency(run_dir, n=200, config="TB", seed=7):
    """Time window statistics and full traces on n alerts that `config` removes (needs config_alerts.parquet)."""
    con = duckdb.connect(str(build_db(run_dir)), read_only=True)
    ya = pd.read_parquet(Path(run_dir) / "config_alerts.parquet")
    rm = ya[ya.y_none & ~ya[f"y_{config}"]]
    rm = rm.sample(min(n, len(rm)), random_state=seed)
    ta, tb, agree, nrows = [], [], 0, []
    for r in rm.itertuples():
        k = (r.district, r.slice, r.asof)
        t0 = time.perf_counter(); stats(con, k, keep_expr(config)); ta.append(time.perf_counter() - t0)
        t0 = time.perf_counter(); tr = trace(con, k, config); tb.append(time.perf_counter() - t0)
        nrows.append(len(tr["folded"])); agree += int(tr["before"]["alert"] and not tr["after"]["alert"])
    q = lambda x: (round(1000 * float(np.median(x)), 1), round(1000 * float(np.percentile(x, 95)), 1)) if x else None
    out = dict(n=len(ta), config=config, window_stats_ms_median_p95=q(ta), full_trace_ms_median_p95=q(tb),
               folded_rows_median=int(np.median(nrows)) if nrows else 0, consistent_with_replay=agree)
    (Path(run_dir) / f"trace_latency_{config}.json").write_text(json.dumps(out, indent=1))
    print(out)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run_dir"); p.add_argument("key", nargs="*", help="DISTRICT SLICE ASOF CONFIG")
    p.add_argument("--latency", type=int); p.add_argument("--config", default="TB")
    a = p.parse_args()
    if a.latency:
        latency(a.run_dir, a.latency, a.config)
    else:
        district, sl, asof, config = a.key
        con = duckdb.connect(str(build_db(a.run_dir)), read_only=True)
        t0 = time.perf_counter(); r = trace(con, (district, sl, asof), config); ms = round(1000 * (time.perf_counter() - t0), 1)
        print(json.dumps({**{k: v for k, v in r.items() if k != "folded"}, "folded_rows": len(r["folded"]), "ms": ms}, indent=1, ensure_ascii=False))
        print("first folded rows:", r["folded"][:5])
