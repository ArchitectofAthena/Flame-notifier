# Grok-Codex Provenance Bridge v0.1

## Purpose

Carry provider-attributed context into a bounded review membrane without merging provider identity, inheriting authority, or creating a reverse execution channel.

```text
source artifact
→ provider attribution
→ source SHA-256
→ typed context packet
→ strict review
→ ACCEPT_CONTEXT | HOLD | REJECT
→ deterministic review receipt
```

## Packet layers

Every packet keeps three fields distinct:

- `observation`: what the source directly supplied or displayed;
- `interpretation`: a model or human reading of that material;
- `proposal`: a suggested next step that remains non-authoritative.

Agreement, repetition, confidence, or provider identity never promotes a proposal into a command.

## Decisions

### `ACCEPT_CONTEXT`

The packet is well-formed, current, unique under the caller's seen sets, source-hash consistent, non-authoritative, and contains no recognized secret-shaped material.

### `HOLD`

The packet is attributable but requires review because it is stale, duplicated, or contains secret-shaped content. Secrets are redacted in the returned receipt before any caller chooses whether to persist it.

### `REJECT`

The packet is malformed, contains unknown fields, loses provenance, mismatches its source hash, attempts authority escalation, or removes the human-review requirement.

## Read-only adapter

`examples/read_only_context_adapter.py` reads one local JSON packet and prints one review receipt to stdout. It has no provider callback, network request, source mutation, or persistence path.

## Security posture

Recognized secret-shaped forms include private-key blocks, common provider/API token prefixes, AWS access keys, and explicit password/token/key assignments. This is a fail-safe screening membrane, not a complete secret-detection system. Callers should retain platform secret scanning and repository protections.

## Determinism

Review receipt hashes exclude wall-clock generation timestamps. Given the same packet, configured staleness window, review time, and seen sets, the bridge reproduces the same canonical receipt.

## Boundaries

```text
provider output != command
context transfer != identity merge
agreement != truth
repetition != authority
bridge != reverse execution channel
```

Every review receipt preserves:

```json
{
  "authority": false,
  "human_review_required": true,
  "may_call_provider": false,
  "may_mutate_source": false
}
```

No plaintext secret persistence, credential transfer, external messaging, source mutation, wallet, signing, trading, execution, capital movement, autonomous promotion, or merge authority is present.
