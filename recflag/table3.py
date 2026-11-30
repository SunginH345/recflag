"""Porting check on public 311 data (rows, gap days, staff-duplicate recall and precision) from runs of schema -> flags -> staff_check.

    python -m recflag.table3 OUT_DIR [--expected reproduce/us_port_check.json]

OUT_DIR holds one run directory per city (nyc, chicago, sf, boston). Prints and writes
OUT_DIR/table3.json; with --expected, compares the data-determined columns with the paper's values
(rows in millions, gap days, recall, precision lower bound, recall over all staff duplicates,
rows without a district, exact-coordinate share of burst_25). Build seconds depend on the machine
and are reported, not compared.
"""
import argparse, json
from pathlib import Path

CITIES = ["nyc", "chicago", "sf", "boston"]


def row(run):
    f = json.loads((run / "flags_summary.json").read_text())
    r = dict(rows_m=round(f["rows"] / 1e6, 1), rows=f["rows"], build_s=f["flags_s"], gap_days=f["gap_days"],
             gap_day_list=f["gap_day_list"], null_district=f["null_district"], burst=f["burst"])
    if "burst_r0" in f:
        r["exact_over_25_pct"] = round(100 * f["burst_r0"] / max(f["burst"], 1), 1)
    sc = run / "staff_check.json"
    if sc.exists():
        s = json.loads(sc.read_text())
        r.update(recall_pct=s.get("recall_sameday"), precision_lb_pct=s.get("precision_lb"), recall_all_pct=s.get("recall_all"))
    return r


def fmt_pct(x):
    return None if x is None else f"{round(x):d}%"


def main(out_dir, expected=None):
    out = Path(out_dir); T = {c: row(out / c) for c in CITIES if (out / c / "flags_summary.json").exists()}
    res = {"table3": T}
    if expected:
        E = json.loads(Path(expected).read_text()); cmp = {}
        for c, e in E.items():
            if c not in T:
                continue
            got = T[c]; m = {}
            for k, v in e.items():
                g = got.get(k)
                if isinstance(v, str) and v.endswith("%"):
                    g = fmt_pct(g)
                m[k] = dict(paper=v, here=g, match=(g == v))
            cmp[c] = m
        res["comparison"] = cmp
        res["all_match"] = all(x["match"] for m in cmp.values() for x in m.values())
    (out / "table3.json").write_text(json.dumps(res, indent=1))
    print(f"{'city':10s} {'rows(M)':>8s} {'build s':>8s} {'gap':>4s} {'recall':>7s} {'prec>=':>7s}")
    for c, r in T.items():
        print(f"{c:10s} {r['rows_m']:8.1f} {r['build_s']:8.1f} {r['gap_days']:4d} {str(fmt_pct(r.get('recall_pct'))):>7s} {str(fmt_pct(r.get('precision_lb_pct'))):>7s}")
    if expected:
        for c, m in res["comparison"].items():
            bad = {k: x for k, x in m.items() if not x["match"]}
            print(c, "matches the paper" if not bad else f"DIFFERS: {bad}")
    return res


if __name__ == "__main__":
    p = argparse.ArgumentParser(); p.add_argument("out_dir"); p.add_argument("--expected")
    a = p.parse_args(); main(a.out_dir, a.expected)
