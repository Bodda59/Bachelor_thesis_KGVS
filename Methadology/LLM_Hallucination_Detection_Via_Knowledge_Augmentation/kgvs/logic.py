"""Stage 3: find contradictions inside the answer."""
import json
from typing import Dict, List, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, model_validator

from .config import llm_second
from .prompts import LOGICAL_INCONSISTENCY_SYSTEM_PROMPT
from .utils import _safe_parse_list, _strip_fences, message_text


# ─────────────────────────────────────────────────────────────────
# Domain rules
# ─────────────────────────────────────────────────────────────────

MONOTONIC_DECREASING = {   # must DECREASE as credit score increases
    "INTEREST_RATE_CHARGED_AS_ANNUAL_BORROWING_COST_PERCENTAGE",
    "DEFAULT_PROBABILITY_RECORDED_AS_HISTORICAL_NONREPAYMENT_RATE",
    "DOWN_PAYMENT_REQUIRED_AS_UPFRONT_BORROWER_CASH_CONTRIBUTION",
}

MONOTONIC_INCREASING = {   # must INCREASE as credit score increases
    "APPROVAL_ODDS_ESTIMATED_AS_LENDER_ACCEPTANCE_LIKELIHOOD",
    "CREDIT_LIMIT_MULTIPLIER_APPLIED_AS_INCOME_BASED_BORROWING_CEILING_FACTOR",
    "MAX_DTI_PERMITTED_AS_MONTHLY_DEBT_BURDEN_CEILING",
}

TIER_ORDER = {
    "deep subprime": 1,
    "subprime":      2,
    "near prime":    3,
    "prime":         4,
    "super prime":   5,
}


# ─────────────────────────────────────────────────────────────────
# Pydantic models
# ─────────────────────────────────────────────────────────────────


class LogicalInconsistency(BaseModel):
    model_config = {"json_schema_extra": {"required": ["type", "severity", "explanation", "triples_involved"]}}
    
    type: Literal[
        "DIRECT_CONFLICT",
        "MONOTONICITY_VIOLATION",
        "TIER_ORDER_VIOLATION",
    ]
    severity: Literal["HIGH", "MEDIUM", "LOW"]
    explanation: str
    triples_involved: List[Dict[str, str]]


class LogicalInconsistencyResult(BaseModel):
    model_config = {"json_schema_extra": {"required": ["inconsistencies"]}}
    
    inconsistencies: List[LogicalInconsistency]

    @model_validator(mode="before")
    @classmethod
    def wrap_if_list(cls, values):
        if isinstance(values, list):
            return {"inconsistencies": values}
        return values


# ─────────────────────────────────────────────────────────────────
# Group builder — organizes triples, LLM does the comparison
# ─────────────────────────────────────────────────────────────────

def _build_groups(canonicalized: list) -> dict:
    """
    Organizes canonicalized triples into three groups for the LLM to compare.
    No violation detection here — the LLM does all comparison and reasoning.
    """
    from collections import defaultdict

    triples = [item.get("canonical", {}) for item in canonicalized]

    ordered_predicates = MONOTONIC_DECREASING | MONOTONIC_INCREASING
    tier_predicate     = "RISK_TIER_CLASSIFIED_AS_BORROWER_DANGER_LEVEL"

    # ── Group 1: same subject + same predicate, different objects ─
    subj_pred_map = defaultdict(list)
    for t in triples:
        key = (
            str(t.get("subject",   "")).strip().lower(),
            str(t.get("predicate", "")).strip().upper(),
        )
        subj_pred_map[key].append(t)

    same_subject_same_predicate = [
        {
            "subject":   ts[0]["subject"],
            "predicate": ts[0]["predicate"],
            "triples":   ts,
        }
        for (_, __), ts in subj_pred_map.items()
        if len(ts) > 1
    ]

    # ── Group 2: same predicate, different score subjects ─────────
    # Includes ordered predicates and tier predicate
    # Annotated with required direction so LLM knows what to check
    pred_map = defaultdict(list)
    for t in triples:
        pred = str(t.get("predicate", "")).strip().upper()
        if pred in ordered_predicates or pred == tier_predicate:
            pred_map[pred].append(t)

    same_predicate_different_scores = []
    for pred, ts in pred_map.items():
        # Only include if there are multiple different score subjects
        subjects = {str(t.get("subject", "")).strip().lower() for t in ts}
        if len(subjects) < 2:
            continue

        if pred in MONOTONIC_DECREASING:
            direction = "DECREASING"
        elif pred in MONOTONIC_INCREASING:
            direction = "INCREASING"
        else:
            direction = "TIER"

        same_predicate_different_scores.append({
            "predicate":          pred,
            "required_direction": direction,
            "triples":            ts,
        })

    return {
        "same_subject_same_predicate":      same_subject_same_predicate,
        "same_predicate_different_scores":  same_predicate_different_scores,
        "all_triples":                      triples,
    }


# ─────────────────────────────────────────────────────────────────
# STEP 3 — detect_logical_inconsistencies
# ─────────────────────────────────────────────────────────────────

def detect_logical_inconsistencies(state: dict) -> dict:
    canonicalized = state.get("canonicalized_triples", [])
    if not canonicalized:
        state["logical_inconsistencies"] = []
        return state

    groups = _build_groups(canonicalized)

    # Skip LLM if no candidates in any group
    if (not groups["same_subject_same_predicate"] and
        not groups["same_predicate_different_scores"]):
        print("[detect_logical_inconsistencies] no candidates — skipping LLM")
        state["logical_inconsistencies"] = []
        return state

    messages = [
        SystemMessage(content=LOGICAL_INCONSISTENCY_SYSTEM_PROMPT),
        HumanMessage(content=json.dumps(groups, indent=2)),
    ]

    inconsistencies = []
    try:
            raw_response = llm_second.invoke(messages)
            raw_text     = _strip_fences(message_text(raw_response))
            raw_list     = _safe_parse_list(raw_text, "detect_logical_inconsistencies")
            for item in raw_list:
                inconsistencies.append({
                    "type":             item.get("type",             "DIRECT_CONFLICT"),
                    "severity":         item.get("severity",         "MEDIUM"),
                    "explanation":      item.get("explanation",      ""),
                    "triples_involved": item.get("triples_involved", []),
                })
            print(f"[detect_logical_inconsistencies] {len(inconsistencies)} inconsistency/ies")
    except Exception as e2:
            raise RuntimeError(f"Logic check failed: {e2}") from e2
        

    for inc in inconsistencies:
        inc["label"] = "logically_inconsistent"
        print(f"  → [{inc['severity']}] {inc['type']}: {inc['explanation']}")

    state["logical_inconsistencies"] = inconsistencies
    return state
