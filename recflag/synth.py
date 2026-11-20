"""Synthetic citizen reports (two-level districts, twelve fields), so the pipeline runs end to end
without any real records.

    python -m recflag.synth OUT_DIR [--seed 0] [--days 1095] [--provinces 4] [--municipalities 6] [--no-text]

Every value is random. Districts are named P01..Pnn / M01..Mnn, fields F01..F12, report ids S000000001..,
and coordinates fall in a made-up 2 x 2 degree box near (1, 1) that stands for no real place.
Schema (one row per report; reporter text stored as hash and length):
  report_id, report_date (YYYYMMDD), province, municipality, field_code, lat, lon, text_hash, text_len
  text (synthetic token strings, so that near_dup can run; NULL with --no-text)
Planted record-processing artefacts (written to OUT_DIR/planted.json):
  text floods (one text copied many times in a district-day), near-duplicate floods (one text with
  small edits), bursts (many distinct reports within a few metres in a district-field-day), a
  single-source month, genuine increases (extra scattered reports over a week), gap days, a renamed
  province (old name before a switch day; OUT_DIR/region_renames.csv maps old to new keys), rows with a
  garbled district and a rare mis-entered district.
"""
import argparse, hashlib, json
from pathlib import Path
import numpy as np, pandas as pd

N_FIELDS = 12
VOCAB = 400
REPLACEMENT_CHAR = chr(0xFFFD)   # what a broken character encoding leaves in a name


def text_of(tokens):
    return " ".join(f"w{t:03d}" for t in tokens)


def run(out, seed=0, days=1095, n_prov=4, n_mun=6, with_text=True, start="2022-01-03"):
    rng = np.random.default_rng(seed); out = Path(out); out.mkdir(parents=True, exist_ok=True)
    cal = pd.date_range(start, periods=days, freq="D")
    dist = [(f"P{p + 1:02d}", f"M{m + 1:02d}") for p in range(n_prov) for m in range(n_mun)]
    K = len(dist)
    center = rng.uniform(0.2, 1.8, (K, 2))                      # (lat, lon) inside the made-up box
    hot = center[:, None, :] + rng.normal(0, 0.01, (K, 20, 2))  # 20 recurring hotspots per district
    rate = rng.lognormal(-0.6, 0.8, (K, N_FIELDS))              # reports per district-field-day
    week = np.where(cal.dayofweek >= 5, 0.7, 1.0) * (1 + 0.2 * np.sin(2 * np.pi * np.arange(days) / 365.25))
    lam = rate[:, :, None] * week[None, None, :]
    n = rng.poisson(lam)
    ki, fi, di = np.nonzero(n); cnt = n[ki, fi, di]
    ki, fi, di = np.repeat(ki, cnt), np.repeat(fi, cnt), np.repeat(di, cnt)
    rows = pd.DataFrame({"k": ki, "f": fi, "d": di, "kind": "background", "event": -1})
    at_hot = rng.random(len(rows)) < 0.3
    h = hot[rows.k, rng.integers(0, 20, len(rows))] + rng.normal(0, 0.0003, (len(rows), 2))
    g = center[rows.k] + rng.normal(0, 0.03, (len(rows), 2))
    xy = np.where(at_hot[:, None], h, g)
    rows["lat"], rows["lon"] = xy[:, 0], xy[:, 1]
    rows["tok"] = [rng.integers(0, VOCAB, rng.integers(4, 40)) for _ in range(len(rows))]
    planted = {"text_flood": [], "near_flood": [], "burst": [], "src_month": [], "increase": [], "gap_days": [], "thin_day": None}
    extra = []

    def add(k, f, d, lat, lon, toks, kind, ev):
        extra.append(pd.DataFrame({"k": k, "f": f, "d": d, "lat": lat, "lon": lon, "tok": toks, "kind": kind, "event": ev}))
    ev = 0
    for _ in range(60):                                         # text floods: one text, one point, one day
        k, f, d, m = rng.integers(K), rng.integers(N_FIELDS), rng.integers(100, days), int(rng.integers(5, 80))
        p = center[k] + rng.normal(0, 0.02, 2); toks = rng.integers(0, VOCAB, 20)
        add([k] * m, [f] * m, [d] * m, p[0] + rng.normal(0, 2e-5, m), p[1] + rng.normal(0, 2e-5, m), [toks] * m, "text_flood", ev)
        planted["text_flood"].append(dict(event=ev, district=" ".join(dist[k]), field=f"F{f + 1:02d}", day=str(cal[d].date()), copies=m)); ev += 1
    for _ in range(30):                                         # near-duplicate floods: one token of 40 edited
        k, f, d, m = rng.integers(K), rng.integers(N_FIELDS), rng.integers(100, days), int(rng.integers(5, 60))
        p = center[k] + rng.normal(0, 0.02, 2); base = rng.integers(0, VOCAB, 40); toks = []
        for _ in range(m):
            t = base.copy(); t[rng.integers(0, 40)] = rng.integers(0, VOCAB); toks.append(t)
        add([k] * m, [f] * m, [d] * m, p[0] + rng.normal(0, 3e-4, m), p[1] + rng.normal(0, 3e-4, m), toks, "near_flood", ev)
        planted["near_flood"].append(dict(event=ev, district=" ".join(dist[k]), day=str(cal[d].date()), copies=m)); ev += 1
    for _ in range(80):                                         # bursts: distinct reports within ~10 m
        k, f, d, m = rng.integers(K), rng.integers(N_FIELDS), rng.integers(100, days), int(rng.integers(4, 40))
        p = hot[k, rng.integers(20)]
        add([k] * m, [f] * m, [d] * m, p[0] + rng.normal(0, 4e-5, m), p[1] + rng.normal(0, 4e-5, m),
            [rng.integers(0, VOCAB, rng.integers(4, 40)) for _ in range(m)], "burst", ev)
        planted["burst"].append(dict(event=ev, district=" ".join(dist[k]), field=f"F{f + 1:02d}", day=str(cal[d].date()), reports=m)); ev += 1
    quiet = np.argsort(rate.sum(1))                             # single-source month in the two quietest districts
    for q in range(2):                                          # one text on many days of a month
        firsts = np.where(cal.day == 1)[0]; firsts = firsts[(firsts >= 100) & (firsts < days - 31)]
        k, f, ms = quiet[q], rng.integers(N_FIELDS), firsts[rng.integers(len(firsts))]
        n_copies = int(max(150, 30 * rate[k].sum()))            # about half of the district-month or more
        dd = ms + rng.integers(0, 28, n_copies); toks = rng.integers(0, VOCAB, 25)
        add([k] * len(dd), [f] * len(dd), dd, center[k, 0] + rng.normal(0, 0.03, len(dd)), center[k, 1] + rng.normal(0, 0.03, len(dd)),
            [toks] * len(dd), "src_month", ev)
        planted["src_month"].append(dict(event=ev, district=" ".join(dist[k]), month=str(cal[dd[0]].strftime("%Y-%m")), reports=len(dd))); ev += 1
    for _ in range(40):                                         # genuine increases: scattered extra reports over a week
        k, f, d0 = rng.integers(K), rng.integers(N_FIELDS), rng.integers(100, days - 7)
        m = int(rng.poisson(max(3.0, 7 * rate[k, f] * 2.5))) + 3
        dd = d0 + rng.integers(0, 7, m)
        add([k] * m, [f] * m, dd, center[k, 0] + rng.normal(0, 0.03, m), center[k, 1] + rng.normal(0, 0.03, m),
            [rng.integers(0, VOCAB, rng.integers(4, 40)) for _ in range(m)], "increase", ev)
        planted["increase"].append(dict(event=ev, district=" ".join(dist[k]), field=f"F{f + 1:02d}", first_day=str(cal[d0].date()), reports=m)); ev += 1
    rows = pd.concat([rows] + extra, ignore_index=True)
    gap = rng.choice(np.arange(120, days - 30), 3, replace=False)  # two empty days and one day at 10 % intake
    rows = rows[~rows.d.isin(gap[:2])]
    thin = (rows.d == gap[2]) & (rng.random(len(rows)) > 0.1)
    rows = rows[~thin].reset_index(drop=True)
    planted["gap_days"] = sorted(str(cal[g].date()) for g in gap[:2]); planted["thin_day"] = str(cal[gap[2]].date())
    # ids increase with the day (shuffled within a day), as on a platform that numbers reports on arrival
    rows = rows.iloc[np.lexsort((rng.random(len(rows)), rows.d.to_numpy()))].reset_index(drop=True)
    rows["report_id"] = [f"S{i + 1:09d}" for i in range(len(rows))]
    prov = np.array([dist[k][0] for k in rows.k], dtype=object); mun = np.array([dist[k][1] for k in rows.k], dtype=object)
    switch = days // 3                                          # the last province used an older name before this day
    old = (prov == f"P{n_prov:02d}") & (rows.d.to_numpy() < switch)
    prov[old] = f"P{n_prov:02d}-OLD"
    bad = rng.choice(len(rows), 50, replace=False); mun[bad] = [m + REPLACEMENT_CHAR for m in mun[bad]]   # garbled
    rare = rng.choice(len(rows), 30, replace=False); prov[rare] = "P01"; mun[rare] = "M99"           # mis-entered
    texts = [text_of(t) for t in rows.tok]
    df = pd.DataFrame({"report_id": rows.report_id, "report_date": cal[rows.d].strftime("%Y%m%d"),
                       "province": prov, "municipality": mun, "field_code": [f"F{f + 1:02d}" for f in rows.f],
                       "lat": rows.lat.round(7), "lon": rows.lon.round(7),
                       "text_hash": [hashlib.md5(t.encode()).hexdigest() for t in texts],
                       "text_len": [len(t) for t in texts], "text": texts if with_text else None,
                       "planted": rows.kind})
    df.drop(columns="planted").to_parquet(out / "reports_synthetic.parquet", index=False)
    df[["report_id", "planted"]].to_parquet(out / "planted_rows.parquet", index=False)
    pd.DataFrame({"old": [f"P{n_prov:02d}-OLD {m}" for _, m in dist[:n_mun]], "new": [f"P{n_prov:02d} {m}" for _, m in dist[:n_mun]]}
                 ).to_csv(out / "region_renames.csv", index=False)
    planted.update(rows=len(df), districts=K, fields=N_FIELDS, days=days, rename_switch_day=str(cal[switch].date()), garbled_rows=50, rare_key_rows=30)
    (out / "planted.json").write_text(json.dumps(planted, indent=1))
    print(len(df), "synthetic rows ->", out / "reports_synthetic.parquet")
    return df


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out"); p.add_argument("--seed", type=int, default=0); p.add_argument("--days", type=int, default=1095)
    p.add_argument("--provinces", type=int, default=4); p.add_argument("--municipalities", type=int, default=6)
    p.add_argument("--no-text", action="store_true")
    a = p.parse_args()
    run(a.out, a.seed, a.days, a.provinces, a.municipalities, not a.no_text)
