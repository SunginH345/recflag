# Alert-rule settings and robust alert rules

Section III-B of the paper states that the dependence of alerts on processing holds under nine other
settings of the alert rule and under three robust alert rules fixed in advance. This file gives the
definitions and the aggregate results. All numbers are counts of alerts on the de-identified Korean
records (2019–2025); no record-level data are included.

## Default rule (`rolling_watch_v1`)

For each series and Sunday, `c` is the count of the last seven days and the baseline is the 12
preceding seven-day counts with mean `mu` and sample standard deviation `sd`. The rule raises an alert
if `(c >= 5 and (z >= 2 or c/mu >= 2)) or (mu < 0.5 and c >= 3)`, with `z = (c - mu)/sd`.
If `sd = 0` the z condition is false; if `mu = 0`, `c/mu` is treated as infinite for `c > 0`.

## Nine other settings

Each setting changes one parameter of the default rule. The 100 highest-volume alerts are re-selected
for each setting from its own alerts with nothing folded. T and TB columns: of these 100, the number
removed by the text fold and by the text and burst folds together; the placebo columns give the mean
and the 2.5–97.5 percentile range of the concentrated placebo (Section III-B).

| Setting | Alerts | T | T placebo | TB | TB placebo | Invariant (8 configurations) | Change under one rule | Multiple rules only |
|---|---|---|---|---|---|---|---|---|
| default (z 2, ratio 2, 12 weeks) | 73,859 | 25 | 9.5 [5–13] | 52 | 12.7 [7–18] | 45 | 47 | 8 |
| z 1.5 | 88,359 | 22 | 9.9 [5–15] | 45 | 10.3 [6–15] | 51 | 37 | 12 |
| z 2.5 | 67,803 | 27 | 12.3 [9–16] | 52 | 14.7 [11–20] | 43 | 49 | 8 |
| z 3 | 65,283 | 23 | 11.3 [9–15] | 54 | 15.3 [10–20] | 41 | 55 | 4 |
| ratio 1.5 | 115,863 | 28 | 12.0 [9–16] | 55 | 14.9 [9–19] | 42 | 48 | 10 |
| ratio 3 | 57,769 | 24 | 9.1 [5–12] | 50 | 12.2 [7–17] | 47 | 45 | 8 |
| baseline 8 weeks | 77,137 | 19 | 6.8 [4–10] | 37 | 9.1 [5–13] | 58 | 35 | 7 |
| baseline 26 weeks | 77,249 | 29 | 12.3 [9–16] | 52 | 16.0 [13–19] | 45 | 46 | 9 |
| z condition only | 56,153 | 24 | 9.1 [5–12] | 50 | 12.2 [7–17] | 47 | 45 | 8 |
| ratio condition only | 63,232 | 23 | 11.2 [8–14] | 50 | 17.4 [13–21] | 49 | 49 | 2 |

In every setting both folds remove more of the 100 highest-volume alerts than the upper end of the
placebo range.

## Three robust alert rules

The low-baseline clause `(mu < 0.5 and c >= 3)` is kept in all rules.

* **R1, median/MAD score.** `med` = median of the baseline, `MAD` = median absolute deviation,
  `z_rob = (c - med)/(1.4826 MAD)` (the default z when `MAD = 0`). Alert if
  `c >= 5 and (z_rob >= 2 or c/mu >= 2)`.
* **R1m, ratio to the median.** As R1, with the ratio taken to the median: `c/med >= 2`.
* **R2, quasi-Poisson bound** (a simplified Farrington-type bound). `phi = max(1, var/mu)`,
  `U = mu + 2 sqrt(phi mu)`. Alert if `c >= 5 and c > U`.

| Rule | Alerts | Invariant (of 100) | Change under one rule | Multiple rules only | T removes (of 100) | Concentrated placebo, mean [2.5–97.5] |
|---|---|---|---|---|---|---|
| default | 73,859 | 45 | 47 | 8 | 25 | 11.8 [10–15] |
| R1 | 94,206 | 40 | 50 | 10 | 24 | 10.4 [6–16] |
| R1m | 104,255 | 38 | 52 | 10 | 25 | 11.3 [7–17] |
| R2 | 54,246 | 47 | 45 | 8 | 24 | 11.3 [9–15] |

Under the robust rules a single processing rule still changes 45–52 of the 100 highest-volume alerts,
and the text fold still removes more of them than the concentrated placebo.

The placebo here uses 20 draws per rule, so its default-rule range differs slightly from the 200-draw
range reported in Section III-B of the paper.
