"""Checks on the synthetic end-to-end run (scripts/run_synthetic.sh): the planted artefacts are flagged,
the cube matches direct recomputation, and every step wrote its output.

    python tests/check_synthetic.py WORK_DIR
"""
import json, sys
from pathlib import Path
import pandas as pd

work = Path(sys.argv[1] if len(sys.argv) > 1 else "work/synthetic"); run = work / "run"
P = json.loads((work / "data" / "planted.json").read_text())
fl = pd.read_parquet(run / "flags.parquet").merge(
    pd.read_parquet(work / "data" / "planted_rows.parquet").rename(columns={"report_id": "uid"}), on="uid")
res = {}


def check(name, ok, detail):
    res[name] = dict(ok=bool(ok), detail=detail); print(("PASS " if ok else "FAIL ") + name, detail)


cs = json.loads((run / "configs_summary.json").read_text())
check("cube_equals_direct_all_8", all(c["counts_equal"] and c["alerts_equal"] for c in cs["checks"]), [c["alerts"] for c in cs["checks"]])
fs = json.loads((run / "flags_summary.json").read_text())
want = set(P["gap_days"]) | {P["thin_day"]}
check("gap_days_found", want <= set(fs["gap_day_list"]), dict(planted=sorted(want), flagged=fs["gap_day_list"]))
check("region_key_districts", fs["districts"] == P["districts"] and not fl.district.dropna().str.contains("OLD").any(),
      dict(districts=fs["districts"], expected=P["districts"], null_rows=fs["null_district"]))
check("region_key_nulls", fs["null_district"] >= P["garbled_rows"] + P["rare_key_rows"], fs["null_district"])
g = fl[fl.planted == "text_flood"]; n_extra = sum(e["copies"] - 1 for e in P["text_flood"])
check("text_flood_folded", g.text_dup.sum() >= 0.95 * n_extra, dict(text_dup=int(g.text_dup.sum()), extra_copies=n_extra))
g = fl[fl.planted == "near_flood"]; n_extra = sum(e["copies"] - 1 for e in P["near_flood"])
check("near_flood_folded", (g.text_dup | g.near_dup).sum() >= 0.8 * n_extra, dict(text_or_near=int((g.text_dup | g.near_dup).sum()), extra=n_extra))
g = fl[fl.planted == "burst"]; n_extra = sum(e["reports"] - 1 for e in P["burst"])
check("burst_folded", g.burst.sum() >= 0.8 * n_extra, dict(burst=int(g.burst.sum()), extra=n_extra))
g = fl[fl.planted == "src_month"]
check("src_month_flagged", g.src_month.mean() >= 0.9, dict(share=round(float(g.src_month.mean()), 3)))
g = fl[fl.planted == "background"]
check("background_rarely_text_dup", g.text_dup.mean() < 0.01, dict(share=round(float(g.text_dup.mean()), 4)))
for f in ["cube_counts.parquet", "config_alerts.parquet", "trace_latency_TB.json", "placebo_none_T.json", "placebo_T_B.json", "inject_summary.json"]:
    check("output_" + f, (run / f).exists(), str(run / f))
tl = json.loads((run / "trace_latency_TB.json").read_text())
check("trace_consistent_with_replay", tl["consistent_with_replay"] == tl["n"], tl)
inj = json.loads((run / "inject_summary.json").read_text())["conditions"]
check("inject_tf1_removed_more_than_negative_control", inj["TF1"]["removed_by_match"] > inj["NC1"]["removed_by_match"],
      dict(TF1=inj["TF1"]["removed_by_match"], NC1=inj["NC1"]["removed_by_match"]))
check("inject_traces_consistent", all((v["trace_consistent"] or 0) >= 0.95 for k, v in inj.items() if k in ("TF1", "BU12", "BU25")),
      {k: v["trace_consistent"] for k, v in inj.items()})
(work / "checks.json").write_text(json.dumps(res, indent=1))
bad = [k for k, v in res.items() if not v["ok"]]
print("ALL CHECKS PASS" if not bad else f"FAILED: {bad}")
sys.exit(1 if bad else 0)
