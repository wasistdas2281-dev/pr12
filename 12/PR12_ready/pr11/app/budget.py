"""Денний бюджет у USD з атомарним станом і резервуванням."""
from __future__ import annotations
import datetime as dt, json, os, tempfile, threading, uuid
from pathlib import Path
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
import logging
load_dotenv()
DAILY_USD = max(0.0, float(os.getenv("BUDGET_DAILY_USD", "1.00")))
WARN_AT = min(1.0, max(0.0, float(os.getenv("BUDGET_WARN_AT", "0.8"))))
BUDGET_FILE = os.getenv("BUDGET_FILE", "state/budget.json")
TZ_NAME = os.getenv("BUDGET_TIMEZONE", "Europe/Kyiv")
_lock = threading.RLock()
_log = logging.getLogger("app.budget")
class BudgetExceeded(Exception):
    def __init__(self, spent: float, limit: float, resets_at: str):
        super().__init__(f"Денний ліміт {limit:.2f} USD вичерпано; витрачено {spent:.6f} USD. Відновиться {resets_at}.")
        self.spent, self.limit, self.resets_at = spent, limit, resets_at

def _now() -> dt.datetime:
    try: return dt.datetime.now(ZoneInfo(TZ_NAME))
    except Exception: return dt.datetime.now().astimezone()
def _reset_at(now: dt.datetime) -> str:
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)).isoformat()
def _default(now: dt.datetime) -> dict:
    return {"day": now.date().isoformat(), "spent": 0.0, "reserved": {}, "warning_logged": False, "updated_at": now.isoformat()}
def _read(now: dt.datetime) -> dict:
    path = Path(BUDGET_FILE)
    try: data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError): data = _default(now)
    if data.get("day") != now.date().isoformat(): data = _default(now)
    data.setdefault("reserved", {})
    return data
def _write(data: dict) -> None:
    path = Path(BUDGET_FILE); path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try: os.unlink(tmp)
        except FileNotFoundError: pass

def settings() -> dict:
    return {"daily_usd": DAILY_USD, "warn_at": WARN_AT, "file": BUDGET_FILE, "timezone": TZ_NAME}

def reserve(expected_cost: float = 0.0) -> str:
    """Атомарно резервує очікувану суму перед платною спробою."""
    expected = max(0.0, float(expected_cost or 0.0)); now = _now()
    with _lock:
        data = _read(now); spent = float(data.get("spent", 0.0)); reserved = data["reserved"]
        held = sum(float(v) for v in reserved.values())
        if spent + held + expected > DAILY_USD + 1e-12:
            raise BudgetExceeded(spent + held, DAILY_USD, _reset_at(now))
        token = uuid.uuid4().hex
        reserved[token] = expected; data["updated_at"] = now.isoformat(); _write(data)
        return token

def check(expected_cost: float | None = None) -> None:
    now = _now()
    with _lock:
        data = _read(now); spent = float(data.get("spent", 0.0)); held = sum(float(v) for v in data.get("reserved", {}).values())
        if spent + held + max(0.0, float(expected_cost or 0.0)) > DAILY_USD + 1e-12:
            raise BudgetExceeded(spent + held, DAILY_USD, _reset_at(now))

def record(cost: float | None, reservation_id: str | None = None) -> None:
    """Зняти резерв і записати фактичну або оцінену вартість."""
    now = _now()
    with _lock:
        data = _read(now)
        if reservation_id: data.setdefault("reserved", {}).pop(reservation_id, None)
        if cost is not None: data["spent"] = round(float(data.get("spent", 0.0)) + max(0.0, float(cost)), 8)
        data["updated_at"] = now.isoformat()
        if DAILY_USD > 0 and not data.get("warning_logged") and data["spent"] / DAILY_USD >= WARN_AT:
            data["warning_logged"] = True
            _log.warning("budget.warning", extra={"day": data["day"], "spent": data["spent"],
                                                    "limit": DAILY_USD, "warn_at": WARN_AT,
                                                    "remaining": max(0.0, DAILY_USD - data["spent"])})
        _write(data)

def status() -> dict:
    now = _now()
    with _lock:
        data = _read(now); spent = float(data.get("spent", 0.0)); reserved = sum(float(v) for v in data.get("reserved", {}).values())
        remaining = max(0.0, DAILY_USD - spent - reserved)
        warning = DAILY_USD > 0 and spent / DAILY_USD >= WARN_AT
        return {"day": data["day"], "spent": round(spent, 8), "reserved": round(reserved, 8),
                "limit": DAILY_USD, "remaining": round(remaining, 8), "warning": warning,
                "exceeded": spent + reserved >= DAILY_USD, "resets_at": _reset_at(now)}
