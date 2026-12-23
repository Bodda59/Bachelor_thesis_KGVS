"""Run the tests of docs/KGVS_Test_Plan.pdf day by day. Shows progress only, never a score.

    python daily.py                 what is finished and what comes next
    python daily.py run local       the two methods that run on this computer (no requests)
    python daily.py run gemini      continue with the next part until today's requests are used up
    python daily.py run groq        the second model (test 6); can run next to gemini
    python daily.py run gemini --only 1    only parts of test 1

Every part continues where it stopped, so run the same command again the next day.
Run each line in one window at a time: two gemini runs at once would exceed the speed limit.
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN, SECOND = 50, 5  # sources per task type: 900 and 90 answers


def ragtruth(test, method, model, limit=MAIN):
    name = "local" if model == "local" else model
    command = ["run_ragtruth.py", "--method", method, "--split", "test", "--limit", str(limit)]
    return {"test": test, "what": method, "where": model, "need": limit * 18,
            "file": HERE / "results" / f"test_{name}_{method}.jsonl",
            "command": command + ([] if model == "local" else ["--model", model])}


def credit(method, model="gemini"):
    return {"test": 3, "what": f"credit: {method}", "where": model, "need": None,
            "file": HERE / "results" / f"credit_{model}_{method}.jsonl", "command": ["credit.py", "--method", method]}


PARTS = [
    ragtruth(1, "nli", "local"),
    ragtruth(5, "lettucedetect", "local"),
    ragtruth(1, "judge", "gemini"),
    ragtruth(1, "selfcheck", "gemini"),
    ragtruth(1, "kgvs", "gemini"),
    {"test": 3, "what": "credit: write answers", "where": "gemini", "need": 200,
     "file": HERE / "credit" / "answers.jsonl", "command": ["credit.py", "--generate"]},
    *(credit(m) for m in ("judge", "selfcheck", "kgvs", "kgvs-no-rules")),
    credit("nli", "local"),
    ragtruth(2, "kgvs-graph-only", "gemini"),
    ragtruth(6, "judge", "groq", SECOND),
    ragtruth(6, "kgvs", "groq", SECOND),
]


def lines(path):
    if not path.exists():
        return 0
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def needed(part):
    """Credit answers without any claim are left out, so their number is known only after writing them."""
    if part["need"]:
        return part["need"]
    from credit import ANSWERS, load_credit
    return len(list(load_credit())) if lines(ANSWERS) == 200 else 200


def status():
    print(f"{'test':<6}{'part':<26}{'runs on':<10}{'done':>12}")
    for p in PARTS:
        done, need = lines(p["file"]), needed(p)
        print(f"{p['test']:<6}{p['what']:<26}{p['where']:<10}{f'{done} / {need}':>12}{'  finished' if done >= need else ''}")
    print("Test 2 (other ablations) and test 4 (rating pages) use the finished KGVS results of test 1.")


def start(command):
    """Run one part and show its output. True if it stopped at a rate limit."""
    limited = False
    with subprocess.Popen([sys.executable, "-u", *command], cwd=HERE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as p:
        for line in p.stdout:
            print(line, end="", flush=True)
            limited |= "Stopped at the rate limit" in line or "RESOURCE_EXHAUSTED" in line or "RateLimit" in line
    return limited


def run(where, only=None):
    for p in PARTS:
        if p["where"] != where or (only and p["test"] != only):
            continue
        if p["what"].startswith("credit: ") and "--method" in p["command"] and lines(HERE / "credit" / "answers.jsonl") < 200:
            print("Skipped the credit part: its answers are not written yet (gemini line).")
            continue
        for _ in range(3):  # single failures are retried twice
            before = lines(p["file"])
            if before >= needed(p):
                break
            print(f"\n== Test {p['test']}, {p['what']} on {where}: {before} of {needed(p)} done", flush=True)
            if start(p["command"]):
                print("\nToday's requests are used up. Run the same command tomorrow.")
                return
            if lines(p["file"]) == before:
                break
        if lines(p["file"]) < needed(p):
            print(f"\nStopped: {p['what']} is not finished. Read the messages above.")
            return
    print(f"\nEverything for {where} is finished.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", nargs="?", choices=["run"])
    ap.add_argument("where", nargs="?", choices=["local", "gemini", "groq"])
    ap.add_argument("--only", type=int, help="only this test")
    args = ap.parse_args()
    if not args.step:
        return status()
    if not args.where:
        ap.error("choose local, gemini or groq")
    run(args.where, args.only)


if __name__ == "__main__":
    main()
