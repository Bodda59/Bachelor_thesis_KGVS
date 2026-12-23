"""The models of both systems, read from LLM_MODELS in Methadology/.env.

    LLM_MODELS=groq:openai/gpt-oss-120b,gemini:...,openrouter:...

Nothing else is used. The first model does the main work (see kgvs/config.py).
"""
import os
from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).resolve().parent / ".env"
KEYS = {"groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


def model_specs() -> dict:
    """Short name -> (provider, model), in .env order. The short name is the provider."""
    load_dotenv(ENV_FILE)
    specs = {}
    for entry in os.getenv("LLM_MODELS", "").split(","):
        provider, _, model = entry.strip().partition(":")
        if not provider:
            continue
        if provider not in KEYS or not model:
            raise ValueError(f"Cannot read {entry!r} in LLM_MODELS. Use provider:model with {', '.join(KEYS)}.")
        if not os.getenv(KEYS[provider]):
            raise ValueError(f"LLM_MODELS lists {entry.strip()} but {KEYS[provider]} is missing in {ENV_FILE}")
        name = provider if provider not in specs else f"{provider}:{model}"
        specs[name] = (provider, model)
    if not specs:
        raise ValueError(f"LLM_MODELS is missing in {ENV_FILE}")
    return specs


def api_keys(provider: str) -> list:
    """The provider's keys in order: NAME, NAME_2, NAME_3, ..."""
    load_dotenv(ENV_FILE)
    names = [KEYS[provider]] + [f"{KEYS[provider]}_{i}" for i in range(2, 10)]
    return list(dict.fromkeys(os.environ[n] for n in names if os.getenv(n)))


def make_model(provider: str, model: str, temperature: float = 0, key: str = None):
    key = key or os.environ[KEYS[provider]]
    if provider == "groq":
        from langchain_groq import ChatGroq
        return ChatGroq(model=model, temperature=temperature, max_retries=5, api_key=key)
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI
        return ChatGoogleGenerativeAI(model=model, temperature=temperature, max_retries=5, google_api_key=key)
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(model=model, temperature=temperature, max_retries=5, api_key=key,
                      base_url="https://openrouter.ai/api/v1")


def message_text(message) -> str:
    """The reply as plain text. Some models return a list of parts instead of a string."""
    content = message.content
    if isinstance(content, str):
        return content
    return "".join(p if isinstance(p, str) else p.get("text", "") for p in content)
