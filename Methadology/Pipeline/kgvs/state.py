"""The dictionary passed from stage to stage."""
from typing import Any, Dict, List, TypedDict


# ─────────────────────────────────────────────────────────────────
# STATE  (plain dict — replaces LangGraph TypedDict/StateGraph)
# ─────────────────────────────────────────────────────────────────
# We keep the TypedDict as a documentation aid; it is NOT used by
# any framework — just passed as a regular dict between steps.
class PipelineState(TypedDict):
    user_input:             str
    raw_response:           str
    extracted_triples:      List[Dict[str, str]]     
    canonicalized_triples:  List[Dict[str, Any]]
    canonicalized_triples_Before:  List[Dict[str, Any]] 
    symbolic_violations:    List[Dict[str, Any]]
    neo4j_evidence:         List[Dict[str, Any]]
    hallucination_report:   Any
    logical_inconsistencies:List[Dict[str, Any]]
