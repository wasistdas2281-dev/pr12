"""Точний кеш результатів із TTL та атомарним файловим сховищем."""
from __future__ import annotations
import hashlib, json, os, tempfile, threading, time
from dataclasses import asdict
from pathlib import Path
from dotenv import load_dotenv
from .providers.base import Request, Result
load_dotenv()
ENABLED = os.getenv("CACHE_ENABLED", "1") == "1"
TTL_SECONDS = max(0.0, float(os.getenv("CACHE_TTL_SECONDS", "3600")))
MAX_ENTRIES = max(1, int(os.getenv("CACHE_MAX_ENTRIES", "500")))
CACHE_FILE = os.getenv("CACHE_FILE", "state/cache.json")
_lock = threading.RLock()
_entries: dict[str, dict] = {}
_hits = _misses = _bypassed = 0
_loaded = False

def settings() -> dict:
    return {"enabled": ENABLED, "ttl_seconds": TTL_SECONDS, "max_entries": MAX_ENTRIES, "file": CACHE_FILE or None}

def make_key(request: Request, prompt_version: str) -> str:
    relevant = {"provider": os.getenv("LLM_PROVIDER", "mock"), "model": request.model or os.getenv("LLM_MODEL", ""),
                "prompt_version": prompt_version, "messages": request.messages,
                "temperature": request.temperature, "max_tokens": request.max_tokens}
    payload = json.dumps(relevant, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

def _load() -> None:
    global _loaded, _entries
    if _loaded: return
    _loaded = True
    if not CACHE_FILE: return
    path = Path(CACHE_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict): _entries = data
    except (OSError, ValueError, TypeError):
        _entries = {}

def _save() -> None:
    if not CACHE_FILE: return
    path = Path(CACHE_FILE); path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(_entries, stream, ensure_ascii=False)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        try: os.unlink(tmp)
        except FileNotFoundError: pass

def _result_from(data: dict) -> Result:
    return Result(**{k: data.get(k) for k in Result.__dataclass_fields__ if k in data})

def get(key: str) -> Result | None:
    global _hits, _misses
    if not ENABLED: return None
    now = time.time()
    with _lock:
        _load(); entry = _entries.get(key)
        if not entry:
            _misses += 1; return None
        if now - float(entry.get("created", 0)) > TTL_SECONDS:
            _entries.pop(key, None); _misses += 1; _save(); return None
        _hits += 1
        try: return _result_from(entry["result"])
        except (TypeError, ValueError, KeyError):
            _entries.pop(key, None); _misses += 1; _save(); return None

def put(key: str, result: Result) -> None:
    if not ENABLED or result.fallback: return
    with _lock:
        _load()
        data = asdict(result)
        _entries[key] = {"created": time.time(), "result": data}
        # Видалити прострочене й найстаріше, щоб не рости безмежно.
        now = time.time()
        for old_key in list(_entries):
            if now - float(_entries[old_key].get("created", 0)) > TTL_SECONDS:
                _entries.pop(old_key, None)
        while len(_entries) > MAX_ENTRIES:
            oldest = min(_entries, key=lambda k: _entries[k].get("created", 0))
            _entries.pop(oldest, None)
        _save()

def bypassed() -> None:
    global _bypassed
    with _lock: _bypassed += 1

def stats() -> dict:
    with _lock:
        _load()
        now = time.time()
        valid = sum(1 for v in _entries.values() if now - float(v.get("created", 0)) <= TTL_SECONDS)
        return {"hits": _hits, "misses": _misses, "bypassed": _bypassed,
                "entries": valid, "enabled": ENABLED}
