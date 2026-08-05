from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from enum import StrEnum
import hashlib
import json
import re
from typing import Any, Mapping


class BridgeDecision(StrEnum):
    ACCEPT_CONTEXT = "ACCEPT_CONTEXT"
    HOLD = "HOLD"
    REJECT = "REJECT"


class PacketValidationError(ValueError):
    pass


_PACKET_FIELDS = frozenset(
    {
        "schema_version",
        "packet_id",
        "provider",
        "source_ref",
        "captured_at",
        "source_content",
        "source_sha256",
        "observation",
        "interpretation",
        "proposal",
        "authority",
        "human_review_required",
    }
)

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private-key",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
    ),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    (
        "secret-assignment",
        re.compile(
            r"(?i)\b(password|passwd|secret|token|api[_-]?key)\b\s*[:=]\s*['\"]?[^\s'\"]{8,}"
        ),
    ),
)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _parse_timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise PacketValidationError("captured_at must be a non-empty ISO-8601 string")
    normalized = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise PacketValidationError("captured_at is not valid ISO-8601") from exc
    if parsed.tzinfo is None:
        raise PacketValidationError("captured_at must include a timezone")
    return parsed.astimezone(timezone.utc)


def _string_tuple(value: Any, field: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise PacketValidationError(f"{field} must be an array of strings")
    if not all(isinstance(item, str) and item.strip() for item in value):
        raise PacketValidationError(f"{field} entries must be non-empty strings")
    return tuple(value)


def redact_secret_shaped_content(content: str) -> tuple[str, tuple[str, ...]]:
    redacted = content
    findings: list[str] = []
    for label, pattern in _SECRET_PATTERNS:
        if pattern.search(redacted):
            findings.append(label)
            redacted = pattern.sub(f"<REDACTED:{label}>", redacted)
    return redacted, tuple(sorted(set(findings)))


@dataclass(frozen=True, slots=True)
class ContextPacket:
    schema_version: str
    packet_id: str
    provider: str
    source_ref: str
    captured_at: datetime
    source_content: str
    source_sha256: str
    observation: tuple[str, ...]
    interpretation: tuple[str, ...]
    proposal: tuple[str, ...]
    authority: bool = False
    human_review_required: bool = True

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> "ContextPacket":
        if not isinstance(raw, Mapping):
            raise PacketValidationError("packet must be a JSON object")
        keys = frozenset(raw.keys())
        unknown = sorted(keys - _PACKET_FIELDS)
        missing = sorted(_PACKET_FIELDS - keys)
        if unknown:
            raise PacketValidationError(f"unknown fields: {', '.join(unknown)}")
        if missing:
            raise PacketValidationError(f"missing fields: {', '.join(missing)}")
        if raw["schema_version"] != "grok-codex-context-packet-v0.1":
            raise PacketValidationError("unsupported schema_version")
        for field in ("packet_id", "provider", "source_ref", "source_content"):
            if not isinstance(raw[field], str) or not raw[field].strip():
                raise PacketValidationError(f"{field} must be a non-empty string")
        source_sha256 = raw["source_sha256"]
        if not isinstance(source_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", source_sha256):
            raise PacketValidationError("source_sha256 must be a lowercase SHA-256 digest")
        if raw["authority"] is not False:
            raise PacketValidationError("authority escalation rejected")
        if raw["human_review_required"] is not True:
            raise PacketValidationError("human_review_required must remain true")
        return cls(
            schema_version=raw["schema_version"],
            packet_id=raw["packet_id"],
            provider=raw["provider"],
            source_ref=raw["source_ref"],
            captured_at=_parse_timestamp(raw["captured_at"]),
            source_content=raw["source_content"],
            source_sha256=source_sha256,
            observation=_string_tuple(raw["observation"], "observation"),
            interpretation=_string_tuple(raw["interpretation"], "interpretation"),
            proposal=_string_tuple(raw["proposal"], "proposal"),
        )


@dataclass(frozen=True, slots=True)
class BridgeReviewReceipt:
    schema_version: str
    packet_id: str
    decision: BridgeDecision
    reasons: tuple[str, ...]
    provider: str | None
    source_ref: str | None
    source_sha256: str | None
    sanitized_source_content: str
    sanitized_content_sha256: str
    duplicate: bool
    stale: bool
    authority: bool = False
    human_review_required: bool = True
    may_call_provider: bool = False
    may_mutate_source: bool = False
    receipt_sha256: str = ""

    def canonical_payload(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("receipt_sha256", None)
        return payload

    def canonical_json(self) -> str:
        return json.dumps(
            self.canonical_payload(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

    def with_digest(self) -> "BridgeReviewReceipt":
        digest = sha256_text(self.canonical_json())
        return replace(self, receipt_sha256=digest)


class ContextBridge:
    """Read-only provenance review membrane.

    It classifies supplied packets only. It cannot call either provider, mutate a
    source, persist secrets, execute proposals, or elevate authority.
    """

    def __init__(self, *, stale_after: timedelta = timedelta(days=30)) -> None:
        if stale_after <= timedelta(0):
            raise ValueError("stale_after must be positive")
        self.stale_after = stale_after

    def review(
        self,
        raw: Mapping[str, Any],
        *,
        now: datetime | None = None,
        seen_packet_ids: frozenset[str] = frozenset(),
        seen_source_hashes: frozenset[str] = frozenset(),
    ) -> BridgeReviewReceipt:
        now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        raw_content = raw.get("source_content", "") if isinstance(raw, Mapping) else ""
        if not isinstance(raw_content, str):
            raw_content = ""
        sanitized, secret_findings = redact_secret_shaped_content(raw_content)

        try:
            packet = ContextPacket.from_mapping(raw)
        except PacketValidationError as exc:
            return self._receipt(
                packet_id=self._safe_string(raw, "packet_id", "<unknown>"),
                decision=BridgeDecision.REJECT,
                reasons=(str(exc),),
                provider=self._safe_optional_string(raw, "provider"),
                source_ref=self._safe_optional_string(raw, "source_ref"),
                source_sha256=self._safe_optional_string(raw, "source_sha256"),
                sanitized=sanitized,
                duplicate=False,
                stale=False,
            )

        if sha256_text(packet.source_content) != packet.source_sha256:
            return self._receipt(
                packet_id=packet.packet_id,
                decision=BridgeDecision.REJECT,
                reasons=("source_sha256 does not match source_content",),
                provider=packet.provider,
                source_ref=packet.source_ref,
                source_sha256=packet.source_sha256,
                sanitized=sanitized,
                duplicate=False,
                stale=False,
            )

        duplicate = (
            packet.packet_id in seen_packet_ids
            or packet.source_sha256 in seen_source_hashes
        )
        stale = now_utc - packet.captured_at > self.stale_after

        hold_reasons: list[str] = []
        if secret_findings:
            hold_reasons.append(
                "secret-shaped content quarantined: " + ", ".join(secret_findings)
            )
        if duplicate:
            hold_reasons.append("duplicate packet or source hash")
        if stale:
            hold_reasons.append("packet is stale under configured review window")

        if hold_reasons:
            decision = BridgeDecision.HOLD
            reasons = tuple(hold_reasons)
        else:
            decision = BridgeDecision.ACCEPT_CONTEXT
            reasons = ("packet is attributable, current, unique, and non-authoritative",)

        return self._receipt(
            packet_id=packet.packet_id,
            decision=decision,
            reasons=reasons,
            provider=packet.provider,
            source_ref=packet.source_ref,
            source_sha256=packet.source_sha256,
            sanitized=sanitized,
            duplicate=duplicate,
            stale=stale,
        )

    @staticmethod
    def _safe_string(raw: Mapping[str, Any], key: str, fallback: str) -> str:
        value = raw.get(key) if isinstance(raw, Mapping) else None
        return value if isinstance(value, str) and value else fallback

    @staticmethod
    def _safe_optional_string(raw: Mapping[str, Any], key: str) -> str | None:
        value = raw.get(key) if isinstance(raw, Mapping) else None
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _receipt(
        *,
        packet_id: str,
        decision: BridgeDecision,
        reasons: tuple[str, ...],
        provider: str | None,
        source_ref: str | None,
        source_sha256: str | None,
        sanitized: str,
        duplicate: bool,
        stale: bool,
    ) -> BridgeReviewReceipt:
        return BridgeReviewReceipt(
            schema_version="grok-codex-bridge-review-v0.1",
            packet_id=packet_id,
            decision=decision,
            reasons=reasons,
            provider=provider,
            source_ref=source_ref,
            source_sha256=source_sha256,
            sanitized_source_content=sanitized,
            sanitized_content_sha256=sha256_text(sanitized),
            duplicate=duplicate,
            stale=stale,
        ).with_digest()
