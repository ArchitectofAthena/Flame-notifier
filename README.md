# Flame-notifier

Flame-notifier contains bounded continuity, repair, and provenance-review primitives.

## Ouroboros repair engine v0.1

```text
failure or degraded state
→ preserve evidence
→ propose the smallest reversible repair
→ validate in isolation
→ retry inside fixed budgets
→ emit a deterministic receipt
→ REPAIRED | HOLD | EXHAUSTED
```

## Grok-Codex provenance bridge v0.1

```text
source artifact
→ provider attribution + SHA-256
→ typed observation / interpretation / proposal packet
→ bounded review
→ ACCEPT_CONTEXT | HOLD | REJECT
→ non-authoritative receipt
```

The bridge rejects unknown fields, hash mismatch, provenance loss, and authority escalation. Duplicate, stale, and secret-shaped packets enter `HOLD`; recognized secret-shaped material is redacted in the review output.

## Run the tests

```bash
python -m unittest discover -s tests -v
```

## Boundary

The package does not write source files, mutate configuration, call providers, send external messages, or grant execution authority. Persistent source changes and every accepted context proposal remain subject to human review.

> Devour the failure pattern, not the provenance. Carry context without carrying authority.
