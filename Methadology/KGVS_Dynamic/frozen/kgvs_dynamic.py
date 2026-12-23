"""KGVS with a dynamic context.

Same stages as Detect_Hallucination.ipynb, but nothing is tied to one domain:
every example brings its own context, and a graph is built from that context.

    context  -> build_graph ----------------+
    answer   -> extract -> canonicalize -> logic check -> evidence -> verify

extract ends with a coverage check (details no fact mentions are asked for again).
verify = model verdict, then a second look at flagged facts and at accepted facts whose evidence
code cannot find in the source, then exact value checks in code.

`llm` is any function (system_prompt, user_prompt) -> str.
"""
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

CHUNK_CHARS = 3000
BATCH_SIZE = 10
PASSAGES = 5  # source passages retrieved per fact
RECHECK_PASSAGES = 10  # the same, for the second look at flagged facts
CODE_VERSION = "7"  # change when non-prompt logic changes, so old results are not reused
HALLUCINATED = {"CONTRADICTED", "FABRICATED_FACT", "RULE_VIOLATION"}
VERDICTS = {"CORRECT", "CONTRADICTED", "FABRICATED_FACT", "UNVERIFIABLE"}

GRAPH_PROMPT = """You build a knowledge graph from a source text.
Extract every fact the text states as (subject, predicate, object).
- Use only the text. Never add outside knowledge.
- Predicates are specific and UPPER_SNAKE_CASE. Reuse one predicate for one meaning.
- Use the full name of an entity, not a pronoun. Keep numbers, dates, units and negation.
Return ONLY a JSON array: [{"subject": "...", "predicate": "...", "object": "..."}]"""

EXTRACT_PROMPT = """You split an answer into checkable facts.
You receive numbered sentences. Extract every fact they assert as (subject, predicate, object).
- Include facts that look wrong. Do not correct anything.
- Predicates are specific and UPPER_SNAKE_CASE. Resolve pronouns to the full entity name.
- Keep numbers, dates, units, negation and hedging.
- One fact per triple. Split lists: "no WiFi or parking" gives one triple for WiFi and one
  for parking, each with the negation. Negate only what the sentence negates: "not trendy or
  classy, but casual" gives not trendy, not classy, and casual.
- Skip calculation steps, greetings, statements that the information is not available, and
  remarks about the text itself, such as "the article discusses" or who published it.
- "sentence_id" is the sentence number. "quote" is the shortest exact copy of the words
  in that sentence that state the fact.
Return ONLY a JSON array:
[{"subject": "...", "predicate": "...", "object": "...", "sentence_id": 0, "quote": "..."}]"""

COVERAGE_PROMPT = """You complete a list of facts taken from an answer.
Each item has a "sentence", the "facts" already taken from it and "missing" words that no fact
mentions. Add a fact for every detail the sentence asserts that the facts leave out, such as a
time, number, name, place, reason, scene or list item.
- Do not repeat a fact that is already listed. Do not correct anything.
- One fact per triple, with the full entity name. Keep the negation.
- Each fact must make sense on its own. Put a time or place together with its event:
  "turned 40 yesterday", never only "yesterday".
- Skip greetings, words that add no detail, and remarks about the text itself, including who
  wrote or published it.
- "quote" is the shortest exact copy of the words in the sentence that state the fact.
Return ONLY a JSON array, [] if nothing is missing:
[{"subject": "...", "predicate": "...", "object": "...", "sentence_id": 0, "quote": "..."}]"""

CANONICALIZE_PROMPT = """You align triples with the vocabulary of a knowledge graph.
You receive the graph's "entities" and "predicates", and "triples" with ids.
For each triple:
- subject: the graph entity that is the same thing, otherwise unchanged.
- predicate: the graph predicate with the same meaning, otherwise unchanged.
- Never change the object. Never pick a match only because it is the closest one.
- confidence: HIGH (same wording), MEDIUM (paraphrase), LOW (predicate has no match).
Return ONLY a JSON array with one item per triple:
[{"id": 0, "subject": "...", "predicate": "...", "confidence": "HIGH"}]"""

LOGIC_PROMPT = """You check whether an answer contradicts itself.
Each group holds triples with the same subject and predicate but different objects.
Report a group only if its objects cannot all be true together. Several authors or
several opening days are fine; two different birth dates are not. Objects that add detail to each
other, or that say several things are absent, do not conflict. Use no outside knowledge.
Return ONLY a JSON array with one item per group. Explain first, then decide:
[{"group": 0, "explanation": "one sentence", "conflict": false}]"""

VERIFY_PROMPT = """You check facts against evidence. Use only the evidence, never outside knowledge.
You receive "items" and possibly "text_evidence" (passages of the source, shared by all items).
Each item has a "claim" (a fact taken from an answer), the answer "quote" it came from and
"graph_evidence" (facts from the source graph).
Graph evidence and text evidence are two views of the same source, and both are incomplete.
Support from EITHER ONE is enough. Never reject a fact because only one of them states it, or
because the claim's predicate is worded oddly: judge what the quote says.
Verdicts:
- CORRECT: the evidence states the fact or directly implies it. Paraphrase is fine.
- CONTRADICTED: the evidence gives an incompatible value for the same thing.
- FABRICATED_FACT: the evidence neither supports nor contradicts the fact.
"claim" and "quote" come from the answer being checked. They show what is claimed and are never
evidence. The wording may differ from the evidence: compare meaning.
"not specified" or null in the evidence means unknown: it supports neither yes nor no, so a claim
that the thing exists or does not exist is FABRICATED_FACT. A fair summary of the evidence is CORRECT.
A general remark or conclusion that fits the evidence and adds no specific new claim is also
CORRECT. A new name, number, date, event, cause or feature that the evidence lacks is not.
Numbers, dates and names must agree. A different object is not a contradiction when the
predicate can hold several values.
Return ONLY a JSON array with one item per input:
[{"id": 0, "evidence": "exact words from the evidence, or null", "explanation": "one sentence", "verdict": "CORRECT"}]
Write the explanation first; the verdict must follow from it. If the evidence is null, the verdict
cannot be CORRECT unless the claim is only a general remark."""

RECHECK_PROMPT = """You review facts that a first check rejected. Use only the evidence, never outside knowledge.
The first check saw less evidence and may be wrong or right. Decide again from the start.
Some facts were accepted, but their evidence could not be found in the source: "bad_evidence" is
that text. Do not use it again; quote the real evidence if there is any. "not_in_source"
lists details of the claim that the source never mentions. Such a detail may be written another way
(16:30 for 4:30 PM) or follow from the evidence. If neither is the case, the claim is not CORRECT.
You receive "items" and possibly "text_evidence" (passages of the source, shared by all items).
Each item has a "claim", the answer "sentence" it came from, the "quote" and "graph_evidence".
"claim", "sentence" and "quote" come from the answer being checked. They are never evidence.
Support from either kind of evidence is enough. Judge what the sentence means, not its wording.
Every part of the claim needs support: a place, group or time that the evidence does not name for
this statement is a new detail. "not specified" or null means unknown: it supports neither yes nor no.
- CORRECT: the evidence states or implies it, or it is a fair summary, or a general remark that
  fits the evidence and adds no specific new claim.
- CONTRADICTED: the evidence gives an incompatible value for the same thing.
- FABRICATED_FACT: it adds a specific detail (name, number, date, event, cause, feature, opinion)
  that the evidence does not contain.
Also give the "kind" of the claim:
- general: a broad closing or linking remark that could follow from the topic as a whole, such as
  "his work is still remembered". Nobody could look it up as a separate fact.
- specific: anything that could be looked up, such as a feature, offer, place, time, event,
  definition, reason or reported opinion. When in doubt, specific.
Return ONLY a JSON array with one item per input:
[{"id": 0, "evidence": "exact words from the evidence, or null", "explanation": "one sentence", "kind": "specific", "verdict": "CORRECT"}]
Write the explanation first; the verdict must follow from it. If the evidence is null, the verdict
cannot be CORRECT unless the claim is only a general remark."""

PROOF_PROMPT = """You look for the sentences of a source that prove a claim.
Each item has a "claim" and numbered "sentences" from the source. Use only these sentences, never
outside knowledge. Paraphrase is fine, but every part of the claim must be covered: who, what,
where, when and how much. Sharing a topic or some words is not proof.
Return ONLY a JSON array with one item per input. Explain first, then give the numbers of the
sentences that together prove the claim, or [] if they do not:
[{"id": 0, "explanation": "one sentence", "proof": [2]}]"""

SUSPICION_NOTE = """
Some items have a "suspicion": the doubt of another reviewer. It is only a hint about what to look
at, not evidence, and it may be wrong. Reject the claim only if the evidence itself shows a problem."""

ANSWER_PROMPT = "Answer the question using only the given context."


# ── helpers ──────────────────────────────────────────────────────
def norm(value):
    return re.sub(r"[\s_]+", " ", str(value)).strip().lower()


def parse_array(raw):
    """Read a JSON array of objects from a model reply. Raises ValueError if there is none."""
    start, end = raw.find("["), raw.rfind("]")
    if start == -1 or end < start:
        raise ValueError(f"no JSON array in reply: {raw[:200]!r}")
    return [x for x in json.loads(raw[start:end + 1]) if isinstance(x, dict)]


def ask(llm, system, payload):
    """Call the model and retry once on bad JSON. A second failure is raised, not hidden."""
    user = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    try:
        return parse_array(llm(system, user))
    except ValueError:
        return parse_array(llm(system, user + "\n\nReturn only a valid JSON array."))


def by_id(items, size):
    """Index replies by id, so a dropped or reordered item cannot shift the others."""
    out = {}
    for item in items:
        try:
            i = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if 0 <= i < size:
            out[i] = item
    return out


def sentences(text):
    """(start, end) of every sentence."""
    return [m.span() for m in re.finditer(r"\S[^\n]*?(?:[.!?](?=\s)|(?=\n)|$)", text)]


def chunks(text, size=CHUNK_CHARS):
    out, start, last = [], 0, 0
    for _, end in sentences(text):
        if end - start > size and last > start:
            out.append(text[start:last])
            start = last
        last = end
    out.append(text[start:])
    return [c.strip() for c in out if c.strip()]


def as_text(context):
    return context if isinstance(context, str) else json.dumps(context, ensure_ascii=False, indent=1)


# ── graph ────────────────────────────────────────────────────────
class ContextGraph:
    """The graph of one context, with the notebook's lookup order."""

    def __init__(self, triples):
        self.triples, seen = [], set()
        for t in triples:
            s, p, o = (str(t.get(k) or "").strip() for k in ("subject", "predicate", "object"))
            key = (norm(s), norm(p), norm(o))
            if s and p and o and key not in seen:
                seen.add(key)
                self.triples.append({"subject": s, "predicate": p, "object": o})
        self.entities = list(dict.fromkeys(t["subject"] for t in self.triples))
        self.predicates = list(dict.fromkeys(t["predicate"] for t in self.triples))

    def lookup(self, triple, limit=20):
        s, p, o = (norm(triple[k]) for k in ("subject", "predicate", "object"))
        for strategy, match in (
            ("subject+predicate", lambda t: norm(t["subject"]) == s and norm(t["predicate"]) == p),
            ("subject_only", lambda t: norm(t["subject"]) == s),
            ("object+predicate", lambda t: norm(t["object"]) == o and norm(t["predicate"]) == p),
            ("object_only", lambda t: o in (norm(t["object"]), norm(t["subject"]))),
        ):
            found = [t for t in self.triples if match(t)]
            if found:
                return strategy, found[:limit]
        return None, []


def flatten(value, subject, path=()):
    """Turn structured data into triples without a model. Also returns long text fields."""
    triples, texts = [], []
    if isinstance(value, dict):
        for key, child in value.items():
            t, x = flatten(child, subject, path + (str(key),))
            triples += t
            texts += x
    elif isinstance(value, list):
        for child in value:
            t, x = flatten(child, subject, path)
            triples += t
            texts += x
    else:
        text = "not specified" if value is None else str(value)
        if len(text) > 200:
            texts.append(text)
        else:
            predicate = re.sub(r"\W+", "_", "_".join(path)).upper() or "VALUE"
            triples.append({"subject": subject, "predicate": predicate, "object": text})
    return triples, texts


def build_graph(context, llm, cache_dir=None, cache_tag=""):
    """Build the graph for one context. Cached, because many answers can share a context."""
    text = as_text(context)
    path = None
    if cache_dir:
        key = hashlib.sha256("\0".join([cache_tag, GRAPH_PROMPT, text]).encode()).hexdigest()[:24]
        path = Path(cache_dir) / f"{key}.json"
        if path.exists():
            return ContextGraph(json.loads(path.read_text(encoding="utf-8")))
    if isinstance(context, str):
        triples, texts = [], [context]
    else:
        name = context.get("name") if isinstance(context, dict) else None
        triples, texts = flatten(context, str(name or "record"))
    for t in texts:
        for chunk in chunks(t):
            triples += ask(llm, GRAPH_PROMPT, chunk)
    graph = ContextGraph(triples)
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(graph.triples, ensure_ascii=False), encoding="utf-8")
    return graph


def text_evidence(triple, passages, k=3):
    """The k source passages that share the most words with the triple."""
    words = set(re.findall(r"\w+", norm(" ".join(
        str(triple[f]) for f in ("subject", "predicate", "object", "quote")))))
    scored = [(len(words & set(re.findall(r"\w+", p.lower()))), i) for i, p in enumerate(passages)]
    best = sorted((s for s in scored if s[0]), key=lambda s: (-s[0], s[1]))[:k]
    return [passages[i] for _, i in sorted(best, key=lambda s: s[1])]


# ── stages ───────────────────────────────────────────────────────
def extract(answer, llm):
    spans = sentences(answer)
    if not spans:
        return []
    listing = "\n".join(f"[{i}] {answer[a:b]}" for i, (a, b) in enumerate(spans))
    triples = read_facts(ask(llm, EXTRACT_PROMPT, listing), answer, spans)
    gaps = uncovered(answer, spans, triples)
    if gaps:
        known = {norm(claim(t)) for t in triples}
        triples += [t for t in read_facts(ask(llm, COVERAGE_PROMPT, gaps), answer, spans)
                    if norm(claim(t)) not in known and not only_time(t["object"])]
    return triples


def read_facts(items, answer, spans):
    triples = []
    for item in items:
        t = {k: str(item.get(k) or "").strip() for k in ("subject", "predicate", "object", "quote")}
        if not (t["subject"] and t["predicate"] and t["object"]):
            continue
        if norm(t["subject"]) == norm(t["object"]) or not re.search(r"[^\W\d_]", t["subject"] + t["object"]):
            continue  # a list number ("5 | IS | 5") or an empty statement, not a fact
        try:
            sid = int(item.get("sentence_id"))
        except (TypeError, ValueError):
            sid = -1
        a, b = spans[sid] if 0 <= sid < len(spans) else (0, len(answer))
        at = answer.find(t["quote"], a, b) if t["quote"] else -1
        t["start"], t["end"] = (at, at + len(t["quote"])) if at >= 0 else (a, b)
        t["sentence"] = [a, b]
        triples.append(t)
    return triples


COMMON = set("""about above after again also although among another because been before being below between
both could does doing down during each either else ever every from further have having here however
into itself just more most much must only other others over same should since some such than that their
them then there these they this those through under until very were what when where which while will
with within would your overall based""".split())
TIME_WORDS = set("""today yesterday tomorrow tonight daily weekly monthly yearly annually currently recently
now ago morning evening night noon midnight""".split())


def only_time(text):
    """True for a fragment such as "today", which is not a fact on its own."""
    return set(re.findall(r"[^\W_]+", text.lower())) <= TIME_WORDS


def uncovered(answer, spans, triples):
    """Sentences with details that no extracted fact mentions."""
    gaps = []
    for i, (a, b) in enumerate(spans):
        text = re.sub(r"^[\s*#-]*\d+[.)]\s", "", answer[a:b])
        if "unable to answer based on" in text.lower():
            continue
        mine = [claim(t) for t in triples if t["sentence"] == [a, b]]
        stems = {w[:5] for w in re.findall(r"[^\W_]+", " ".join(mine).lower())}
        missing, strong = [], False
        for n, word in enumerate(re.findall(r"[^\W_]+", text)):
            w = word.lower()
            if w[:5] in stems or w in COMMON:
                continue
            exact = w[0].isdigit() or w in TIME_WORDS or (n > 0 and word[0].isupper() and len(w) > 1)
            if exact or len(w) > 3:
                missing.append(word)
                strong |= exact
        if missing and (strong or len(missing) >= 3):
            gaps.append({"sentence_id": i, "sentence": text, "facts": mine, "missing": missing})
    return gaps


def claim(t):
    """The fact as the answer states it. Matched names find evidence; this is what gets judged,
    so a wrong match cannot change the claim."""
    return f"{t['subject']} | {t['predicate']} | {t['object']}"


def stated(t):
    """The claim as the answer states it, also after matching ("is not", not "is characterized as")."""
    return t.get("claim") or claim(t)


ABOUT_TEXT = re.compile(
    r"^(the |this |an? |provided |given |above )*(article|passage|text|publication|story|summary|document|report)s?"
    r"( \d+)? \| [^|]*\b(discuss|delv|explor|conclud|publish|highlight|emphasi|cover|focus|provid|examin|describ|contain)"
    r"|\| [^|]*\b(publish|written|wrote|write)[^|]*\| (the |this |an? )*(article|publication|story|report)\b"
    r"|\bsteps? (\d+|above|below)\b")


def about_text(t):
    """Remarks about the text itself ("CNN published an article", "follow steps 4 and 5"). They say
    nothing about the subject, so there is nothing to check. "The article states X" is kept."""
    return bool(ABOUT_TEXT.search(norm(claim(t))))


def canonicalize(triples, graph, llm):
    if not graph.triples:
        return [{**t, "claim": claim(t), "confidence": "LOW"} for t in triples]
    entities, predicates = ({norm(x): x for x in xs} for xs in (graph.entities, graph.predicates))
    out = []
    for start in range(0, len(triples), BATCH_SIZE):
        batch = triples[start:start + BATCH_SIZE]
        reply = by_id(ask(llm, CANONICALIZE_PROMPT, {
            "entities": graph.entities,
            "predicates": graph.predicates,
            "triples": [{"id": i, **{k: t[k] for k in ("subject", "predicate", "object")}}
                        for i, t in enumerate(batch)],
        }), len(batch))
        for i, t in enumerate(batch):
            r = reply.get(i, {})
            # Only names that exist in the graph count as a match.
            out.append({**t, "claim": claim(t),
                        "subject": entities.get(norm(r.get("subject")), t["subject"]),
                        "predicate": predicates.get(norm(r.get("predicate")), t["predicate"]),
                        "confidence": r.get("confidence", "LOW")})
    return out


def logic_check(triples, llm):
    groups = defaultdict(list)
    for i, t in enumerate(triples):
        groups[norm(t["subject"]), norm(t["predicate"])].append(i)
    # "not A" and "not B" can always both be true, so groups of only negations are left out.
    groups = [g for g in groups.values() if len({norm(triples[i]["object"]) for i in g}) > 1
              and not all(NEGATED.search(norm(stated(triples[i]))) for i in g)]
    if not groups:
        return []
    reply = ask(llm, LOGIC_PROMPT, [
        {"group": n, "triples": [stated(triples[i]) for i in g]}
        for n, g in enumerate(groups)])
    return [{"type": "DIRECT_CONFLICT", "triples": groups[r["group"]],
             "explanation": r.get("explanation", "")}
            for r in reply if r.get("conflict") is True and isinstance(r.get("group"), int) and 0 <= r["group"] < len(groups)]


def numbers(text):
    return [float(x.replace(",", "")) for x in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w:])", text)]


def clock_times(text):
    """Times as (minutes, exact). exact is False for "9:00" without am/pm, which may be either half."""
    out = []
    for h, m, half in re.findall(r"\b(\d{1,2})(?::(\d{1,2}))?\s*([ap])?\.?(?:m\b)?", text.lower()):
        if m or half:
            hour = int(h) % 12 + (12 if half == "p" else 0) if half else int(h)
            out.append((hour * 60 + int(m or 0), bool(half) or int(h) > 12))
    return out


NEGATED = re.compile(r"\b(no|not|never|without|lacks?|lacking|cannot|unavailable|neither|nor)\b|n't\b|n\u2019t\b")


def value_conflict(r, found):
    """Compare a yes/no value, number or opening hours with the graph, in code.

    Returns a message only for a definite conflict: the fact matched one relation that holds one
    value, and the claim names that relation itself (so the model's own match confidence is not needed). Agreement is left to the model, because the
    claim may say more than the value ("indoor and outdoor seating").
    """
    values = {t["object"] for t in found}
    if r["strategy"] != "subject+predicate" or len(values) != 1:
        return None
    value, said = values.pop(), r["claim"].replace("_", " ").lower() + " " + r["quote"].lower()
    told = f'the source gives {r["predicate"]} = {value}'
    relation = re.sub(r"[\W_]+", "", r["predicate"]).lower()
    shared = [w for w in re.findall(r"[^\W\d_]{4,}", said) if w.rstrip("s") in relation]
    if not shared:
        return None
    if value.lower() in ("true", "false", "yes", "no", "not specified"):
        if re.search(r"\d|\b(but|except|limited|only|if|may|might|unclear|mention\w*|specif\w*)\b", said):
            return None
        if value.lower() == "not specified":
            return told  # unknown, so neither "has it" nor "does not have it" is supported
        claimed, actual = not NEGATED.search(said), value.lower() in ("true", "yes")
        return None if claimed == actual else told
    if re.fullmatch(r"\d+(\.\d+)?", value):
        mine = set(numbers(r["object"]))
        if len(mine) != 1 or re.search(r"\b(about|around|nearly|almost|over|approximately|review\w*)\b", said):
            return None
        return None if mine == {float(value)} else told
    if re.fullmatch(r"\d{1,2}:\d{1,2}-\d{1,2}:\d{1,2}", value) and value != "0:0-0:0":
        mine, theirs = clock_times(r["object"]), clock_times(value)
        if len(mine) != 2:
            return None
        same = all(x == y or (not exact and (x - y) % 720 == 0) for (x, exact), (y, _) in zip(mine, theirs))
        return None if same else told
    return None


def plain(text):
    return " ".join(re.findall(r"[^\W_]+", str(text).replace("\\n", " ").replace("\\u2019", "'").lower()))


class Source:
    """What the verifier may quote: the graph facts and, unless graph-only, the source text."""

    def __init__(self, graph, passages, use_text):
        parts = [f'{t["subject"]} {t["predicate"]} {t["object"]}' for t in graph.triples]
        self.parts = [plain(p) for p in parts + (list(passages) if use_text else [])]
        self.text = f' {" ".join(plain(p) for p in passages) if use_text else ""} {" ".join(self.parts)} '
        self.bags = [set(p.split()) for p in self.parts]
        self.words = set(self.text.split())

    def holds(self, evidence):
        """True if every quoted piece is in the source, word for word or with at most one word in
        ten different inside a single passage or graph fact."""
        if isinstance(evidence, dict):
            evidence = " ".join(map(str, evidence.values()))
        pieces = evidence if isinstance(evidence, list) else re.split(r"\.{3}|\u2026|[;\n]|passage \d+:", str(evidence or ""))
        pieces = [plain(" ".join(map(str, p.values())) if isinstance(p, dict) else p) for p in pieces]
        pieces = [p for p in pieces if p]

        def found(piece):
            words = set(piece.split())
            return f" {piece} " in self.text or any(len(words - bag) <= len(words) // 10 for bag in self.bags)
        return bool(pieces) and all(map(found, pieces))

    def unknown_details(self, r):
        """Numbers, names and time words of the claim that the source never mentions."""
        out, said = [], r["claim"].split(" | ", 2)[-1]
        if clock_times(said):  # 16:30 and 4:30 PM are compared by the value check instead
            said = re.sub(r"\d[\d:]*", " ", said)
        for word in re.findall(r"[^\W_]+", said):
            w = re.sub(r"^(\d+)[a-z]+$", r"\1", word.lower())  # $5m, 40th
            if (w[0].isdigit() or w in TIME_WORDS or (word[0].isupper() and len(w) > 2)) and w not in self.words \
                    and w.rstrip("s") not in self.words:
                out.append(word)
        return out


def second_look(flagged, graph, passages, answer, llm, use_text, source):
    """Check doubtful facts again with more evidence. The first verdict is kept in first_verdict."""
    for start in range(0, len(flagged), BATCH_SIZE):
        batch = flagged[start:start + BATCH_SIZE]
        lines = [f'{t["subject"]} | {t["predicate"]} | {t["object"]}' for t in graph.triples]
        payload = {"items": [{"id": i, "claim": r["claim"], "sentence": answer[slice(*r["sentence"])],
                              "quote": r["quote"], "graph_evidence": text_evidence(r, lines, 15),
                              "not_in_source": source.unknown_details(r),
                              "bad_evidence": r["evidence"] if r["verdict"] == "CORRECT"
                              and not source.holds(r["evidence"]) else None}
                             for i, r in enumerate(batch)]}
        if use_text:
            found = {p for r in batch for p in text_evidence(r, passages, RECHECK_PASSAGES)}
            payload["text_evidence"] = [p for p in passages if p in found]
        prompt = RECHECK_PROMPT
        if any(r.get("suspicion") for r in batch):
            prompt += SUSPICION_NOTE
            for item, r in zip(payload["items"], batch):
                item["suspicion"] = r.get("suspicion")
        reply = by_id(ask(llm, prompt, payload), len(batch))
        for i, r in enumerate(batch):
            v = reply.get(i, {})
            if v.get("verdict") in VERDICTS:
                r.update(first_verdict=r["verdict"], verdict=v["verdict"], evidence=v.get("evidence"),
                         kind=v.get("kind"),
                         explanation=v.get("explanation", ""))


def verify(triples, graph, passages, llm, rules=(), use_text=True, answer=""):
    results, todo = [], []
    for t in triples:
        strategy, found = graph.lookup(t)
        r = {**t, "strategy": strategy, "verdict": "UNVERIFIABLE", "evidence": None, "explanation": ""}
        results.append(r)
        broken = next((msg for msg in (rule(t) for rule in rules) if msg), None)
        if broken:
            r.update(verdict="RULE_VIOLATION", explanation=broken)
            continue
        item = {"claim": t.get("claim") or claim(t),
                "quote": t["quote"], "graph_evidence": found}
        todo.append((r, item))
    for start in range(0, len(todo), BATCH_SIZE):
        batch = todo[start:start + BATCH_SIZE]
        payload = {"items": [{"id": i, **item} for i, (_, item) in enumerate(batch)]}
        if use_text:
            # One shared list: every fact also sees the passages found for its neighbours.
            found = {p for r, _ in batch for p in text_evidence(r, passages, PASSAGES)}
            payload["text_evidence"] = [p for p in passages if p in found]
        reply = by_id(ask(llm, VERIFY_PROMPT, payload), len(batch))
        for i, (r, _) in enumerate(batch):
            v = reply.get(i, {})
            if v.get("verdict") in VERDICTS:
                r.update(verdict=v["verdict"], evidence=v.get("evidence"),
                         explanation=v.get("explanation", ""))
            else:
                r["explanation"] = "The verifier returned no valid verdict."
    source = Source(graph, passages, use_text)
    doubtful = [r for r, _ in todo if r["verdict"] in HALLUCINATED or
                (r["verdict"] == "CORRECT" and (not source.holds(r["evidence"]) or source.unknown_details(r)))]
    second_look(doubtful, graph, passages, answer, llm, use_text, source)
    find_proof([r for r, _ in todo], graph, passages, answer, llm, use_text, source)
    code_checks([r for r, _ in todo], graph, answer, source)
    return results


def is_general(r, source):
    """A broad remark in which nothing could be looked up."""
    return r.get("kind") == "general" and not source.unknown_details(r) and not re.search(r"\d", r["quote"])


def no_proof(r, answer, source):
    """Why an accepted fact has no usable evidence, or None. Paraphrased evidence is let through."""
    if r["verdict"] != "CORRECT" or source.holds(r["evidence"]) or is_general(r, source):
        return None
    said, unknown = plain(r["evidence"] or ""), source.unknown_details(r)
    if said and f" {said} " in f" {plain(answer)} ":
        return "the quoted evidence comes from the answer"
    if unknown:
        return f'the source never mentions {", ".join(unknown)}'
    return None if said else "a specific claim was accepted without any evidence"


def best_sentences(r, lines, k=8):
    """The k source sentences that share the most content words with the claim, in source order."""
    def stems(text):
        return {w[:5] for w in plain(text).split() if len(w) > 2 and w not in COMMON}
    words = stems(claim_words(r))
    scored = sorted(((-len(words & stems(line)), i) for i, line in enumerate(lines)))[:k]
    return [lines[i] for score, i in sorted(scored, key=lambda x: x[1]) if score]


def claim_words(r):
    return stated(r).replace("_", " ") + " " + r["quote"]


def find_proof(rows, graph, passages, answer, llm, use_text, source):
    """Look for real evidence for accepted facts that have none, before code_checks rejects them.

    The model only points at numbered source sentences, so it cannot quote the answer. Details the
    source never mentions cannot be proven and are left to code_checks.
    """
    rows = [r for r in rows if no_proof(r, answer, source) and not source.unknown_details(r)]
    lines = [f'{t["subject"]} | {t["predicate"]} | {t["object"]}' for t in graph.triples]
    if use_text:
        lines = [p[a:b] for p in passages for a, b in sentences(p)] + lines
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start:start + BATCH_SIZE]
        options = [best_sentences(r, lines) for r in batch]
        reply = by_id(ask(llm, PROOF_PROMPT, [
            {"id": i, "claim": stated(r), "sentences": [f"[{n}] {s}" for n, s in enumerate(o)]}
            for i, (r, o) in enumerate(zip(batch, options))]), len(batch))
        for i, (r, o) in enumerate(zip(batch, options)):
            picked = reply.get(i, {}).get("proof")
            picked = [n for n in picked if isinstance(n, int) and 0 <= n < len(o)] if isinstance(picked, list) else []
            r["first_evidence"], r["proof_explanation"] = r["evidence"], reply.get(i, {}).get("explanation", "")
            if picked:
                r["evidence"] = [o[n] for n in picked]


def code_checks(rows, graph, answer, source):
    """The checks no model takes part in. They have the last word."""
    for r in rows:
        r["evidence_found"] = source.holds(r["evidence"])
        if r["verdict"] == "FABRICATED_FACT" and is_general(r, source):
            # Unsupported, but nothing in it could be looked up. A contradiction still counts.
            r.update(model_verdict=r["verdict"], verdict="CORRECT", checked_by="general remark")
            continue
        why = no_proof(r, answer, source)
        if why:
            r.update(model_verdict=r["verdict"], verdict="FABRICATED_FACT", checked_by="evidence check",
                     explanation=f"Evidence check: {why}.")
    for r in rows:
        conflict = value_conflict(r, graph.lookup(r)[1])
        if conflict:
            # The model's verdict is kept, so the effect of this check can be measured afterwards.
            r.setdefault("model_verdict", r["verdict"])
            r.update(verdict="FABRICATED_FACT" if conflict.endswith("not specified") else "CONTRADICTED",
                     checked_by="value check",
                     evidence=conflict, explanation=f"Value check: {conflict}.")


def run(context, llm, answer=None, question="", answer_llm=None, rules=(),
        use_text=True, use_logic=True, cache_dir=None, cache_tag=""):
    """Check one answer against one context.

    answer    : given by the dataset. If None, answer_llm (or llm) writes one.
    rules     : optional domain rules, each a function(triple) -> message or None.
    use_text  : also show the verifier source passages, so a fact that graph building
                missed is not called fabricated. False = graph only (an ablation).
    """
    if answer is None:
        answer = (answer_llm or llm)(ANSWER_PROMPT, f"Context:\n{as_text(context)}\n\nQuestion: {question}")
    graph = build_graph(context, llm, cache_dir, cache_tag)
    found = extract(answer, llm)
    triples = [t for t in found if not about_text(t)]
    if triples:
        triples = canonicalize(triples, graph, llm)
    conflicts = logic_check(triples, llm) if use_logic else []
    results = verify(triples, graph, chunks(as_text(context), 500), llm, rules, use_text, answer)
    return {
        "answer": answer,
        "graph_size": len(graph.triples),
        "skipped": [claim(t) for t in found if about_text(t)],
        "triples": results,
        "logical_inconsistencies": conflicts,
        "hallucinated": bool(conflicts) or any(r["verdict"] in HALLUCINATED for r in results),
        "spans": sorted({(r["start"], r["end"]) for r in results if r["verdict"] in HALLUCINATED}),
    }


def locate(quote, answer):
    """Where a judge's quote is in the answer. Judges sometimes shorten or reword it."""
    at = answer.find(quote)
    if at >= 0:
        return at, at + len(quote)
    pieces = [p.strip() for p in re.split(r"\.{3}|\u2026", quote) if len(p.strip()) > 3]
    hits = [(at, at + len(p)) for p in pieces if (at := answer.find(p)) >= 0]
    if hits:
        return min(h[0] for h in hits), max(h[1] for h in hits)
    words = set(plain(quote).split())
    best = max(sentences(answer), key=lambda s: len(words & set(plain(answer[slice(*s)]).split())), default=None)
    return best if best and words & set(plain(answer[slice(*best)]).split()) else None


def add_judge(result, suspicions, context, llm, use_text=True, cache_dir=None, cache_tag=""):
    """KGVS + judge: check what an LLM judge found suspicious, on top of a finished KGVS result.

    The judge only says where to look. Each suspicion becomes a fact that KGVS checks against the
    graph, the source and the code checks; a suspicion that KGVS cannot confirm has no effect.
    KGVS's own verdicts stay as they are, so the difference to `result` is what the judge added.
    suspicions : [{"quote": "...", "explanation": "..."}]
    """
    answer = result["answer"]
    graph = build_graph(context, llm, cache_dir, cache_tag)
    passages = chunks(as_text(context), 500)
    spans, rows, open_places = sentences(answer), [], []
    for s in suspicions:
        place = locate(str(s.get("quote") or ""), answer) if s.get("quote") else None
        if not place:
            continue
        a, b = place
        why = f'"{s["quote"]}": {s.get("explanation", "")}'
        known = [t for t in result["triples"] if t["start"] < b and t["end"] > a]
        if any(t["verdict"] in HALLUCINATED for t in known):
            continue  # KGVS found it without help
        if known:
            rows += [{**t, "origin": "judge", "suspicion": why} for t in known
                     if not any(t["claim"] == r["claim"] for r in rows)]
        else:
            open_places.append((a, b, why))
    if open_places:
        gaps = [{"sentence_id": i, "sentence": answer[x:y], "facts": [], "missing": re.findall(r"[^\W_]+", answer[max(a, x):min(b, y)])}
                for a, b, _ in open_places for i, (x, y) in enumerate(spans) if x < b and y > a]
        for t in canonicalize(read_facts(ask(llm, COVERAGE_PROMPT, gaps), answer, spans), graph, llm):
            why = next((w for a, b, w in open_places if t["start"] < b and t["end"] > a), None)
            if why:
                rows.append({**t, "strategy": graph.lookup(t)[0], "verdict": "UNVERIFIABLE", "evidence": None,
                             "explanation": "", "origin": "judge", "suspicion": why})
    if rows:
        source = Source(graph, passages, use_text)
        second_look(rows, graph, passages, answer, llm, use_text, source)
        find_proof(rows, graph, passages, answer, llm, use_text, source)
        code_checks(rows, graph, answer, source)
    added = [r for r in rows if r["verdict"] in HALLUCINATED]
    return {**result, "suspicions": suspicions, "judge_facts": rows, "hallucinated_kgvs_alone": result["hallucinated"],
            "hallucinated": result["hallucinated"] or bool(added),
            "spans": sorted({tuple(x) for x in result["spans"]} | {(r["start"], r["end"]) for r in added})}
