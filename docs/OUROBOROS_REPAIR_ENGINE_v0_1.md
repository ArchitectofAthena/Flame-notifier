# Ouroboros Repair Engine v0.1

## Purpose

Provide a bounded, reversible repair loop for degraded Flame-notifier state without turning recovery into autonomous self-rewriting.

## Operator contract

The caller supplies:

- a typed `FaultRecord` with preserved evidence lineage;
- the degraded state;
- the last verified state;
- a proposer that returns one bounded `RepairCandidate` at a time;
- an applier that operates on an isolated copy;
- a validator;
- an optional rollback adapter.

The engine supplies:

- retry and timeout enforcement;
- rollback after rejected, failed, invalid, or timed-out attempts;
- explicit `REPAIRED`, `HOLD`, or `EXHAUSTED` termination;
- deterministic SHA-256 repair receipts;
- authority false and human-review-required posture.

## Outcome semantics

### `REPAIRED`

A candidate was applied to an isolated state and passed validation before either budget expired.

### `HOLD`

No bounded repair should proceed. This occurs when the fault is marked non-repairable or the proposer returns no candidate.

### `EXHAUSTED`

The retry budget or timeout budget was consumed without a valid repair.

## Persistent-change boundary

Candidates may declare `persistent_paths`. They are rejected by default. Setting `allow_persistent_changes=True` only allows the supplied applier to evaluate such a candidate; it does not remove the receipt's `human_review_required: true` posture and does not itself write anything.

## Determinism

Receipt hashes exclude wall-clock timestamps and depend only on the fault, configured budgets, observed attempt sequence, outcome, and canonical final-state hash. Identical runs with identical injected clocks and callbacks reproduce the same receipt.

## Failure handling

```text
candidate rejected or apply fails or validation fails
→ preserve attempt evidence
→ rollback to last verified state
→ continue only while budgets remain
→ HOLD or EXHAUSTED instead of infinite recursion
```

## Non-authority

```text
repair != self-promotion
retry != infinite recursion
receipt != command authority
failure evidence != permission to rewrite everything
```

No wallet, signing, transaction, trading, capital, credential export, public-bind expansion, autonomous merge, or destructive mutation authority is present in this module.
