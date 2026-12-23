"""Compare methods on RAGTruth's human labels.

    python score.py results/test_*.jsonl
    python score.py results/test_*.jsonl --tune results/train_*.jsonl

Only answers that every file contains are scored, so all methods are judged on the same ones.
Answer F1: does the answer contain a hallucination?  Span F1: overlap in characters.
The 95% interval resamples sources, because six answers share each source.
"p" tests the F1 difference to KGVS on the same answers (paired randomization over sources).
--tune picks the sentence threshold of selfcheck and nli on training results, never on test.
"""
import argparse
import json
import random
from collections import defaultdict

from baselines import THRESHOLD, decide


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0
    r = tp / (tp + fn) if tp + fn else 0
    return p, r, 2 * p * r / (p + r) if p + r else 0


def response_counts(rows):
    return (sum(bool(r["gold"]) and r["hallucinated"] for r in rows),
            sum(not r["gold"] and r["hallucinated"] for r in rows),
            sum(bool(r["gold"]) and not r["hallucinated"] for r in rows))


def span_counts(rows):
    tp = fp = fn = 0
    for r in rows:
        gold = {i for g in r["gold"] for i in range(g["start"], g["end"])}
        pred = {i for s in r["spans"] for i in range(s[0], s[1])}
        tp, fp, fn = tp + len(gold & pred), fp + len(pred - gold), fn + len(gold - pred)
    return tp, fp, fn


def per_source(rows):
    """Counts per source, in a fixed order, so methods can be compared source by source."""
    groups = defaultdict(list)
    for r in rows:
        groups[r["source_id"]].append(r)
    return [response_counts(groups[s]) for s in sorted(groups)]


def f1(counts):
    return prf(*map(sum, zip(*counts)))[2]


def interval(counts, n=2000):
    rng = random.Random(0)
    values = sorted(f1(rng.choices(counts, k=len(counts))) for _ in range(n))
    return values[int(0.025 * n)], values[int(0.975 * n) - 1]


def p_value(a, b, n=2000):
    """Swap the two methods at random per source. How often is the gap at least as large?"""
    rng, gap, hits = random.Random(0), abs(f1(a) - f1(b)), 0
    for _ in range(n):
        pairs = [(x, y) if rng.random() < 0.5 else (y, x) for x, y in zip(a, b)]
        hits += abs(f1([p[0] for p in pairs]) - f1([p[1] for p in pairs])) >= gap - 1e-12
    return (hits + 1) / (n + 1)


def best_threshold(rows):
    def score(t):
        return prf(*response_counts([{**r, **decide(r["units"], t)} for r in rows]))[2]
    values = sorted({u[2] for r in rows for u in r["units"]})
    middles = [(a + b) / 2 for a, b in zip(values, values[1:])]
    step = max(1, len(middles) // 200)
    return max([THRESHOLD, *middles[::step]], key=score)


def load(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--tune", nargs="+", default=[], help="training results for the thresholds")
    args = ap.parse_args()

    tuned = {}
    for path in args.tune:
        rows = load(path)
        if rows and rows[0]["config"]["split"] != "train":
            raise SystemExit(f"{path} is not from the training split")
        if rows and "units" in rows[0]:
            c = rows[0]["config"]
            tuned[c["method"], c["model"]] = best_threshold(rows)
    methods, splits = {}, set()
    for path in args.files:
        rows = load(path)
        if not rows:
            print(f"{path} is empty, skipped")
            continue
        c = rows[0]["config"]
        splits.add(c["split"])
        if "units" in rows[0]:
            t = tuned.get((c["method"], c["model"]), THRESHOLD)
            rows = [{**r, **decide(r["units"], t)} for r in rows]
            print(f"{c['method']}: sentence threshold {t:.3f} ({'tuned' if (c['method'], c['model']) in tuned else 'default'})")
        label = f"{c['method']} ({c['model'].split('/')[-1].split(':')[-1] if '/' in c['model'] else c['model'].split(':')[-1]})"
        if label in methods:
            raise SystemExit(f"two files for {label}")
        methods[label] = {r["id"]: r for r in rows}
    if not methods or len(splits) > 1:
        raise SystemExit("Give results of one split.")

    common = set.intersection(*(set(m) for m in methods.values()))
    if not common:
        raise SystemExit("The files share no answers.")
    for label, m in methods.items():
        if len(m) > len(common):
            print(f"{label}: {len(m) - len(common)} answers left out, other methods lack them")
    methods = {k: [m[i] for i in sorted(common)] for k, m in methods.items()}
    first = next(iter(methods.values()))
    methods["flag everything"] = [{**r, "hallucinated": True, "spans": []} for r in first]
    kgvs = next((k for k in methods if k.startswith("kgvs (")), None)
    print(f"\n{len(common)} answers, {len({r['source_id'] for r in first})} sources, "
          f"{sum(bool(r['gold']) for r in first)} hallucinated, {splits.pop()} split\n")

    width = max(map(len, methods)) + 2
    tasks = sorted({r["task"] for r in first})
    print(f"{'method':{width}}{'P':>6}{'R':>7}{'F1':>7}  {'95% interval':14}{'span F1':>8}{'p':>8}  "
          + "".join(f"{t:>10}" for t in tasks))
    pct = lambda x: f"{100 * x:.1f}"
    for label, rows in methods.items():
        p, r, f = prf(*response_counts(rows))
        counts = per_source(rows)
        low, high = interval(counts)
        span = "-" if label == "flag everything" else pct(prf(*span_counts(rows))[2])
        test = "-" if kgvs is None or label == kgvs else f"{p_value(counts, per_source(methods[kgvs])):.3f}"
        by_task = "".join(f"{pct(prf(*response_counts([x for x in rows if x['task'] == t]))[2]):>10}" for t in tasks)
        print(f"{label:{width}}{pct(p):>6}{pct(r):>7}{pct(f):>7}  {pct(low) + ' - ' + pct(high):14}{span:>8}{test:>8}  {by_task}")
    print("\nThe task columns are answer F1.")


if __name__ == "__main__":
    main()
