"""The credit-score rules of the thesis: an example of domain rules for KGVS. Used by the web app.

broken_rule knows the limits, such as allowed loan terms, but never the values of the table.
"""
import re

import kgvs_dynamic as kgvs
from run_ragtruth import HERE

CONTEXT = HERE.parent / "Pipeline" / "data" / "credit_score_context.txt"
LOW, HIGH = 300, 850
NONE = "not available"

# attribute: (pattern in the thesis context, words that name it in a model's answer)
ATTRIBUTES = {
    "risk tier": (r"risk tier of ([a-z ]+?)(?:,| and|\.)", r"tier"),
    "interest rate": (r"interest rate of ([\d.]+)", r"interest"),
    "approval odds": (r"approval odds of (\d+)", r"approval|odds"),
    "maximum debt-to-income ratio": (r"maximum debt-to-income ratio of (\d+)", r"dti|debt|dept"),
    "loan term": (r"loan term of ([\d to]+?) months", r"loan.?term|\bterm\b"),
    "down payment": (r"down payment of ([\d.]+)", r"down.?payment"),
    "credit limit multiplier": (r"credit limit multiplier of ([\d.]+)", r"multiplier|limit"),
    "default probability": (r"default probability of ([\d.]+)", r"default"),
    "lender pool": (r"lender pool includes ([A-Za-z ]+?)\s*(?:\.|$)", r"lender|pool"),
    "collateral type": (r"collateral type (\w+)", r"collateral"),
}
UNITS = {"interest rate": "%", "approval odds": "%", "maximum debt-to-income ratio": "%", "down payment": "%",
         "default probability": "%", "credit limit multiplier": "x", "loan term": " months"}
TIERS = [(300, "deep subprime"), (580, "subprime"), (620, "near prime"), (660, "prime"), (740, "super prime")]
LOAN_TERMS = {"12", "24", "36", "48", "60", "84", "12 to 24", "36 to 48", "48 to 60", "60 to 84"}
RANGES = {"interest rate": (0, 30), "approval odds": (0, 100), "down payment": (0, 50),
          "maximum debt-to-income ratio": (28, 52), "default probability": (0, 100)}

# ── table ─────────────────────────────────────────────
def read_table():
    """{score: {attribute: value}} from the thesis context. Unlisted values repeat the last listed one."""
    table, last = {}, {}
    for line in CONTEXT.read_text(encoding="utf-8").splitlines():
        m = re.match(r"A (\d{3}) credit score has (.*)", line.strip())
        if not m:
            continue
        found = {}
        for name, (pattern, _) in ATTRIBUTES.items():
            hit = re.search(pattern, m[2])
            if hit:
                found[name] = hit[1].strip()
        found["collateral type"] = found.get("collateral type", NONE).replace("vechile", "vehicle")
        last = {**last, **found}
        table[int(m[1])] = {a: last[a] for a in ATTRIBUTES}
    return table


def tier(score):
    return [name for start, name in TIERS if score >= start][-1]


def show(attribute, value):
    return value if value == NONE else value + UNITS.get(attribute, "")


def number(value):
    m = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
    return float(m[0]) if m else None


def simple(value):
    value = re.sub(r"\s*(-|\u2013)\s*(?=\d)", " to ", value.lower())
    value = re.sub(r"\bmonths?\b|\bthe\b|[.]", " ", value.replace("_", " "))
    return re.sub(r"\s+", " ", value).strip()


def missing(value):
    return bool(re.search(r"not (available|specified|applicable|assigned|listed|given|defined|provided)"
                          r"|\bn/?a\b|^(none|null|no|unknown)\b|no (collateral|value|data)|does not exist",
                          value.lower()))


# ── domain rules for KGVS (the symbolic part) ────────────────────
def broken_rule(t):
    """The constraints of the thesis graph. They know the limits, never the values of the table."""
    text = str(t.get("claim") or t.get("quote") or "")
    name = next((a for a, (_, words) in ATTRIBUTES.items()
                 if re.search(words, str(t["predicate"]).lower().replace("_", " "))), None)
    score = re.search(r"\b\d{3}\b", str(t["subject"])) or re.search(r"\bscore (\d{3})\b", text)
    value = str(t.get("object", ""))
    if not name or not score or missing(value) or missing(text) or kgvs.NEGATED.search(text.lower()):
        return None
    score = int(re.search(r"\d{3}", score[0])[0])
    if not LOW <= score <= HIGH:
        return f"Credit score {score} is outside {LOW} to {HIGH}, so it has no {name}."
    if name in RANGES and number(value) is not None and not RANGES[name][0] <= number(value) <= RANGES[name][1]:
        return f"The {name} must be between {RANGES[name][0]} and {RANGES[name][1]} percent."
    if name == "loan term" and re.search(r"\d", value) and simple(value) not in LOAN_TERMS:
        return f"{value} is not an allowed loan term."
    if name == "risk tier" and simple(value).replace("-", " ") in {n for _, n in TIERS} - {tier(score)}:
        return f"Credit score {score} belongs to the tier {tier(score)}."
    return None
