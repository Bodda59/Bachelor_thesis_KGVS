"""KGVS 2: KGVS with four edits. Version 1 (kgvs_dynamic.py) is frozen and only imported here.

    python kgvs_v2.py --data DATA --dry-run            count the requests, send nothing
    python kgvs_v2.py --data DATA [--method METHOD]    judge, v1 or v2 (default)
    python kgvs_v2.py --data DATA --score              all methods, and version 2 without each edit
    python kgvs_v2.py --freeze                         after development, before any test

DATA:
    dev-qags       60 QAGS summaries, for development
    dev-ragtruth   108 new RAGTruth training answers, for development
    same-ragtruth  the 396 answers of version 1's main test
    same-qags      the 474 summaries of version 1's test 5
    new            198 RAGTruth test answers that no version has seen

Version 2 starts from the saved facts, conflicts and graphs of version 1 and from the saved answers of the
judge. All methods are therefore compared on the same facts, and only the edits differ.

The edits were designed after looking at the errors on the "same" data. Those results show the effect of the
edits, but only "new" is an independent test.

The edits and the reason for each are in docs/KGVS_V2.md:
    1 confirm  a rejected fact counts only if the judge doubts the same place in the answer
    2 strict   the first check sees the whole sentence and must name any mismatch; a fact with a
               mismatch cannot be CORRECT
    3 recheck  accepted facts that the judge doubts are checked again; this rejects a fact only if the
               source contradicts it
    4 logic    a contradiction inside the answer counts only if the source rejects one of its facts
"""
import argparse
import hashlib
import json
import random
import re
import shutil
import time
from collections import Counter, defaultdict
from pathlib import Path

import baselines
import kgvs_dynamic as k
from qags import accuracy, gain, gains, load_qags, middle, p_value, pair_counts
from run_ragtruth import RPM, Keys, Pace, api_keys, load_ragtruth, make_llm, model_specs, process, read_jsonl
from score import holm

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results" / "v2"
CACHE = HERE / "cache_v2"  # version 1 and its ablations keep their own cache
FROZEN = HERE / "frozen" / "frozen_v2.json"
VERSION = "2"  # change when non-prompt logic changes, so old results are not reused
KEPT = {"CORRECT", "UNVERIFIABLE"}


# ── edit 2: prompts that ask for the mismatch ────────────────────
def changed(prompt, *pairs):
    """Version 1's prompt with some lines replaced. Fails if a line is not found exactly once."""
    for old, new in pairs:
        if prompt.count(old) != 1:
            raise ValueError(f"not found once in the prompt: {old[:50]}")
        prompt = prompt.replace(old, new)
    return prompt


FIELDS = ('"explanation": "one sentence", ', '"mismatch": "what differs, or null", "explanation": "one sentence", ')
MISMATCH_RULE = """
Fill in "mismatch" before the verdict. Compare the claim with the evidence part by part: who does it, to
whom, what, where, when, how much, how certain, and whether it is negated. Name the part that differs or that
the evidence lacks. Different wording with the same meaning is not a mismatch: then write null.
A claim with a mismatch is never CORRECT."""
VERIFY_PROMPT = changed(
    k.VERIFY_PROMPT, FIELDS,
    ('Each item has a "claim" (a fact taken from an answer), the answer "quote" it came from and',
     'Each item has a "claim" (a fact taken from an answer), the answer "sentence" and "quote" it came from and'),
    ('"claim" and "quote" come from', '"claim", "sentence" and "quote" come from'),
    ("judge what the quote says.", "judge what the sentence says about it. If the claim leaves out or changes "
     "something the sentence says about this fact, judge the sentence.")) + MISMATCH_RULE
RECHECK_PROMPT = changed(k.RECHECK_PROMPT, FIELDS) + MISMATCH_RULE
DOUBT_PROMPT = changed(RECHECK_PROMPT, (
    '[{"id": 0, "evidence"', '[{"id": 0, "doubt_reason": "one sentence", "doubt": "right or wrong", "evidence"')) + """
Each item has a "suspicion": words of the answer that another reviewer doubts, with the reviewer's reason. The
reviewer is often wrong, and a suspicion is never evidence. Answer it before anything else, from the evidence:
- "doubt_reason": what the evidence says about exactly the doubted words.
- "doubt": "right" if the evidence gives something else for them, or if they add a specific detail that the
  evidence does not contain. "wrong" if the evidence states or implies them, or if only the wording differs.
The doubted words are part of what you check, even if the claim mentions them only in passing or leaves them
out. In "the new station in Paris | OPENED_IN | 2010", evidence for 2010 alone does not support "in Paris".
If one of several doubts is right, answer "right". If the doubt is right, the claim is not CORRECT."""


def mismatch(value):
    """The mismatch the model named, or None. Models also write "none" or "no mismatch"."""
    text = k.plain(value or "")
    return None if not text or re.fullmatch(r"(null|none|no|n a|nothing|no (mismatch|difference)\w*)", text) else str(value)


def read_verdict(r, reply):
    """Copy a model's reply into the fact. Returns False if the reply is not valid."""
    if reply.get("verdict") not in k.VERDICTS:
        return False
    r.update(verdict=reply["verdict"], evidence=reply.get("evidence"), explanation=reply.get("explanation", ""),
             mismatch=mismatch(reply.get("mismatch")))
    if reply.get("doubt") in ("right", "wrong"):
        r.update(doubt=reply["doubt"], doubt_reason=str(reply.get("doubt_reason") or ""))
        if reply["doubt"] == "right" and not r["mismatch"]:  # so that code rejects a CORRECT here as well
            r["mismatch"] = r["doubt_reason"] or "the doubted words are not supported"
    return True


# ── stages ───────────────────────────────────────────────────────
class Checker:
    """The verification stages for one answer."""

    def __init__(self, graph, context, answer, llm):
        self.graph, self.answer, self.llm = graph, answer, llm
        self.passages = k.chunks(k.as_text(context), 500)
        self.source = k.Source(graph, self.passages, True)

    def ask(self, prompt, rows, item, count):
        """Check facts in batches. Every fact also sees the passages found for its neighbours."""
        for start in range(0, len(rows), k.BATCH_SIZE):
            batch = rows[start:start + k.BATCH_SIZE]
            found = {p for r in batch for p in k.text_evidence(r, self.passages, count)}
            payload = {"items": [{"id": i, "claim": r["claim"], "sentence": self.answer[slice(*r["sentence"])],
                                  "quote": r["quote"], **item(r)} for i, r in enumerate(batch)],
                       "text_evidence": [p for p in self.passages if p in found]}
            reply = k.by_id(k.ask(self.llm, prompt, payload), len(batch))
            yield from ((r, reply.get(i, {})) for i, r in enumerate(batch))

    def first_check(self, rows):
        for r, reply in self.ask(VERIFY_PROMPT, rows, lambda r: {"graph_evidence": self.graph.lookup(r)[1]}, k.PASSAGES):
            if not read_verdict(r, reply):
                r["explanation"] = "The verifier returned no valid verdict."

    def second_look(self, rows, prompt=RECHECK_PROMPT + k.SUSPICION_NOTE):
        lines = [f'{t["subject"]} | {t["predicate"]} | {t["object"]}' for t in self.graph.triples]

        def item(r):
            lost = r["verdict"] == "CORRECT" and not self.source.holds(r["evidence"])
            return {"graph_evidence": k.text_evidence(r, lines, 15), "not_in_source": self.source.unknown_details(r),
                    "bad_evidence": r["evidence"] if lost else None, "suspicion": r.get("suspicion")}
        for r, reply in self.ask(prompt, rows, item, k.RECHECK_PASSAGES):
            before = r["verdict"]
            if read_verdict(r, reply):
                r.update(first_verdict=before, kind=reply.get("kind"))

    def finish(self, rows):
        """Code has the last word: a named mismatch, evidence that does not exist, wrong values."""
        for r in rows:
            if r["verdict"] == "CORRECT" and r.get("mismatch"):
                r.update(model_verdict="CORRECT", verdict="FABRICATED_FACT", checked_by="mismatch check",
                         explanation=f"Mismatch: {r['mismatch']}")
        k.find_proof(rows, self.graph, self.passages, self.answer, self.llm, True, self.source)
        k.code_checks(rows, self.graph, self.answer, self.source)

    def doubtful(self, r):
        return r["verdict"] in k.HALLUCINATED or (r["verdict"] == "CORRECT" and (
            r.get("mismatch") or not self.source.holds(r["evidence"]) or self.source.unknown_details(r)))

    def verify(self, triples, rules=()):
        rows, todo = [], []
        for t in triples:
            r = {**t, "claim": k.stated(t), "strategy": self.graph.lookup(t)[0], "verdict": "UNVERIFIABLE",
                 "evidence": None, "explanation": ""}
            rows.append(r)
            broken = next((msg for msg in (rule(t) for rule in rules) if msg), None)
            if broken:
                r.update(verdict="RULE_VIOLATION", explanation=broken)
            else:
                todo.append(r)
        self.first_check(todo)
        self.second_look([r for r in todo if self.doubtful(r)])
        self.finish(todo)
        return rows


def overlaps(t, place):
    return t["start"] < place[1] and t["end"] > place[0]


def concerns(t, place, answer):
    """Is this fact about the doubted place? A fact is marked at one place ("has been delayed"), but its claim
    can hold words from elsewhere in the sentence ("plans for 100,000 homes"). Those words count as well."""
    if overlaps(t, place):
        return True
    words = k.plain(answer[place[0]:place[1]])
    same_sentence = t["sentence"][0] < place[1] and t["sentence"][1] > place[0]
    return bool(words) and same_sentence and f" {words} " in f" {k.plain(t['claim'])} "


def missing_facts(places, answer, graph, llm):
    """Facts for the places the judge doubts but from which no fact was taken."""
    if not places:
        return []
    spans = k.sentences(answer)
    gaps = [{"sentence_id": i, "sentence": answer[x:y], "facts": [],
             "missing": re.findall(r"[^\W_]+", answer[max(a, x):min(b, y)])}
            for a, b, _ in places for i, (x, y) in enumerate(spans) if x < b and y > a]
    found = [t for t in k.read_facts(k.ask(llm, k.COVERAGE_PROMPT, gaps), answer, spans)
             if any(overlaps(t, p) for p in places)]
    return k.canonicalize(found, graph, llm) if found else []


def recheck(checker, rows, doubts):
    """Edits 3 and 4: check accepted facts again. doubts: {row number: (reason, text)}.

    Only a rejection changes a fact. Its verdict before is kept, so each edit can be measured later.
    """
    again = {i: {**rows[i], "suspicion": text} for i, (_, text) in doubts.items() if rows[i]["verdict"] in KEPT}
    if not again:
        return
    judged = [r for i, r in again.items() if doubts[i][0] == "judge"]
    checker.second_look(judged, DOUBT_PROMPT)
    checker.second_look([r for i, r in again.items() if doubts[i][0] != "judge"])
    checker.finish(list(again.values()))
    for i, r in again.items():
        if r["verdict"] in k.HALLUCINATED:
            rows[i] = {**r, "before_recheck": rows[i]["verdict"], "rechecked_for": doubts[i][0]}
        else:
            rows[i].update(recheck_passed=doubts[i][0], doubt_reason=r.get("doubt_reason"))


def decide(result, confirm=True, recheck=True, logic=True, contradicted=True):
    """The answer's label from the saved facts. Switching an edit off needs no new requests.

    contradicted: a doubt of the judge rejects a fact only if the source contradicts it. That the source does not
    mention something is left to the first check, because the recheck agrees with such doubts too easily.
    """
    def doubt_counts(t):
        return recheck and (t["verdict"] == "CONTRADICTED" or not contradicted)

    def verdict(t):
        undone = (t.get("rechecked_for") == "judge" and not doubt_counts(t)) or (t.get("rechecked_for") == "logic" and not logic)
        return t["before_recheck"] if undone else t["verdict"]

    def counts(t):  # the judge knows the source but not the rules of a domain
        return t["judge_agrees"] or not confirm or t["verdict"] == "RULE_VIOLATION"
    facts = result["triples"]
    flagged = [t for t in facts if verdict(t) in k.HALLUCINATED and counts(t)
               and (t.get("origin") != "judge" or doubt_counts(t))]
    conflicts = [] if logic else [c for c in result["logical_inconsistencies"]
                                  if any(counts(facts[i]) for i in c["triples"])]
    return {"hallucinated": bool(flagged or conflicts), "spans": sorted({(t["start"], t["end"]) for t in flagged})}


def first_steps(context, llm, answer, question, graph):
    """The steps that version 2 shares with version 1 and the judge."""
    found = k.extract(answer, llm)
    triples = [t for t in found if not k.about_text(t)]
    if triples:
        triples = k.canonicalize(triples, graph, llm)
    return {"triples": triples, "conflicts": k.logic_check(triples, llm),
            "skipped": [k.claim(t) for t in found if k.about_text(t)],
            "quotes": baselines.judge({"context": context, "question": question, "answer": answer}, llm)["quotes"]}


FACT = ("subject", "predicate", "object", "quote", "start", "end", "sentence", "claim", "confidence")


def saved_steps(v1, judge):
    """The same steps from finished results, without version 1's verdicts."""
    return {"triples": [{x: t[x] for x in FACT} for t in v1["triples"]],
            "conflicts": [{x: c[x] for x in ("type", "triples", "explanation")} for c in v1["logical_inconsistencies"]],
            "skipped": v1["skipped"], "quotes": judge["quotes"]}


def run(context, llm, answer, question="", rules=(), cache_dir=None, cache_tag="", saved=None):
    """Check one answer against one source with KGVS 2. saved: the result of saved_steps."""
    graph = k.build_graph(context, llm, cache_dir, cache_tag)
    steps = saved or first_steps(context, llm, answer, question, graph)
    triples, conflicts, suspicions = list(steps["triples"]), steps["conflicts"], steps["quotes"]
    places = [(*at, f'"{s["quote"]}": {s.get("explanation", "")}') for s in suspicions
              if s.get("quote") and (at := k.locate(str(s["quote"]), answer))]
    open_places = [p for p in places if not any(concerns(t, p, answer) for t in triples)]
    triples += [{**t, "origin": "judge"} for t in missing_facts(open_places, answer, graph, llm)]

    checker = Checker(graph, context, answer, llm)
    rows = checker.verify(triples, rules)
    doubts = {}
    for c in conflicts:
        both = " / ".join(rows[i]["claim"] for i in c["triples"])
        doubts.update({i: ("logic", f"The answer states facts that may not fit together: {both}") for i in c["triples"]})
    for i, r in enumerate(rows):
        why = " / ".join(p[2] for p in places if concerns(r, p, answer))
        r["judge_agrees"] = bool(why)
        if why:
            doubts[i] = ("judge", why)
    recheck(checker, rows, doubts)

    for c in conflicts:
        c["confirmed"] = any(rows[i]["verdict"] in k.HALLUCINATED for i in c["triples"])
    result = {"answer": answer, "graph_size": len(graph.triples), "skipped": steps["skipped"],
              "suspicions": suspicions, "triples": rows, "logical_inconsistencies": conflicts}
    return {**result, **decide(result)}


# ── data ─────────────────────────────────────────────────────────
DATA = ("dev-qags", "dev-ragtruth", "same-ragtruth", "same-qags", "new")
RAGTRUTH = HERE / "data" / "ragtruth"


def used_sources():
    """Training sources that version 1 was developed on."""
    files = [*(HERE / "results").glob("train_*.jsonl"), *(HERE / "results").glob("pilot*/*.jsonl")]
    return {r["source_id"] for f in files for r in read_jsonl(f)}


def sample(rows, used, sources, answers, seed):
    """Draw sources per task and answers per source, without the used sources."""
    tasks = defaultdict(lambda: defaultdict(list))
    for e in rows:
        if e["source_id"] not in used:
            tasks[e["task"]][e["source_id"]].append(e)
    rng = random.Random(seed)
    return [e for task in sorted(tasks) for s in rng.sample(sorted(tasks[task]), sources)
            for e in rng.sample(tasks[task][s], min(answers, len(tasks[task][s])))]


def examples(data):
    if data == "same-qags":
        return list(load_qags())
    if data == "dev-qags":
        rows = list(load_qags())
        return [e for d in ("QAGS-C", "QAGS-X")
                for e in random.Random(f"v2-{d}").sample([r for r in rows if r["task"] == d], 30)]
    if data == "dev-ragtruth":
        return sample(load_ragtruth(RAGTRUTH, "train"), used_sources(), 12, 3, "v2")
    old = list(load_ragtruth(RAGTRUTH, "test", 22))
    if data == "same-ragtruth":
        return old
    return sample(load_ragtruth(RAGTRUTH, "test"), {e["source_id"] for e in old}, 22, 3, "v2-new")


def output(data, method):
    """Where results are. Version 1 and the judge are already finished on QAGS and on the 396 answers."""
    if method != "v2" and data.endswith("qags"):
        return HERE / "results" / f"qags_gemini_{'kgvs' if method == 'v1' else 'judge'}.jsonl"
    if method != "v2" and data == "same-ragtruth":
        return HERE / "results" / f"test_gemini_{'kgvs' if method == 'v1' else 'judge'}.jsonl"
    return RESULTS / f"{data}_{method}.jsonl"


def results(data, method):
    path = output(data, method)
    return {r["id"]: r for r in read_jsonl(path)} if path.exists() else {}


def prompt_version():
    prompts = [VERSION, k.CODE_VERSION, k.GRAPH_PROMPT, k.EXTRACT_PROMPT, k.COVERAGE_PROMPT, k.CANONICALIZE_PROMPT,
               k.LOGIC_PROMPT, k.PROOF_PROMPT, k.SUSPICION_NOTE, baselines.JUDGE_PROMPT, VERIFY_PROMPT, RECHECK_PROMPT]
    return hashlib.sha256("\0".join(prompts).encode()).hexdigest()[:8]


def fingerprint():
    return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def freeze():
    if FROZEN.exists():
        raise SystemExit("Version 2 is already frozen.")
    shutil.copy(__file__, FROZEN.with_name("kgvs_v2.py"))
    FROZEN.write_text(json.dumps({"frozen_at": time.strftime("%Y-%m-%dT%H:%M"), "kgvs_v2.py": fingerprint()}, indent=1))
    print("Version 2 is frozen. Do not change kgvs_v2.py any more.")


def is_frozen():
    return FROZEN.exists() and json.loads(FROZEN.read_text())["kgvs_v2.py"] == fingerprint()


def batches(n):
    return -(-n // k.BATCH_SIZE)


def dry_run(data, method, rows):
    """Estimate the requests. Version 2 is counted from the saved results of version 1."""
    v1, judge = results(data, "v1"), results(data, "judge")
    if method != "v2":
        done = len({e["id"] for e in rows} & set(v1 if method == "v1" else judge))
        need = f"about {(len(rows) - done) * (7 if method == 'v1' else 1)} requests"
    elif all(e["id"] in v1 and e["id"] in judge for e in rows):
        low = high = 0
        for e in rows:
            facts, doubted = v1[e["id"]]["triples"], bool(judge[e["id"]]["quotes"])
            low += batches(len(facts)) + batches(sum("first_verdict" in t for t in facts))
            high += 1 + 2 * doubted
        need = f"about {low} to {low + high} requests"
    else:
        need = "unknown until v1 and judge are finished on this data"
    print(f"{data}, {method}: {len(rows)} answers from {len({e['source_id'] for e in rows})} sources, "
          f"{sum(bool(e['gold']) for e in rows)} hallucinated, {need}. Nothing was sent.")


# ── results ──────────────────────────────────────────────────────
def line(name, rows):
    pairs = pair_counts(rows, rows)
    caught, bad, passed, good = map(sum, zip(*(p[0] for p in pairs)))
    flagged = caught + good - passed
    f1 = 2 * caught / (flagged + bad) if flagged + bad else 0
    return (f"{name:24}{f'{caught}/{bad}':>10}{f'{good - passed}/{good}':>14}{100 * caught / flagged if flagged else 0:>11.1f}"
            f"{100 * f1:>7.1f}{100 * accuracy([p[0] for p in pairs]):>11.1f}")


def score(data):
    wanted = [e["id"] for e in examples(data)]
    saved = {m: results(data, m) for m in ("judge", "v1", "v2")}
    saved["v2"] = {i: {**r, **decide(r)} for i, r in saved["v2"].items()}  # development runs may have an older rule
    short = [f"{m} {sum(i in r for i in wanted)}/{len(wanted)}" for m, r in saved.items() if any(i not in r for i in wanted)]
    if short:
        raise SystemExit(f"Not opened, still missing: {', '.join(short)}.")
    print({"dev": "\nDEVELOPMENT DATA. Not a test result.", "same": "\nSAME SETUP AS VERSION 1. The edits were designed after "
           "looking at errors on these answers, so this is not an independent test.",
           "new": "\nINDEPENDENT TEST on answers that no version has seen."}[data.split("-")[0]])
    tests = {}
    tasks = sorted({r["task"] for r in saved["v2"].values()}) if data.endswith("qags") else ["RAGTruth"]
    for task in tasks:
        ids = [i for i in wanted if task in ("RAGTruth", saved["v2"][i]["task"])]
        judge, v1, v2 = ([saved[m][i] for i in ids] for m in ("judge", "v1", "v2"))
        print(f"\n{task}, {len(ids)} answers\n{'':24}{'caught':>10}{'false alarms':>14}{'precision':>11}{'F1':>7}{'bal. acc.':>11}")
        print(line("Gemini alone (judge)", judge), line("KGVS 1", v1), line("KGVS 2", v2), sep="\n")
        for edit in ("confirm", "recheck", "logic"):
            print(line(f"  without {edit}", [{**r, **decide(r, **{edit: False})} for r in v2]))
        print(line("  recheck of round 2", [{**r, **decide(r, contradicted=False)} for r in v2]))
        for name, other in (("KGVS 1", v1), ("the judge", judge)):
            pairs = pair_counts(other, v2)
            low, high = middle(gains(pairs))
            tests[task, name] = p_value(pairs)
            print(f"Gain in balanced accuracy over {name}: {100 * gain(pairs):+.1f} ({100 * low:+.1f} to {100 * high:+.1f})")
    if data == "new":
        print("\np after Holm's correction: " + ", ".join(f"{name} {p:.3f}" for (_, name), p in holm(tests).items()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", choices=DATA)
    ap.add_argument("--method", choices=["judge", "v1", "v2"], default="v2")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--score", action="store_true")
    ap.add_argument("--freeze", action="store_true")
    ap.add_argument("--rpm", type=float)
    args = ap.parse_args()
    if args.freeze:
        return freeze()
    if not args.data:
        ap.error("choose --data")
    if args.score:
        return score(args.data)
    rows = examples(args.data)
    if args.dry_run:
        return dry_run(args.data, args.method, rows)
    if args.method != "v2" and (args.data.endswith("qags") or args.data == "same-ragtruth"):
        ap.error(f"{args.method} is already finished on this data")
    if not args.data.startswith("dev") and not is_frozen():
        raise SystemExit("Not started: this is test data. Finish development and run --freeze first.")
    v1, judge = results(args.data, "v1"), results(args.data, "judge")
    if args.method == "v2" and any(e["id"] not in v1 or e["id"] not in judge for e in rows):
        raise SystemExit("Not started: run --method judge and --method v1 on this data first.")
    model_id = ":".join(model_specs()["gemini"])
    llm = make_llm("gemini", Pace(args.rpm or RPM["gemini"]), keys=Keys(api_keys("gemini")))
    CACHE.mkdir(exist_ok=True)
    for graph in (HERE / "cache").glob("*.json"):  # version 1's graphs, only read
        if not (CACHE / graph.name).exists():
            shutil.copy(graph, CACHE)

    def check(e):
        if args.method == "judge":
            return baselines.judge(e, llm)
        if args.method == "v1":
            return k.run(e["context"], llm, answer=e["answer"], cache_dir=CACHE, cache_tag=model_id)
        return run(e["context"], llm, e["answer"], e["question"], cache_dir=CACHE, cache_tag=model_id,
                   saved=saved_steps(v1[e["id"]], judge[e["id"]]))
    process(rows, check, output(args.data, args.method),
            {"method": args.method, "model": model_id, "data": args.data, "prompts": prompt_version()})


if __name__ == "__main__":
    main()
