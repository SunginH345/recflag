"""Download public 311 data for the four US cities used in the paper.

    python fetch/fetch_us311.py <city> <data_dir> [first_year] [last_year]

city: nyc | chicago | sf | boston | boston_text
Files are written under <data_dir>/<city>/ and skipped if already present.
The data stay under each city's terms of use; this repository does not redistribute them.
"""
import gzip, json, sys, time, urllib.parse, urllib.request
from datetime import date, timedelta
from pathlib import Path

UA = {"User-Agent": "recflag-reproduction"}

SOCRATA = {
    # city: (dataset by year, date column, order column)
    "nyc": (lambda y: "https://data.cityofnewyork.us/resource/" + ("76ig-c548" if y <= 2019 else "erm2-nwe9") + ".csv",
            "created_date", "unique_key"),
    "chicago": (lambda y: "https://data.cityofchicago.org/resource/v6vf-nfxy.csv", "created_date", "sr_number"),
    "sf": (lambda y: "https://data.sfgov.org/resource/vw6y-z8j6.csv", "requested_datetime", "service_request_id"),
}

BOSTON_BULK = {
    2019: "ea2e4696-4a2d-429c-9807-d02eb92e0222/download/lagan_311_open_data_2019_rvsd3.csv",
    2020: "6ff6a6fd-3141-4440-a880-6f60a37fe789/download/lagan_311_open_data_2020_rvsd3.csv",
    2021: "f53ebccd-bc61-49f9-83db-625f209c95f5/download/lagan_311_open_data_2021_rvsd3.csv",
    2022: "81a7b022-f8fc-4da5-80e4-b160058ca207/download/lagan_311_open_data_2022_rvsd3.csv",
    2023: "e6013a93-1321-4f2a-bf91-8d8a02f1e62f/download/lagan_311_open_data_2023_rvsd3.csv",
    2024: "dff4d804-5031-443a-8409-8344efd0e5c8/download/lagan_311_open_data_2024_rvsd3.csv",
    2025: "9d7c2214-4709-478a-a2e8-fb2020a5bb94/download/lagan_311_open_data_2025_rvsd3.csv",
}
BOSTON_BASE = "https://data.boston.gov/dataset/8048697b-ad64-4bfc-b090-ee00169f2323/resource/"
BOSTON_OPEN311 = "https://311.boston.gov/open311/v2/requests.json"


def get(url, tries=6, timeout=1200):
    for t in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except Exception as e:  # network hiccups and rate limits
            print("retry", t, e, flush=True)
            time.sleep(10 * (t + 1))
    raise RuntimeError(url)


def socrata(city, out, y0, y1):
    base, col, order = SOCRATA[city]
    for y in range(y0, y1 + 1):
        for m in range(1, 13):
            f = out / f"{y}-{m:02d}.csv"
            if f.exists() and f.stat().st_size > 0:
                continue
            s = date(y, m, 1); e = date(y + (m == 12), m % 12 + 1, 1)
            q = urllib.parse.urlencode({"$where": f"{col} >= '{s}T00:00:00' and {col} < '{e}T00:00:00'",
                                        "$limit": 2000000, "$order": order})
            f.write_bytes(get(base(y) + "?" + q))
            print(city, y, m, f.stat().st_size, flush=True)


def boston(out, y0, y1):
    for y in range(y0, y1 + 1):
        f = out / f"{y}.csv"
        if not (f.exists() and f.stat().st_size > 0):
            f.write_bytes(get(BOSTON_BASE + BOSTON_BULK[y]))
            print("boston", y, f.stat().st_size, flush=True)


def boston_text(out, y0, y1):
    """Reporter descriptions from Boston's Open311 API (one file per month)."""
    d = date(y0, 1, 1)
    while d.year <= y1:
        f = out / f"{d:%Y-%m}.jsonl.gz"
        nxt = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
        if not f.exists():
            rows = []
            day = d
            while day < nxt:
                p = 1
                while True:
                    q = urllib.parse.urlencode({"start_date": f"{day}T00:00:00Z", "end_date": f"{day + timedelta(days=1)}T00:00:00Z",
                                                "page_size": 300, "page": p})
                    page = json.loads(get(BOSTON_OPEN311 + "?" + q, timeout=120))
                    rows += [{"service_request_id": r.get("service_request_id"), "description": r.get("description")} for r in page]
                    if len(page) < 300 or p >= 60:
                        break
                    p += 1; time.sleep(0.5)
                day += timedelta(days=1)
            with gzip.open(f, "wt") as o:
                for r in rows:
                    o.write(json.dumps(r) + "\n")
            print("boston_text", d, len(rows), flush=True)
        d = nxt


if __name__ == "__main__":
    city, root = sys.argv[1], Path(sys.argv[2])
    y0 = int(sys.argv[3]) if len(sys.argv) > 3 else 2019
    y1 = int(sys.argv[4]) if len(sys.argv) > 4 else 2025
    out = root / city; out.mkdir(parents=True, exist_ok=True)
    if city in SOCRATA:
        socrata(city, out, y0, y1)
    elif city == "boston":
        boston(out, y0, y1)
    elif city == "boston_text":
        boston_text(out, y0, y1)
    else:
        sys.exit("unknown city")
