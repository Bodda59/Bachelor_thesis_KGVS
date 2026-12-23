"""Stage 2: map predicates to the relationship types of the graph."""
import json
from typing import List, Literal, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.output_parsers.pydantic import PydanticOutputParser
from pydantic import BaseModel, Field, model_validator

from .config import driver, llm_main
from .prompts import CANONICALIZE_SYSTEM_PROMPT
from .utils import _safe_parse_list, _strip_fences, message_text


# STEP 3 — canonicalize_triples
# ─────────────────────────────────────────────────────────────────


# Global cache for relationship types (fetch once)
_global_rel_types = None

def _get_global_relationship_types():
    global _global_rel_types
    if _global_rel_types is None:
        with driver.session() as session:
            result = session.run("MATCH ()-[r]->() RETURN DISTINCT type(r) AS rel_type")
            _global_rel_types = [r["rel_type"] for r in result]
    return _global_rel_types


class CanonicalizedTriple(BaseModel):
    subject: str = Field(description="Subject entity name, passed through unchanged")
    predicate: str = Field(description="Original predicate from extraction")
    object: str = Field(description="Object value, passed through unchanged")
    canonicalized_predicate: str = Field(
        default="",                      # ← default: empty if LLM omits it
        description="Matched database relationship type (or original if no match)"
    )
    match_confidence: Literal["HIGH", "MEDIUM", "LOW"] = Field(
        default="LOW",                   # ← default: LOW if LLM omits it
        description="Confidence level: HIGH, MEDIUM, or LOW"
    )
    matched_node_info: Optional[str] = Field(
        None, description="Brief description of matched node (optional)"
    )

    @model_validator(mode="before")
    @classmethod
    def fill_missing_canonicalized(cls, values):
        """
        If LLM returns the output format with 'canonical.predicate' instead of
        'canonicalized_predicate', remap it. Also fill defaults from original fields.
        """
        # Handle case where LLM returns nested canonical dict instead of flat fields
        if "canonical" in values and isinstance(values["canonical"], dict):
            canon = values["canonical"]
            if not values.get("canonicalized_predicate"):
                values["canonicalized_predicate"] = canon.get("predicate", "")
            if not values.get("subject"):
                values["subject"] = canon.get("subject", values.get("subject", ""))
            if not values.get("object"):
                values["object"] = canon.get("object", values.get("object", ""))

        # Fallback: if canonicalized_predicate still empty, copy from predicate
        if not values.get("canonicalized_predicate"):
            values["canonicalized_predicate"] = values.get("predicate", "")

        return values


class CanonicalizedOutput(BaseModel):
    triples: List[CanonicalizedTriple]

    @model_validator(mode="before")
    @classmethod
    def parse_triples_if_string(cls, values):
        triples = values.get("triples")
        if isinstance(triples, str):
            try:
                parsed = json.loads(triples)
                values["triples"] = parsed if isinstance(parsed, list) else []
            except (json.JSONDecodeError, ValueError):
                values["triples"] = []
        return values

# Instantiate the parser once (outside the function)
parser = PydanticOutputParser(pydantic_object=CanonicalizedOutput)

# ── correct schema ──

# Plain reply, parsed below: the prompt asks for a JSON array, and gpt-oss on Groq
# rejects with_structured_output for it.
canonicalize_chain = llm_main

def canonicalize_triples(state: dict) -> dict:
    extracted = state.get("extracted_triples", [])
    if not extracted:
        state["canonicalized_triples"] = []
        return state

    global_rel_types = _get_global_relationship_types()

    human_payload = {
        "relationship_types": global_rel_types,
        "triples": [
            {
                "subject":              triple.get("subject",              ""),
                "predicate":            triple.get("predicate",            ""),
                "object":               triple.get("object",               ""),
                "predicate_definition": triple.get("predicate_definition", ""),
            }
            for triple in extracted
        ],
    }

    messages = [
        SystemMessage(content=CANONICALIZE_SYSTEM_PROMPT),
        HumanMessage(content=json.dumps(human_payload, separators=(',', ':'))),
    ]

    canonicalized = []
    try:
        response = canonicalize_chain.invoke(messages)

        # ── structured output: Pydantic object (has .triples) ──
        if hasattr(response, "triples"):
            for t, triple in zip(response.triples, extracted):
                canonicalized.append({
                    "original": {
                        "subject":   triple.get("subject",   ""),
                        "predicate": triple.get("predicate", ""),
                        "object":    triple.get("object",    ""),
                    },
                    "canonical": {
                        "subject":   t.subject,
                        "predicate": t.canonicalized_predicate or t.predicate,
                        "object":    t.object,
                    },
                    "match_confidence": t.match_confidence,
                })
            print(f"[canonicalize_triples] parsed {len(canonicalized)} triples")

        # ── plain reply: AIMessage (has .content) ──
        elif hasattr(response, "content"):
            raw_text = _strip_fences(message_text(response))
            raw_list = _safe_parse_list(raw_text, "canonicalize_triples")

            for item, triple in zip(raw_list, extracted):
                if not isinstance(item, dict):
                    continue
                original = item.get("original", {})
                canonical = item.get("canonical", {})

                if isinstance(original, dict) and original:
                    canonicalized.append({
                        "original": {
                            "subject":   original.get("subject",   triple.get("subject",   "")),
                            "predicate": original.get("predicate", triple.get("predicate", "")),
                            "object":    original.get("object",    triple.get("object",    "")),
                        },
                        "canonical": {
                            "subject":   canonical.get("subject",   triple.get("subject",   "")),
                            "predicate": canonical.get("predicate", triple.get("predicate", "")),
                            "object":    canonical.get("object",    triple.get("object",    "")),
                        },
                        "match_confidence": item.get("match_confidence", "LOW"),
                    })
                else:
                    canonicalized.append({
                        "original": {
                            "subject":   triple.get("subject",   ""),
                            "predicate": triple.get("predicate", ""),
                            "object":    triple.get("object",    ""),
                        },
                        "canonical": {
                            "subject":   triple.get("subject",   ""),
                            "predicate": item.get("canonicalized_predicate", triple.get("predicate", "")),
                            "object":    triple.get("object",    ""),
                        },
                        "match_confidence": item.get("match_confidence", "LOW"),
                    })
            print(f"[canonicalize_triples] raw model parsed {len(canonicalized)} triples")

        else:
            print(f"[canonicalize_triples] unexpected response type: {type(response)}")

    except Exception as e:
        raise RuntimeError(f"Canonicalization failed: {e}") from e

    if len(canonicalized) != len(extracted):
        raise RuntimeError(f"Canonicalization returned {len(canonicalized)} of {len(extracted)} triples")

    
    state["canonicalized_triples"]        = canonicalized
    state["canonicalized_triples_Before"] = canonicalized
    print(f"[canonicalize_triples] canonicalized {len(canonicalized)} triples")
    return state
