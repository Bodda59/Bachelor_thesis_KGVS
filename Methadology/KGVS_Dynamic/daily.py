"""Run the tests of docs/KGVS_Test_Plan.pdf day by day. Shows progress only, never a score.

    python daily.py                 what is finished and what comes next
    python daily.py run local       the two methods that run on this computer (no requests)
    python daily.py run gemini      continue with the next part until today's requests are used up
    python daily.py run gemini --only 1    only parts of test 1

Every part continues where it stopped, so run the same command again the next day.
Run each line in one window at a time: two gemini runs at once would exceed the speed limit.
"""
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MAIN = 22  # sources per task type: 396 answers


def ragtruth(test, method, model, limit=MAIN):
    name = "local" if model == "local" else model
    command = ["run_ragtruth.py", "--method", method, "--split", "test", "--limit", str(limit)]
    return {"test": test, "what": method, "where": model, "need": limit * 18,
            "file": HERE / "results" / f"test_{name}_{method}.jsonl",
            "command": command + ([] if model == "local" else ["--model", model])}


def qags(method):
    """Test 5: the LLM alone (judge) and the same LLM with KGVS."""
    return {"test": 5, "what": f"qags: {method}", "where": "gemini", "need": 474,
            "file": HERE / "results" / f"qags_gemini_{method}.jsonl", "command": ["qags.py", "--method", method]}


PARTS = [
    ragtruth(1, "nli", "local"),
    ragtruth(4, "lettucedetect", "local"),
    ragtruth(1, "judge", "gemini"),
    ragtruth(1, "kgvs", "gemini"),
    ragtruth(2, "kgvs-text-only", "gemini"),
    ragtruth(2, "kgvs-graph-only", "gemini"),
    qags("judge"),
    qags("kgvs"),
]


def lines(path):
    if not path.exists():
        return 0
    with open(path, encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def status():
    print(f"{'test':<6}{'part':<26}{'runs on':<10}{'done':>12}")
    for p in PARTS:
        done, need = lines(p["file"]), p["need"]
        print(f"{p['test']:<6}{p['what']:<26}{p['where']:<10}{f'{min(done, need)} / {need}':>12}{'  finished' if done >= need else ''}")
    print("Test 2 (other ablations) and test 3 (rating pages) use the finished KGVS results of test 1.")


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
        for _ in range(3):  # single failures are retried twice
            before = lines(p["file"])
            if before >= p["need"]:
                break
            print(f"\n== Test {p['test']}, {p['what']} on {where}: {before} of {p['need']} done", flush=True)
            if start(p["command"]):
                print("\nToday's requests are used up. Run the same command tomorrow.")
                return
            if lines(p["file"]) == before:
                break
        if lines(p["file"]) < p["need"]:
            print(f"\nStopped: {p['what']} is not finished. Read the messages above.")
            return
    print(f"\nEverything for {where} is finished.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", nargs="?", choices=["run"])
    ap.add_argument("where", nargs="?", choices=["local", "gemini"])
    ap.add_argument("--only", type=int, help="only this test")
    args = ap.parse_args()
    if not args.step:
        return status()
    if not args.where:
        ap.error("choose local or gemini")
    try:
        run(args.where, args.only)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")


if __name__ == "__main__":
    main()
