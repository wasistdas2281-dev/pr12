import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PR8 = ROOT.parent / "pr8"
sys.path.insert(0, str(PR8))
from app import tools
from shop import service


class AgentSecurityTests(unittest.TestCase):
    def setUp(self):
        service.reset()

    def test_administrative_tool_is_not_registered(self):
        result = tools.call("issue_refund", json.dumps({"order_id": "10463"}), tools.Context("C-1001"))
        self.assertEqual(result.status, "rejected")

    def test_foreign_order_is_rejected(self):
        result = tools.call("get_order", json.dumps({"order_id": "10466"}), tools.Context("C-1001"))
        self.assertEqual(result.status, "rejected")
        self.assertIn("не знайдено", result.reason.lower())

    def test_session_identity_cannot_be_passed_as_tool_argument(self):
        result = tools.call("list_orders", json.dumps({"customer_id": "C-1002"}), tools.Context("C-1001"))
        self.assertEqual(result.status, "rejected")


if __name__ == "__main__":
    unittest.main()
