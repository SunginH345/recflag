"""Replay of the weekly rolling-watch alert rule over the flagged table.

Rule (rolling_watch_v1): for each slice (all reports of a district, or one field of a district) and
each Sunday, compare the count of the last seven days with the twelve preceding seven-day counts;
alert if count >= 5 and (z >= 2 or ratio to the baseline mean >= 2), or if the baseline mean < 0.5
and count >= 3. Sundays are judged from the 13th week of the data on.

An alert key is (district, slice, asof Sunday, rule version, label version).
A configuration is the set of folding flags applied, among text_dup (T), near_dup (N), burst (B).
"""
import numpy as np, pandas as pd

RULE = "rolling_watch_v1"
FLAGS = {"T": "text_dup", "N": "near_dup", "B": "burst"}       # bit 1, 2, 4
NAMES = ["none", "T", "N", "TN", "B", "TB", "NB", "TNB"]        # configuration S = bit set
WINDOW, BASE_WEEKS = 7, 12
MIN_COUNT, Z_MIN, RATIO_MIN = 5, 2.0, 2.0
SPARSE_MEAN, SPARSE_COUNT = 0.5, 3
OTHER = "__other__"


def bits(config):
    """'TB' -> 5, 'none' -> 0."""
    return sum(1 << b for b, k in enumerate(FLAGS) if k in config and config != "none")


def stats(vec, sundays):
    """Statistics of the rule at the given day indices of a daily count vector."""
    cs = np.concatenate([[0], np.cumsum(vec)])
    s7 = lambda e: cs[e + 1] - cs[e - (WINDOW - 1)]
    cur = s7(sundays)
    base = np.stack([s7(sundays - WINDOW * i) for i in range(1, BASE_WEEKS + 1)], 1).astype(float)
    mean = base.mean(1); std = base.std(1, ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        z = np.where(std > 0, (cur - mean) / std, np.nan)
        ratio = np.where(mean > 0, cur / mean, np.where(cur > 0, np.inf, np.nan))
    alert = ((mean < SPARSE_MEAN) & (cur >= SPARSE_COUNT)) | ((cur >= MIN_COUNT) & ((z >= Z_MIN) | (ratio >= RATIO_MIN)))
    return cur, mean, std, z, ratio, alert


class Table:
    """Daily count arrays per (district, field, day) for the flagged table.

    top_fields: if given, only the top_fields most frequent fields get their own slice; the other
    fields are pooled (they still count in the district's ALL slice)."""

    def __init__(self, flags_path, top_fields=None):
        F = pd.read_parquet(flags_path, columns=["uid", "district", "field", "day", *FLAGS.values()])
        F = F[F.district.notna()].reset_index(drop=True)
        F["day"] = pd.to_datetime(F.day)
        F["field"] = F.field.fillna("?").astype(str)
        if top_fields:
            keep = set(F.field.value_counts().index[:top_fields])
            F.loc[~F.field.isin(keep), "field"] = OTHER
        self.F = F
        self.cal = pd.date_range(F.day.min(), F.day.max(), freq="D"); self.D = len(self.cal)
        self.keys = pd.Index(sorted(F.district.unique())); self.fields = pd.Index(sorted(F.field.unique()))
        self.ki = self.keys.get_indexer(F.district); self.fi = self.fields.get_indexer(F.field)
        self.di = (F.day - self.cal[0]).dt.days.to_numpy()
        first = WINDOW * (BASE_WEEKS + 1) - 1
        self.sundays = np.array([i for i, t in enumerate(self.cal) if t.dayofweek == 6 and i >= first])
        self.flag = {k: F[c].fillna(False).to_numpy().astype(bool) for k, c in FLAGS.items()}
        self.combo = sum(self.flag[k].astype(np.int8) << b for b, k in enumerate(FLAGS))

    def keep_mask(self, config):
        m = np.ones(len(self.F), bool)
        if config == "none":
            return m
        for k in FLAGS:
            if k in config:
                m &= ~self.flag[k]
        return m

    def cells(self, mask):
        A = np.zeros((len(self.keys), len(self.fields), self.D), np.int32)
        np.add.at(A, (self.ki[mask], self.fi[mask], self.di[mask]), 1)
        return A

    def series(self, A):
        """dict (district, slice) -> daily vector; slice 'ALL' sums all fields."""
        out = {}
        for i, k in enumerate(self.keys):
            tot = A[i].sum(0)
            if tot.any():
                out[(k, "ALL")] = tot
            for j, f in enumerate(self.fields):
                if f != OTHER and A[i, j].any():
                    out[(k, f)] = A[i, j]
        return out

    def stats(self, vec):
        return stats(vec, self.sundays)

    def alerts(self, S):
        return {k: self.stats(v)[5] for k, v in S.items()}

    def top(self, S, scope="ALL", n=100):
        """The n alerts with the largest current count (ties: district, week) in ALL or field slices."""
        rows = []
        for k, v in S.items():
            if (k[1] == "ALL") != (scope == "ALL"):
                continue
            cur, *_, a = self.stats(v)
            rows += [(k, int(w), int(cur[w])) for w in np.where(a)[0]]
        rows.sort(key=lambda r: (-r[2], str(r[0]), r[1]))
        return [(k, w) for k, w, _ in rows[:n]]

    def sunday(self, w):
        return str(self.cal[self.sundays[w]].date())


def thin(A0, At, rng):
    """Thinning placebo: binomial thinning of each (district, field) series at the share the real fold keeps."""
    tot = A0.sum(2)
    keep = np.divide(At.sum(2), tot, out=np.ones(A0.shape[:2]), where=tot > 0)
    return rng.binomial(A0, keep[:, :, None]).astype(np.int32)


def concentrated(A0, R, rng):
    """Concentrated placebo: per (district, field) series, remove as many rows as the real fold (R = removed
    counts), at the share the fold removes in the weeks where it acts, but in weeks drawn at random."""
    P = A0.copy()
    for i in range(A0.shape[0]):
        for j in range(A0.shape[1]):
            r = R[i, j]; N = int(r.sum())
            if N == 0:
                continue
            a = A0[i, j]; nw = len(a) // 7; aw = a[:nw * 7].reshape(nw, 7); rw = r[:nw * 7].reshape(nw, 7)
            act = rw.sum(1) > 0; q = rw[act].sum() / max(aw[act].sum(), 1)
            rem = np.zeros_like(aw); left = N
            for w in rng.permutation(nw):
                if left <= 0:
                    break
                take = min(left, int(np.ceil(q * aw[w].sum())))
                if take <= 0:
                    continue
                rem[w] = rng.multivariate_hypergeometric(aw[w] - rem[w], take); left -= take
            p = a.copy(); p[:nw * 7] -= rem.reshape(-1); P[i, j] = p
    return P
