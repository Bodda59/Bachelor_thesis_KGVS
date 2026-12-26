"""Test 2: which parts of KGVS matter? Computed from saved KGVS results, without any model calls.

    python ablations.py results/test_gemini_kgvs.jsonl --open
    python ablations.py results/test_gemini_kgvs.jsonl --open \\
        --with results/test_gemini_kgvs-text-only.jsonl results/test_gemini_kgvs-graph-only.jsonl

KGVS saves the verdict from before each check, so a part can be taken out afterwards:
no logic check      contradictions inside the answer are ignored
no value check      numbers, yes/no values and opening hours are not compared in code
no evidence check   accepted facts need no evidence that exists; general remarks get no exception
no code checks      the model's verdict after the second look counts
first check only    the model's first verdict counts: no second look, no code checks
Working without the graph (text-only) or without the source text (graph-only) changes the model's
input, so each needs its own run (--with).
"""
import argparse

from kgvs_dynamic import HALLUCINATED
from score import common_rows, load, report


def before(t, *checks):
    """The verdict of a fact if these code checks did not exist."""
    return t.get("model_verdict", t["verdict"]) if t.get("checked_by") in checks else t["verdict"]


VARIANTS = {
    "no logic check": (lambda t: t["verdict"], False),
    "no value check": (lambda t: before(t, "value check"), True),
    "no evidence check": (lambda t: before(t, "evidence check", "general remark"), True),
    "no code checks": (lambda t: t.get("model_verdict", t["verdict"]), True),
    "first check only": (lambda t: t.get("first_verdict", t.get("model_verdict", t["verdict"])), True),
}


def without(row, verdict, use_logic):
    """The same result with other verdicts. The logic check has no spans, as in kgvs_dynamic.run."""
    bad = [t for t in row["triples"] if verdict(t) in HALLUCINATED]
    return {**row, "hallucinated": bool(bad) or (use_logic and bool(row["logical_inconsistencies"])),
            "spans": sorted({(t["start"], t["end"]) for t in bad})}


def unclear(rows):
    """Facts where the value check may have hidden an evidence check result."""
    return sum(t.get("checked_by") == "value check" and t.get("model_verdict") == "CORRECT"
               and not t.get("evidence_found") for r in rows for t in r["triples"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", help="results of --method kgvs")
    ap.add_argument("--with", dest="other", nargs="*", default=[], help="results of other KGVS runs")
    ap.add_argument("--open", action="store_true", help="show test results")
    ap.add_argument("--latex")
    args = ap.parse_args()
    rows = load(args.file)
    if rows[0]["config"]["split"] == "test" and not args.open:
        raise SystemExit("These are test results. Open them once, when test 1 is finished: add --open.")
    methods = {"kgvs (full)": {r["id"]: r for r in rows}}
    for name, (verdict, use_logic) in VARIANTS.items():
        methods[name] = {r["id"]: without(r, verdict, use_logic) for r in rows}
    for path in args.other:
        extra = load(path)
        methods[extra[0]["config"]["method"].replace("kgvs-", "")] = {r["id"]: r for r in extra}
    report(common_rows(methods), "KGVS ablations", args.latex)
    if unclear(rows):
        print(f"Note: {unclear(rows)} facts could also have failed the evidence check in 'no value check'.")


if __name__ == "__main__":
    main()
