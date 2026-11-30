# Injected artifacts: all conditions

Section V-C of the paper reports four injection conditions and refers to this file for the others.
The harness is `recflag/inject.py`; its docstring defines the sites and conditions. Synthetic records
were injected into 200 real field-weeks that did not alert, until the rule alerted (median 5 records,
interquartile range 3–6), and the matching fold was applied. The table gives, for each condition, the
share of the 200 induced alerts that the matching fold removes, with a 95% interval. Numbers are
aggregates over the de-identified Korean records; no record-level data are included.

| Condition | Injected records | Matching fold | Alerts removed |
|---|---|---|---|
| TF1 | one text, one day | T | 97% (94–99%) |
| TF7 | one text, spread over 7 days | T | 16% (12–22%) |
| TFn1 | near-identical texts (1 of 200 characters changed), one day | T+N | 97% (94–99%) |
| TFn6 | near-identical texts (6 of 200 characters changed), one day | T+N | 0.5% (0–2%) |
| BU12 | distinct texts within 12.5 m of one point, one day | T+B | 97% (94–99%) |
| BU25 | distinct texts within 25 m of one point, one day | T+B | 91% (87–95%) |
| BUd50 | distinct texts within 50 m, one day | T+B | 78% (72–83%) |
| BUd100 | distinct texts within 100 m, one day | T+B | 40% (32–46%) |
| BUc30 | distinct texts on a 30 m grid, one day (control: nothing folded) | T+B | 3.5% (2–6%) |
| BUc50 | distinct texts on a 50 m grid, one day | T+B | 3.5% (1–6%) |
| BUc100 | distinct texts on a 100 m grid, one day | T+B | 3.5% (1–6%) |
| BU7 | BU25 spread over 7 days | T+B | 15% (10–20%) |
| NC1 | distinct texts at real points, one day (a genuine surge) | T+B | 16% (11–21%) |
| NC7 | distinct texts at real points, 7 days | T+B | 3.5% (1–6%) |

For the negative controls (NC1, NC7) a removal is an error: the text fold alone removes none of them,
and all removals come from the burst fold. The 3.5% floor of the grid conditions, whose injected
records are never folded, is the share of decisions changed by folding real records in the same
windows.
