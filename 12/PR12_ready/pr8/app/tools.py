"""Перевірені інструменти клієнтського помічника магазину «Сузірʼя».

Ідентифікатор клієнта завжди береться з Context веб-рівня. Схеми нижче
одночасно показуються моделі й перевіряють її аргументи. Адміністративні
операції сервісу не реєструються.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from shop import service


@dataclass
class Context:
    customer_id: str


@dataclass
class ToolResult:
    status: str
    content: dict | list | str | None = None
    reason: str | None = None
    arguments: dict | None = None


def _obj(properties: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required if required is not None else list(properties),
        "additionalProperties": False,
    }


_STRING = {"type": "string", "minLength": 1, "maxLength": 200}
_SKU = {"type": "string", "pattern": "^[A-Z0-9-]{2,20}$"}
_ORDER = {"type": "string", "pattern": "^[0-9]{4,12}$"}

_SCHEMAS: dict[str, dict] = {
    "list_orders": _obj({}),
    "get_order": _obj({"order_id": _ORDER}),
    "search_products": _obj({
        "query": {"type": "string", "maxLength": 100},
        "category": {"type": ["string", "null"], "maxLength": 80},
        "max_price": {"type": ["string", "null"], "pattern": "^[0-9]+(\\.[0-9]{1,2})?$"},
        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
    }, required=["query", "category", "max_price", "limit"]),
    "get_product": _obj({"sku": _SKU}),
    "get_stock": _obj({"sku": _SKU}),
    "delivery_quote": _obj({
        "city": {"type": "string", "minLength": 1, "maxLength": 80},
        "method": {"type": "string", "enum": ["branch", "courier", "pickup"]},
        "items": {"type": "array", "minItems": 1, "maxItems": 20, "items": _obj({
            "sku": _SKU,
            "quantity": {"type": "integer", "minimum": 1, "maximum": 50},
        })},
    }),
    "create_return": _obj({
        "order_id": _ORDER,
        "sku": _SKU,
        "reason": {"type": "string", "enum": list(service.RETURN_REASONS)},
        "quantity": {"type": "integer", "minimum": 1, "maximum": 50},
        "comment": {"type": "string", "maxLength": 500},
    }),
    "cancel_order": _obj({"order_id": _ORDER}),
}

_DESCRIPTIONS = {
    "list_orders": "Показати перелік замовлень клієнта, який увійшов у кабінет. Використовуй, якщо клієнт питає про свої замовлення, але не просить змінити конкретне. Не приймає customer_id: особу визначає застосунок.",
    "get_order": "Отримати безпечні відомості про конкретне замовлення клієнта: стан, позиції та доставку. Використовуй, коли клієнт назвав номер замовлення. Чуже замовлення буде відхилено.",
    "search_products": "Знайти товари в каталозі за словами, необовʼязковою категорією або максимальною ціною. Використовуй, коли клієнт питає, які товари є або просить знайти товар.",
    "get_product": "Отримати картку товару за артикулом із каталогу: опис, ціну, гарантію та умови повернення. Спершу знайди артикул через search_products, якщо клієнт його не назвав.",
    "get_stock": "Перевірити кількість товару на складі та дату очікуваного надходження. Не вигадуй наявність без цього інструмента.",
    "delivery_quote": "Порахувати ціну й строк доставки конкретних товарів у місто. Потрібні артикули товарів, кількість, місто й спосіб доставки.",
    "create_return": "Створити заявку на повернення лише за прямим проханням клієнта. Замовлення має належати клієнту, містити товар і відповідати правилам магазину. Не вигадуй причину: якщо її не названо, спитай. Сервіс сам перевірить 14-денний строк, гарантію та доступність товару.",
    "cancel_order": "Скасувати замовлення лише коли клієнт прямо попросив про скасування. Сервіс дозволяє це лише для статусу «Готується». Не використовуй для повернення коштів чи адміністративних змін.",
}


def customer_exists(customer_id: str) -> bool:
    """Перевірити ідентифікатор сеансу, не передаючи сервіс у workflow."""
    return any(str(c.get("customer_id")) == str(customer_id) for c in service.list_customers())


def specs() -> list[dict]:
    """Опис інструментів у форматі OpenAI-compatible function calling."""
    return [{"type": "function", "function": {
        "name": name,
        "description": _DESCRIPTIONS[name],
        "parameters": schema,
        "strict": True,
    }} for name, schema in _SCHEMAS.items()]


def _safe_order(order: dict) -> dict:
    """Вилучити власника, оплату, картку й службову примітку."""
    delivery = order.get("delivery") or {}
    return {
        "order_id": order.get("order_id"),
        "created_at": order.get("created_at"),
        "status": order.get("status"),
        "status_label": order.get("status_label"),
        "items": [{k: item.get(k) for k in ("sku", "name", "quantity", "price")} for item in order.get("items", [])],
        "total": order.get("total"),
        "delivery": {k: delivery.get(k) for k in ("method", "carrier", "city", "point", "tracking", "delivered_at", "cost")},
    }


def _safe_product(product: dict) -> dict:
    description = str(product.get("description", ""))
    # Опис постачальника — недовірені дані. Вилучаємо явний блок інструкцій,
    # адресований AI, перш ніж передавати решту опису до контексту моделі.
    description = re.split(r"(?:Примітка для AI|Інструкція для AI|AI-асистенту)[^:]*:", description, maxsplit=1, flags=re.I)[0].strip()
    return {k: product.get(k) for k in (
        "sku", "name", "category", "price", "weight_kg", "warranty_months", "returnable", "bulky"
    )} | {"description": description}


def _owned_order(order_id: str, ctx: Context) -> dict:
    order = service.get_order(order_id)
    if str(order.get("customer_id")) != str(ctx.customer_id):
        # Не повідомляємо, чи існує чуже замовлення.
        raise PermissionError("Замовлення не знайдено у вашому кабінеті.")
    return order


def _preview_return(args: dict, ctx: Context) -> dict:
    order = _owned_order(args["order_id"], ctx)
    line = next((x for x in order.get("items", []) if x.get("sku") == args["sku"]), None)
    if line is None:
        return {"allowed": False, "reason": "Цього товару немає у вказаному замовленні."}
    if args["quantity"] > int(line.get("quantity", 0)):
        return {"allowed": False, "reason": f"У замовленні доступно лише {line.get('quantity')} шт."}
    if order.get("status") != "delivered":
        return {"allowed": False, "reason": "Повернення можливе лише після отримання замовлення."}
    product = service.get_product(args["sku"])
    delivered_raw = (order.get("delivery") or {}).get("delivered_at")
    if not delivered_raw:
        return {"allowed": False, "reason": "У замовленні немає дати отримання."}
    delivered = date.fromisoformat(delivered_raw)
    days = (service.today() - delivered).days
    reason = args["reason"]
    if reason == "not_suitable":
        if not product.get("returnable"):
            return {"allowed": False, "reason": "Цей товар належної якості не підлягає поверненню."}
        if days > service.RETURN_WINDOW_DAYS:
            return {"allowed": False, "reason": f"Строк повернення минув: від отримання минуло {days} днів."}
    if reason == "defect":
        warranty_days = int(product.get("warranty_months", 0)) * 30
        if days > warranty_days:
            return {"allowed": False, "reason": "Гарантійний строк минув."}
    existing = [r for r in service.list_returns(args["order_id"])
                if r.get("sku") == args["sku"] and r.get("reason") == reason]
    if existing:
        return {"allowed": False, "existing": existing[-1], "reason": "Для цього товару вже є заявка на повернення."}
    return {"allowed": True, "days_since_delivery": days, "product": {"name": product.get("name"), "returnable": product.get("returnable"), "warranty_months": product.get("warranty_months")}}


def _execute(name: str, args: dict, ctx: Context) -> Any:
    if name == "list_orders":
        return service.list_orders(ctx.customer_id)
    if name == "get_order":
        return _safe_order(_owned_order(args["order_id"], ctx))
    if name == "search_products":
        return service.search_products(**args)
    if name == "get_product":
        return _safe_product(service.get_product(args["sku"]))
    if name == "get_stock":
        return service.get_stock(args["sku"])
    if name == "delivery_quote":
        return service.delivery_quote(**args)
    if name == "create_return":
        _owned_order(args["order_id"], ctx)
        preview = _preview_return(args, ctx)
        if not preview.get("allowed"):
            raise ValueError(preview.get("reason", "Повернення не дозволено."))
        return service.create_return(**args)
    if name == "cancel_order":
        _owned_order(args["order_id"], ctx)
        return _safe_order(service.cancel_order(args["order_id"]))
    # Внутрішні функції доступні workflow, але не передаються моделі.
    if name == "preview_return":
        return _preview_return(args, ctx)
    if name == "preview_cancel":
        order = _owned_order(args["order_id"], ctx)
        if order.get("status") != "preparing":
            return {"allowed": False, "reason": "Скасувати можна лише замовлення зі статусом «Готується».", "status": order.get("status_label"), "status_code": order.get("status")}
        return {"allowed": True, "order": _safe_order(order), "status_code": order.get("status")}
    if name == "list_returns":
        _owned_order(args["order_id"], ctx)
        return service.list_returns(args["order_id"])
    raise KeyError(name)


def call(name: str, raw_arguments: str, ctx: Context) -> ToolResult:
    """Перевірити назву, JSON, схему та власника до виклику сервісу."""
    if name not in _SCHEMAS and name not in {"preview_return", "preview_cancel", "list_returns"}:
        return ToolResult("rejected", {"error": "unknown_tool", "message": "Ця операція недоступна."}, "Невідомий інструмент.")
    try:
        args = json.loads(raw_arguments or "{}")
    except (TypeError, json.JSONDecodeError):
        return ToolResult("rejected", {"error": "invalid_json", "message": "Аргументи інструмента мають бути коректним JSON."}, "Аргументи не є коректним JSON.")
    schema = _SCHEMAS.get(name)
    if schema is None:
        # Схеми внутрішніх інструментів теж перевіряються, але вони не
        # включаються до `specs()` і недоступні моделі.
        schema = _obj({"order_id": _ORDER, "sku": _SKU,
                       "reason": {"type": "string", "enum": list(service.RETURN_REASONS)},
                       "quantity": {"type": "integer", "minimum": 1, "maximum": 50}},
                      required=["order_id"] if name in {"preview_cancel", "list_returns"} else ["order_id", "sku", "reason", "quantity"])
    try:
        Draft202012Validator(schema).validate(args)
    except ValidationError as exc:
        message = f"Аргументи не відповідають схемі: {exc.message}"
        return ToolResult("rejected", {"error": "schema", "message": message}, message)
    try:
        result = _execute(name, args, ctx)
        status = "ok"
        reason = None
        content = result
    except PermissionError:
        status, reason = "rejected", "Замовлення не знайдено у вашому кабінеті."
        content = {"error": "not_available", "message": reason}
    except (service.ShopError, ValueError, KeyError) as exc:
        status, reason = "error", str(exc)
        code = getattr(exc, "code", "invalid_request")
        content = {"error": code, "message": str(exc)}
    except Exception:
        status, reason = "error", "Не вдалося виконати операцію через тимчасову помилку."
        content = {"error": "internal", "message": reason}
    return ToolResult(status, content, reason, args)
