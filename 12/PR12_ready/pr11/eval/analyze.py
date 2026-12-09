"""Аналіз JSONL-журналу: повільні, збої, повтори, витрати й кеш."""
from __future__ import annotations
import argparse, json, statistics
from collections import Counter, defaultdict
from pathlib import Path


def read_events(path: Path) -> list[dict]:
    events = []
    if not path.exists(): return events
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip(): continue
        try: events.append(json.loads(line))
        except json.JSONDecodeError: print(f"пропущено невалідний JSON у рядку {line_no}")
    return events

def percentile(values: list[float], q: float) -> float | None:
    if not values: return None
    arr = sorted(values)
    index = max(0, min(len(arr)-1, int(round((q/100)*(len(arr)-1)))))
    return round(arr[index], 2)

def _attempts(events: list[dict]) -> list[dict]:
    return [e for e in events if e.get("event") == "llm.attempt"]

def slow(events: list[dict], limit: int = 10) -> dict:
    rows = _attempts(events)
    durations = [float(x.get("duration_ms")) for x in rows if isinstance(x.get("duration_ms"), (int, float))]
    return {"count": len(durations), "median_ms": round(statistics.median(durations), 2) if durations else None,
            "p95_ms": percentile(durations, 95), "slowest": sorted(rows, key=lambda x: float(x.get("duration_ms") or 0), reverse=True)[:limit]}

def failed(events: list[dict]) -> dict:
    rows = [x for x in _attempts(events) if x.get("status") != "ok"]
    return {"count": len(rows), "by_kind": dict(Counter(str(x.get("kind") or "unknown") for x in rows)), "items": rows}

def repeated(events: list[dict]) -> dict:
    by_key = defaultdict(list); by_draft = defaultdict(list)
    for row in _attempts(events):
        if row.get("cache_key"): by_key[row["cache_key"]].append(row)
        if row.get("draft_id"): by_draft[row["draft_id"]].append(row)
    repeated_keys = {k: v for k, v in by_key.items() if len(v) > 1}
    repeated_drafts = {k: v for k, v in by_draft.items() if len(v) > 1}
    return {"same_cache_key": len(repeated_keys), "same_draft_multiple_attempts": len(repeated_drafts),
            "cache_key_groups": repeated_keys, "draft_groups": repeated_drafts}

def spend(events: list[dict]) -> dict:
    daily = defaultdict(float); models = defaultdict(float); estimated = 0
    for row in _attempts(events):
        cost = row.get("cost")
        if isinstance(cost, (int, float)):
            day = str(row.get("ts", ""))[:10] or "unknown"
            daily[day] += float(cost); models[str(row.get("model") or "unknown")] += float(cost)
        if row.get("cost_estimated"): estimated += 1
    return {"by_day": {k: round(v, 8) for k, v in sorted(daily.items())},
            "by_model": {k: round(v, 8) for k, v in sorted(models.items())},
            "total_usd": round(sum(daily.values()), 8), "estimated_attempts": estimated}

def cache_report(events: list[dict]) -> dict:
    hits = sum(1 for e in events if e.get("event") == "cache.hit")
    attempts = len(_attempts(events))
    return {"hits": hits, "provider_attempts": attempts,
            "hit_share_of_cache_events": round(hits / max(1, hits + sum(1 for e in events if e.get("event") == "cache.miss")), 4)}

def analyze(path: Path) -> dict:
    events = read_events(path)
    return {"source": str(path), "events": len(events), "attempts": len(_attempts(events)),
            "slow": slow(events), "failed": failed(events), "repeated": repeated(events),
            "spend": spend(events), "cache": cache_report(events)}

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", default="logs/app.jsonl", help="шлях до JSONL-журналу")
    parser.add_argument("--out", default="eval/analysis.json", help="файл звіту JSON")
    args = parser.parse_args()
    report = analyze(Path(args.log)); Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nЗвіт записано: {args.out}")
    return 0
if __name__ == "__main__": raise SystemExit(main())
