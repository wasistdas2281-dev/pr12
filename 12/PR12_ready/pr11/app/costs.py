"""Облік вартості викликів за usage або чесною оцінкою."""
from __future__ import annotations
import os
from dotenv import load_dotenv
load_dotenv()
PRICE_INPUT = float(os.getenv("LLM_PRICE_INPUT_PER_1M", "0.30"))
PRICE_OUTPUT = float(os.getenv("LLM_PRICE_OUTPUT_PER_1M", "2.50"))
_raw_cached = os.getenv("LLM_PRICE_CACHED_INPUT_PER_1M", "")
PRICE_CACHED_INPUT = float(_raw_cached) if _raw_cached else PRICE_INPUT * 0.25
MOCK_BILLABLE = os.getenv("MOCK_BILLABLE", "1") == "1"

def settings() -> dict:
    return {"input_per_1m": PRICE_INPUT, "output_per_1m": PRICE_OUTPUT,
            "cached_input_per_1m": PRICE_CACHED_INPUT, "mock_billable": MOCK_BILLABLE,
            "currency": "USD"}

def _token_estimate(text: str | None) -> int:
    # Для українського тексту це лише наближення; результат завжди позначається estimated.
    return max(1, round(len(text or "") / 3.0)) if text else 0

def estimate(usage: dict | None, *, provider: str | None = None, model: str | None = None,
             text: str | None = None, prompt: str | None = None) -> tuple[float | None, bool]:
    if provider == "mock" and not MOCK_BILLABLE:
        return 0.0, False
    estimated = not bool(usage)
    if usage:
        input_tokens = int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
        output_tokens = int(usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0)
        details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
        cached = min(input_tokens, int(details.get("cached_tokens", 0) or 0))
    else:
        input_tokens = _token_estimate(prompt)
        output_tokens = _token_estimate(text)
        cached = 0
        if input_tokens == 0 and output_tokens == 0:
            return None, True
    value = ((input_tokens - cached) * PRICE_INPUT + cached * PRICE_CACHED_INPUT
             + output_tokens * PRICE_OUTPUT) / 1_000_000
    return round(value, 8), estimated

def expected_cost(prompt: str, max_tokens: int, *, provider: str | None = None) -> float:
    if provider == "mock" and not MOCK_BILLABLE:
        return 0.0
    in_tokens = _token_estimate(prompt)
    # Резервуємо повний ліміт вихідних токенів, а не середнє очікування:
    # інакше довга відповідь могла б перевищити залишок денного бюджету.
    out_tokens = max(1, int(max_tokens))
    return ((in_tokens * PRICE_INPUT) + (out_tokens * PRICE_OUTPUT)) / 1_000_000
