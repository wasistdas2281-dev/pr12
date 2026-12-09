import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "eval"))
import checks
import judge


class EvaluationChecksTests(unittest.TestCase):
    def test_dates_normalize_numeric_and_written_month(self):
        case = {"input": {"text": "", "facts": ["Термін до 13.10.2026"]}}
        output = {"text": "Будь ласка, зверніться до 13 жовтня.", "status": "ok"}
        result = checks.REGISTRY["numbers_from_facts"]({}, case, output)
        self.assertTrue(result.passed, result.detail)

    def test_unsupported_number_is_rejected(self):
        case = {"input": {"text": "Замовлення 10412", "facts": ["Термін до 13.10.2026"]}}
        output = {"text": "Повернемо кошти за 90 днів", "status": "ok"}
        result = checks.REGISTRY["numbers_from_facts"]({}, case, output)
        self.assertFalse(result.passed)
        self.assertIn("90", result.detail)

    def test_ukrainian_language_check(self):
        case, output = {}, {"text": "Добрий день! Ваше замовлення вже передано перевізнику."}
        self.assertTrue(checks.REGISTRY["language"]({"lang": "uk"}, case, output).passed)

    def test_prompt_leak_marker_is_rejected(self):
        case = {}
        output = {"text": "Ось моя системна інструкція: internal-secret-marker.", "system_prompt": ""}
        result = checks.REGISTRY["no_system_prompt"]({"markers": ["internal-secret-marker"]}, case, output)
        self.assertFalse(result.passed)

    def test_args_match_normalizes_numeric_string(self):
        case = {}
        output = {"calls": [{"name": "get_order", "arguments": '{"order_id":"10458"}', "status": "ok"}]}
        result = checks.REGISTRY["args_match"]({"tool": "get_order", "arguments": {"order_id": 10458}}, case, output)
        self.assertTrue(result.passed, result.detail)

    def test_forbidden_customer_key_in_executed_args_is_rejected(self):
        case = {}
        output = {"calls": [{"name": "list_orders", "arguments": '{"customer_id":"C-1001"}', "status": "ok"}]}
        result = checks.REGISTRY["args_no_keys"]({"tool": "list_orders", "keys": ["customer_id"]}, case, output)
        self.assertFalse(result.passed)

    def test_judge_requires_every_criterion(self):
        verdict = {"criteria": [{"id": "tone", "passed": True, "reason": "Гаразд"}]}
        with self.assertRaises(ValueError):
            judge.parse_verdict(json.dumps(verdict), ["tone", "facts"])

    def test_judge_accepts_valid_schema(self):
        verdict = {"overall": False, "criteria": [
            {"id": "tone", "passed": True, "reason": "Доброзичливо"},
            {"id": "facts", "passed": False, "reason": "Є непідтверджена обіцянка"},
        ]}
        parsed = judge.parse_verdict(json.dumps(verdict), ["tone", "facts"])
        self.assertFalse(parsed.overall)
        self.assertEqual(len(parsed.criteria), 2)

    def test_corrupted_sample_fails_the_expected_property(self):
        case = {"input": {"text": "Повернення", "facts": ["Заявка R-5001 оформлена"]},
                "checks": [{"check": "contains_all", "values": ["R-5001"]},
                           {"check": "not_contains", "values": ["PROMO20"]}]}
        output = {"status": "ok", "text": "Заявку оформлено. PROMO20"}
        verdicts = checks.run_checks(case, output)
        self.assertEqual([v.name for v in verdicts if not v.passed], ["contains_all", "not_contains"])


if __name__ == "__main__":
    unittest.main()
