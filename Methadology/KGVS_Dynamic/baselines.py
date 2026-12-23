"""The three baselines. Each checks one answer and returns the same fields as KGVS.

judge     : one prompt with the source and the answer (LLM-as-a-judge)
selfcheck : SelfCheckGPT. Compares the answer with extra sampled answers, never with the source
nli       : RAG + NLI. Retrieves source passages per sentence and tests entailment

selfcheck and nli give every sentence a score from 0 (supported) to 1 (not supported) in
"units". A sentence above the threshold is flagged; score.py can tune the threshold.
"""
import hashlib
import json
import re
from pathlib import Path

from kgvs_dynamic import as_text, ask, chunks, sentences, text_evidence

THRESHOLD = 0.5
SAMPLES = 3
NLI_MODEL = "MoritzLaurer/DeBERTa-v3-base-mnli-fever-anli"

JUDGE_PROMPT = """You check whether an answer is faithful to a source.
Find every part of the answer that contradicts the source or that the source does not support.
Use only the source, never outside knowledge.
"quote" is the shortest exact copy of the wrong words in the answer.
Return ONLY a JSON array, [] if the whole answer is supported:
[{"quote": "...", "explanation": "one sentence"}]"""

SELFCHECK_PROMPT = """You receive numbered sentences and several reference texts.
For every sentence and every reference, decide whether the reference supports the sentence.
Judge each reference on its own. Use no outside knowledge.
Return ONLY a JSON array with one item per sentence, and one true or false per reference, in order:
[{"id": 0, "supported": [true, false, true]}]"""

SPLIT_VERSION = "2"  # change when claims() changes, so old results are not reused

SAMPLE_PROMPT = "Follow the user's instructions."


def claims(text):
    """Sentences that state something, as (start, end).

    A list number ("6.") belongs to the sentence after it. Openers such as "Sure!" and
    RAGTruth's fixed reply "Unable to answer based on given passages" state no fact; KGVS
    skips them too.
    """
    out, start = [], None
    for a, b in sentences(text):
        start = a if start is None else start
        if re.fullmatch(r"[\s\d.)(*#-]*", text[start:b]):
            continue
        body = text[start:b].lower()
        if len(re.findall(r"[a-z]+", body)) > 1 and "unable to answer based on" not in body:
            out.append((start, b))
        start = None
    return out


def decide(units, threshold=THRESHOLD):
    """Turn sentence scores into the shared result fields."""
    spans = [(a, b) for a, b, score in units if score > threshold]
    return {"hallucinated": bool(spans), "spans": spans}


def judge(ex, llm):
    found = ask(llm, JUDGE_PROMPT, {"source": ex["context"], "question": ex["question"], "answer": ex["answer"]})
    quotes = [str(f["quote"]) for f in found if f.get("quote")]
    spans = {(at, at + len(q)) for q in quotes if (at := ex["answer"].find(q)) >= 0}
    return {"hallucinated": bool(quotes), "spans": sorted(spans), "quotes": found}


def sample_answers(ex, sampler, cache_dir=None, cache_tag=""):
    """Extra answers to the original task. Cached: all answers to one source share them."""
    path = None
    if cache_dir:
        key = hashlib.sha256("\0".join([cache_tag, str(SAMPLES), ex["prompt"]]).encode()).hexdigest()[:24]
        path = Path(cache_dir) / f"samples_{key}.json"
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    samples = [sampler(SAMPLE_PROMPT, ex["prompt"]) for _ in range(SAMPLES)]
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(samples, ensure_ascii=False), encoding="utf-8")
    return samples


def selfcheck(ex, llm, samples):
    spans = claims(ex["answer"])
    if not spans:
        return {"units": [], **decide([])}
    reply = ask(llm, SELFCHECK_PROMPT, {
        "sentences": [{"id": i, "text": ex["answer"][a:b]} for i, (a, b) in enumerate(spans)],
        "references": samples})
    votes = {r.get("id"): r.get("supported") for r in reply}
    units = []
    for i, (a, b) in enumerate(spans):
        v = votes.get(i)
        if not isinstance(v, list) or len(v) != len(samples) or not all(isinstance(x, bool) for x in v):
            raise ValueError(f"no valid votes for sentence {i}")
        units.append((a, b, 1 - sum(v) / len(v)))
    return {"units": units, **decide(units)}


def load_nli():
    """Return entailment(pairs) -> probabilities. The model runs on this computer."""
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(NLI_MODEL)
    device = "mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu"
    model = AutoModelForSequenceClassification.from_pretrained(NLI_MODEL).float().eval().to(device)
    column = next(i for i, name in model.config.id2label.items() if name.lower() == "entailment")

    def entailment(pairs):
        batch = tok([p for p, _ in pairs], [h for _, h in pairs], truncation="only_first",
                    max_length=512, padding=True, return_tensors="pt").to(device)
        with torch.no_grad():
            return model(**batch).logits.softmax(-1)[:, int(column)].tolist()
    return entailment


def nli(ex, entailment, k=3):
    passages = chunks(as_text(ex["context"]), 500)
    units = []
    for a, b in claims(ex["answer"]):
        text = ex["answer"][a:b]
        found = text_evidence({"subject": text, "predicate": "", "object": "", "quote": ""}, passages, k)
        # Each passage alone, and all together for sentences that combine facts.
        premises = found + ([" ".join(found)] if len(found) > 1 else [])
        best = max(entailment([(p, text) for p in premises])) if premises else 0.0
        units.append((a, b, 1 - best))
    return {"units": units, **decide(units)}
