"""The only file that knows the LLM provider.

call(note_id, messages) returns one attempt as a plain dict, the same shape in
live, record and mock mode. It does not raise on API errors.
"""
import json
import os
import sys
import time
from pathlib import Path

from schema import Extraction

MODEL = "gemini-helium"
# gemini-helium accepts minimal, low, medium, high, xhigh; its default is high.
THINKING_LEVEL = "medium"
# USD per 1 million tokens. Thinking tokens are billed as output tokens.
# gemini-helium list prices.
INPUT_PRICE = 1.50
OUTPUT_PRICE = 7.50

ROOT = Path(__file__).parent
MOCK_FILE = ROOT / "data" / "mock_responses.json"


def attempt(text="", input_tokens=0, output_tokens=0, thinking_tokens=0,
            latency_seconds=0.0, error=None):
    return {"text": text, "input_tokens": input_tokens, "output_tokens": output_tokens,
            "thinking_tokens": thinking_tokens, "latency_seconds": latency_seconds,
            "error": error}


def live_caller():
    from dotenv import load_dotenv
    from langchain_google_genai import ChatGoogleGenerativeAI

    load_dotenv(ROOT / ".env")
    key = os.getenv("GOOGLE_GEN_AI_API")
    if not key:
        sys.exit("GOOGLE_GEN_AI_API is not set. Add it to .env or run with --mock.")

    # max_retries=1 means a single request: retries are handled (and logged) in extract.py.
    # temperature=None sends no temperature, so the model's own default applies. Without it
    # LangChain does not recognise this name as Gemini 3+ and sends 0.7.
    llm = ChatGoogleGenerativeAI(model=MODEL, thinking_level=THINKING_LEVEL,
                                 temperature=None, api_key=key, max_retries=1)
    structured = llm.with_structured_output(Extraction, include_raw=True)

    def call(note_id, messages):
        start = time.perf_counter()
        try:
            # Only the raw message is used, so live and mock share one validation path.
            raw = structured.invoke(messages)["raw"]
        except Exception as exc:
            # Keep only the class name: the full message could contain the key.
            return attempt(latency_seconds=time.perf_counter() - start, error=type(exc).__name__)
        latency = time.perf_counter() - start
        usage = raw.usage_metadata or {}
        # LangChain's output_tokens already includes the thinking ("reasoning") tokens.
        return attempt(
            text=raw.text,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            thinking_tokens=usage.get("output_token_details", {}).get("reasoning", 0),
            latency_seconds=latency,
        )

    return call


def record_caller():
    live = live_caller()
    recorded = {}

    def call(note_id, messages):
        result = live(note_id, messages)
        recorded.setdefault(note_id, []).append(result)
        # Saved after every attempt, so an interrupted run keeps what it has.
        MOCK_FILE.write_text(json.dumps(recorded, ensure_ascii=False, indent=2), encoding="utf-8")
        return result

    return call


def mock_caller():
    if not MOCK_FILE.exists():
        sys.exit(f"{MOCK_FILE} not found. Run 'python extract.py --record' once with an API key.")
    recorded = json.loads(MOCK_FILE.read_text(encoding="utf-8"))

    def call(note_id, messages):
        remaining = recorded.get(note_id, [])
        if not remaining:
            return attempt(error="NoRecordedAttempt")
        return remaining.pop(0)

    return call
