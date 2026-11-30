"""Algorithm 1: exact configuration-space audit of one candidate alert (Section IV-B of the paper).

A candidate e is a series (district, slice) and a Sunday. Its decision depends only on the records
in its 13-week window. Group those records by the set c = f(x) of rules that flag them; W[c] is the
13-week count vector of the records with combination c (index 0 = the current week, 1..12 = the
baseline weeks). Combination 0 holds the records no rule flags.

A configuration S (a bit mask over rules) excludes record x iff f(x) & S != 0. Configurations whose
union U(S) of excluded combinations is equal give the same counts and therefore the same decision
(Proposition 1). `class_table` builds the table U -> (number of configurations, fewest switches from
S0) one rule at a time (Proposition 2, proof in docs/proof_prop2.md) and evaluates the alert rule once
per final class. `enumerate_all` is the plain enumeration used as the reference.

    python -m recflag.classes --selftest 2000      # random windows, Algorithm 1 vs. enumeration
"""
import argparse, math, random


def alert_rule(v):
    """rolling_watch_v1 on a 13-week vector (same rule as recflag.replay)."""
    cur, base = v[0], v[1:]
    mean = sum(base) / 12.0
    if mean < 0.5 and cur >= 3:
        return True
    if cur < 5:
        return False
    if mean > 0 and cur / mean >= 2:
        return True
    if mean == 0 and cur > 0:
        return True
    sd = math.sqrt(sum((x - mean) ** 2 for x in base) / 11.0)
    return sd > 0 and (cur - mean) / sd >= 2


def _prepare(W):
    total = [0] * 13
    for v in W.values():
        for i in range(13):
            total[i] += v[i]
    present = [c for c in W if c != 0]
    rel = 0
    for c in present:
        rel |= c
    rules = [b for b in range(64) if rel >> b & 1]              # relevant rules only
    H = {b: sum(1 << i for i, c in enumerate(present) if c >> b & 1) for b in rules}
    return total, present, rules, H


def class_table(W, s0=0, rule=alert_rule):
    """Algorithm 1. Returns dict(R, d, m, n_classes, y0).

    R  = share of the 2^m configurations of the relevant rules that raise the alert
         (equal to the share over all 2^k, since irrelevant rules double every class alike);
    d  = fewest rule switches from s0 that change the decision (None if no configuration does).
    """
    total, present, rules, H = _prepare(W)
    vec = [W[c] for c in present]
    table = {0: [1, (0,) * 13, 0]}                               # U -> [n, removed counts, delta]
    for b in rules:
        Hb, in_s0 = H[b], (s0 >> b) & 1
        new = {}
        for U, (n, removed, delta) in table.items():
            for V, dv in ((U, delta + in_s0), (U | Hb, delta + 1 - in_s0)):   # rule b off / on
                e = new.get(V)
                if e is not None:
                    e[0] += n
                    e[2] = min(e[2], dv)
                    continue
                rv = list(removed)
                add, i = (V & ~U), 0
                while add:
                    if add & 1:
                        for j in range(13):
                            rv[j] += vec[i][j]
                    add >>= 1
                    i += 1
                new[V] = [n, tuple(rv), dv]
        table = new
    y = {U: rule([t - r for t, r in zip(total, rv)]) for U, (n, rv, dv) in table.items()}
    m = len(rules)
    R = sum(table[U][0] for U in table if y[U]) / float(1 << m)
    U0 = 0
    for b in rules:
        if s0 >> b & 1:
            U0 |= H[b]
    cand = [table[U][2] for U in table if y[U] != y[U0]]
    return {"R": R, "d": min(cand) if cand else None, "m": m, "n_classes": len(table), "y0": y[0]}


def enumerate_all(W, s0=0, rule=alert_rule):
    """Plain enumeration over all 2^m configurations of the relevant rules (reference)."""
    total, present, rules, H = _prepare(W)
    m = len(rules)
    ys, cache = [], {}
    for k in range(1 << m):
        U = 0
        for i, b in enumerate(rules):
            if k >> i & 1:
                U |= H[b]
        if U not in cache:
            v = list(total)
            for i, c in enumerate(present):
                if U >> i & 1:
                    for j in range(13):
                        v[j] -= W[c][j]
            cache[U] = rule(v)
        ys.append(cache[U])
    s0_rel = sum(1 << i for i, b in enumerate(rules) if s0 >> b & 1)
    d = [bin(k ^ s0_rel).count("1") for k in range(1 << m) if ys[k] != ys[s0_rel]]
    return {"R": sum(ys) / float(1 << m), "d": min(d) if d else None, "m": m, "n_classes": len(cache), "y0": ys[0]}


def _random_window(rng, k):
    W = {0: [rng.randint(0, 30) for _ in range(13)]}
    for _ in range(rng.randint(1, 8)):
        c = rng.randint(1, (1 << k) - 1)
        if rng.random() < 0.5:                                   # nested thresholds, as with radii
            c |= c << 1 & ((1 << k) - 1)
        W[c] = [rng.randint(0, 25) if rng.random() < 0.4 else 0 for _ in range(13)]
        W[c][0] += rng.randint(0, 40)
    return W


def selftest(n, k=10, seed=0):
    rng = random.Random(seed)
    for t in range(n):
        W = _random_window(rng, k)
        s0 = rng.randint(0, (1 << k) - 1) if t % 2 else 0
        a, b = class_table(W, s0), enumerate_all(W, s0)
        assert (a["R"], a["d"], a["m"], a["n_classes"], a["y0"]) == (b["R"], b["d"], b["m"], b["n_classes"], b["y0"]), (t, a, b)
    print(f"selftest: {n} random windows, Algorithm 1 equals enumeration (R, d, classes)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", type=int, default=1000)
    selftest(ap.parse_args().selftest)
