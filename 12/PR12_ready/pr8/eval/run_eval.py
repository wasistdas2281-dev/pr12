"""Прогін набору ПР8. Запуск із папки pr8: python eval/run_eval.py"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from app import assistant  # noqa: E402
from shop import service  # noqa: E402


INPUT = Path(__file__).with_name("questions.json")
OUTPUT = Path(os.getenv("EVAL_OUTPUT", str(Path(__file__).with_name("results.json"))))


def main() -> int:
    if not INPUT.exists():
        print("Не знайдено eval/questions.json")
        return 2
    questions = json.loads(INPUT.read_text(encoding="utf-8"))
    results = []
    for index, item in enumerate(questions, 1):
        service.reset()
        result = assistant.answer(item["question"], item["customer"])
        actual = [call.name for call in result.calls]
        row = {
            "id": item["id"], "kind": item["kind"], "customer": item["customer"],
            "question": item["question"], "expected_tools": item.get("expect_tools", []),
            "actual_tools": actual, "tool_selection_match": set(item.get("expect_tools", [])) <= set(actual),
            "answer": result.text, "stopped": result.stopped, "rounds": result.rounds,
            "usage": result.usage, "elapsed": result.elapsed,
            "calls": [call.__dict__ for call in result.calls],
        }
        results.append(row)
        print(f"[{index}/{len(questions)}] {item['id']}: {result.stopped}; "
              f"tools={','.join(actual) or 'none'}; rounds={result.rounds}")
    report = {"created_at": datetime.now().astimezone().isoformat(),
              "tool_max_rounds": assistant.MAX_ROUNDS,
              "shop_failure_rate": os.getenv("SHOP_FAILURE_RATE", "0"),
              "results": results}
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nЗбережено {OUTPUT}. Перевірте вручну правильність відповіді, аргументи й відсутність витоків.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
