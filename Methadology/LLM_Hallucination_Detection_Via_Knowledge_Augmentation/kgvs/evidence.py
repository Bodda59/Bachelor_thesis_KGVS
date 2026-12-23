"""Stage 4: fetch evidence and constraints from Neo4j."""
from .canonicalization import _get_global_relationship_types
from .config import driver


# ─────────────────────────────────────────────────────────────────
# STEP 4 — fetch_neo4j_evidence
# ─────────────────────────────────────────────────────────────────
_global_constraints = None


def get_constraints() -> list:
    """Load the domain constraints from Neo4j once and keep them."""
    global _global_constraints
    if _global_constraints is None:
        with driver.session() as session:
            result = session.run("""
                MATCH (c:Constraint)
                RETURN properties(c) AS constraint
            """)
            _global_constraints = [record["constraint"] for record in result]
        print(f"[fetch_domain_constraints] loaded {len(_global_constraints)} constraints")
    return _global_constraints


def fetch_neo4j_evidence(state: dict) -> dict:
    """
    Retrieve ground-truth DB candidates for every canonical triple.
    """
    canonicalized = state.get("canonicalized_triples", [])
    evidence_list = []

    with driver.session() as session:
        for item in canonicalized:

            # LOW-confidence triples skipped — no DB lookup needed
            # LOW-confidence triples: no DB lookup, but still passed to
        # hallucination detection with predicate_known flag so they
        # can be classified as FABRICATED_FACT or UNVERIFIABLE.
            if item.get("match_confidence") == "LOW":
                canonical_pred = item.get("canonical", {}).get("predicate", "")
                global_rel_types = _get_global_relationship_types()
                pred_known = canonical_pred in global_rel_types
                evidence_list.append({
                    "original_triple":  item["original"],
                    "canonical_triple": item["canonical"],
                    "match_confidence": "LOW",
                    "predicate_known":  pred_known,
                    "search_strategy":  None,
                    "db_candidates":    [],
                })
                continue

            t         = item["canonical"]
            subject   = str(t.get("subject",   ""))
            predicate = str(t.get("predicate", ""))
            obj       = str(t.get("object",    ""))

            # ── All 4 lookup strategies in one round-trip ─────────────────────
            cypher = """
            // Q1 — subject + predicate  (strongest)
            OPTIONAL MATCH (n1)-[r1]->(m1)
            WHERE type(r1) = $predicate
            AND NOT 'Constraint' IN labels(n1)
            AND NOT 'Constraint' IN labels(m1)
            AND NOT 'Domain' IN labels(n1)
            AND any(p IN keys(n1) WHERE
                n1[p] IS NOT NULL
                AND NOT (n1[p] = true OR n1[p] = false)
                AND size([x IN [n1[p]] WHERE x = x]) > 0
                AND toLower(toString(n1[p])) = toLower($subject)
            )
            WITH collect({
                subj_props: properties(n1),
                predicate:  type(r1),
                obj_props:  properties(m1),
                strategy:   'subject+predicate'
            }) AS q1

            // Q2 — subject only
            OPTIONAL MATCH (n2)-[r2]->(m2)
            WHERE NOT 'Constraint' IN labels(n2)
            AND NOT 'Constraint' IN labels(m2)
            AND NOT 'Domain' IN labels(n2)
            AND any(p IN keys(n2) WHERE
                n2[p] IS NOT NULL
                AND NOT (n2[p] = true OR n2[p] = false)
                AND toLower(toString(n2[p])) = toLower($subject)
            )
            WITH q1, collect({
                subj_props: properties(n2),
                predicate:  type(r2),
                obj_props:  properties(m2),
                strategy:   'subject_only'
            }) AS q2

            // Q3 — object + predicate
            OPTIONAL MATCH (n3)-[r3]->(m3)
            WHERE type(r3) = $predicate
            AND NOT 'Constraint' IN labels(n3)
            AND NOT 'Constraint' IN labels(m3)
            AND NOT 'Domain' IN labels(n3)
            AND any(p IN keys(m3) WHERE
                m3[p] IS NOT NULL
                AND NOT (m3[p] = true OR m3[p] = false)
                AND toLower(toString(m3[p])) = toLower($obj)
            )
            WITH q1, q2, collect({
                subj_props: properties(n3),
                predicate:  type(r3),
                obj_props:  properties(m3),
                strategy:   'object+predicate'
            }) AS q3

            RETURN q1, q2, q3
            """

            row = session.run(
                cypher,
                subject=subject,
                predicate=predicate,
                obj=obj,
            ).single()

            # Pick the highest-priority non-empty result
            strategy, records = None, []
            if row:
                for key in ("q1", "q2", "q3"):
                    candidates = [
                        c for c in (row[key] or [])
                        if c.get("subj_props") is not None
                    ]
                    if candidates:
                        strategy = candidates[0]["strategy"]
                        records  = candidates
                        break

            # In fetch_neo4j_evidence, add predicate_known flag to evidence entry:
            evidence_list.append({
                    "original_triple":  item["original"],
                    "canonical_triple": item["canonical"],
                    "match_confidence": item["match_confidence"],
                    "predicate_known":  True,   # non-LOW always canonicalized to real DB type
                    "search_strategy":  strategy,
                    "db_candidates":    records,
                })

    state["neo4j_evidence"] = evidence_list
    get_constraints()
    return state
