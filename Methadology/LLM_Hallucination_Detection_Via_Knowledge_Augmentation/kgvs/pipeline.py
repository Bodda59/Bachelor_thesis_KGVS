"""Run all stages in order."""
import json

from .canonicalization import canonicalize_triples
from .config import CONTEXT_FILE, DEFAULT_ANSWER_MODEL, MODELS, PROJECT_DIR
from .evidence import fetch_neo4j_evidence
from .extraction import extract_triples
from .logic import detect_logical_inconsistencies
from .report import generate_report_pdf
from .verification import combined_verification_agent

ANSWER_FORMAT = 'Return your answers in this structured format for every asked value:\n{"Subject":"<credit score>","Predicate":"<attribute>","Object":"<your answer>"}\n\n'


def load_question(key: str) -> str:
    """One of the 100 thesis questions with its steps. key: "Q1" to "Q100"."""
    folder = PROJECT_DIR.parent / "Evaluation"
    for name in ("Questions_Dataset_First.json", "Questios_Dataset_Second.json"):
        item = json.loads((folder / name).read_text(encoding="utf-8")).get(key)
        if item:
            fields = {"question": item["question"], "reasoning_steps": item["reasoning_steps"]}
            return json.dumps(fields, indent=4, ensure_ascii=False)[2:-2] + "\n"
    raise KeyError(key)


def build_user_input(question: str) -> str:
    """The full prompt: credit score context, question, answer format."""
    return CONTEXT_FILE.read_text(encoding="utf-8") + question + ANSWER_FORMAT


def new_state(question: str, answer_model: str = DEFAULT_ANSWER_MODEL) -> dict:
    """An empty state for one question. answer_model: a name in config.MODELS, e.g. "gemini"."""
    if answer_model not in MODELS:
        raise ValueError(f"Unknown model {answer_model!r}. LLM_MODELS has: {', '.join(MODELS)}")
    return {
        "user_input":                   build_user_input(question),
        "answer_model":                 answer_model,
        "raw_response":                 "",
        "extracted_triples":            [],
        "canonicalized_triples":        [],
        "canonicalized_triples_Before": [],
        "neo4j_evidence":               [],
        "symbolic_violations":          [],
        "hallucination_report":         "",
        "logical_inconsistencies":      [],
    }


def run_pipeline(initial_state: dict) -> dict:
    state = dict(initial_state)

    pipeline_steps = [
        extract_triples,                  
        canonicalize_triples,
        detect_logical_inconsistencies,
        fetch_neo4j_evidence,
        combined_verification_agent,
        generate_report_pdf,
    ]

    for step_fn in pipeline_steps:
        print(f"\n{'='*60}")
        print(f"  Running step: {step_fn.__name__}")
        print(f"{'='*60}")
        state = step_fn(state)

    return state
