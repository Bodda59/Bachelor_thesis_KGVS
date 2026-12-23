"""Stage 1: get the answer and extract its triples."""
import json

from pydantic import BaseModel, Field, model_validator

from .config import DEFAULT_ANSWER_MODEL, MODELS, llm_main
from .prompts import answer_prompt, extract_prompt
from .utils import message_text


class VerifiableTriple(BaseModel):
    subject: str
    predicate: str
    object: str
    predicate_definition: str = Field(
        default="",                      # ← empty string if LLM omits it
        description="One sentence defining what this relationship means"
    )

class KnowledgeGraph(BaseModel):
    triples: list[VerifiableTriple]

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


structured_extractor = extract_prompt | llm_main

def extract_triples(state: dict) -> dict:
    # Stage 1: LLM answers the question
    answer_chain = answer_prompt | MODELS[state.get("answer_model", DEFAULT_ANSWER_MODEL)]
    answer = answer_chain.invoke({"user_input": state["user_input"]})
    generated_answer = message_text(answer)
    print(generated_answer)
    state["raw_response"] = generated_answer

    # ── helper: read the triples from the model reply ──
    def parse_reply(generated_answer: str) -> KnowledgeGraph:
        try:
            response = structured_extractor.invoke({"answer": generated_answer})
            content = message_text(response)
            if "```json" in content:
                content = content.split("```json")[1].split("```")[0]
            elif "```" in content:
                content = content.split("```")[1].split("```")[0]
            data = json.loads(content.strip())
            if isinstance(data, list):
                return KnowledgeGraph(triples=data)
            elif isinstance(data, dict) and "triples" in data:
                return KnowledgeGraph(triples=data["triples"])
            elif isinstance(data, dict) and "subject" in data:
                return KnowledgeGraph(triples=[data])
            else:
                return KnowledgeGraph(triples=[])
        except Exception as e:
            # An empty list here would look like an answer without hallucinations.
            raise RuntimeError(f"Triple extraction failed: {e}") from e

    # Stage 2: Extract verifiable triples from the answer
    

    kg = parse_reply(generated_answer)
    verifiable = [t.model_dump() for t in kg.triples ]
    print("\nExtracted triples (JSON):")
    print(json.dumps(verifiable, indent=2))
    state["extracted_triples"] = verifiable
    return state
