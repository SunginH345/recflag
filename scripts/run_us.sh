#!/bin/bash
# Porting check on public US 311 data (Table III of the paper):
#   scripts/run_us.sh <city> <data_dir> <out_dir> [python]      city: nyc | chicago | sf | boston
# data_dir holds what fetch/fetch_us311.py downloaded (<data_dir>/<city>/..., and boston_text/ for Boston).
set -e
city=$1; data=$2; out=$3; py=${4:-python}
$py -m recflag.schema --mapping configs/mappings/$city.json --data "$data" --out "$out/$city"
$py -m recflag.flags "$out/$city" --workers 8
$py -m recflag.staff_check "$out/$city"
