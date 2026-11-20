# RecFlag

Code for **"RecFlag: Tracing How Record Processing Changes Alerts over Citizen Reports"**.

RecFlag stores record-processing choices as row-level flags, replays a weekly rolling-watch alert rule under every combination of folding flags, and traces an alert to the folded reports and the rules that folded them. This repository contains the code only. It contains no data.

## Data statement

* **Korean national records: not released.** The results on the Korean citizen-report records (Sections III and VI of the paper; Tables I–II and IV–VIII) cannot be reproduced from this repository. The records are not public and are not included here in any form: no rows, texts, text hashes, coordinates, district names, aggregates, audit samples or human judgements. To run the code end to end without real records, `recflag.synth` generates a random table (see below). The synthetic values do not describe any real place, district or report, and results on them say nothing about the paper's Korean results.
* **US 311 data: public, downloaded by you.** `fetch/fetch_us311.py` downloads the four cities' data from their open-data portals (URLs below). The data remain under each city's terms of use and are not redistributed here.

## What this repository contains

| Paper element | Module |
|---|---|
| Field mapping from any source table to the common schema | `recflag/schema.py`, `configs/mappings/*.json` |
| Flags (Section IV-A): `region_key`, `text_dup`, `near_dup` (MinHash), `src_month`, `burst_r`, `gap_day` | `recflag/flags.py`, `recflag/minhash.py` |
| Alert replay, `rolling_watch_v1` rule | `recflag/replay.py` |
| Flag-combination cube, check of all eight configurations against direct recomputation, configuration space: R(e), d(e, S0), non-monotone alerts (Section IV-B) | `recflag/configs.py` |
| Alert trace query and its latency | `recflag/trace.py` |
| Placebos: thinning, coordinate swap, concentrated | `recflag/placebos.py` |
| Injection harness | `recflag/inject.py` |
| Porting to public 311 data, Table III | `scripts/run_us.sh`, `recflag/staff_check.py`, `recflag/table3.py` |
| Synthetic data | `recflag/synth.py`, `configs/mappings/synthetic.json` |

The paper's other analyses on the Korean records need data that are not released and are not included.

## Requirements

Python 3.10+ and `pip install -r requirements.txt` (DuckDB, NumPy, pandas, PyArrow). No GPU. Run all commands from the repository root. A US city takes from seconds to a few minutes; New York (22 M rows) needs about 16 GB of memory.

## Quick start: synthetic data, end to end

```bash
scripts/run_synthetic.sh work/synthetic
```

This generates about 230,000 synthetic reports (24 districts, 12 fields, three years) with planted artefacts: text floods, near-duplicate floods, same-place bursts, a single-source month, genuine increases, gap days, a renamed province, garbled and mis-entered districts. It then runs every step below and finishes with `tests/check_synthetic.py`, which checks that the planted artefacts are flagged, that all eight configurations from the cube equal direct recomputation, and that every step wrote its output. It takes about five minutes.

## Running on your own table

1. Write a mapping (copy `configs/mappings/synthetic.json` or a city mapping). The mapping gives a DuckDB table expression for the source and one SQL expression per common column:
   `uid, day, district, field, text, text_hash, n_char, lat, lon, staff_dup, staff_parent`.
   Columns you do not have are left out (NULL). If you give `text`, `text_hash` and `n_char` default to its MD5 and length. `lat0` is the reference latitude of the local metric projection, and `coord_box` sets coordinates outside the box to NULL. `region_key` holds the district normalisation (upper-casing, null values, rename table, minimum rows per key). `flags` holds the flag parameters (radius, extra radii, field condition, minimum text length, `src_month` and `gap_day` thresholds).
2. Run the steps:

```bash
python -m recflag.schema   --mapping my_mapping.json --data DATA_DIR --out RUN_DIR
python -m recflag.flags    RUN_DIR [--radius 25] [--no-field] [--workers 8]
python -m recflag.configs  RUN_DIR [--top-fields 12]
python -m recflag.trace    RUN_DIR "<district>" ALL 2024-06-16 TB      # one alert, one configuration
python -m recflag.trace    RUN_DIR --latency 200 --config TB           # timing on alerts TB removes
python -m recflag.placebos RUN_DIR --fold T --base none --draws 20
python -m recflag.placebos RUN_DIR --fold B --base T --draws 20 --swap
python -m recflag.inject   RUN_DIR --sites 200
```

Every path is an argument. Outputs (Parquet and JSON) go to `RUN_DIR`.

## US 311 data and Table III

Download (files are skipped if present; the years are those of Table III):

```bash
python fetch/fetch_us311.py nyc         data 2019 2025   # Socrata 76ig-c548 (2019) and erm2-nwe9 (2020-)
python fetch/fetch_us311.py chicago     data 2019 2024   # Socrata v6vf-nfxy
python fetch/fetch_us311.py sf          data 2019 2024   # Socrata vw6y-z8j6
python fetch/fetch_us311.py boston      data 2019 2025   # data.boston.gov annual files
python fetch/fetch_us311.py boston_text data 2019 2025   # reporter descriptions, Boston Open311 API (slow)
```

Portals:
`https://data.cityofnewyork.us/resource/{76ig-c548,erm2-nwe9}.csv`,
`https://data.cityofchicago.org/resource/v6vf-nfxy.csv`,
`https://data.sfgov.org/resource/vw6y-z8j6.csv`,
`https://data.boston.gov/dataset/8048697b-ad64-4bfc-b090-ee00169f2323` (annual CSV resources listed in the script),
`https://311.boston.gov/open311/v2/requests.json`.
Portal schemas and dataset identifiers change over time. Only the mappings in `configs/mappings/` are city-specific.

Run and compare with the paper:

```bash
for c in nyc chicago sf boston; do scripts/run_us.sh $c data out; done
python -m recflag.table3 out --expected reproduce/table3_paper.json
```

On data downloaded between August and November 2026, rows, gap days, recall, precision lower bound, recall over all staff duplicates, rows without a district and the exact-coordinate share of `burst_25` all equal the paper's values. Build seconds depend on the machine. Later downloads may differ as the portals revise their data. Numbers from US cities are a check that the method runs as described. They do not reproduce the Korean results.

## Definitions

* Alert rule (`rolling_watch_v1`): for each district (all reports, or one field) and each Sunday, the count of the last seven days is compared with the twelve preceding seven-day counts. The rule alerts if the count is at least 5 and either z ≥ 2 or the ratio to the baseline mean is at least 2. It also alerts if the baseline mean is below 0.5 and the count is at least 3.
* Alert key: district, slice, Sunday, rule version, label version.
* Configuration: the set of folding flags applied among `text_dup` (T), `near_dup` beyond exact duplicates (N) and `burst` (B). Flags are computed once, in a fixed order. A configuration only selects which flags to fold.
* Retention R(e): share of the eight configurations under which alert e is raised. It is a share of this predefined configuration space, not a probability or a measure of accuracy.
* Minimum configuration changes d(e, S0): the fewest rules to switch, starting from configuration S0, to flip the decision on alert e.
* Non-monotone alert: off under some configuration S and on again under a superset of S.

## Limitations

The alert rule, thresholds and flag parameters are those of the paper; nothing here selects them. Staff duplicate links are an incomplete reference, so the precision figure is a lower bound. The injection harness measures sensitivity and traceability, not detection accuracy, and its synthetic texts are random strings. Flag definitions (radius, field condition, taxonomy) are not maintained incrementally.

## License

MIT (code only). See `LICENSE`.
