"""Run KGVS or a baseline on RAGTruth and save one JSON line per answer.

    python run_ragtruth.py --method judge --limit 1 --dry-run    no LLM calls, estimates them
    python run_ragtruth.py --method kgvs --limit 1 --split train
    python score.py results/*.jsonl

Methods: kgvs, kgvs-judge, kgvs-graph-only, kgvs-text-only, kgvs-no-logic, judge, nli, lettucedetect.
kgvs-judge reuses the saved kgvs and judge results, so run those two first.
--limit counts sources per task type (six answers each). The sources are a fixed random
sample, so every method gets the same answers, and a larger limit adds to a smaller one.
Rerunning continues where it stopped. A rate limit stops the run; failures are never saved.
"""
import argparse
import hashlib
import json
import random
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import baselines
import kgvs_dynamic as kgvs
import trained_detector

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent))
from llm_models import api_keys, make_model, message_text, model_specs  # noqa: E402

KGVS_OPTIONS = {"kgvs": {}, "kgvs-graph-only": {"use_text": False}, "kgvs-no-logic": {"use_logic": False}}
# Requests per minute, a little under the free limits (Gemini's is 15). Groq also allows only 8,000
# tokens per minute, which is about 3 requests here. Change with --rpm.
RPM = {"gemini": 12, "groq": 3, "openrouter": 12}
METHODS = [*KGVS_OPTIONS, "kgvs-text-only", "kgvs-judge", "judge", "nli", "lettucedetect"]


def prompt_version(method):
    """Changes when a prompt of the method changes, so old and new results are never mixed."""
    prompts = {"judge": [baselines.JUDGE_PROMPT], "nli": [baselines.SPLIT_VERSION],
               "lettucedetect": [trained_detector.VERSION]}.get(
        method, [str(kgvs.PASSAGES), str(kgvs.RECHECK_PASSAGES), kgvs.CODE_VERSION, kgvs.GRAPH_PROMPT,
                 kgvs.EXTRACT_PROMPT, kgvs.COVERAGE_PROMPT, kgvs.RECHECK_PROMPT, kgvs.PROOF_PROMPT, kgvs.CANONICALIZE_PROMPT,
                 kgvs.LOGIC_PROMPT, kgvs.VERIFY_PROMPT]
        + ([kgvs.SUSPICION_NOTE, baselines.JUDGE_PROMPT] if method == "kgvs-judge" else []))
    return hashlib.sha256("\0".join(prompts).encode()).hexdigest()[:8]


FROZEN = HERE / "frozen" / "frozen.json"


def fingerprint(name):
    return hashlib.sha256((HERE / name).read_bytes()).hexdigest()


def changed_since_freeze():
    """Files that differ from the frozen version. The test set is only run with frozen code."""
    if not FROZEN.exists():
        return ["frozen/frozen.json is missing"]
    files = json.loads(FROZEN.read_text(encoding="utf-8"))["files"]
    return [name for name, value in files.items() if fingerprint(name) != value]


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load_ragtruth(folder, split="test", limit=None, seed=0):
    """Yield examples. limit = sources per task type, drawn at random with a fixed seed."""
    sources = {s["source_id"]: s for s in read_jsonl(Path(folder) / "source_info.jsonl")}
    responses = [r for r in read_jsonl(Path(folder) / "response.jsonl") if r["split"] == split]
    if limit:
        by_task = defaultdict(set)
        for r in responses:
            by_task[sources[r["source_id"]]["task_type"]].add(r["source_id"])
        chosen = set()
        for task in sorted(by_task):
            ids = sorted(by_task[task])
            random.Random(f"{seed}-{task}").shuffle(ids)
            chosen.update(ids[:limit])
        responses = [r for r in responses if r["source_id"] in chosen]
    for r in responses:
        src = sources[r["source_id"]]
        task, info, question = src["task_type"], src["source_info"], ""
        if task == "QA":
            question, info = info["question"], info["passages"]
        yield {"id": r["id"], "source_id": r["source_id"], "task": task, "model": r["model"],
               "quality": r["quality"], "question": question, "context": info,
               "prompt": src.get("prompt", ""), "answer": r["response"], "gold": r["labels"]}


class Pace:
    """Space out requests from all workers. Run one method at a time, or the pace adds up."""

    def __init__(self, rpm):
        self.gap, self.next, self.lock = 60 / rpm, 0.0, threading.Lock()

    def wait(self):
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.gap
        time.sleep(at - now)


class Keys:
    """The key in use, shared by all workers. Moves on only when a key's daily limit is used up."""

    def __init__(self, keys):
        self.keys, self.current, self.lock = keys, 0, threading.Lock()

    def used_up(self, index):
        """Report key `index` as used up. Returns False if no key is left."""
        with self.lock:
            if index == self.current and index + 1 < len(self.keys):
                self.current += 1
                print(f"Daily limit reached on key {index + 1}, now using key {index + 2} of {len(self.keys)}",
                      flush=True)
                return True
            return index < self.current


def is_daily_limit(error):
    """Gemini says PerDay, Groq "per day", OpenRouter "per-day"."""
    return "429" in str(error) and bool(re.search(r"per[ -]?day", str(error), re.I))


def is_too_large(error):
    """Groq refuses a request that alone is over its tokens per minute. Trying again cannot help."""
    return getattr(error, "status_code", None) == 413 or "Request too large" in str(error)


def halves(user):
    """Split the facts of a request into two requests. Everything else, such as the source passages,
    stays in both, so each fact is checked with the same evidence. None if it cannot be split."""
    try:
        payload, end = json.JSONDecoder().raw_decode(user)
    except ValueError:
        return None
    field = next((k for k in ("items", "triples") if k in payload), None) if isinstance(payload, dict) else None
    facts = payload[field] if field else payload
    if not isinstance(facts, list) or len(facts) < 2:
        return None
    middle = len(facts) // 2
    return [json.dumps({**payload, field: part} if field else part, ensure_ascii=False) + user[end:]
            for part in (facts[:middle], facts[middle:])]


def split_if_too_large(llm):
    """Send a refused request in halves and join the replies. Facts keep their ids, so nothing shifts."""
    def smaller(system, user):
        try:
            return llm(system, user)
        except Exception as e:
            parts = halves(user) if is_too_large(e) else None
            if not parts:
                raise
        print("Request too large for the model's limit, sending it in two parts", flush=True)
        return json.dumps([x for part in parts for x in kgvs.parse_array(smaller(system, part))], ensure_ascii=False)
    return smaller


def make_llm(name, pace, temperature=0, keys=None):
    provider, model = model_specs()[name]
    keys = keys or Keys(api_keys(provider))
    chats = [make_model(provider, model, temperature=temperature, key=k) for k in keys.keys]

    def llm(system, user):
        while True:
            index = keys.current
            pace.wait()
            try:
                return message_text(chats[index].invoke([("system", system), ("user", user)]))
            except Exception as e:
                if not (is_daily_limit(e) and keys.used_up(index)):
                    raise
    return split_if_too_large(llm)


def text_only(ex, llm, cache_dir, tag):
    """KGVS without its graph (an ablation). The code of KGVS is frozen, so it finds an empty graph in
    the place where it saves finished graphs. Everything that needs the graph then has nothing to use:
    graph evidence, matching names to the graph and the value check."""
    folder, text = Path(cache_dir) / "no-graph", kgvs.as_text(ex["context"])
    key = hashlib.sha256("\0".join([tag, kgvs.GRAPH_PROMPT, text]).encode()).hexdigest()[:24]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{key}.json").write_text("[]", encoding="utf-8")
    result = kgvs.run(ex["context"], llm, answer=ex["answer"], cache_dir=folder, cache_tag=tag)
    if result["graph_size"]:
        raise RuntimeError("the text-only run used a graph")
    return result


def make_checker(method, llm, entailment, cache_dir, tag, saved=None):
    """Return check(example) -> result fields. saved: {"kgvs": {id: row}, "judge": {id: row}}"""
    if method == "kgvs-judge":
        own, judged = (make_checker(m, llm, None, cache_dir, tag) for m in ("kgvs", "judge"))

        def both(ex):
            base = (saved or {}).get("kgvs", {}).get(ex["id"]) or own(ex)
            found = (saved or {}).get("judge", {}).get(ex["id"]) or judged(ex)
            fields = {k: base[k] for k in ("answer", "graph_size", "skipped", "triples", "logical_inconsistencies",
                                           "hallucinated", "spans")}
            return kgvs.add_judge(fields, found["quotes"], ex["context"], llm, cache_dir=cache_dir, cache_tag=tag)
        return both
    if method in KGVS_OPTIONS:
        return lambda ex: kgvs.run(ex["context"], llm, answer=ex["answer"], cache_dir=cache_dir,
                                   cache_tag=tag, **KGVS_OPTIONS[method])
    if method == "kgvs-text-only":
        return lambda ex: text_only(ex, llm, cache_dir, tag)
    if method == "judge":
        return lambda ex: baselines.judge(ex, llm)
    if method == "lettucedetect":
        return lambda ex: trained_detector.trained(ex, entailment)
    return lambda ex: baselines.nli(ex, entailment)


def dry_run(examples, method, model_id):
    """Send the real data through the real code with a stand-in model that only counts calls.

    For KGVS it pretends every answer sentence holds one fact, so the count is an estimate.
    Second looks are not counted, since they depend on the verdicts.
    """
    import tempfile
    calls, chars = Counter(), 0
    names = {kgvs.GRAPH_PROMPT: "graph", kgvs.EXTRACT_PROMPT: "extract", kgvs.LOGIC_PROMPT: "logic",
             kgvs.CANONICALIZE_PROMPT: "canonicalize", kgvs.VERIFY_PROMPT: "verify",
             kgvs.COVERAGE_PROMPT: "coverage", kgvs.RECHECK_PROMPT: "second look",
             kgvs.PROOF_PROMPT: "find proof",
             baselines.JUDGE_PROMPT: "judge"}

    def stand_in(system, user):
        nonlocal chars
        calls[names[system]] += 1
        chars += len(system) + len(user)
        if system == kgvs.GRAPH_PROMPT:
            return '[{"subject": "s", "predicate": "P", "object": "o"}]'
        if system == kgvs.EXTRACT_PROMPT:
            return json.dumps([{"subject": f"s{i}", "predicate": "P", "object": "o", "sentence_id": int(i)}
                               for i in re.findall(r"^\[(\d+)\]", user, re.M)])
        return "[]"

    with tempfile.TemporaryDirectory() as cache:
        check = make_checker(method, stand_in, lambda pairs: [1.0] * len(pairs), cache, "")
        for ex in examples:
            check(ex)
    print(f"method         {method}, model {model_id}")
    print(f"answers        {len(examples)}  {dict(Counter(e['task'] for e in examples))}")
    print(f"sources        {len({e['source_id'] for e in examples})}")
    print(f"hallucinated   {sum(bool(e['gold']) for e in examples)} (human labels)")
    print(f"LLM calls      about {sum(calls.values())}  {dict(calls)}")
    print(f"input tokens   at least {chars // 4:,}")
    print("Dry run finished. Nothing was sent to a model.")


def is_rate_limit(error):
    text = f"{type(error).__name__} {error}"
    return "RateLimit" in text or "429" in text or "RESOURCE_EXHAUSTED" in text


def process(examples, check, out, config, workers=3):
    """Run check on every example that is not saved yet and append the results. Returns what is done."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        for row in read_jsonl(out):
            if row["config"] != config:
                raise SystemExit(f"{out} was made with {row['config']}. Use another --out.")
            done.add(row["id"])

    # One worker handles all answers of a source, so its graph or samples are made only once.
    by_source = defaultdict(list)
    for ex in examples:
        if ex["id"] not in done:
            by_source[ex["source_id"]].append(ex)
    stop, lock, count = threading.Event(), threading.Lock(), Counter()
    already = len(done & {e["id"] for e in examples})

    def check_source(group):
        for ex in group:
            if stop.is_set():
                return
            try:
                result = check(ex)
            except Exception as e:  # never record a failure as a verdict
                with lock:
                    count["failed"] += 1
                    print(f"{ex['id']} FAILED: {type(e).__name__}: {str(e)[:300]}", flush=True)
                if is_rate_limit(e):
                    stop.set()
                continue
            row = {k: ex[k] for k in ("id", "source_id", "task", "model", "quality", "gold")}
            with lock:
                count["saved"] += 1
                f.write(json.dumps({**row, "config": config, **result}, ensure_ascii=False) + "\n")
                f.flush()
                if count["saved"] % 10 == 0:
                    print(f"{time.strftime('%H:%M')}  {already + count['saved']} of {len(examples)} answers done", flush=True)

    with open(out, "a", encoding="utf-8") as f, ThreadPoolExecutor(workers) as pool:
        try:
            for job in as_completed([pool.submit(check_source, g) for g in by_source.values()]):
                job.result()
        except KeyboardInterrupt:
            stop.set()  # finish the answers in progress, start no new ones
            print("Stopping. Everything finished so far is saved.", flush=True)
            raise SystemExit(130)
    total = already + count["saved"]
    print(f"{config["method"]}: {total} of {len(examples)} answers done, {count['failed']} failed -> {out}")
    if stop.is_set():
        print("Stopped at the rate limit. Run the same command again later to continue.")
    return total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", default="kgvs", choices=METHODS)
    ap.add_argument("--data", default=str(HERE / "data" / "ragtruth"))
    ap.add_argument("--split", default="test", choices=["test", "train"])
    ap.add_argument("--limit", type=int, help="sources per task type")
    ap.add_argument("--model", help="a name from LLM_MODELS in .env, e.g. gemini (default: the first)")
    ap.add_argument("--workers", type=int, default=3, help="sources processed at the same time")
    ap.add_argument("--rpm", type=float, help="requests per minute (default depends on the model)")
    ap.add_argument("--ids", help="only these answer ids, comma separated (for small checks)")
    ap.add_argument("--dry-run", action="store_true", help="check everything without LLM calls")
    ap.add_argument("--out", help="default: results/<split>_<model>_<method>.jsonl")
    args = ap.parse_args()

    examples = list(load_ragtruth(args.data, args.split, args.limit))
    if args.method in ("nli", "lettucedetect"):
        name, model_id = "local", baselines.NLI_MODEL if args.method == "nli" else trained_detector.MODEL
    else:
        specs = model_specs()
        name = args.model or next(iter(specs))
        if name not in specs:
            ap.error(f"--model must be one of: {', '.join(specs)}")
        model_id = ":".join(specs[name])
    if args.ids:
        wanted = set(args.ids.split(","))
        examples = [e for e in examples if e["id"] in wanted]
        if len(examples) != len(wanted):
            ap.error("some --ids are not in this split and --limit")
    if args.dry_run:
        return dry_run(examples, args.method, model_id)

    if args.split == "test" and changed_since_freeze():
        raise SystemExit(f"Not started: changed since the freeze: {', '.join(changed_since_freeze())}. "
                         "Restore the copy in frozen/ before running the test set.")

    safe_name = re.sub(r"\W+", "-", name)
    out = Path(args.out or HERE / "results" / f"{args.split}_{safe_name}_{args.method}.jsonl")
    config = {"method": args.method, "model": model_id, "split": args.split,
              "prompts": prompt_version(args.method)}
    llm = entailment = None
    if args.method == "nli":
        entailment, args.workers = baselines.load_nli(), 1
    elif args.method == "lettucedetect":
        entailment, args.workers = trained_detector.load_detector(), 1
    else:
        pace = Pace(args.rpm or RPM[name.split(":")[0]])
        keys = Keys(api_keys(model_specs()[name][0]))
        llm = make_llm(name, pace, keys=keys)
    saved = {}
    if args.method == "kgvs-judge":
        # Build on finished kgvs and judge results, so all three are compared on the same outputs.
        for m in ("kgvs", "judge"):
            path = out.with_name(f"{args.split}_{safe_name}_{m}.jsonl")
            saved[m] = {r["id"]: r for r in (read_jsonl(path) if path.exists() else [])
                        if r["config"] == {**config, "method": m, "prompts": prompt_version(m)}}
        print(", ".join(f"{len(rows)} saved {m} results" for m, rows in saved.items()))
    check = make_checker(args.method, llm, entailment, HERE / "cache", model_id, saved)

    process(examples, check, out, config, args.workers)


if __name__ == "__main__":
    main()
