"""Settings, database connection and models. Everything secret comes from Methadology/.env."""
import os
import sys
from pathlib import Path

from neo4j import GraphDatabase

PROJECT_DIR = Path(__file__).resolve().parent.parent
REPORTS_DIR = PROJECT_DIR / "reports"
CONTEXT_FILE = PROJECT_DIR / "data" / "credit_score_context.txt"

sys.path.append(str(PROJECT_DIR.parent))  # for llm_models.py, shared with KGVS_Dynamic
from llm_models import make_model, message_text, model_specs  # noqa: E402,F401

# ── Models: only those in LLM_MODELS, in that order ──
MODELS = {name: make_model(*spec) for name, spec in model_specs().items()}
_names = list(MODELS)

# First model: extraction, canonicalization, constraint check, verification.
llm_main = MODELS[_names[0]]
# Second model: logic check, fallback for the constraint check, and default answering model,
# so that by default a model does not judge its own answer.
llm_second = MODELS[_names[1 % len(_names)]]
DEFAULT_ANSWER_MODEL = _names[1 % len(_names)]

# ── Neo4j (connects on first use) ──
if not os.getenv("NEO4J_PASSWORD"):
    raise ValueError("NEO4J_PASSWORD is missing in Methadology/.env")
driver = GraphDatabase.driver(
    os.getenv("NEO4J_URI", "neo4j://127.0.0.1:7687"),
    auth=(os.getenv("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"]),
)
