from __future__ import annotations

from datetime import datetime, timedelta, timezone
import unittest

from flame_notifier import BridgeDecision, ContextBridge, sha256_text


NOW = datetime(2026, 8, 5, 18, 0, tzinfo=timezone.utc)


def valid_packet(**overrides):
    content = overrides.pop("source_content", "Grok observation: route A and route B disagree.")
    packet = {
        "schema_version": "grok-codex-context-packet-v0.1",
        "packet_id": "packet-001",
        "provider": "grok",
        "source_ref": "conversation:grok:example-001",
        "captured_at": "2026-08-05T17:00:00+00:00",
        "source_content": content,
        "source_sha256": sha256_text(content),
        "observation": ["Two route models disagree."],
        "interpretation": ["The disagreement may be horizon-dependent."],
        "proposal": ["Preserve both models for human review."],
        "authority": False,
        "human_review_required": True,
    }
    packet.update(overrides)
    return packet


class ContextBridgeTests(unittest.TestCase):
    def test_valid_packet_is_accepted_as_context(self) -> None:
        receipt = ContextBridge().review(valid_packet(), now=NOW)

        self.assertEqual(receipt.decision, BridgeDecision.ACCEPT_CONTEXT)
        self.assertEqual(receipt.provider, "grok")
        self.assertFalse(receipt.authority)
        self.assertTrue(receipt.human_review_required)
        self.assertFalse(receipt.may_call_provider)
        self.assertFalse(receipt.may_mutate_source)
        self.assertEqual(len(receipt.receipt_sha256), 64)

    def test_unknown_field_fails_closed(self) -> None:
        packet = valid_packet(callback_url="https://example.invalid/call-back")
        receipt = ContextBridge().review(packet, now=NOW)

        self.assertEqual(receipt.decision, BridgeDecision.REJECT)
        self.assertIn("unknown fields", receipt.reasons[0])

    def test_authority_escalation_is_rejected(self) -> None:
        receipt = ContextBridge().review(valid_packet(authority=True), now=NOW)

        self.assertEqual(receipt.decision, BridgeDecision.REJECT)
        self.assertIn("authority escalation", receipt.reasons[0])

    def test_source_hash_mismatch_is_rejected(self) -> None:
        receipt = ContextBridge().review(
            valid_packet(source_sha256="0" * 64),
            now=NOW,
        )

        self.assertEqual(receipt.decision, BridgeDecision.REJECT)
        self.assertIn("does not match", receipt.reasons[0])

    def test_stale_packet_is_held(self) -> None:
        packet = valid_packet(captured_at="2026-06-01T00:00:00+00:00")
        receipt = ContextBridge(stale_after=timedelta(days=30)).review(packet, now=NOW)

        self.assertEqual(receipt.decision, BridgeDecision.HOLD)
        self.assertTrue(receipt.stale)
        self.assertIn("stale", " ".join(receipt.reasons))

    def test_duplicate_packet_is_held(self) -> None:
        packet = valid_packet()
        receipt = ContextBridge().review(
            packet,
            now=NOW,
            seen_packet_ids=frozenset({"packet-001"}),
        )

        self.assertEqual(receipt.decision, BridgeDecision.HOLD)
        self.assertTrue(receipt.duplicate)

    def test_secret_shaped_content_is_redacted_before_output(self) -> None:
        secret = "provider token=ghp_abcdefghijklmnopqrstuvwxyz123456"
        receipt = ContextBridge().review(
            valid_packet(source_content=secret),
            now=NOW,
        )

        self.assertEqual(receipt.decision, BridgeDecision.HOLD)
        self.assertNotIn("ghp_", receipt.sanitized_source_content)
        self.assertIn("<REDACTED:", receipt.sanitized_source_content)
        self.assertIn("quarantined", " ".join(receipt.reasons))

    def test_malformed_packet_is_rejected(self) -> None:
        packet = valid_packet(observation="not-an-array")
        receipt = ContextBridge().review(packet, now=NOW)

        self.assertEqual(receipt.decision, BridgeDecision.REJECT)
        self.assertIn("observation", receipt.reasons[0])

    def test_identical_reviews_emit_identical_receipts(self) -> None:
        first = ContextBridge().review(valid_packet(), now=NOW)
        second = ContextBridge().review(valid_packet(), now=NOW)

        self.assertEqual(first.canonical_json(), second.canonical_json())
        self.assertEqual(first.receipt_sha256, second.receipt_sha256)


if __name__ == "__main__":
    unittest.main()
