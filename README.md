# Flame-notifier

Flame-notifier contains bounded continuity and repair primitives. The first implemented slice is the **Ouroboros repair engine v0.1**.

```text
failure or degraded state
→ preserve evidence
→ propose the smallest reversible repair
→ validate in isolation
→ retry inside fixed budgets
→ emit a deterministic receipt
→ REPAIRED | HOLD | EXHAUSTED
```

## Run the tests

```bash
python -m unittest discover -s tests -v
```

## Boundary

The engine does not write source files, mutate configuration, call external services, or grant execution authority. Persistent paths declared by a candidate fail closed unless a caller explicitly opts in, and persistent source changes still require human review.

> Devour the failure pattern, not the provenance. Rise with the receipt intact.
