"""Map a source table to the common report schema through a field mapping.

    python -m recflag.schema --mapping MAPPING.json --data DATA_DIR --out RUN_DIR

The mapping is a JSON file (examples in configs/mappings/):
  source     DuckDB table expression; "{data}" is replaced by the absolute DATA_DIR,
             e.g. "read_parquet('{data}/reports.parquet')" or a parenthesised subquery
  where      optional SQL filter over the source
  columns    one SQL expression over the source per common column; a missing column is NULL:
               uid, day, district, field, text, text_hash, n_char, lat, lon, staff_dup, staff_parent
             text_hash defaults to md5(text) and n_char to length(text) when text is given
  lat0       reference latitude of the local metric projection used by the burst flag
  coord_box  [lat_min, lat_max, lon_min, lon_max]; coordinates outside are set to NULL
  region_key options for the region_key flag (see flags.py)
  flags      options for the other flags (see flags.py)

Common schema, written to RUN_DIR/reports.parquet (one row per report):
  uid, day (date), district (raw value), field (report type), text (or NULL), text_hash, n_char,
  lat, lon, staff_dup (0/1), staff_parent (uid of the original, if any), lat0
Only the mapping changes between platforms; flags, replay, cube and trace are the same code.
RUN_DIR/run_config.json keeps the options that later steps read.
"""
import argparse, json, time
from pathlib import Path
import duckdb

COLS = dict(uid="varchar", day="date", district="varchar", field="varchar", text="varchar", text_hash="varchar",
            n_char="integer", lat="double", lon="double", staff_dup="integer", staff_parent="varchar")


def load_mapping(path, data_dir):
    m = json.loads(Path(path).read_text())
    d = str(Path(data_dir).resolve())
    m["source"] = m["source"].replace("{data}", d)
    rk = m.setdefault("region_key", {})
    if rk.get("rename_csv"):
        rk["rename_csv"] = rk["rename_csv"].replace("{data}", d)
    return m


def build(mapping, data_dir, out_dir):
    m = load_mapping(mapping, data_dir)
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    cols = m["columns"]
    sel = ", ".join(f"cast({cols[c]} as {t}) AS {c}" if cols.get(c) else f"null::{t} AS {c}" for c, t in COLS.items())
    where = f"where {m['where']}" if m.get("where") else ""
    lat0 = float(m["lat0"]); a, b, c, d = m["coord_box"]
    inbox = f"(lat between {a} and {b} and lon between {c} and {d})"
    con = duckdb.connect()
    t0 = time.time()
    con.execute(f"create view s1 as select {sel} from {m['source']} {where}")
    con.execute(f"""copy (select uid, day, district, field, text,
        coalesce(text_hash, case when length(text) >= 1 then md5(text) end) text_hash,
        coalesce(n_char, length(text))::integer n_char,
        case when {inbox} then lat end lat, case when {inbox} then lon end lon,
        coalesce(staff_dup, 0)::integer staff_dup, staff_parent, {lat0}::double lat0
      from s1 where day is not null and uid is not null) to '{out}/reports.parquet' (format parquet)""")
    n = con.execute(f"select count(*) from '{out}/reports.parquet'").fetchone()[0]
    cfg = {"mapping": Path(mapping).name, "lat0": lat0, "region_key": m.get("region_key", {}), "flags": m.get("flags", {}),
           "rows": int(n), "load_s": round(time.time() - t0, 1)}
    (out / "run_config.json").write_text(json.dumps(cfg, indent=1))
    print(n, "rows ->", out / "reports.parquet")
    return n


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--mapping", required=True); p.add_argument("--data", required=True); p.add_argument("--out", required=True)
    a = p.parse_args()
    build(a.mapping, a.data, a.out)
