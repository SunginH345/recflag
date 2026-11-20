#!/bin/bash
# End-to-end run on synthetic data:
#   [SEED=0] scripts/run_synthetic.sh [work_dir] [python]
# Generates the data, maps it, computes the flags, checks the cube against direct recomputation,
# analyses the configuration space, traces 50 alerts that TB removes, runs the placebos and a small injection run.
set -e
work=${1:-work/synthetic}; py=${2:-python}; seed=${SEED:-0}
$py -m recflag.synth "$work/data" --seed "$seed"
$py -m recflag.schema --mapping configs/mappings/synthetic.json --data "$work/data" --out "$work/run"
$py -m recflag.flags "$work/run" --workers 4
$py -m recflag.configs "$work/run"
$py -m recflag.trace "$work/run" --latency 50 --config TB
$py -m recflag.placebos "$work/run" --fold T --base none --draws 10
$py -m recflag.placebos "$work/run" --fold B --base T --draws 10 --swap
$py -m recflag.inject "$work/run" --sites 60
$py tests/check_synthetic.py "$work"
