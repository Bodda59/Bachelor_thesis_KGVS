"""Test 7: does KGVS improve the LLM? The LLM alone against the same LLM with KGVS.

    python qags.py --method judge        Gemini alone on 474 summaries (one prompt per summary)
    python qags.py --method kgvs         Gemini + KGVS on the same summaries
    python qags.py --method kgvs --dry-run
    python qags.py --score --open        the table over RAGTruth, QAGS-C and QAGS-X

Data: QAGS-C and QAGS-X (Wang et al. 2020, github.com/W4ngatang/qags), three votes per sentence.
A summary is correct only if the majority accepts every sentence.
"Alone" is the judge of baselines.py. The RAGTruth rows use the finished results of tests 1 and 6.
"""
import argparse
import random
from collections import Counter, defaultdict
from pathlib import Path

import baselines
import kgvs_dynamic as kgvs
from run_ragtruth import (HERE, RPM, Keys, Pace, api_keys, changed_since_freeze, dry_run, load_ragtruth, make_llm,
                          model_specs, process, prompt_version, read_jsonl)
from score import holm

DATA = HERE / "data" / "qags"
RESULTS = HERE / "results"
FILES = {"QAGS-C": ("mturk_cnndm.jsonl", "bottom-up"), "QAGS-X": ("mturk_xsum.jsonl", "bart")}
METHODS = ["judge", "kgvs"]


def load_qags(folder=DATA):
    """Yield the summaries in the format of load_ragtruth. gold = the sentences people rejected."""
    for name, (file, model) in FILES.items():
        for n, row in enumerate(read_jsonl(Path(folder) / file)):
            answer, gold = "", []
            for s in row["summary_sentences"]:
                start = len(answer) + bool(answer)
                answer += (" " if answer else "") + s["sentence"]
                votes = [r["response"] == "yes" for r in s["responses"]]
                if sum(votes) * 2 <= len(votes):
                    gold.append({"start": start, "end": len(answer), "text": s["sentence"]})
            yield {"id": f"{name}-{n}", "source_id": f"{name}-{n}", "task": name, "model": model, "quality": "good",
                   "question": "", "context": row["article"], "prompt": "", "answer": answer, "gold": gold}


def output(method):
    return RESULTS / f"qags_gemini_{method}.jsonl"


def run(method, rpm=None, workers=3):
    if changed_since_freeze():
        raise SystemExit(f"Not started: changed since the freeze: {', '.join(changed_since_freeze())}.")
    model_id = ":".join(model_specs()["gemini"])
    llm = make_llm("gemini", Pace(rpm or RPM["gemini"]), keys=Keys(api_keys("gemini")))

    def check(ex):
        if method == "judge":
            return baselines.judge(ex, llm)
        return kgvs.run(ex["context"], llm, answer=ex["answer"], cache_dir=HERE / "cache", cache_tag=model_id)
    config = {"method": method, "model": model_id, "split": "test", "data": "qags", "prompts": prompt_version(method)}
    process(list(load_qags()), check, output(method), config, workers)


def pair_counts(alone, ours):
    """Per source: [caught, hallucinated, passed, correct] for both methods, in the same order."""
    groups = defaultdict(lambda: ([0] * 4, [0] * 4))
    for rows, side in ((alone, 0), (ours, 1)):
        for r in rows:
            c = groups[r["source_id"]][side]
            wrong = bool(r["gold"])
            c[1 if wrong else 3] += 1
            c[0 if wrong else 2] += r["hallucinated"] == wrong
    return [groups[s] for s in sorted(groups)]


def accuracy(counts):
    """Balanced accuracy: mean of hallucinated answers caught and correct answers passed."""
    caught, bad, passed, good = map(sum, zip(*counts))
    return ((caught / bad if bad else 0) + (passed / good if good else 0)) / 2


def gain(pairs):
    return accuracy([p[1] for p in pairs]) - accuracy([p[0] for p in pairs])


def gains(pairs, n=2000, seed=0):
    """The gain on n random draws of the sources."""
    rng = random.Random(seed)
    return [gain(rng.choices(pairs, k=len(pairs))) for _ in range(n)]


def middle(values):
    values = sorted(values)
    return values[int(0.025 * len(values))], values[int(0.975 * len(values)) - 1]


def p_value(pairs, n=2000):
    """Swap the two methods at random per source. How often is the gain at least as far from zero?"""
    rng, seen = random.Random(0), abs(gain(pairs))
    hits = sum(abs(gain([p if rng.random() < 0.5 else (p[1], p[0]) for p in pairs])) >= seen - 1e-12 for _ in range(n))
    return (hits + 1) / (n + 1)


def planned():
    """(dataset, LLM, wanted ids, file alone, file with KGVS). The last row is not in the average."""
    ragtruth = HERE / "data" / "ragtruth"
    ids = {d: [e["id"] for e in load_qags() if e["task"] == d] for d in FILES}
    rows = [("RAGTruth", "Gemini", [e["id"] for e in load_ragtruth(ragtruth, "test", 22)],
             RESULTS / "test_gemini_judge.jsonl", RESULTS / "test_gemini_kgvs.jsonl")]
    rows += [(d, "Gemini", ids[d], output("judge"), output("kgvs")) for d in FILES]
    return rows + [("RAGTruth", "gpt-oss-120b", [e["id"] for e in load_ragtruth(ragtruth, "test", 5)],
                    RESULTS / "test_groq_judge.jsonl", RESULTS / "test_groq_kgvs.jsonl")]


def compare(plan):
    """One result per row of the plan. Stops if any planned answer is missing."""
    tables, short = [], []
    for data, name, wanted, *files in plan:
        both = []
        for path, kind in zip(files, ("alone", "+ KGVS")):
            saved = {r["id"]: r for r in read_jsonl(path)} if Path(path).exists() else {}
            both.append([saved[i] for i in wanted if i in saved])
            if len(both[-1]) < len(wanted):
                short.append(f"{data} {name} {kind} {len(both[-1])}/{len(wanted)}")
        tables.append((data, name, len(wanted), both))
    if short:
        raise SystemExit("Not opened, still missing: " + ", ".join(short) + ".")
    out = []
    for data, name, n, both in tables:
        pairs = pair_counts(*both)
        out.append({"data": data, "llm": name, "n": n, "alone": accuracy([p[0] for p in pairs]),
                    "with": accuracy([p[1] for p in pairs]), "gain": gain(pairs),
                    "draws": gains(pairs, seed=len(out)), "p": p_value(pairs)})
    fixed = holm({i: r["p"] for i, r in enumerate(out)})
    for i, r in enumerate(out):
        r["p"] = fixed[i]
    return out


def average(rows):
    """The mean gain, weighted by the number of answers, and its 95% interval."""
    total = sum(r["n"] for r in rows)
    draws = [sum(g * r["n"] for g, r in zip(gs, rows)) / total for gs in zip(*(r["draws"] for r in rows))]
    return sum(r["gain"] * r["n"] for r in rows) / total, middle(draws)


def score(latex=None, plan=None):
    rows = compare(plan or planned())
    signed = lambda x: f"{100 * x:+.1f}"  # noqa: E731
    head = ["data", "LLM", "answers", "alone", "+ KGVS", "gain", "95% of gain", "p"]
    table = [[r["data"], r["llm"], str(r["n"]), f"{100 * r['alone']:.1f}", f"{100 * r['with']:.1f}", signed(r["gain"]),
              " to ".join(map(signed, middle(r["draws"]))), f"{r['p']:.3f}"] for r in rows]
    widths = [max(len(x[i]) for x in [head, *table]) for i in range(len(head))]
    print("\nBalanced accuracy (%), 50 = guessing\n")
    for row in [head, *table]:
        print("  ".join(c.ljust(w) if i < 2 else c.rjust(w) for i, (c, w) in enumerate(zip(row, widths))))
    mean, span = average([r for r in rows if r["llm"] == "Gemini"])
    print(f"\nAverage gain with Gemini, weighted by answers: {signed(mean)} ({' to '.join(map(signed, span))})")
    print("p uses Holm's correction for the rows of this table.")
    if latex:
        lines = [" & ".join(c.replace("%", r"\%") for c in row) + r" \\" for row in [head, *table]]
        Path(latex).write_text("\n".join([r"\begin{tabular}{ll" + "r" * 6 + "}", r"\hline", lines[0], r"\hline",
                                          *lines[1:], r"\hline", r"\end{tabular}", ""]), encoding="utf-8")
        print(f"LaTeX table -> {latex}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", choices=METHODS)
    ap.add_argument("--dry-run", action="store_true", help="count the requests, send nothing")
    ap.add_argument("--score", action="store_true")
    ap.add_argument("--open", action="store_true", help="needed for --score")
    ap.add_argument("--latex")
    ap.add_argument("--rpm", type=float)
    args = ap.parse_args()
    if args.score:
        if not args.open:
            raise SystemExit("These are test results. Open them once, when all parts are finished: add --open.")
        return score(args.latex)
    if not args.method:
        ap.error("choose --method or --score")
    if args.dry_run:
        examples = list(load_qags())
        print({d: Counter(bool(e["gold"]) for e in examples if e["task"] == d) for d in FILES})
        return dry_run(examples, args.method, ":".join(model_specs()["gemini"]))
    run(args.method, args.rpm)


if __name__ == "__main__":
    main()
