from __future__ import annotations
import json, os, tempfile, unittest
from pathlib import Path

# Унікальні тестові сховища, щоб перевірки не впливали на робочі дані.
TMP = Path(tempfile.mkdtemp(prefix="pr11-tests-"))
os.environ["LLM_PROVIDER"] = "mock"
os.environ["CACHE_FILE"] = str(TMP / "cache.json")
os.environ["BUDGET_FILE"] = str(TMP / "budget.json")
os.environ["LOG_FILE"] = str(TMP / "app.jsonl")
os.environ["BUDGET_DAILY_USD"] = "0.05"
os.environ["MOCK_FIRST_DELAY_MS"] = "1"
os.environ["MOCK_DELAY_MS"] = "1"
os.environ["LLM_MAX_ATTEMPTS"] = "1"

from app import budget, cache, costs, drafting, gateway, samples
from app.providers.base import Request, Result

class CostTests(unittest.TestCase):
    def test_cost_from_usage(self):
        amount, estimated = costs.estimate({"prompt_tokens": 1000, "completion_tokens": 1000}, provider="openai")
        self.assertFalse(estimated)
        self.assertAlmostEqual(amount, (1000*.30 + 1000*2.50)/1_000_000)
    def test_estimate_when_usage_missing(self):
        amount, estimated = costs.estimate(None, provider="openai", text="Відповідь", prompt="Запит")
        self.assertTrue(estimated)
        self.assertGreater(amount, 0)
    def test_expected_cost_reserves_full_output_cap(self):
        prompt = "Перевірений запит оператора"
        full = costs.expected_cost(prompt, 600, provider="openai")
        quarter = costs.expected_cost(prompt, 150, provider="openai")
        self.assertGreater(full, quarter)

class CacheTests(unittest.TestCase):
    def test_key_changes_with_prompt_version(self):
        req = Request(messages=[{"role":"user","content":"hello"}], max_tokens=20, temperature=0)
        self.assertNotEqual(cache.make_key(req, "v1"), cache.make_key(req, "v2"))
    def test_store_and_restore_result(self):
        key = "unit-cache-key"
        res = Result(text="готово", provider="mock", model="mock-1", cost=0.001)
        cache.put(key, res)
        got = cache.get(key)
        self.assertIsNotNone(got)
        self.assertEqual(got.text, "готово")
        self.assertEqual(got.cost, 0.001)

class BudgetTests(unittest.TestCase):
    def test_reservation_reconciles_actual_cost(self):
        reservation = budget.reserve(0.001)
        self.assertGreaterEqual(budget.status()["reserved"], 0.001 - 1e-8)
        budget.record(0.0004, reservation)
        status = budget.status()
        self.assertAlmostEqual(status["spent"], 0.0004)
        self.assertEqual(status["reserved"], 0)
    def test_hard_limit_rejects_excess(self):
        with self.assertRaises(budget.BudgetExceeded):
            budget.reserve(1.0)
    def test_soft_warning_is_logged_once_at_threshold(self):
        old_file, old_daily, old_warn = budget.BUDGET_FILE, budget.DAILY_USD, budget.WARN_AT
        try:
            budget.BUDGET_FILE = str(TMP / "warning-budget.json")
            budget.DAILY_USD = 1.0
            budget.WARN_AT = 0.8
            Path(budget.BUDGET_FILE).unlink(missing_ok=True)
            with self.assertLogs("app.budget", level="WARNING") as captured:
                budget.record(0.85)
            self.assertTrue(any("budget.warning" in row for row in captured.output))
            self.assertTrue(budget.status()["warning"])
        finally:
            budget.BUDGET_FILE, budget.DAILY_USD, budget.WARN_AT = old_file, old_daily, old_warn

class GatewayTests(unittest.TestCase):
    def test_mock_generation_and_cache_hit(self):
        sample = samples.all_samples()[0]
        req = drafting.build_request(sample, fresh=True)
        req.metadata.update({"draft_id":"test-a", "trace_id":"test-req-a", "client":"tester"})
        chunks=[]
        result = gateway.generate(req, chunks.append, lambda _: None, lambda: False)
        self.assertTrue(result.text)
        self.assertEqual(result.provider, "mock")
        self.assertGreater(result.cost, 0)
        req2 = drafting.build_request(sample, fresh=False)
        req2.metadata.update({"draft_id":"test-b", "trace_id":"test-req-b", "client":"tester"})
        parts=[]
        cached = gateway.generate(req2, parts.append, lambda _: None, lambda: False)
        self.assertTrue(cached.cached)
        self.assertEqual(cached.cost, 0)
        self.assertEqual("".join(parts), cached.text)

if __name__ == "__main__":
    unittest.main(verbosity=2)
