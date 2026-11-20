"""Record-level flags in SQL (DuckDB), as defined in Section IV-A of the paper.

    python -m recflag.flags RUN_DIR [--radius R] [--no-field] [--workers N] [--near-dup-uids FILE]

Input  RUN_DIR/reports.parquet (common schema, see schema.py) and RUN_DIR/run_config.json
Output RUN_DIR/flags.parquet, one row per report:
         uid, district (= region_key), field, day, text_dup, near_dup, burst, src_month, gap_day
         [, burst_r<r> for each extra radius]
       RUN_DIR/gap_days.parquet (calendar), RUN_DIR/flags_summary.json
Flags are computed once, in a fixed order; a configuration later only chooses which flags to fold.

  region_key : district trimmed (optionally upper-cased); NULL if empty, in null_values or containing
               U+FFFD (garbled); then renamed through an optional table (rename_csv: old,new
               [,valid_from,valid_to]); keys with fewer than min_rows rows are set to NULL.
               Rows with a NULL key take no part in alerts.
  text_dup   : an earlier report (by uid) of the same district and day has the same text hash;
               only texts of at least min_chars characters
  near_dup   : MinHash near duplicate (minhash.py) that is not text_dup; needs the text column, or
               --near-dup-uids: a Parquet file with column uid, from minhash.fold run where the text is kept
  burst      : an earlier report (by uid) of the same district, field and day lies within r metres,
               among reports that are not text_dup; no transitive closure; grid blocking on cells of
               side r; r = 0 means identical coordinates. --no-field drops the field condition.
  src_month  : the report's text hash makes up >= src_month_share and >= src_month_min_rows of its
               district-month
  gap_day    : a day with no reports, or with a total below gap_ratio times the median of the
               non-empty days within +-gap_halfwindow days
"""
import argparse, json, resource, time
from pathlib import Path
import duckdb, pandas as pd
from . import minhash

DEFAULT_REGION = dict(upper=False, null_values=[""], drop_replacement_char=True, rename_csv=None, min_rows=0)
DEFAULT_FLAGS = dict(radius=25, extra_radii=[], field_condition=True, min_chars=30, src_month_min_rows=100,
                     src_month_share=0.3, gap_ratio=0.2, gap_halfwindow=14, near_dup=True)
M_PER_DEG_LAT, M_PER_DEG_LON_EQ = 110540, 111320   # metres per degree (local equirectangular projection)


def burst_sql(radius, field):
    cond = "and a.field=b.field" if field else ""
    if radius == 0:
        geo = "a.x=b.x and a.y=b.y"
        cell = 1.0
    else:
        geo = f"abs(a.cx-b.cx)<=1 and abs(a.cy-b.cy)<=1 and (a.x-b.x)^2+(a.y-b.y)^2<={radius}*{radius}"
        cell = radius
    return f"""select distinct b.uid from (select *, floor(x/{cell})::bigint cx, floor(y/{cell})::bigint cy from cand) a
        join (select *, floor(x/{cell})::bigint cx, floor(y/{cell})::bigint cy from cand) b
        on a.district=b.district and a.day=b.day {cond} and a.uid<b.uid and {geo}"""


def build(run_dir, radius=None, field=None, workers=1, near_dup_uids=None):
    run = Path(run_dir)
    cfg = json.loads((run / "run_config.json").read_text()) if (run / "run_config.json").exists() else {}
    rk = {**DEFAULT_REGION, **cfg.get("region_key", {})}
    fo = {**DEFAULT_FLAGS, **cfg.get("flags", {})}
    if radius is not None:
        fo["radius"] = radius
    if field is not None:
        fo["field_condition"] = field
    con = duckdb.connect(); T = {}
    rep = f"'{run}/reports.parquet'"

    def step(name, sql):
        t = time.time(); con.execute(sql); T[name] = round(time.time() - t, 2)
    t0 = time.time()
    # region_key
    k0 = "upper(trim(district))" if rk["upper"] else "trim(district)"
    nulls = ", ".join("'" + str(v).replace("'", "''") + "'" for v in rk["null_values"]) or "''"
    garbled = "or contains(k0, chr(65533))" if rk["drop_replacement_char"] else ""
    if rk.get("rename_csv"):
        ren = pd.read_csv(rk["rename_csv"], dtype=str)
        for c in ("valid_from", "valid_to"):
            if c not in ren:
                ren[c] = None
        con.register("ren_df", ren)
        con.execute("create table ren as select old, new, try_cast(valid_from as date) vf, try_cast(valid_to as date) vt from ren_df")
        rename = "left join ren on ren.old=k1.k0 and (ren.vf is null or k1.day>=ren.vf) and (ren.vt is null or k1.day<=ren.vt)"
        newk = "coalesce(ren.new, k1.k0)"
    else:
        rename, newk = "", "k1.k0"
    step("region_key", f"""create table rk0 as with k1 as (select uid, day, {k0} k0 from {rep})
        select k1.uid, case when k1.k0 is null or k1.k0 in ({nulls}) {garbled.replace('k0', 'k1.k0')} then null else {newk} end district
        from k1 {rename}""")
    if rk["min_rows"]:
        con.execute(f"""create table rk as select uid, case when count(*) over (partition by district) < {int(rk['min_rows'])}
            then null else district end district from rk0""")
    else:
        con.execute("create table rk as select * from rk0")
    lat0 = f"(select any_value(lat0) from {rep})"
    step("load", f"""create table r as select p.uid, p.day, p.field, p.text_hash, p.n_char, rk.district,
        p.lon*{M_PER_DEG_LON_EQ}*cos(radians({lat0})) x, p.lat*{M_PER_DEG_LAT} y
        from {rep} p join rk using(uid)""")
    mc = int(fo["min_chars"])
    step("text_dup", f"""create table td as select uid, (text_hash is not null and n_char>={mc} and
        row_number() over (partition by district, day, text_hash order by uid)>1) text_dup from r""")
    con.execute("""create table cand as select r.uid, district, field, day, x, y
        from r join td using(uid) where not text_dup and district is not null and x is not null""")
    radii = [float(fo["radius"])] + [float(x) for x in fo.get("extra_radii", []) if float(x) != float(fo["radius"])]
    for r_ in radii:
        step(f"burst_{r_:g}", f"create table bu_{int(r_ * 10)} as {burst_sql(r_, fo['field_condition'])}")
    sm_n, sm_s = int(fo["src_month_min_rows"]), float(fo["src_month_share"])
    step("src_month", f"""create table sm as with m as (select uid, district, text_hash, n_char, strftime(day,'%Y-%m') ym from r),
        t as (select district, ym, count(*) tot from m group by all),
        c as (select district, ym, text_hash, count(*) n from m where text_hash is not null and n_char>={mc} group by all)
        select m.uid from m join c using(district, ym, text_hash) join t using(district, ym) where c.n>={sm_n} and c.n>={sm_s}*t.tot""")
    hw, gr = int(fo["gap_halfwindow"]), float(fo["gap_ratio"])
    step("gap_day", f"""create table gd as with n as (select day, count(*) c from r group by day),
        cal as (select unnest(generate_series((select min(day) from r),(select max(day) from r), interval 1 day))::date AS day),
        s as (select cal.day, coalesce(c,0) c from cal left join n using(day)),
        m as (select day, c, median(case when c>0 then c end) over (order by day rows between {hw} preceding and {hw} following) med from s)
        select day, c, (c=0 or c<{gr}*med) gap_day from m""")
    flags_s = round(time.time() - t0, 1)
    # near_dup (Python; only when the reports carry text)
    has_text = con.execute(f"select count(*) from {rep} where text is not null").fetchone()[0] > 0
    t1 = time.time()
    if near_dup_uids:
        nd = pd.read_parquet(near_dup_uids, columns=["uid"]).astype({"uid": str})
    elif has_text and fo.get("near_dup", True):
        d = con.execute(f"select p.uid, rk.district, p.day, p.text, p.n_char from {rep} p join rk using(uid)").df()
        nd = pd.DataFrame({"uid": minhash.fold(d, min_chars=mc, workers=workers).astype(str)})
        del d
    else:
        nd = pd.DataFrame({"uid": pd.Series([], dtype=str)})
    con.register("nd", nd)
    T["near_dup"] = round(time.time() - t1, 1)
    extra = "".join(f", r.uid in (select uid from bu_{int(r_ * 10)}) burst_r{r_:g}" for r_ in radii[1:])
    con.execute(f"""copy (select r.uid, r.district, r.field, r.day, td.text_dup,
        (not td.text_dup and r.uid in (select uid from nd)) near_dup,
        r.uid in (select uid from bu_{int(radii[0] * 10)}) burst, r.uid in (select uid from sm) src_month, gd.gap_day {extra}
        from r join td using(uid) join gd using(day)) to '{run}/flags.parquet' (format parquet)""")
    con.execute(f"copy (select * from gd order by day) to '{run}/gap_days.parquet' (format parquet)")
    q = lambda s: con.execute(s).fetchone()
    st = q(f"""select count(*), sum(text_dup::int), sum(near_dup::int), sum(burst::int), sum(src_month::int),
        count(*) filter (where district is null), count(distinct district) from '{run}/flags.parquet'""")
    raw_keys = q(f"select count(distinct district) from {rep}")[0]
    gaps = [str(r[0]) for r in con.execute("select day from gd where gap_day order by day").fetchall()]
    out = dict(rows=st[0], text_dup=st[1], near_dup=st[2], burst=st[3], src_month=st[4], null_district=st[5],
               districts_raw=raw_keys, districts=st[6], gap_days=len(gaps), gap_day_list=gaps[:50],
               radius=radii[0], field_condition=fo["field_condition"], flags_s=flags_s, step_s=T,
               max_rss_gb=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 2))
    for r_ in radii[1:]:
        out[f"burst_r{r_:g}"] = q(f"select count(*) from bu_{int(r_ * 10)}")[0]
    (run / "flags_summary.json").write_text(json.dumps(out, indent=1, default=str))
    print({k: v for k, v in out.items() if k != "gap_day_list"})
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("run_dir"); p.add_argument("--radius", type=float); p.add_argument("--no-field", action="store_true")
    p.add_argument("--workers", type=int, default=1); p.add_argument("--near-dup-uids")
    a = p.parse_args()
    build(a.run_dir, radius=a.radius, field=False if a.no_field else None, workers=a.workers, near_dup_uids=a.near_dup_uids)
