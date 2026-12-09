"""Керований цикл tool-calling для ПР8."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field

from dotenv import load_dotenv

from . import llm, tools

load_dotenv()
MAX_ROUNDS = max(1, int(os.getenv("TOOL_MAX_ROUNDS", "3")))


@dataclass
class ToolTrace:
    round: int
    name: str
    arguments: str
    status: str
    reason: str | None = None
    result: dict | list | str | None = None
    elapsed: float | None = None


@dataclass
class Answer:
    text: str
    calls: list[ToolTrace] = field(default_factory=list)
    rounds: int = 0
    stopped: str = "answer"
    model: str | None = None
    elapsed: dict = field(default_factory=dict)
    usage: dict | None = None


def _add_usage(total: dict, new: dict | None) -> None:
    if not new:
        return
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        total[key] = int(total.get(key, 0) or 0) + int(new.get(key, 0) or 0)


def _content(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        return json.dumps({"error": "serialization", "message": "Не вдалося передати результат інструмента."}, ensure_ascii=False)


def answer(question: str, customer_id: str) -> Answer:
    if not question or not question.strip():
        return Answer("Напишіть, будь ласка, ваше запитання.", stopped="invalid_input")
    messages = llm.build_messages(question.strip())
    traces: list[ToolTrace] = []
    elapsed = {"model": 0.0, "tools": 0.0}
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    model_name = None
    ctx = tools.Context(customer_id=customer_id)

    for round_no in range(1, MAX_ROUNDS + 1):
        try:
            result = llm.chat(messages, tools.specs(), tool_choice="auto")
        except llm.LLMError as exc:
            return Answer(f"Тимчасово не вдалося отримати відповідь: {exc}", traces, round_no - 1,
                          "model_error", model_name, elapsed, usage)
        elapsed["model"] += float(result.get("elapsed", 0.0))
        _add_usage(usage, result.get("usage"))
        model_name = result.get("model") or model_name
        message = result["message"]
        messages.append(message)  # повертаємо повідомлення моделі без перебудови
        calls = message.get("tool_calls") or []
        if not calls:
            text = message.get("content")
            if isinstance(text, list):
                text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
            if text and str(text).strip():
                return Answer(str(text).strip(), traces, round_no, "answer", model_name, elapsed, usage)
            return Answer("Не вдалося сформувати відповідь. Уточніть, будь ласка, запитання.", traces,
                          round_no, "empty_response", model_name, elapsed, usage)

        for call in calls:
            fn = call.get("function") or {}
            name = str(fn.get("name", ""))
            raw = fn.get("arguments", "{}")
            if not isinstance(raw, str):
                raw = _content(raw)
            started = time.perf_counter()
            # На останньому дозволеному звертанні забороняємо зміни:
            # не можна лишити виконану дію без можливості відповісти клієнту.
            mutating = name in {"create_return", "cancel_order"}
            if round_no >= MAX_ROUNDS and mutating:
                tool_result = tools.ToolResult("rejected", {"error": "round_limit", "message": "Досягнуто ліміту звертань; дію не виконано."}, "Ліміт звертань: змінювальну операцію не виконано.")
            else:
                tool_result = tools.call(name, raw, ctx)
            duration = time.perf_counter() - started
            elapsed["tools"] += duration
            traces.append(ToolTrace(round_no, name, raw, tool_result.status,
                                    tool_result.reason, tool_result.content, duration))
            messages.append({"role": "tool", "tool_call_id": call.get("id", ""),
                             "content": _content(tool_result.content)})

        if round_no == MAX_ROUNDS:
            return Answer("Не вдалося завершити відповідь у межах установленого ліміту звертань. "
                          "Спробуйте уточнити запитання або зверніться до оператора.",
                          traces, round_no, "limit", model_name, elapsed, usage)

    return Answer("Обробку зупинено через ліміт звертань.", traces, MAX_ROUNDS,
                  "limit", model_name, elapsed, usage)
