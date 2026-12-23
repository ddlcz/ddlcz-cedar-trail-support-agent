"""Unit tests for PII redaction, structured JSON logging, and secret loading."""

from __future__ import annotations

import json
import logging
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from cedar_trail_support.logging_utils import JsonLogFormatter
from cedar_trail_support.pii import PiiRedactor, redact_text_local
from cedar_trail_support.secrets import SecretLoader


class TestPiiRedaction(unittest.TestCase):
    def test_redacts_common_pii_and_tokens(self) -> None:
        fake_key = "AIza" + "0" * 24
        raw = (
            "Email alex.rivera@example.com, phone (555) 019-2834, "
            f"SSN 000-00-0000, card 4000-0000-0000-0002, token {fake_key}"
        )
        scrubbed = redact_text_local(raw)
        self.assertIn("[REDACTED_EMAIL]", scrubbed)
        self.assertIn("[REDACTED_PHONE]", scrubbed)
        self.assertIn("[REDACTED_SSN]", scrubbed)
        self.assertIn("[REDACTED_CARD]", scrubbed)
        self.assertIn("[REDACTED_SECRET]", scrubbed)
        for sensitive in ("alex.rivera@example.com", "555", "000-00-0000", "4000", fake_key):
            self.assertNotIn(sensitive, scrubbed)

    def test_preserves_order_and_tracking_identifiers(self) -> None:
        text = "Order ORD-1001 shipped 2026-12-05 via TPX-90001122 (REF-12AB34CD)."
        self.assertEqual(redact_text_local(text), text)

    def test_dlp_mode_uses_client_and_falls_back_on_error(self) -> None:
        class FakeDlpClient:
            def deidentify_content(self, *, request: dict) -> SimpleNamespace:
                assert request["parent"] == "projects/demo-proj/locations/global"
                return SimpleNamespace(item=SimpleNamespace(value="hi [EMAIL_ADDRESS]"))

        redactor = PiiRedactor(
            mode="dlp",
            project_id="demo-proj",
            dlp_client=FakeDlpClient(),
        )
        self.assertEqual(redactor.redact_text("hi user@example.com"), "hi [EMAIL_ADDRESS]")

        class FailingDlpClient:
            def deidentify_content(self, *, request: dict) -> None:
                raise RuntimeError("offline")

        fallback_redactor = PiiRedactor(
            mode="dlp",
            project_id="demo-proj",
            dlp_client=FailingDlpClient(),
            fallback_to_local=True,
        )
        with self.assertLogs("cedar_trail_support.pii", level="WARNING"):
            result = fallback_redactor.redact_text("reach me at user@example.com")
        self.assertEqual(result, "reach me at [REDACTED_EMAIL]")

    def test_redact_object_handles_nested_structures(self) -> None:
        redactor = PiiRedactor(mode="local")
        payload = {"user": {"email": "a@example.com", "count": 2}, "notes": ["call 555-010-9999"]}
        scrubbed = redactor.redact_object(payload)
        self.assertEqual(scrubbed["user"]["email"], "[REDACTED_EMAIL]")
        self.assertEqual(scrubbed["user"]["count"], 2)
        self.assertEqual(scrubbed["notes"], ["call [REDACTED_PHONE]"])


class TestStructuredLogging(unittest.TestCase):
    def test_json_formatter_emits_valid_redacted_json(self) -> None:
        formatter = JsonLogFormatter(redactor=PiiRedactor(mode="local"), project_id="demo-proj")
        record = logging.LogRecord(
            name="cedar_trail_support.tools",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="Checked ticket for %s",
            args=("morgan@example.com",),
            exc_info=None,
        )
        record.event_type = "tool_intent"
        record.intended_args = {"note": "phone 555-011-2233"}

        parsed = json.loads(formatter.format(record))
        self.assertEqual(parsed["severity"], "INFO")
        self.assertEqual(parsed["event_type"], "tool_intent")
        self.assertEqual(parsed["message"], "Checked ticket for [REDACTED_EMAIL]")
        self.assertEqual(parsed["intended_args"]["note"], "phone [REDACTED_PHONE]")


class TestSecretLoader(unittest.TestCase):
    def test_secret_manager_access_and_validation(self) -> None:
        class FakeClient:
            def access_secret_version(self, *, request: dict) -> SimpleNamespace:
                assert request["name"].endswith("/versions/latest")
                return SimpleNamespace(payload=SimpleNamespace(data=b"resolved-value"))

        loader = SecretLoader(provider="secret_manager", client=FakeClient())
        value = loader.get_secret(
            env_var="GOOGLE_API_KEY",
            secret_resource="projects/demo/secrets/api-key/versions/latest",
        )
        self.assertEqual(value, "resolved-value")

        with self.assertRaises(ValueError):
            loader.access_secret_version("invalid-resource-name")

    def test_env_provider_and_required_flag(self) -> None:
        loader = SecretLoader(provider="env")
        with patch.dict(os.environ, {"DEMO_TEST_SECRET": "abc"}, clear=False):
            self.assertEqual(loader.get_secret(env_var="DEMO_TEST_SECRET"), "abc")
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(RuntimeError):
            loader.get_secret(env_var="MISSING_SECRET", required=True)


if __name__ == "__main__":
    unittest.main()
