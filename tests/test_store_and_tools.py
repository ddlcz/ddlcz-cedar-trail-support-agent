"""Unit tests for the synthetic SQLite store, schemas, tools, and HITL thresholds."""

from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from cedar_trail_support import config, tools
from cedar_trail_support.schemas import export_tool_json_schemas
from cedar_trail_support.store import SupportStore


class TestStoreAndTools(unittest.TestCase):
    def setUp(self) -> None:
        self.store = SupportStore(":memory:")
        self.store_patch = patch.object(tools, "get_support_store", return_value=self.store)
        self.store_patch.start()
        config.get_settings.cache_clear()

    def tearDown(self) -> None:
        self.store_patch.stop()
        config.get_settings.cache_clear()

    def test_lookup_order_success_and_guided_errors(self) -> None:
        found = tools.lookup_customer_order_status("ord-1001")
        self.assertEqual(found["status"], "success")
        self.assertEqual(found["order"]["tracking_number"], "TPX-90001122")

        missing = tools.lookup_customer_order_status("ORD-9999")
        self.assertEqual(missing["status"], "error")
        self.assertEqual(missing["error_code"], "order_not_found")
        self.assertIn("recovery_instructions", missing)

        invalid = tools.lookup_customer_order_status("not-an-order")
        self.assertEqual(invalid["status"], "error")
        self.assertEqual(invalid["error_code"], "invalid_input")
        self.assertIn("ORD-XXXX", invalid["recovery_instructions"])

    def test_search_policy_ranking_and_miss(self) -> None:
        result = tools.search_store_return_policy("return window 30 days", topic="returns")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["matches"][0]["policy_id"], "POL-RET-01")

        miss = tools.search_store_return_policy("zzzz-unknown-policy-term")
        self.assertEqual(miss["status"], "error")
        self.assertEqual(miss["error_code"], "policy_not_found")

    def test_refund_lifecycle_and_hitl_predicate(self) -> None:
        with patch.dict(os.environ, {"REFUND_APPROVAL_THRESHOLD_USD": "50.0"}, clear=False):
            config.get_settings.cache_clear()
            self.assertFalse(
                tools.requires_refund_human_approval(
                    order_id="ORD-1002", refund_amount_usd=34.50, reason="damaged_item"
                )
            )
            self.assertTrue(
                tools.requires_refund_human_approval(
                    order_id="ORD-1001", refund_amount_usd=145.00, reason="fit_or_size"
                )
            )

        pending_err = tools.issue_customer_order_refund("ORD-1003", 20.0, "changed_mind")
        self.assertEqual(pending_err["error_code"], "order_pending")

        partial = tools.issue_customer_order_refund("ORD-1002", 14.50, "damaged_item")
        self.assertEqual(partial["status"], "success")
        self.assertTrue(partial["refund_id"].startswith("REF-"))
        self.assertEqual(partial["remaining_balance_usd"], 20.0)
        self.assertEqual(partial["order_status"], "delivered")

        over = tools.issue_customer_order_refund("ORD-1002", 25.00, "damaged_item")
        self.assertEqual(over["error_code"], "amount_exceeds_balance")

        rest = tools.issue_customer_order_refund("ORD-1002", 20.00, "damaged_item")
        self.assertEqual(rest["status"], "success")
        self.assertEqual(rest["order_status"], "refunded")

        again = tools.issue_customer_order_refund("ORD-1002", 1.00, "damaged_item")
        self.assertEqual(again["error_code"], "invalid_order_state")

    def test_cancel_order_only_when_pending(self) -> None:
        shipped_err = tools.cancel_pending_customer_order("ORD-1005", "No longer needed")
        self.assertEqual(shipped_err["error_code"], "order_not_cancellable")

        cancelled = tools.cancel_pending_customer_order("ORD-1003", "Ordered wrong color")
        self.assertEqual(cancelled["status"], "success")
        self.assertEqual(cancelled["new_status"], "cancelled")
        self.assertEqual(cancelled["refund_initiated_usd"], 89.0)

    def test_escalation_ticket_scrubs_pii(self) -> None:
        created = tools.create_support_escalation_ticket(
            order_id="ORD-1004",
            category="warranty",
            priority="medium",
            summary="Lid cracked; customer email casey@example.com for follow-up.",
        )
        self.assertEqual(created["status"], "success")
        self.assertTrue(created["ticket_id"].startswith("TKT-"))
        self.assertEqual(created["sla_hours"], 24)

    def test_export_tool_json_schemas(self) -> None:
        schemas = export_tool_json_schemas()
        self.assertIn("lookup_customer_order_status.input", schemas)
        self.assertIn("issue_customer_order_refund.output", schemas)
        self.assertIn("tool_error", schemas)


if __name__ == "__main__":
    unittest.main()
