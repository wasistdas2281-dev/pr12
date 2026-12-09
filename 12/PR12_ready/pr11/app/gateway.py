"""Шлюз із трьома таймаутами, контрольованими повторами й fallback."""

import os
import queue
import random
import threading
import time
from dataclasses import replace
from typing import Callable

from dotenv import load_dotenv

from .providers.base import Provider, ProviderError, Request, Result
from . import budget, cache, costs, telemetry
import logging

log = logging.getLogger("app.gateway")

load_dotenv()
PROVIDER = os.getenv("LLM_PROVIDER", "mock")
FALLBACK = os.getenv("LLM_FALLBACK", "none")
TIMEOUT = float(os.getenv("LLM_TIMEOUT", "20"))
IDLE_TIMEOUT = float(os.getenv("LLM_IDLE_TIMEOUT", "8"))
TOTAL_TIMEOUT = float(os.getenv("LLM_TOTAL_TIMEOUT", "45"))
MAX_ATTEMPTS = max(1, int(os.getenv("LLM_MAX_ATTEMPTS", "3")))
BACKOFF_BASE = max(0.0, float(os.getenv("LLM_BACKOFF_BASE", "0.5")))
BACKOFF_MAX = max(BACKOFF_BASE, float(os.getenv("LLM_BACKOFF_MAX", "8")))
MAX_CONCURRENT = max(1, int(os.getenv("LLM_MAX_CONCURRENT", "2")))
MODEL = os.getenv("LLM_MODEL", "") or None
TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.3"))
MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "600"))

# Semaphore належить шлюзу, а його дозвіл звільняє саме робочий потік
# провайдера. Після таймауту повільний SDK-потік не звільнить слот завчасно.
_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT)


def settings() -> dict:
    return {"provider": PROVIDER, "fallback": FALLBACK, "model": MODEL,
            "timeout": TIMEOUT, "idle_timeout": IDLE_TIMEOUT,
            "total_timeout": TOTAL_TIMEOUT, "max_attempts": MAX_ATTEMPTS,
            "max_concurrent": MAX_CONCURRENT}


def make_provider(name: str) -> Provider:
    """Зібрати mock, основний OpenAI-сумісний або іншу модель fallback."""
    normalized = (name or "mock").strip()
    if normalized == "mock":
        from .providers.mock import MockProvider
        return MockProvider()
    base_url = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
    api_key = os.getenv("LLM_API_KEY", "")
    model = MODEL or "gpt-4o-mini"
    if normalized not in ("openai", ""):
        model = normalized
    if not api_key:
        raise ProviderError("auth", "Не задано ключ доступу до мовної моделі.", retryable=False)
    from .providers.openai_compat import OpenAICompatProvider
    return OpenAICompatProvider(base_url=base_url, api_key=api_key,
                                model=model, timeout=TIMEOUT)


def _call_stream(provider: Provider, request: Request, *, attempt: int,
                 fallback: bool, deadline: float, on_delta: Callable[[str], None],
                 on_status: Callable[[dict], None], is_cancelled: Callable[[], bool],
                 allow_partial_retry: bool = False) -> tuple[Result, bool]:
    """Читати синхронний iterator через worker queue, щоб контролювати idle-timeout.

    Повертає (Result, чи було хоча б один текстовий фрагмент). Робочий потік
    сам звільняє semaphore навіть тоді, коли клієнтський бік уже перервався.
    """
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ProviderError("timeout", "Вичерпано загальний час генерації.", retryable=True)
    if not _semaphore.acquire(timeout=remaining):
        raise ProviderError("timeout", "Чернетка очікувала вільний слот генерації довше за бюджет.", retryable=True)

    events: queue.Queue = queue.Queue(maxsize=8)
    stop = threading.Event()
    worker_request = replace(request, metadata={**request.metadata, "_cancel_event": stop})

    def put_event(item: tuple) -> None:
        while not stop.is_set():
            try:
                events.put(item, timeout=0.1)
                return
            except queue.Full:
                continue

    def worker() -> None:
        iterator = None
        try:
            iterator = provider.stream(worker_request)
            for chunk in iterator:
                if stop.is_set():
                    break
                put_event(("chunk", chunk))
            put_event(("end", None))
        except ProviderError as exc:
            put_event(("error", exc))
        except BaseException as exc:  # гарантуємо кінцевий стан і для неочікуваних збоїв
            put_event(("error", ProviderError("unknown", "Неочікуваний збій провайдера.",
                                               retryable=False, detail=repr(exc))))
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            _semaphore.release()

    thread = threading.Thread(target=worker, name=f"llm-{provider.name}-{attempt}", daemon=True)
    try:
        thread.start()
    except Exception:
        _semaphore.release()
        raise

    started = time.monotonic()
    last_activity = started
    first_token: float | None = None
    text_parts: list[str] = []
    usage = None
    finish_reason = None
    try:
        while True:
            if is_cancelled():
                raise ProviderError("cancelled", "Генерацію скасовано оператором.")
            now = time.monotonic()
            total_left = deadline - now
            attempt_left = TIMEOUT - (now - started)
            idle_left = IDLE_TIMEOUT - (now - last_activity)
            left = min(total_left, attempt_left, idle_left)
            if left <= 0:
                if total_left <= 0:
                    message = "Вичерпано загальний бюджет часу генерації."
                elif attempt_left <= 0:
                    message = "Час однієї спроби генерації вичерпано."
                else:
                    message = "Потік провайдера не надсилав фрагментів довше за таймаут бездіяльності."
                raise ProviderError("timeout", message, retryable=True)
            try:
                kind, payload = events.get(timeout=min(max(0.01, left), 0.1))
            except queue.Empty:
                continue
            if is_cancelled():
                raise ProviderError("cancelled", "Генерацію скасовано оператором.")
            if kind == "chunk":
                chunk = payload
                if chunk.usage:
                    usage = chunk.usage
                if chunk.finish_reason:
                    finish_reason = chunk.finish_reason
                if chunk.text:
                    now = time.monotonic()
                    if first_token is None:
                        first_token = now - started
                        on_status({"status": "running", "attempt": attempt,
                                   "provider": provider.name, "fallback": fallback,
                                   "first_token": round(first_token, 3)})
                    last_activity = now
                    text_parts.append(chunk.text)
                    on_delta(chunk.text)
                continue
            if kind == "error":
                raise payload
            if kind == "end":
                if not text_parts:
                    raise ProviderError("bad_request", "Провайдер повернув порожню чернетку.", retryable=False)
                elapsed = time.monotonic() - started
                return (Result(text="".join(text_parts), provider=provider.name,
                               model=getattr(provider, "model", None) or request.model or "unknown",
                               usage=usage, finish_reason=finish_reason or "stop",
                               elapsed=elapsed, attempts=attempt, fallback=fallback,
                               first_token=first_token), bool(text_parts))
    finally:
        stop.set()


def _prompt_text(request: Request) -> str:
    return "\n".join(str(m.get("content", "")) for m in request.messages if isinstance(m, dict))


def _cache_copy(result: Result) -> Result:
    return replace(result, cost=0.0, cost_estimated=False, cached=True, attempts=0, elapsed=0.0, first_token=0.0)


def generate(request: Request, on_delta: Callable[[str], None],
             on_status: Callable[[dict], None], is_cancelled: Callable[[], bool]) -> Result:
    """Кеш → бюджет → спроби → fallback; кожен платний виклик лишає слід.

    Кеш перевіряється раніше за бюджет: готову чернетку можна повернути,
    навіть коли денний бюджет вичерпано. `fresh` примусово обходить кеш.
    Бюджет резервується окремо перед кожною спробою, а після завершення
    звіряється з фактичною або оціненою вартістю.
    """
    overall_started = time.monotonic()
    trace_id = str(request.metadata.get("trace_id") or telemetry.request_id_var.get() or "")
    draft_id = str(request.metadata.get("draft_id") or "")
    client = str(request.metadata.get("client") or "")
    client_hash = __import__("hashlib").sha256(client.encode()).hexdigest()[:12] if client else None
    prompt_version = str(request.metadata.get("prompt_version", "unknown"))
    text_prompt = _prompt_text(request)
    primary_name = PROVIDER
    key = cache.make_key(request, prompt_version)

    if bool(request.metadata.get("fresh")):
        cache.bypassed()
    elif cache.ENABLED:
        cached = cache.get(key)
        if cached is None:
            log.info("cache.miss", extra={"request_id": trace_id, "draft_id": draft_id, "prompt_version": prompt_version, "cache_key": key, "cached": False})
        if cached is not None:
            cached = _cache_copy(cached)
            on_status({"status": "running", "attempt": 0, "provider": cached.provider,
                       "fallback": False, "cached": True, "detail": "відповідь із кешу"})
            on_delta(cached.text)
            log.info("cache.hit", extra={"request_id": trace_id, "draft_id": draft_id,
                                         "prompt_version": prompt_version, "cached": True, "cache_key": key,
                                         "provider": cached.provider, "model": cached.model})
            return cached

    total_attempts = 0
    total_cost = 0.0
    any_estimated = False
    first_token_overall: float | None = None
    partial = False
    primary: Provider | None = None
    last_error = ProviderError("unknown", "Не вдалося створити чернетку.", retryable=False)

    try:
        primary = make_provider(primary_name)
    except ProviderError as exc:
        last_error = exc

    def run_one(provider: Provider, attempt: int, fallback: bool) -> Result:
        nonlocal partial, first_token_overall, total_cost, any_estimated
        expected = costs.expected_cost(text_prompt, request.max_tokens, provider=provider.name)
        try:
            reservation = budget.reserve(expected)
        except budget.BudgetExceeded as exc:
            raise ProviderError("budget", str(exc), retryable=False, detail="daily_budget") from exc
        attempt_started = time.monotonic()
        attempt_text: list[str] = []
        on_status({"status": "running", "attempt": attempt, "provider": provider.name,
                   "fallback": fallback, "detail": "генерація" if not fallback else "запасний варіант"})

        def collect_delta(part: str) -> None:
            nonlocal partial, first_token_overall
            partial = True
            attempt_text.append(part)
            if first_token_overall is None:
                first_token_overall = time.monotonic() - overall_started
            on_delta(part)

        try:
            result, _ = _call_stream(provider, request, attempt=attempt, fallback=fallback,
                                     deadline=deadline, on_delta=collect_delta, on_status=on_status,
                                     is_cancelled=is_cancelled)
            amount, estimated = costs.estimate(result.usage, provider=provider.name,
                                               model=result.model, text=result.text, prompt=text_prompt)
            if amount is None:
                amount, estimated = costs.estimate(None, provider=provider.name,
                                                   model=result.model, text=result.text, prompt=text_prompt)
            budget.record(amount or 0.0, reservation)
            total_cost += amount or 0.0
            any_estimated = any_estimated or estimated
            elapsed_ms = round((time.monotonic() - attempt_started) * 1000, 1)
            usage = result.usage or {}
            log.info("llm.attempt", extra={
                "request_id": trace_id, "draft_id": draft_id, "client_hash": client_hash,
                "attempt": attempt, "provider": provider.name, "model": result.model,
                "prompt_version": prompt_version, "duration_ms": elapsed_ms,
                "first_token_ms": round((result.first_token or 0) * 1000, 1),
                "status": "ok", "kind": None, "fallback": fallback,
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens"),
                "cost": amount, "cost_estimated": estimated, "cached": False, "cache_key": key,
            })
            return replace(result, cost=round(total_cost, 8), cost_estimated=any_estimated)
        except ProviderError as exc:
            # Збійна спроба могла вже сплатити вхідні токени; фіксуємо нижню оцінку.
            amount, estimated = costs.estimate(None, provider=provider.name,
                                               model=getattr(provider, "model", None),
                                               text="".join(attempt_text), prompt=text_prompt)
            budget.record(amount or 0.0, reservation)
            total_cost += amount or 0.0
            any_estimated = True
            usage = {}
            log.warning("llm.attempt", extra={
                "request_id": trace_id, "draft_id": draft_id, "client_hash": client_hash,
                "attempt": attempt, "provider": provider.name,
                "model": getattr(provider, "model", request.model), "prompt_version": prompt_version,
                "duration_ms": round((time.monotonic() - attempt_started) * 1000, 1),
                "first_token_ms": None, "status": "error", "kind": exc.kind,
                "fallback": fallback, "prompt_tokens": None, "completion_tokens": None,
                "cost": amount, "cost_estimated": True, "cached": False, "cache_key": key,
            })
            raise
        except BaseException:
            budget.record(None, reservation)
            raise

    deadline = overall_started + max(0.05, TOTAL_TIMEOUT)
    if primary is not None:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            if is_cancelled():
                raise ProviderError("cancelled", "Генерацію скасовано оператором.")
            if time.monotonic() >= deadline:
                last_error = ProviderError("timeout", "Вичерпано загальний бюджет часу генерації.", retryable=True)
                break
            total_attempts += 1
            try:
                result = run_one(primary, attempt, False)
                result = replace(result, attempts=total_attempts,
                                 elapsed=time.monotonic() - overall_started,
                                 first_token=first_token_overall,
                                 cost=round(total_cost, 8), cost_estimated=any_estimated)
                if not result.fallback:
                    cache.put(key, result)
                log.info("draft.generated", extra={"request_id": trace_id, "draft_id": draft_id,
                                                   "provider": result.provider, "model": result.model,
                                                   "prompt_version": prompt_version, "attempts": total_attempts,
                                                   "cost": result.cost, "cost_estimated": result.cost_estimated,
                                                   "cached": False})
                return result
            except ProviderError as exc:
                last_error = exc
                if exc.kind == "cancelled" or is_cancelled():
                    raise ProviderError("cancelled", "Генерацію скасовано оператором.")
                if exc.kind == "budget":
                    break
                if partial or not exc.retryable or attempt >= MAX_ATTEMPTS:
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0: break
                exponential = min(BACKOFF_MAX, BACKOFF_BASE * (2 ** (attempt - 1)))
                delay = exc.retry_after if exc.retry_after is not None else exponential * random.uniform(0.5, 1.5)
                if delay >= remaining:
                    last_error = ProviderError(exc.kind,
                        "Провайдер попросив зачекати довше, ніж дозволяє бюджет часу.",
                        retryable=exc.retryable, retry_after=exc.retry_after, detail=exc.detail)
                    break
                on_status({"status": "running", "attempt": attempt + 1,
                           "provider": primary.name, "fallback": False,
                           "retry_in": round(delay, 2), "detail": "повторна спроба"})
                end_pause = time.monotonic() + delay
                while time.monotonic() < end_pause:
                    if is_cancelled():
                        raise ProviderError("cancelled", "Генерацію скасовано оператором.")
                    time.sleep(min(0.05, end_pause - time.monotonic()))

    if is_cancelled():
        raise ProviderError("cancelled", "Генерацію скасовано оператором.")

    if not partial and last_error.kind != "budget" and FALLBACK not in ("", "none", "None") and FALLBACK != primary_name:
        try:
            fallback_provider = make_provider(FALLBACK)
            total_attempts += 1
            result = run_one(fallback_provider, total_attempts, True)
            result = replace(result, attempts=total_attempts, fallback=True,
                             elapsed=time.monotonic() - overall_started,
                             first_token=first_token_overall,
                             cost=round(total_cost, 8), cost_estimated=any_estimated)
            log.warning("draft.fallback", extra={"request_id": trace_id, "draft_id": draft_id,
                                                  "provider": result.provider, "model": result.model,
                                                  "prompt_version": prompt_version, "cost": result.cost})
            return result
        except ProviderError as exc:
            if exc.kind == "cancelled" or is_cancelled():
                raise ProviderError("cancelled", "Генерацію скасовано оператором.")
            last_error = exc

    if partial:
        raise ProviderError(last_error.kind,
            f"{last_error.message} Частина чернетки вже надійшла; перевірте її або замовте нову.",
            retryable=last_error.retryable, retry_after=last_error.retry_after, detail=last_error.detail)
    raise last_error
