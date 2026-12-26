"""Helpers for reading model output."""
import json
import re

from .config import message_text  # noqa: F401


# ─────────────────────────────────────────────────────────────────
# UTILITIES  (unchanged from original)
# ─────────────────────────────────────────────────────────────────
def _strip_fences(text: str) -> str:
    """Remove markdown code fences from LLM output."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$",          "", text)
    return text.strip()


def _safe_parse_list(raw: str, label: str) -> list:
    try:
        result = json.loads(raw)
        return result if isinstance(result, list) else []
    except (json.JSONDecodeError, ValueError) as e:
        print(f"[{label}] JSON parse error: {e} — attempting truncation recovery")
        # NEW: show the part near the error position
        if hasattr(e, 'pos') and e.pos:
            start = max(0, e.pos - 50)
            end = min(len(raw), e.pos + 50)
            print(f"[{label}] Error context: ...{raw[start:end]}...")
        # Your existing recovery logic...
        last_valid = raw.rfind("\n  }")
        if last_valid != -1:
            recovered = raw[: last_valid + 4] + "\n]"
            try:
                result = json.loads(recovered)
                result = result if isinstance(result, list) else []
                print(f"[{label}] recovered {len(result)} items")
                return result
            except (json.JSONDecodeError, ValueError):
                pass
        print(f"[{label}] recovery failed — returning []")
        # NEW: log the tail of the raw response to see if it's cut off
        print(f"[{label}] Raw response tail: ...{raw[-200:]}")
        return []
