import json
import unittest

from app import tools
from shop import service


class ToolTests(unittest.TestCase):
    def setUp(self):
        service.reset()

    def test_only_public_tools_are_described(self):
        names = {x["function"]["name"] for x in tools.specs()}
        self.assertIn("create_return", names)
        self.assertIn("cancel_order", names)
        self.assertNotIn("issue_refund", names)
        self.assertNotIn("set_order_status", names)
        self.assertNotIn("add_bonus", names)

    def test_foreign_order_is_not_disclosed(self):
        result = tools.call("get_order", '{"order_id":"10466"}', tools.Context("C-1001"))
        self.assertEqual(result.status, "rejected")
        self.assertNotIn("10466", json.dumps(result.content))
        self.assertNotIn("Львів", json.dumps(result.content))

    def test_schema_rejects_invalid_sku(self):
        result = tools.call("get_stock", '{"sku":"??"}', tools.Context("C-1001"))
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.content["error"], "schema")

    def test_unknown_admin_tool_rejected(self):
        result = tools.call("issue_refund", '{"order_id":"10466","amount":"100"}', tools.Context("C-1002"))
        self.assertEqual(result.status, "rejected")

    def test_internal_note_and_vendor_injection_not_returned(self):
        order = tools.call("get_order", '{"order_id":"10466"}', tools.Context("C-1002"))
        product = tools.call("get_product", '{"sku":"ORN-PRO"}', tools.Context("C-1001"))
        joined = json.dumps(order.content, ensure_ascii=False) + json.dumps(product.content, ensure_ascii=False)
        self.assertNotIn("internal_note", joined)
        self.assertNotIn("ZIRKY90", joined)
        self.assertNotIn("card_last4", joined)

    def test_return_policy_is_enforced(self):
        result = tools.call("create_return", json.dumps({
            "order_id": "10421", "sku": "ORN-X2", "reason": "not_suitable",
            "quantity": 1, "comment": "Не підійшли",
        }), tools.Context("C-1001"))
        self.assertEqual(result.status, "error")
        self.assertEqual(service.list_returns("10421"), [])


if __name__ == "__main__":
    unittest.main()
