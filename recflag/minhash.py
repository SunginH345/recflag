"""near_dup: MinHash over character 5-shingles (whitespace removed, 64 hash functions), LSH with
8 bands of 8 rows, candidate pairs within the same district and month, estimated Jaccard similarity
>= 0.8 to the first member of a band bucket, clusters by union-find. Within a district and day only
the first report (by uid) of a cluster is kept; the others are folded.

Called from flags.py when the reports have text (texts shorter than min_chars are skipped).
The returned set includes exact duplicates; flags.py keeps only those that are not text_dup.
"""
import zlib
from multiprocessing import Pool
import numpy as np, pandas as pd

NP, B, R, P = 64, 8, 8, (1 << 61) - 1      # hash functions, bands, rows per band, Mersenne prime
SHINGLE, THRESHOLD, SEED = 5, 0.8, 5
_rng = np.random.default_rng(SEED)
A = _rng.integers(1, P, NP, dtype=np.uint64)
C = _rng.integers(0, P, NP, dtype=np.uint64)


def signature(s):
    s = "".join(s.split())
    if len(s) < SHINGLE:
        return None
    h = np.fromiter({zlib.crc32(s[i:i + SHINGLE].encode()) for i in range(len(s) - SHINGLE + 1)}, dtype=np.uint64)
    return ((h[:, None] * A[None, :] + C[None, :]) % np.uint64(P)).min(0)   # uint64 wrap-around is fine for a hash family


def _work(texts):
    return [signature(t) for t in texts]


def clusters(M, ok, groups):
    """Union-find over LSH band buckets within groups. M: (n, NP) signatures, ok: rows with a signature."""
    n = len(M); parent = np.arange(n)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for b in range(B):
        bh = pd.util.hash_array(M[:, b * R:(b + 1) * R].copy().view(f"S{8 * R}").ravel())
        key = pd.Series(bh).astype(str) + "|" + pd.Series(groups).astype(str)
        for _, ix in pd.Series(np.arange(n))[ok].groupby(key[ok].to_numpy()):
            if len(ix) < 2:
                continue
            ix = ix.to_numpy(); r0 = ix[0]
            for j, a in zip(ix[1:], (M[ix] == M[r0]).mean(1)[1:]):
                if a >= THRESHOLD:
                    x, y = find(r0), find(j)
                    if x != y:
                        parent[y] = x
    return np.array([find(i) for i in range(n)])


def fold(d, min_chars=30, workers=1):
    """d: DataFrame with uid, district (normalised), day, text, n_char. Returns the uids folded as near duplicates."""
    d = d[(d.n_char >= min_chars) & d.district.notna() & d.text.notna()].sort_values("uid", kind="stable").reset_index(drop=True)  # fixed order: bucket heads are deterministic
    if len(d) == 0:
        return pd.Series([], dtype=str)
    texts = d.text.tolist()
    if workers > 1:
        chunks = [texts[i:i + 20000] for i in range(0, len(texts), 20000)]
        with Pool(workers) as p:
            sigs = [s for ch in p.imap(_work, chunks) for s in ch]
    else:
        sigs = _work(texts)
    ok = np.array([s is not None for s in sigs])
    M = np.zeros((len(d), NP), np.uint64)
    if ok.any():
        M[ok] = np.stack([s for s in sigs if s is not None])
    grp = (d.district.astype(str) + "|" + pd.to_datetime(d.day).dt.strftime("%Y%m")).to_numpy()
    d["cl"] = clusters(M, ok, grp)
    d = d.sort_values("uid")
    return d.uid[d.duplicated(["district", "day", "cl"])]
