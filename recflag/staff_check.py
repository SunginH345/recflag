"""Burst flag against staff duplicate links (Table III of the paper).

    python -m recflag.staff_check <run_dir>

recall_sameday : share of staff duplicates whose linked original is on the same day (and that have
                 coordinates) which the burst flag flags
recall_all     : share of all staff duplicates the burst flag flags
precision_lb   : share of burst-flagged reports that staff marked as duplicates; a lower bound,
                 since staff mark only some duplicates
"""
import sys, json
from pathlib import Path
import duckdb


def run(run_dir):
    run = Path(run_dir); con = duckdb.connect()
    con.execute(f"""create view r as select p.uid, p.day, p.staff_dup, p.staff_parent, p.lat, f.burst
        from '{run}/reports.parquet' p join '{run}/flags.parquet' f using(uid)""")
    q = lambda s: con.execute(s).fetchone()
    if q("select count(*) from r where staff_dup=1")[0] == 0:
        print("no staff duplicate links in this city"); return
    a = q("select count(*) filter (where c.burst), count(*) from r c join r p on p.uid=c.staff_parent where c.staff_dup=1 and p.day=c.day and c.lat is not null")
    b = q("select count(*) filter (where burst), count(*) from r where staff_dup=1")
    c = q("select count(*) filter (where staff_dup=1), count(*) from r where burst")
    out = dict(recall_sameday=round(100 * a[0] / max(a[1], 1), 1), n_sameday=a[1],
               recall_all=round(100 * b[0] / max(b[1], 1), 1), n_staff_dup=b[1],
               precision_lb=round(100 * c[0] / max(c[1], 1), 1), n_burst=c[1])
    json.dump(out, open(run / "staff_check.json", "w"), indent=1); print(out)


if __name__ == "__main__":
    run(sys.argv[1])
