"""The original SelfCheckGPT (NLI variant, the one its authors recommend) as a baseline.

    python selfcheck_original.py sample                    extra answers by Gemini, 20 per source
    python selfcheck_original.py sample --data credit      the same for test 3, 5 per question
    ../venv_selfcheck/bin/python selfcheck_original.py score [--data credit]

Scoring is done by the authors' own package (selfcheckgpt 0.1.7, class SelfCheckNLI) and their
model, unchanged. A sentence's score is how strongly the extra answers contradict it, on average.
The package needs an older transformers version than the rest, so it has its own environment.
Sentences are split with spaCy, as the authors do. As for every method, an answer is flagged if one
of its sentences scores above 0.5.
One difference remains: on RAGTruth the extra answers come from Gemini, not from the model that
wrote the answer, because most of those models cannot be asked again. In test 3 it is the same model.
"""
import argparse
import hashlib
import json
from collections import defaultdict

import baselines
from run_ragtruth import HERE, RPM, Keys, Pace, load_ragtruth, make_llm, process, read_jsonl

MODEL = "potsawee/deberta-v3-large-mnli"
VERSION = "1"
SAMPLES = {"ragtruth": 20, "credit": 5}
LIMIT = 22  # sources per task type, as in daily.py


def examples(data):
    if data == "credit":
        from credit import load_credit
        return list(load_credit())
    return list(load_ragtruth(HERE / "data" / "ragtruth", "test", LIMIT))


def group_of(ex, data):
    """Answers with the same prompt share their extra answers."""
    return ex["id"] if data == "credit" else ex["source_id"]


def sample_file(data):
    return HERE / "samples" / f"{data}_gemini.jsonl"


def result_file(data):
    return HERE / "results" / f"{'credit' if data == 'credit' else 'test'}_local_selfcheck-nli.jsonl"


def sample_jobs(data):
    """One job per extra answer, so a run can stop and continue anywhere."""
    prompts = {group_of(ex, data): ex for ex in examples(data)}
    return [{**ex, "id": f"{group}#{k}", "gold": []}
            for group, ex in prompts.items() for k in range(SAMPLES[data])]


def sample(data, model="gemini", rpm=None):
    from llm_models import api_keys, model_specs
    provider, model_id = model_specs()[model]
    llm = make_llm(model, Pace(rpm or RPM[provider]), temperature=1, keys=Keys(api_keys(provider)))
    config = {"method": "extra answers", "model": f"{provider}:{model_id}", "data": data,
              "prompts": hashlib.sha256(baselines.SAMPLE_PROMPT.encode()).hexdigest()[:8]}

    def write(job):
        text = llm(baselines.SAMPLE_PROMPT, job["prompt"])
        if not text.strip():
            raise ValueError("empty answer")
        return {"text": text}
    process(sample_jobs(data), write, sample_file(data), config)


def read_samples(data):
    """{group: [texts]}, only for groups that are complete."""
    found = defaultdict(dict)
    for row in read_jsonl(sample_file(data)) if sample_file(data).exists() else []:
        group, k = row["id"].rsplit("#", 1)
        found[group][int(k)] = row["text"]
    return {g: [t[k] for k in sorted(t)] for g, t in found.items() if len(t) >= SAMPLES[data]}


def as_sentences(texts, ex):
    """Credit answers are JSON lines. They get the same sentence form as the answer that is checked."""
    from credit import questions, read_claims, read_table, write_answer
    table, q = read_table(), next(q for q in questions() if q["id"] == ex["source_id"])
    return [write_answer(table, read_claims(t, q))[0] or "No value is given." for t in texts]


def check(ex, texts, split, predict):
    """split(text) -> [(start, end)], predict(sentences, texts) -> scores of the original package."""
    spans = split(ex["answer"])
    scores = predict([ex["answer"][a:b] for a, b in spans], texts) if spans else []
    units = [(a, b, float(s)) for (a, b), s in zip(spans, scores)]
    return {"units": units, **baselines.decide(units)}


def score(data):
    texts, todo = read_samples(data), examples(data)
    missing = {group_of(ex, data) for ex in todo} - set(texts)
    if missing:
        raise SystemExit(f"Not started: {len(missing)} prompts lack extra answers. Run the sample step first.")
    try:
        import spacy
        import torch
        from selfcheckgpt.modeling_selfcheck import SelfCheckNLI
    except ImportError as e:
        raise SystemExit(f"{e}. Use ../venv_selfcheck/bin/python.")
    nlp = spacy.load("en_core_web_sm")
    checker = SelfCheckNLI(device=torch.device("mps" if torch.backends.mps.is_available() else "cpu"))

    def split(text):
        out = []
        for s in nlp(text).sents:
            body = s.text.strip()
            if body:
                start = s.start_char + s.text.index(body)
                out.append((start, start + len(body)))
        return out

    def one(ex):
        found = texts[group_of(ex, data)]
        return check(ex, as_sentences(found, ex) if data == "credit" else found, split,
                     lambda sentences, passages: checker.predict(sentences=sentences, sampled_passages=passages))
    config = {"method": "selfcheck-nli", "model": MODEL, "split": "test", "data": data,
              "samples": SAMPLES[data], "prompts": VERSION}
    process(todo, one, result_file(data), config, workers=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("step", choices=["sample", "score"])
    ap.add_argument("--data", choices=list(SAMPLES), default="ragtruth")
    ap.add_argument("--rpm", type=float)
    args = ap.parse_args()
    if args.step == "sample":
        sample(args.data, rpm=args.rpm)
    else:
        score(args.data)


if __name__ == "__main__":
    main()
