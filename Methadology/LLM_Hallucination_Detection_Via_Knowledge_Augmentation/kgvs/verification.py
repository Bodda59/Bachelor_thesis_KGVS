"""Stage 5: symbolic constraint check, then factual verification."""
import json
from typing import Dict, List

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field, model_validator

from .config import llm_main, llm_second
from .evidence import get_constraints
from .prompts import HALLUCINATION_SYSTEM_PROMPT, SYMBOLIC_CHECK_SYSTEM_PROMPT
from .utils import _safe_parse_list, _strip_fences, message_text


# ─────────────────────────────────────────────────────────────────
# COMBINED AGENT — symbolic_verification + detect_hallucinations
#
# Replaces the two separate agents. Every triple is evaluated in
# two passes inside this single function:
#
#   PASS 1 — Symbolic Constraint Check
#     • Pre-filters constraints by predicate (exact match).
#     • Triples that violate a constraint are labelled:
#         label              = "factually_inconsistent"
#         inconsistency_type = "RULE_VIOLATION"
#       and removed from further checking.
#     • Triples with no matching constraint auto-pass to Pass 2.
#
#   PASS 2 — Hallucination / Factual Verification
#     • Compares each surviving triple against Neo4j evidence.
#     • Verdict → label + inconsistency_type mapping:
#         "CORRECT"              → "factually_consistent"
#         "RULE_VIOLATION"       → "factually_inconsistent", "RULE_VIOLATION"
#         "MULTI_RULE_VIOLATION" → "factually_inconsistent", "MULTI_RULE_VIOLATION"
#         "PREDICATE_MISMATCH"   → "factually_inconsistent", "PREDICATE_MISMATCH"
#         "FABRICATED_FACT"      → "factually_inconsistent", "FABRICATED_FACT"
#         "UNVERIFIABLE"         → "unverifiable"
#   
#
# State keys written:
#   state["symbolic_violations"]   — Pass-1 violating triples
#   state["hallucination_report"]  — Pass-2 verdict dicts
#   state["verification_results"]  — unified per-triple label list
#   state["canonicalized_triples"] — triples surviving Pass 1
# ─────────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────────
# PASS 1 — Symbolic helpers
# ─────────────────────────────────────────────────────────────────
class SymbolicViolation(BaseModel):
    triple: Dict[str, str]
    constraint_id: str = ""
    explanation: str = ""

class PassedTriple(BaseModel):
    triple: Dict[str, str]
    explanation: str = ""

class SymbolicCheckResult(BaseModel):
    violations: List[SymbolicViolation]
    passed: List[PassedTriple]

class TripleClassification(BaseModel):
    subject:       str
    predicate:     str
    object:        str
    passed:        bool  = Field(description="True if triple passes all constraints, False if it violates any")
    constraint_id: str   = Field(default="", description="ID of the violated constraint, empty if passed")
    explanation:   str   = Field(default="", description="One sentence explaining the decision")

    @model_validator(mode="before")
    @classmethod
    def coerce_to_string(cls, values):
        for field in ("subject", "predicate", "object", "constraint_id", "explanation"):
            if field in values and not isinstance(values[field], str):
                values[field] = str(values[field])
        return values


class ClassificationResult(BaseModel):
    classifications: List[TripleClassification]


# ─────────────────────────────────────────────────────────────────
# PASS 2 — Hallucination detection prompt
# ─────────────────────────────────────────────────────────────────

# ─────────────────────────────────────────────────────────────────
# PASS 2 — Single hallucination-detection prompt (all lanes)
# ─────────────────────────────────────────────────────────────────


# ─────────────────────────────────────────────────────────────────
# LABEL MAPPING  (verdict → label + inconsistency_type)
# ─────────────────────────────────────────────────────────────────
VERDICT_TO_LABEL = {
    "CORRECT":              ("factually_consistent",   None),
    "RULE_VIOLATION":       ("factually_inconsistent", "RULE_VIOLATION"),
    "PREDICATE_MISMATCH":   ("factually_inconsistent", "PREDICATE_MISMATCH"),
    "FABRICATED_FACT":      ("factually_inconsistent", "FABRICATED_FACT"),
    "UNVERIFIABLE":         ("unverifiable",           None),
}


# ─────────────────────────────────────────────────────────────────
# COMBINED AGENT
# ─────────────────────────────────────────────────────────────────

def combined_verification_agent(state: dict) -> dict:
    """
    Pass 1 — Symbolic constraint check (pre-filters by predicate match).
    Pass 2 — Hallucination / factual detection against Neo4j evidence.

    State keys written:
        symbolic_violations   — Pass-1 violating triples
                                (label="factually_inconsistent",
                                 inconsistency_type="RULE_VIOLATION")
        hallucination_report  — Pass-2 verdict dicts with label+inconsistency_type
        verification_results  — unified per-triple list
        canonicalized_triples — triples surviving Pass 1
    """

    canonicalized = state.get("canonicalized_triples", [])
    if not canonicalized:
        state["symbolic_violations"]  = []
        state["hallucination_report"] = []
        state["verification_results"] = []
        return state

    # ══════════════════════════════════════════════════════════════
    # PASS 1 — SYMBOLIC CONSTRAINT CHECK
    # ══════════════════════════════════════════════════════════════
    print("\n" + "=" * 60)
    print("COMBINED AGENT — PASS 1: Symbolic Constraint Check")
    print("=" * 60)

    constraints = get_constraints()

    triples_with_constraints = []
    auto_passed_triples      = []

    for item in canonicalized:
        triple = item.get("canonical", {})
        pred   = triple.get("predicate", "").strip().lower()
        if not pred:
            auto_passed_triples.append(triple)
            continue
        matching = [c for c in constraints
                    if c.get("predicate", "").strip().lower() == pred]
        if not matching:
            auto_passed_triples.append(triple)
        else:
            triples_with_constraints.append({"triple": triple, "constraints": matching})

    if triples_with_constraints:
        print("\nTriples checked by LLM (Pass 1):\n")
        for idx, entry in enumerate(triples_with_constraints, 1):
            t = entry["triple"]
            print(f"  {idx}. ({t.get('subject','')}, {t.get('predicate','')}, "
                  f"{t.get('object','')}) — {len(entry['constraints'])} constraint(s)")
    if auto_passed_triples:
        print("\nTriples auto-passed (no matching constraints):\n")
        for idx, t in enumerate(auto_passed_triples, 1):
            print(f"  {idx}. ({t.get('subject','')}, {t.get('predicate','')}, {t.get('object','')})")
    print("=" * 60)

    all_symbolic_violations = []
    all_symbolic_passed     = []

    if triples_with_constraints:
        BATCH_SIZE      = 10
        system_msg      = SystemMessage(content=SYMBOLIC_CHECK_SYSTEM_PROMPT)
        symbolic_chain  = llm_main.with_structured_output(
            ClassificationResult, method="json_mode"
        )
        total_batches = (len(triples_with_constraints) + BATCH_SIZE - 1) // BATCH_SIZE

        for batch_num, batch_start in enumerate(
            range(0, len(triples_with_constraints), BATCH_SIZE), 1
        ):
            batch    = triples_with_constraints[batch_start: batch_start + BATCH_SIZE]
            messages = [system_msg,
                        HumanMessage(content=json.dumps({"items": batch}, indent=2))]
            print(f"[Pass 1] Batch {batch_num}/{total_batches} — {len(batch)} triple(s)")
            try:
                result          = symbolic_chain.invoke(messages)
                classifications = result.classifications
            except Exception as e:
                print(f"[Pass 1] Batch {batch_num} failed: {e} — fallback")
                try:
                    response        = llm_second.invoke(messages)
                    raw             = _strip_fences(message_text(response))
                    parsed          = json.loads(raw)
                    items           = parsed.get("classifications", parsed if isinstance(parsed, list) else [])
                    classifications = [TripleClassification(**item) for item in items]
                except Exception as e2:
                    raise RuntimeError(f"Constraint check failed: {e2}") from e2

            # ── Code does the sorting, not the LLM ──
            batch_violations = []
            batch_passed     = []
            for c in classifications:
                triple_dict = {
                    "subject":   c.subject,
                    "predicate": c.predicate,
                    "object":    c.object,
                }
                if not c.passed:
                    batch_violations.append({
                        "triple":        triple_dict,
                        "constraint_id": c.constraint_id,
                        "explanation":   c.explanation,
                    })
                else:
                    batch_passed.append({
                        "triple":      triple_dict,
                        "explanation": c.explanation,
                    })

            print(f"  -> {len(batch_violations)} violation(s), {len(batch_passed)} passed")
            all_symbolic_violations.extend(batch_violations)
            all_symbolic_passed.extend(batch_passed)

    # Remove any passed triple that also appears in violations
    violation_keys = {
        (v.get("triple", {}).get("subject",   ""),
         v.get("triple", {}).get("predicate", ""),
         v.get("triple", {}).get("object",    ""))
        for v in all_symbolic_violations
    }
    all_symbolic_passed = [
        p for p in all_symbolic_passed
        if (p.get("triple", {}).get("subject",   ""),
            p.get("triple", {}).get("predicate", ""),
            p.get("triple", {}).get("object",    "")) not in violation_keys
    ]
    for t in auto_passed_triples:
        all_symbolic_passed.append({
            "triple":      t,
            "explanation": "No matching constraint found (automatically passed).",
        })

    # Label Pass-1 violations as factually_inconsistent
    for v in all_symbolic_violations:
        v["label"]              = "factually_inconsistent"
        v["inconsistency_type"] = "RULE_VIOLATION"

    print(f"\n[Pass 1 Summary] {len(all_symbolic_violations)} violation(s), "
          f"{len(all_symbolic_passed)} passed")

    # Survivors for Pass 2
    passed_keys = {
        (p.get("triple", {}).get("subject",   ""),
         p.get("triple", {}).get("predicate", ""),
         p.get("triple", {}).get("object",    ""))
        for p in all_symbolic_passed
    }
    state["canonicalized_triples"] = [
        item for item in canonicalized
        if (item.get("canonical", {}).get("subject",   ""),
            item.get("canonical", {}).get("predicate", ""),
            item.get("canonical", {}).get("object",    "")) in passed_keys
    ]
    state["symbolic_violations"] = all_symbolic_violations

    # ══════════════════════════════════════════════════════════════
    # PASS 2 — HALLUCINATION / FACTUAL DETECTION
    # ══════════════════════════════════════════════════════════════
    print("\n" + "=" * 60)
    print("COMBINED AGENT — PASS 2: Hallucination / Factual Detection")
    print("=" * 60)

    def flatten_props(props) -> str:
        if not isinstance(props, dict):
            return str(props) if props is not None else ""
        if not props:
            return ""
        if len(props) == 1:
            return str(next(iter(props.values())))
        for lo, hi in [("min", "max"), ("from", "to"), ("start", "end"),
                       ("lower", "upper"), ("low", "high")]:
            if lo in props and hi in props and len(props) == 2:
                return f"{props[lo]}-{props[hi]}"
        return ", ".join(f"{k}: {v}" for k, v in props.items())

    evidence_list = state.get("neo4j_evidence", [])

    # ── Route every surviving triple into a verdict or an LLM item ─
    auto_verdicts = []   # deterministic — no LLM needed
    llm_items     = []   # will be sent in one batched LLM call

    for item in evidence_list:
        ct         = item["canonical_triple"]
        triple_key = (ct.get("subject", ""), ct.get("predicate", ""), ct.get("object", ""))
        if triple_key not in passed_keys:
            continue  # already flagged in Pass 1

        pred_known = item.get("predicate_known", False)
        strategy   = item.get("search_strategy")  # "subject+predicate" | "subject_only" | "object+predicate" | None

        # ── Rule 1: predicate_known=False → UNVERIFIABLE (no LLM) ──
        if not pred_known:
            auto_verdicts.append({
                "triple"             : ct,
                "verdict"            : "UNVERIFIABLE",
                "match_type"         : "NONE",
                "violated_component" : None,
                "confidence"         : 0.0,
                "evidence"           : None,
                "explanation"        : "Predicate is not present in the DB schema; triple cannot be verified.",
            })
            print(f"  [Pass 2] AUTO → UNVERIFIABLE (predicate unknown): "
                  f"({ct.get('subject')}, {ct.get('predicate')}, {ct.get('object')})")
            continue

        # predicate_known=True from here on ─────────────────────────

        # ── Rule 2: strategy="object+predicate" → FABRICATED_FACT (no LLM) ──
        if strategy == "object+predicate":
            auto_verdicts.append({
                "triple"             : ct,
                "verdict"            : "FABRICATED_FACT",
                "match_type"         : "NONE",
                "violated_component" : "SUBJECT",
                "confidence"         : 0.9,
                "evidence"           : None,
                "explanation"        : (
                    "Object+predicate exist in DB but no matching subject found; "
                    "subject is fabricated."
                ),
            })
            print(f"  [Pass 2] AUTO → FABRICATED_FACT (object+predicate, subject absent): "
                  f"({ct.get('subject')}, {ct.get('predicate')}, {ct.get('object')})")
            continue

        # ── LLM lanes: build item with lane tag ────────────────────
        if strategy == "subject+predicate":
            flattened = [
                {
                    "subject"  : flatten_props(c.get("subj_props", {})),
                    "predicate": str(c.get("predicate", "")),
                    "object"   : flatten_props(c.get("obj_props", {})),
                }
                for c in item.get("db_candidates", [])
            ]
            llm_items.append({
                "triple_to_verify": ct,
                "lane"            : "A",
                "db_candidates"   : flattened,
            })

        elif strategy == "subject_only":
            llm_items.append({
                "triple_to_verify": ct,
                "lane"            : "B",
                "db_candidates"   : [],
            })

        else:  # null or any unexpected value
            llm_items.append({
                "triple_to_verify": ct,
                "lane"            : "C",
                "db_candidates"   : [],
            })

    # ── Single batched LLM call ─────────────────────────────────────
    llm_verdicts = []
    if llm_items:
        BATCH_SIZE    = 10
        total_batches = (len(llm_items) + BATCH_SIZE - 1) // BATCH_SIZE
        for i in range(0, len(llm_items), BATCH_SIZE):
            batch     = llm_items[i: i + BATCH_SIZE]
            batch_num = i // BATCH_SIZE + 1
            messages  = [
                SystemMessage(content=HALLUCINATION_SYSTEM_PROMPT),
                HumanMessage(content=json.dumps(batch, indent=2)),
            ]
            response = llm_main.invoke(messages)
            print(f"  [Pass 2] Batch {batch_num}/{total_batches} preview: "
                  f"{repr(message_text(response)[:200])}")
            batch_verdicts = _safe_parse_list(
                _strip_fences(message_text(response)),
                f"combined_agent.pass2.batch{batch_num}",
            )
            if len(batch_verdicts) != len(batch):
                raise RuntimeError(f"Verification returned {len(batch_verdicts)} of {len(batch)} verdicts")
            llm_verdicts.extend(batch_verdicts)

    all_verdicts = auto_verdicts + llm_verdicts

    print(f"\n[Pass 2] Deterministic: {len(auto_verdicts)} | "
          f"LLM (A+B+C): {len(llm_verdicts)} | "
          f"Total: {len(all_verdicts)}")

    # Attach label + inconsistency_type to each verdict
    for v in all_verdicts:
        verdict      = v.get("verdict", "UNVERIFIABLE")
        label, itype = VERDICT_TO_LABEL.get(verdict, ("unverifiable", None))
        v["label"]   = label
        if itype:
            v["inconsistency_type"] = itype

    state["hallucination_report"] = all_verdicts

    # ══════════════════════════════════════════════════════════════
    # UNIFIED VERIFICATION RESULTS
    # ══════════════════════════════════════════════════════════════
    unified = []

    for sv in all_symbolic_violations:
        t = sv.get("triple", {})
        unified.append({
            "subject":            t.get("subject",   ""),
            "predicate":          t.get("predicate", ""),
            "object":             t.get("object",    ""),
            "label":              sv.get("label",              "factually_inconsistent"),
            "inconsistency_type": sv.get("inconsistency_type", "RULE_VIOLATION"),
            "source":             "symbolic_pass1",
            "explanation":        sv.get("explanation", ""),
            "constraint_id":      sv.get("constraint_id", ""),
        })

    for v in all_verdicts:
        raw  = v.get("triple") or v.get("triple_to_verify", {})
        subj = raw.get("subject",   "") if isinstance(raw, dict) else ""
        pred = raw.get("predicate", "") if isinstance(raw, dict) else ""
        obj  = raw.get("object",    "") if isinstance(raw, dict) else ""
        entry = {
            "subject":    subj,
            "predicate":  pred,
            "object":     obj,
            "label":      v.get("label", "unverifiable"),
            "source":     "hallucination_pass2",
            "verdict":    v.get("verdict", "UNVERIFIABLE"),
            "confidence": v.get("confidence", 0.0),
            "explanation":v.get("explanation", ""),
            "evidence":   v.get("evidence", ""),
        }
        if "inconsistency_type" in v:
            entry["inconsistency_type"] = v["inconsistency_type"]
        unified.append(entry)

    state["verification_results"] = unified
    # Print summary
    print("\n" + "=" * 60)
    print("COMBINED AGENT — FINAL SUMMARY")
    print("=" * 60)
    label_counts: dict = {}
    for u in unified:
        k = u["label"] + (": " + u.get("inconsistency_type", "")
                          if u.get("inconsistency_type") else "")
        label_counts[k] = label_counts.get(k, 0) + 1
    for k, cnt in sorted(label_counts.items()):
        print(f"  {k:<55} {cnt}")
    print("=" * 60)

    return state
