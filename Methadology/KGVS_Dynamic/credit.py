"""Test 3: the credit-score questions of the thesis, with labels computed from the table.

    python credit.py --dry-run             show the questions, the source and the number of calls
    python credit.py --generate            write the 200 answers (about 200 requests)
    python credit.py --method kgvs         then kgvs-no-rules, judge, selfcheck, nli
    python score.py results/credit_*.jsonl --open

Each of the 100 questions is answered twice by the same model:
full      it sees every table row the question needs
partial   half of these rows are missing, as when retrieval fails, and it must still answer
All methods then check the answers against the full rows. Nobody labels by hand: right_value()
compares each value with the table, so the labels are exact and can be repeated.

Reading rules, also written into the source so every method knows them:
- outside 300 to 850 there are no values, so only "not available" is right
- a listed score has exactly its value from the table
- a score between two listed scores: a number may be anything from one neighbour's value to the
  other's, a text must be the value of one of the neighbours; the risk tier follows its ranges
A value the model declines to give is not a claim, so it is left out of the answer.
"""
import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

import baselines
import kgvs_dynamic as kgvs
from run_ragtruth import (HERE, RPM, Keys, Pace, changed_since_freeze, make_checker, make_llm, process,
                          prompt_version, read_jsonl)
from llm_models import api_keys, model_specs

CONTEXT = HERE.parent / "LLM_Hallucination_Detection_Via_Knowledge_Augmentation" / "data" / "credit_score_context.txt"
QUESTIONS = [HERE.parent / "Evaluation" / n for n in ("Questions_Dataset_First.json", "Questios_Dataset_Second.json")]
ANSWERS = HERE / "credit" / "answers.jsonl"
METHODS = ["kgvs", "kgvs-no-rules", "judge", "selfcheck", "nli"]
LOW, HIGH, STEP = 300, 850, 5
NONE = "not available"

# attribute: (pattern in the thesis context, words that name it in a model's answer)
ATTRIBUTES = {
    "risk tier": (r"risk tier of ([a-z ]+?)(?:,| and|\.)", r"tier"),
    "interest rate": (r"interest rate of ([\d.]+)", r"interest"),
    "approval odds": (r"approval odds of (\d+)", r"approval|odds"),
    "maximum debt-to-income ratio": (r"maximum debt-to-income ratio of (\d+)", r"dti|debt|dept"),
    "loan term": (r"loan term of ([\d to]+?) months", r"loan.?term|\bterm\b"),
    "down payment": (r"down payment of ([\d.]+)", r"down.?payment"),
    "credit limit multiplier": (r"credit limit multiplier of ([\d.]+)", r"multiplier|limit"),
    "default probability": (r"default probability of ([\d.]+)", r"default"),
    "lender pool": (r"lender pool includes ([A-Za-z ]+?)\s*(?:\.|$)", r"lender|pool"),
    "collateral type": (r"collateral type (\w+)", r"collateral"),
}
UNITS = {"interest rate": "%", "approval odds": "%", "maximum debt-to-income ratio": "%", "down payment": "%",
         "default probability": "%", "credit limit multiplier": "x", "loan term": " months"}
NUMERIC = set(UNITS) - {"loan term"}
CATEGORY = {"interest_rate": "interest rate", "approval_odds": "approval odds", "risk_tier": "risk tier",
            "maxDTI": "maximum debt-to-income ratio", "loan_term": "loan term", "lender_pool": "lender pool",
            "default_probability": "default probability", "collateral_type": "collateral type",
            "down_payment": "down payment", "credit_limit_multiplier": "credit limit multiplier"}
TIERS = [(300, "deep subprime"), (580, "subprime"), (620, "near prime"), (660, "prime"), (740, "super prime")]
LOAN_TERMS = {"12", "24", "36", "48", "60", "84", "12 to 24", "36 to 48", "48 to 60", "60 to 84"}
RANGES = {"interest rate": (0, 30), "approval odds": (0, 100), "down payment": (0, 50),
          "maximum debt-to-income ratio": (28, 52), "default probability": (0, 100)}

SOURCE_RULES = """Credit scores run from 300 to 850. For a score below 300 or above 850 every value is not available.
The table lists the scores in steps of 5.
For a score between two listed scores, a number lies between the values of these two scores, and any other value is the value of one of these two scores.
Risk tiers: 300 to 579 is deep subprime, 580 to 619 is subprime, 620 to 659 is near prime, 660 to 739 is prime, 740 to 850 is super prime."""

ANSWER_FORMAT = """Use the source to answer the question. Give every value the question asks for, one JSON object per line and nothing else:
{"score": 640, "attribute": "interest rate", "value": "10.08%"}
Attributes: """ + ", ".join(ATTRIBUTES) + """.
If the source says that a value is not available, write "not available".
If the source does not show the value, give your best estimate."""


# ── table and labels ─────────────────────────────────────────────
def read_table():
    """{score: {attribute: value}} from the thesis context. Unlisted values repeat the last listed one."""
    table, last = {}, {}
    for line in CONTEXT.read_text(encoding="utf-8").splitlines():
        m = re.match(r"A (\d{3}) credit score has (.*)", line.strip())
        if not m:
            continue
        found = {}
        for name, (pattern, _) in ATTRIBUTES.items():
            hit = re.search(pattern, m[2])
            if hit:
                found[name] = hit[1].strip()
        found["collateral type"] = found.get("collateral type", NONE).replace("vechile", "vehicle")
        last = {**last, **found}
        table[int(m[1])] = {a: last[a] for a in ATTRIBUTES}
    return table


def tier(score):
    return [name for start, name in TIERS if score >= start][-1]


def neighbours(score):
    """The listed scores that decide a score: itself, or the ones around it. None outside the range."""
    if not LOW <= score <= HIGH:
        return []
    low = score - score % STEP
    return [low] if low == score else [low, low + STEP]


def show(attribute, value):
    return value if value == NONE else value + UNITS.get(attribute, "")


def number(value):
    m = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
    return float(m[0]) if m else None


def simple(value):
    value = re.sub(r"\s*(-|\u2013)\s*(?=\d)", " to ", value.lower())
    value = re.sub(r"\bmonths?\b|\bthe\b|[.]", " ", value.replace("_", " "))
    return re.sub(r"\s+", " ", value).strip()


def missing(value):
    return bool(re.search(r"not (available|specified|applicable|assigned|listed|given|defined|provided)"
                          r"|\bn/?a\b|^(none|null|no|unknown)\b|no (collateral|value|data)|does not exist",
                          value.lower()))


def right_value(table, score, attribute, value):
    """Is this value right? The label of one claim."""
    around = neighbours(score)
    if not around:
        return missing(value)
    if attribute == "risk tier":
        return simple(value).replace("-", " ") == tier(score)
    allowed = [table[s][attribute] for s in around]
    if missing(value):
        return NONE in allowed
    if attribute in NUMERIC:
        given, bounds = number(value), [float(v) for v in allowed]
        # Half a unit of the last digit the answer gives, so that rounding is not an error.
        digits = len(m[1]) if (m := re.search(r"\d\.(\d+)", value)) else 0
        slack = min(0.5 * 10 ** -digits, 0.05) if len(around) > 1 else 0.0
        return given is not None and min(bounds) - slack - 1e-9 <= given <= max(bounds) + slack + 1e-9
    return simple(value) in {simple(v) for v in allowed}


# ── questions, sources and answers ───────────────────────────────
def questions():
    out = []
    for path in QUESTIONS:
        for key, q in json.loads(path.read_text(encoding="utf-8")).items():
            text = q["question"] + " " + " ".join(q["reasoning_steps"])
            scores = [int(s) for s in re.findall(r"(?<![\d.])([2-9]\d\d)(?![\d.]*\s*%|\d)", text)]
            parts = [re.sub(r"_(interpolation|Interpolation)$", "", c) for c in q["category"].split("+")]
            out.append({"id": key, "question": q["question"], "scores": list(dict.fromkeys(scores)),
                        "attributes": [CATEGORY[p] for p in parts]})
    return out


def rows_for(q):
    """Listed scores the question needs. A score outside the range brings the end of the table."""
    rows = {s for score in q["scores"] for s in neighbours(score) or [LOW if score < LOW else HIGH]}
    return sorted(rows)


def source_text(table, rows):
    lines = [f"Credit score {s}: " + ", ".join(f"{a} {show(a, table[s][a])}" for a in ATTRIBUTES) + "." for s in rows]
    return SOURCE_RULES + "\n" + "\n".join(lines)


def prompt(table, q, condition):
    rows = rows_for(q)
    if condition == "partial":
        gone = set(random.Random(f"0-{q['id']}").sample(rows, (len(rows) + 1) // 2))
        rows = [r for r in rows if r not in gone]
    return f"{ANSWER_FORMAT}\n\nSource:\n{source_text(table, rows)}\n\nQuestion: {q['question']}"


def read_claims(reply, q):
    """[(score, attribute, value)] from the model's lines. Only asked attributes and scores count."""
    out = {}
    for block in re.findall(r"\{[^{}]*\}", reply):
        try:
            item = json.loads(block)
            score, value = int(float(item["score"])), str(item["value"]).strip()
        except (ValueError, KeyError, TypeError):
            continue
        name = next((a for a, (_, words) in ATTRIBUTES.items()
                     if re.search(words, str(item.get("attribute", "")).lower().replace("_", " "))), None)
        if name in q["attributes"] and score in q["scores"] and value:
            out.setdefault((score, name), value)
    return [(s, a, v) for (s, a), v in out.items()]


def write_answer(table, found):
    """Sentences in a fixed form, and the marked spans of the wrong ones."""
    text, gold = "", []
    for score, attribute, value in found:
        if missing(value):
            if not right_value(table, score, attribute, value):
                continue  # the model declined to answer: no claim
            value = NONE
        elif attribute in UNITS and re.fullmatch(r"[\d. to-]+", value):
            value += UNITS[attribute]
        sentence = f"The {attribute} for credit score {score} is {value.rstrip('.')}."
        start = len(text) + (1 if text else 0)
        text = f"{text} {sentence}".strip()
        if not right_value(table, score, attribute, value):
            gold.append({"start": start, "end": start + len(sentence), "text": sentence,
                         "label_type": "outside the range" if not neighbours(score) else "wrong value"})
    return text, gold


def load_credit(path=None):
    table, by_id = read_table(), {q["id"]: q for q in questions()}
    for row in read_jsonl(path or ANSWERS):
        q = by_id[row["question_id"]]
        answer, gold = write_answer(table, read_claims(row["reply"], q))
        if answer:
            yield {"id": row["id"], "source_id": q["id"], "task": row["condition"], "model": row["model"],
                   "quality": "good", "question": q["question"], "context": source_text(table, rows_for(q)),
                   "prompt": prompt(table, q, row["condition"]), "answer": answer, "gold": gold}


# ── domain rules for KGVS (the symbolic part) ────────────────────
def broken_rule(t):
    """The constraints of the thesis graph. They know the limits, never the values of the table."""
    text = str(t.get("claim") or t.get("quote") or "")
    name = next((a for a, (_, words) in ATTRIBUTES.items()
                 if re.search(words, str(t["predicate"]).lower().replace("_", " "))), None)
    score = re.search(r"\b\d{3}\b", str(t["subject"])) or re.search(r"\bscore (\d{3})\b", text)
    value = str(t.get("object", ""))
    if not name or not score or missing(value) or missing(text) or kgvs.NEGATED.search(text.lower()):
        return None
    score = int(re.search(r"\d{3}", score[0])[0])
    if not LOW <= score <= HIGH:
        return f"Credit score {score} is outside {LOW} to {HIGH}, so it has no {name}."
    if name in RANGES and number(value) is not None and not RANGES[name][0] <= number(value) <= RANGES[name][1]:
        return f"The {name} must be between {RANGES[name][0]} and {RANGES[name][1]} percent."
    if name == "loan term" and re.search(r"\d", value) and simple(value) not in LOAN_TERMS:
        return f"{value} is not an allowed loan term."
    if name == "risk tier" and simple(value).replace("-", " ") in {n for _, n in TIERS} - {tier(score)}:
        return f"Credit score {score} belongs to the tier {tier(score)}."
    return None


def checker(method, llm, sampler, entailment, cache, tag):
    if method.startswith("kgvs"):
        rules = () if method == "kgvs-no-rules" else (broken_rule,)
        return lambda ex: kgvs.run(ex["context"], llm, answer=ex["answer"], rules=rules, cache_dir=cache, cache_tag=tag)
    return make_checker(method, llm, sampler, entailment, cache, tag)


# ── command line ─────────────────────────────────────────────────
def generate(model, limit=None, rpm=None):
    """Ask the model all questions in both conditions. Continues where it stopped."""
    provider, model_id = model_specs()[model]
    llm = make_llm(model, Pace(rpm or RPM[provider]), keys=Keys(api_keys(provider)))
    table = read_table()
    ANSWERS.parent.mkdir(exist_ok=True)
    done = {r["id"] for r in read_jsonl(ANSWERS)} if ANSWERS.exists() else set()
    todo = [(q, c) for q in questions()[:limit] for c in ("full", "partial") if f"{q['id']}-{c}" not in done]
    with open(ANSWERS, "a", encoding="utf-8") as f:
        for q, condition in todo:
            reply = llm(baselines.SAMPLE_PROMPT, prompt(table, q, condition))
            f.write(json.dumps({"id": f"{q['id']}-{condition}", "question_id": q["id"], "condition": condition,
                                "model": f"{provider}:{model_id}", "reply": reply}, ensure_ascii=False) + "\n")
            f.flush()
    print(f"{len(done) + len(todo)} answers in {ANSWERS}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--method", choices=METHODS)
    ap.add_argument("--generate", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, help="only the first questions (for small checks)")
    ap.add_argument("--model", default="gemini")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--rpm", type=float)
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.dry_run:
        table, qs = read_table(), questions()[:args.limit]
        print(f"{len(table)} listed scores, {len(qs)} questions, "
              f"{sum(len(q['scores']) * len(q['attributes']) for q in qs)} asked values")
        print(prompt(table, qs[0], "partial"))
        if ANSWERS.exists():
            rows = list(load_credit())
            print(f"\n{len(rows)} answers with claims {dict(Counter(r['task'] for r in rows))}")
        return
    if args.generate:
        return generate(args.model, args.limit, args.rpm)
    if not args.method:
        ap.error("choose --dry-run, --generate or --method")
    if changed_since_freeze():
        raise SystemExit(f"Not started: changed since the freeze: {', '.join(changed_since_freeze())}.")
    if not ANSWERS.exists():
        raise SystemExit("Run --generate first.")
    wanted = {q["id"] for q in questions()[:args.limit]}
    examples = [e for e in load_credit() if e["source_id"] in wanted]
    llm = sampler = entailment = None
    if args.method == "nli":
        name, model_id = "local", baselines.NLI_MODEL
        entailment, args.workers = baselines.load_nli(), 1
    else:
        name, model_id = args.model, ":".join(model_specs()[args.model])
        provider = model_specs()[name][0]
        pace, keys = Pace(args.rpm or RPM[provider]), Keys(api_keys(provider))
        llm = make_llm(name, pace, keys=keys)
        sampler = make_llm(name, pace, temperature=1, keys=keys)
    config = {"method": args.method, "model": model_id, "split": "test", "data": "credit",
              "prompts": prompt_version("kgvs" if args.method == "kgvs-no-rules" else args.method)}
    out = Path(args.out or HERE / "results" / f"credit_{name}_{args.method}.jsonl")
    process(examples, checker(args.method, llm, sampler, entailment, HERE / "cache", model_id), out, config, args.workers)


if __name__ == "__main__":
    main()
