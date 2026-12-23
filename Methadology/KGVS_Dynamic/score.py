"""Compare methods against human labels.

    python score.py results/train_*.jsonl
    python score.py results/test_gemini_*.jsonl results/test_local_*.jsonl --open --latex table.tex

Only answers that every file contains are scored, so all methods are judged on the same ones.
P, R, F1    does the answer contain a hallucination?
bal. acc    mean of "hallucinations caught" and "correct answers passed"; flagging everything gives 50
false al.   share of correct answers that were flagged
span F1     overlap with the marked words, in characters
95%         resamples sources, because six answers share each source
p           F1 difference to KGVS on the same answers (paired randomization over sources), with
            Holm's correction for comparing several methods
--tune picks the sentence threshold of selfcheck and nli on training results, never on test.
--open is needed for test results: open them once, after every method has finished. It also
stops if a method lacks answers that another one has, unless --partial is given.
--limit 22 scores only the planned sample of 396 answers, for files that hold more.
"""
import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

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


def false_alarm_rate(rows):
    clean = [r for r in rows if not r["gold"]]
    return sum(r["hallucinated"] for r in clean) / len(clean) if clean else 0


def balanced_accuracy(rows):
    return (prf(*response_counts(rows))[1] + 1 - false_alarm_rate(rows)) / 2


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


def holm(values):
    """Holm's correction. values: {name: p}."""
    out, worst = {}, 0
    for rank, (name, p) in enumerate(sorted(values.items(), key=lambda x: x[1])):
        worst = max(worst, min(1, p * (len(values) - rank)))
        out[name] = worst
    return out


def kappa(a, b):
    """Cohen's kappa of two lists of labels: agreement beyond chance. None if it is undefined."""
    if not a:
        return None
    same = sum(x == y for x, y in zip(a, b)) / len(a)
    chance = sum((a.count(v) / len(a)) * (b.count(v) / len(b)) for v in set(a) | set(b))
    return (same - chance) / (1 - chance) if chance < 1 else None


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


def common_rows(methods):
    """{name: {id: row}} -> {name: [rows]}, only the answers every method has, in the same order."""
    common = set.intersection(*(set(m) for m in methods.values()))
    if not common:
        raise SystemExit("The files share no answers.")
    for label, m in methods.items():
        if len(m) > len(common):
            print(f"{label}: {len(m) - len(common)} answers left out, other methods lack them")
    return {k: [m[i] for i in sorted(common)] for k, m in methods.items()}


def report(methods, title, latex=None):
    """Print the comparison table. methods: {name: [rows]}, all with the same answers."""
    first = next(iter(methods.values()))
    methods = {**methods, "flag everything": [{**r, "hallucinated": True, "spans": []} for r in first]}
    main = next((k for k in methods if k.startswith("kgvs (")), None)
    print(f"\n{len(first)} answers, {len({r['source_id'] for r in first})} sources, "
          f"{sum(bool(r['gold']) for r in first)} hallucinated, {title}\n")
    counts = {k: per_source(rows) for k, rows in methods.items()}
    tests = holm({k: p_value(c, counts[main]) for k, c in counts.items() if k != main}) if main else {}
    tasks = sorted({r["task"] for r in first})
    pct = lambda x: f"{100 * x:.1f}"
    head = ["method", "P", "R", "F1", "95%", "bal. acc", "false al.", "span F1", "p", *tasks]
    table = []
    for label, rows in methods.items():
        p, r, f = prf(*response_counts(rows))
        low, high = interval(counts[label])
        table.append([label, pct(p), pct(r), pct(f), f"{pct(low)} - {pct(high)}", pct(balanced_accuracy(rows)),
                      pct(false_alarm_rate(rows)),
                      "-" if label == "flag everything" else pct(prf(*span_counts(rows))[2]),
                      f"{tests[label]:.3f}" if label in tests else "-",
                      *(pct(prf(*response_counts([x for x in rows if x["task"] == t]))[2]) for t in tasks)])
    widths = [max(len(row[i]) for row in [head, *table]) for i in range(len(head))]
    for row in [head, *table]:
        print("  ".join(c.ljust(w) if i == 0 else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths))))
    print("\nThe task columns are answer F1.")
    if latex:
        lines = [" & ".join(c.replace("%", r"\%").replace("_", r"\_").replace(" - ", "--") for c in row) + r" \\"
                 for row in [head, *table]]
        Path(latex).write_text("\n".join([r"\begin{tabular}{l" + "r" * (len(head) - 1) + "}", r"\hline", lines[0],
                                          r"\hline", *lines[1:], r"\hline", r"\end{tabular}", ""]), encoding="utf-8")
        print(f"LaTeX table -> {latex}")


def label_of(config):
    name = config["model"]
    return f"{config['method']} ({name.split('/')[-1].split(':')[-1] if '/' in name else name.split(':')[-1]})"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--tune", nargs="+", default=[], help="training results for the thresholds")
    ap.add_argument("--open", action="store_true", help="show test results")
    ap.add_argument("--limit", type=int, help="only this RAGTruth sample, as in run_ragtruth.py")
    ap.add_argument("--partial", action="store_true", help="score only the answers all files share")
    ap.add_argument("--latex", help="also write the table to this file")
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
        if label_of(c) in methods:
            raise SystemExit(f"two files for {label_of(c)}")
        methods[label_of(c)] = {r["id"]: r for r in rows}
    if not methods or len(splits) > 1:
        raise SystemExit("Give results of one split.")
    split = splits.pop()
    if split == "test" and not args.open:
        raise SystemExit("These are test results. Open them once, when all methods are finished: add --open.")
    if args.limit:
        from run_ragtruth import HERE, load_ragtruth
        wanted = {e["id"] for e in load_ragtruth(HERE / "data" / "ragtruth", split, args.limit)}
        methods = {k: {i: r for i, r in m.items() if i in wanted} for k, m in methods.items()}
        short = [f"{k} {len(m)}" for k, m in methods.items() if len(m) < len(wanted)]
        if short and not args.partial:
            raise SystemExit(f"Not opened, {len(wanted)} answers are planned: {', '.join(short)}.")
    if split == "test" and not args.partial and len({frozenset(m) for m in methods.values()}) > 1:
        raise SystemExit("Not opened, the methods have different answers: "
                         + ", ".join(f"{k} {len(m)}" for k, m in methods.items()) + ". Finish them first (or --partial).")
    report(common_rows(methods), f"{split} split", args.latex)


if __name__ == "__main__":
    main()
