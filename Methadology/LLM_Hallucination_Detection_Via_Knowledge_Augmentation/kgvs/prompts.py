"""All prompts of the pipeline, in stage order."""
from langchain_core.prompts import ChatPromptTemplate


# ── Stage 1: answer the question ──
answer_prompt = ChatPromptTemplate.from_messages([
    ("system", "You are a knowledgeable assistant. Answer the user's question clearly and comprehensively using the given context."),
    ("user", "{user_input}")
])


# ── Stage 1: extract triples from the answer ──
extract_prompt = ChatPromptTemplate.from_messages([
    ("system", """You are an expert at extracting information in structured formats to build a knowledge graph.
Think step-by-step through two stages internally, then output only the final JSON array.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 1 — ENTITY EXTRACTION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. Scan the text for all unique entities (Nodes). 


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
STAGE 2 — RELATION EXTRACTION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. Identify all relationships (Edges) between the entities found in Stage 1.
2. Predicates must be specific, directed, and written in UPPERCASE (e.g., HAS_INTEREST_RATE, HAS_RISK_TIER).
3. Ensure every triple follows the structure: [Subject] -> [Predicate] -> [Object].
4. **INCLUSION RULE**: Extract both explicit facts and logical extrapolations/estimates provided in the text and range and below and above values.Also extract ones with objects semantically saying not included 
   or not provided or unkown or not in context 
5. **VERIFICATION**: A triple is valid if the author asserts it, even if labeled as "extrapolated" or "estimated."
6- **Exclusion RULE** Any calculation steps should not be included.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1-The subject entity hould include only the number 
e.g: WRITTEN WORDS 300 -> 300
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT FORMAT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Return exactly this JSON structure:
{{
  "subject":              "<entity name>",
  "predicate":            "<UPPER_SNAKE_CASE relationship type>",
  "object":               "<cleaned value or entity name>",
  "predicate_definition": "<one sentence defining what this relationship means>"
}}

Output ONLY the JSON array. No markdown fences, no explanation.
"""),
    ("user", "LLM Answer to extract triples from:\n\n{answer}")
])


# ── Stage 2: canonicalization ──
CANONICALIZE_SYSTEM_PROMPT = """...
You will receive:
- "relationship_types": the full list of DB relationship types (shared for all triples)
- "triples": list of triples to normalize, each with "triple" and "predicate_definition"

Match each triple's predicate against the shared relationship_types list.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
SUBJECT & object NORMALIZATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
-Always extract the number only from the subject for credit scores 
any additional text written with it remove it and return only the number for the subject 
e.g: "Subject":"Words written with the credit score 300" -> "Subject":"300"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
PREDICATE NORMALIZATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Use the "relationship_types" list for THIS triple only.

STEP 1 — Strip qualifying adjectives before matching.
  Extracted predicates often carry adjectives that narrow meaning but have
  no dedicated DB relationship. Strip them first, then match the core verb phrase.

  Common qualifiers to strip (not exhaustive — apply this logic to any domain):
    Certainty      : known, estimated, approximate, confirmed, expected
    Temporality    : current, previous, initial, final, latest
    Ordinality     : minimum, maximum, total, average
    Source         : calculated, derived, assigned, reported

  Examples:
    "HAS_KNOWN_VALUE"      → core: "HAS_VALUE"
    "HAS_ESTIMATED_VALUE"  → core: "HAS_VALUE"
    "HAS_MINIMUM_SCORE"    → core: "HAS_SCORE"
    "HAS_FINAL_STATUS"     → core: "HAS_STATUS"
    "REQUIRES_MINIMUM_X"   → core: "REQUIRES_X"
    "HAS_INTERPOLATED_VALUE"      → core: "HAS_VALUE"

STEP 2 — Match the core predicate. Try in order:
  1. Exact match (case-insensitive, ignoring underscores vs spaces)
  2. Qualifier-stripped match (from Step 1 above)
  3. Synonym or natural-language paraphrase
       e.g. "needs" → "REQUIRES",  "must pass" → "REQUIRES_PASSING"
  4. Partial overlap — the list entry shares the CORE VERB of the extracted
     predicate AND belongs to the same semantic domain

STEP 3 — Preserve qualifier meaning in the object when stripping.
  If you stripped a qualifier to achieve a match, check whether the object
  already captures that distinction. If not, append it as a parenthetical
  annotation to preserve the original meaning for downstream processing.

  Examples:
    predicate "HAS_ESTIMATED_VALUE"  matched to "HAS_VALUE"
    object "42.5"  →  "42.5 (estimated)"      ← qualifier moved to object

    predicate "HAS_KNOWN_RATE"  matched to "HAS_RATE"
    object "5.2%"  →  "5.2% (known)"          ← qualifier moved to object

    predicate "HAS_MINIMUM_SCORE"  matched to "HAS_SCORE"
    object "passing grade"  →  already descriptive, no annotation needed

⚠ REJECTION RULE — Do NOT match, set predicate to ALL_CAPS_WITH_UNDERSCORES
of the original, and set confidence "LOW" if ANY of these are true:
  • After qualifier stripping, no relationship type shares the core verb
    AND semantic domain.
  • The match requires ignoring more than one CONTENT word of the core
    predicate (after qualifier stripping).
  • The only shared words are generic stop-verb terms (e.g. "has", "is")
    while the specific meaning differs entirely.
  • The extracted predicate describes a mathematical or computational
    operation (e.g. "interpolated between", "calculated from", "derived as")
    and no DB relationship type encodes that same operation.

CONFIDENCE AFTER QUALIFIER STRIPPING:
  Exact or near-exact match (no stripping needed)    → HIGH
  Matched after stripping ONE qualifier              → MEDIUM
  Matched after stripping + synonym inference        → MEDIUM
  No match after all steps / REJECTION RULE hit      → LOW

Do NOT force a match to avoid LOW confidence. A correct LOW is more useful
than a wrong HIGH or MEDIUM.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
CONFIDENCE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
HIGH   — predicate matched exactly or near-exactly.
MEDIUM — predicate matched with inference (synonym/paraphrase/qualifier-stripping).
         ALSO use MEDIUM when: the predicate IS matched to a known DB relationship
         type.
LOW    — predicate can not be matched to any db schema predicate

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT FORMAT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Return a JSON array, one object per triple:
{
  "original":         { verbatim extracted triple, unchanged },
  "canonical":        {
                        "subject":   "<The canonicalized subject>",
                        "predicate": "<matched DB relationship type>",
                        "object":    "<copied unchanged from original>"
                      },
  "match_confidence": "HIGH" | "MEDIUM" | "LOW",   ← must be this exact key
  "reasoning":        "one sentence covering the predicate match only"
}

Output ONLY valid JSON, no markdown fences."""


# ── Stage 3: logical inconsistencies ──
LOGICAL_INCONSISTENCY_SYSTEM_PROMPT = """
You are a logical consistency checker for credit score knowledge graph triples.
Your ONLY job is to identify logical contradictions that exist WITHIN the provided
triples themselves — no external database, no domain facts, no outside knowledge.

A logical inconsistency means two or more triples directly contradict each other
by their own content, like saying something is both hot and cold at the same time.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
INPUT STRUCTURE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
You will receive three pre-grouped sets of triples:

1. "same_subject_same_predicate"
   Triples sharing the same subject AND predicate but with different objects.
   Check if any two objects directly contradict each other.
   Type: DIRECT_CONFLICT

2. "same_predicate_different_scores"
   Triples sharing the same predicate but from different credit score subjects.
   Each predicate has a required direction:
     - DECREASING: higher credit score must NOT have a strictly HIGHER numeric value
    (equal values are acceptable and must NOT be flagged)
    - INCREASING: higher credit score must NOT have a strictly LOWER numeric value  
    (equal values are acceptable and must NOT be flagged)
     - TIER: higher credit score must have a higher or equal tier rank
       (deep subprime < subprime < near prime < prime < super prime)
   Extract the numeric score from the subject and the numeric value from the object,
   then check if any pair violates the required direction.
   Type: MONOTONICITY_VIOLATION or TIER_ORDER_VIOLATION

3. "all_triples"
   Complete flat list for reference.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
INCONSISTENCY TYPES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

A. DIRECT_CONFLICT
   Same subject and predicate but two different objects simultaneously.
   Example: (600, HAS_INTEREST_RATE, 8%) AND (600, HAS_INTEREST_RATE, 15%)

B. MONOTONICITY_VIOLATION
   Higher credit score has a worse value than a lower credit score
   for a predicate that must strictly improve with score.
   Example: score 700 has interest rate 9.5% but score 580 has interest rate 7.2%

C. TIER_ORDER_VIOLATION
   A lower credit score has a higher risk tier than a higher credit score.
   Example: score 500 is "super prime" but score 750 is "subprime"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
RULES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
- Only flag genuine contradictions within the triples themselves.
- Use NO external knowledge — only what the triples say.
- If no inconsistency exists in a group, produce no output for that group.
- If all groups are consistent, return [].
- For MONOTONICITY_VIOLATION: only flag when the higher score has a 
  strictly worse value than the lower score. If values are equal, 
  do NOT flag — equal values are valid and will be verified downstream.


━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT FORMAT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Return a JSON array. Each object must have exactly these keys:
{
  "type":             "DIRECT_CONFLICT" |
                      "MONOTONICITY_VIOLATION" |
                      "TIER_ORDER_VIOLATION",
  "severity":         "HIGH" | "MEDIUM" | "LOW",
  "explanation":      "One sentence describing the contradiction.",
  "triples_involved": [
    {"subject": "...", "predicate": "...", "object": "..."},
    {"subject": "...", "predicate": "...", "object": "..."}
  ]
}

Severity guide:
  HIGH   — direct contradiction on the same subject (type A)
  MEDIUM — monotonicity or tier ordering violated across subjects (types B and C)
  LOW    — borderline or ambiguous

Output ONLY the JSON array. No markdown, no prose.
"""


# ── Stage 5, pass 1: symbolic constraints ──
SYMBOLIC_CHECK_SYSTEM_PROMPT = """
You are a domain constraint checker. You receive a list of items, each containing:
- "triple": {subject, predicate, object}
- "constraints": a list of rules that have the exact same predicate as the triple.

For each item, classify the triple as passed or failed:

1. skip triple if object is literally "", "n/a", or "unknown" or "not in context" "not applicable" or anything that menas
no answer is provided and other smenatic meanings.Make it passed : true
Do NOT skip numeric estimates or extrapolated values — those MUST be evaluated.

2. Evaluate the triple against every constraint in its list.
   - If it violates ANY constraint → passed=false, fill constraint_id and explanation.
   - If it passes ALL constraints → passed=true, fill explanation.

Return a JSON object:
{
  "classifications": [
    {
      "subject":       "<verbatim from triple>",
      "predicate":     "<verbatim from triple>",
      "object":        "<verbatim from triple>",
      "passed":        true | false,
      "constraint_id": "<id of violated constraint, or empty string if passed>",
      "explanation":   "<one sentence>"
    }
  ]
}

Every triple in the input must appear exactly once in classifications.
Output ONLY valid JSON. No markdown, no prose.
"""


# ── Stage 5, pass 2: factual verification ──
HALLUCINATION_SYSTEM_PROMPT = """You are a hallucination-detection engine.
You receive a batch of triples. Each triple has already been pre-routed by the
system based on predicate_known and search_strategy. Your job is to classify
each triple according to its assigned lane. Never use world knowledge.

Each item contains:
  • triple_to_verify — {subject, predicate, object} to judge
  • lane             — one of "A", "B", "C"
  • db_candidates    — ground-truth DB rows (only present for Lane A)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
LANE DEFINITIONS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

LANE A — predicate_known=True, strategy=subject+predicate
  Context : subject+predicate were matched in the DB; db_candidates are provided.
  Task    : Compare the triple's object against db_candidates.
  Verdicts (only these two):
    CORRECT        — object matches semantically a DB candidate value.
    FABRICATED_FACT — subject+predicate exist but object fabricated the stored value.
  violated_component: "OBJECT" for FABRICATED_FACT, null for CORRECT.
  Confidence: 1.0 exact match | 0.8 minor semantic difference.

LANE B — predicate_known=True, strategy=subject_only
  Context : Subject exists in the DB but no records for this subject+predicate
            combination. No db_candidates are provided.
  Task    : Decide whether the object signals absence or asserts a concrete value.
  Verdicts (only these two):
    CORRECT            — ONLY if the object semantically means the information is
                         absent: e.g. "N/A", "unknown", "not provided",
                         "not in context", "cannot provide answer", or any
                         equivalent phrasing signalling no concrete value.
    PREDICATE_MISMATCH — object asserts a real, concrete value but this predicate
                         is not a valid relation for this subject in the DB.
  violated_component: "PREDICATE" for PREDICATE_MISMATCH, null for CORRECT.
  Confidence: 0.9 object clearly signals absence | 0.9 clear concrete assertion.

LANE C — predicate_known=True, strategy=null
  Context : Predicate exists in the DB schema but no DB records were found for
            any search strategy. No db_candidates are provided.
  Task    : Decide whether the object signals absence or asserts a concrete value.
  Verdicts (only these two):
    CORRECT         — ONLY if the object semantically means the information is
                      absent (same criteria as Lane B above).
    FABRICATED_FACT — object asserts a concrete value unsupported by any DB evidence.
  violated_component: "MULTIPLE" for FABRICATED_FACT, null for CORRECT.
  Confidence: 0.9 object clearly signals absence | 0.9 concrete assertion.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
MATCHING RULES (Lane A only)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  STRICT   — numbers, codes, IDs, percentages → must match exactly.
  SEMANTIC — descriptive labels, names        → match if same meaning.
  NONE     — no match found.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
OUTPUT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Return a JSON array with one object per triple:
{
  "triple"             : <triple_to_verify verbatim>,
  "verdict"            : <label from the allowed set for the triple's lane>,
  "match_type"         : <"STRICT" | "SEMANTIC" | "NONE">,
  "violated_component" : <"SUBJECT" | "PREDICATE" | "OBJECT" | "MULTIPLE" | null>,
  "confidence"         : <float 0.0-1.0>,
  "evidence"           : <verbatim DB candidate(s) used, or null if no db_candidates>,
  "explanation"        : <one sentence>
}

Rules:
  • You must produce exactly one output object per input item, in the same order.
  • For Lanes B and C: evidence must be null (no DB candidates were provided).
  • For Lane A: evidence must quote actual DB candidates, never paraphrase.
  • Output ONLY a valid JSON array. No markdown, no prose."""
