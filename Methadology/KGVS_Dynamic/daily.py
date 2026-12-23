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
SELFCHECK_PYTHON = HERE.parent / "venv_selfcheck" / "bin" / "python"
# On hold until the professor has decided. True puts the original SelfCheckGPT back into tests 1 and 3.
USE_SELFCHECK = False
MAIN, SECOND = 22, 5  # sources per task type: 396 and 90 answers


def ragtruth(test, method, model, limit=MAIN):
    name = "local" if model == "local" else model
    command = ["run_ragtruth.py", "--method", method, "--split", "test", "--limit", str(limit)]
    return {"test": test, "what": method, "where": model, "need": limit * 18,
            "file": HERE / "results" / f"test_{name}_{method}.jsonl",
            "command": command + ([] if model == "local" else ["--model", model])}


def credit(method, model="gemini"):
    return {"test": 3, "what": f"credit: {method}", "where": model, "need": None,
            "file": HERE / "results" / f"credit_{model}_{method}.jsonl", "command": ["credit.py", "--method", method]}


def original(step, data, test, need=None):
    """The original SelfCheckGPT: Gemini writes extra answers, the authors' package scores them here."""
    first = step == "sample"
    prefix = "credit: " if data == "credit" else ""
    return {"test": test, "what": prefix + ("selfcheck answers" if first else "selfcheck"),
            "where": "gemini" if first else "local", "need": need, "times": 5 if first and data == "credit" else 1,
            "file": HERE / "samples" / f"{data}_gemini.jsonl" if first
            else HERE / "results" / f"{'credit' if data == 'credit' else 'test'}_local_selfcheck-nli.jsonl",
            "python": None if first else SELFCHECK_PYTHON,
            "after": None if first else (HERE / "samples" / f"{data}_gemini.jsonl"),
            "hold": not USE_SELFCHECK, "command": ["selfcheck_original.py", step, "--data", data]}


def qags(method):
    """Test 7: the LLM alone (judge) and the same LLM with KGVS."""
    return {"test": 7, "what": f"qags: {method}", "where": "gemini", "need": 474,
            "file": HERE / "results" / f"qags_gemini_{method}.jsonl", "command": ["qags.py", "--method", method]}


PARTS = [
    ragtruth(1, "nli", "local"),
    ragtruth(5, "lettucedetect", "local"),
    ragtruth(1, "judge", "gemini"),
    original("sample", "ragtruth", 1, MAIN * 3 * 20),
    ragtruth(1, "kgvs", "gemini"),
    original("score", "ragtruth", 1, MAIN * 18),
    {"test": 3, "what": "credit: write answers", "where": "gemini", "need": 200,
     "file": HERE / "credit" / "answers.jsonl", "command": ["credit.py", "--generate"]},
    credit("judge"),
    original("sample", "credit", 3),
    credit("kgvs"),
    credit("kgvs-no-rules"),
    credit("nli", "local"),
    original("score", "credit", 3),
    ragtruth(2, "kgvs-graph-only", "gemini"),
    qags("judge"),
    qags("kgvs"),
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
    return (len(list(load_credit())) if lines(ANSWERS) == 200 else 200) * part.get("times", 1)


def status():
    print(f"{'test':<6}{'part':<26}{'runs on':<10}{'done':>12}")
    for p in PARTS:
        done, need = lines(p["file"]), needed(p)
        print(f"{p['test']:<6}{p['what']:<26}{p['where']:<10}{f'{min(done, need)} / {need}':>12}{'  finished' if done >= need else '  on hold' if p.get('hold') else ''}")
    print("Test 2 (other ablations) and test 4 (rating pages) use the finished KGVS results of test 1.")


def start(command, python=None):
    """Run one part and show its output. True if it stopped at a rate limit."""
    limited = False
    with subprocess.Popen([str(python or sys.executable), "-u", *command], cwd=HERE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as p:
        for line in p.stdout:
            print(line, end="", flush=True)
            limited |= "Stopped at the rate limit" in line or "RESOURCE_EXHAUSTED" in line or "RateLimit" in line
    return limited


def run(where, only=None):
    for p in PARTS:
        if p.get("hold") or p["where"] != where or (only and p["test"] != only):
            continue
        if p["what"].startswith("credit: ") and "--generate" not in p["command"] and lines(HERE / "credit" / "answers.jsonl") < 200:
            print("Skipped the credit part: its answers are not written yet (gemini line).")
            continue
        if p.get("after") and lines(p["file"]) < needed(p):
            source = next(q for q in PARTS if q["file"] == p["after"])
            if lines(p["after"]) < needed(source):
                print(f"Skipped {p['what']}: its extra answers are not written yet (gemini line).")
                continue
            if not p["python"].exists():
                print(f"Skipped {p['what']}: the original SelfCheckGPT is not installed yet.")
                continue
        for _ in range(3):  # single failures are retried twice
            before = lines(p["file"])
            if before >= needed(p):
                break
            print(f"\n== Test {p['test']}, {p['what']} on {where}: {before} of {needed(p)} done", flush=True)
            if start(p["command"], p.get("python")):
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
    try:
        run(args.where, args.only)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")


if __name__ == "__main__":
    main()
