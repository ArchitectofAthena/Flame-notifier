from __future__ import annotations

import unittest

from flame_notifier import (
    AttemptStatus,
    FaultRecord,
    OuroborosRepairEngine,
    RepairCandidate,
    RepairOutcome,
)


FAULT = FaultRecord(
    fault_id="fault-001",
    fault_class="degraded_state",
    summary="service health check failed",
    evidence_hash="a" * 64,
)


class SequenceClock:
    def __init__(self, values: list[float]) -> None:
        self._values = iter(values)
        self._last = values[-1]

    def __call__(self) -> float:
        try:
            self._last = next(self._values)
        except StopIteration:
            pass
        return self._last


class OuroborosRepairEngineTests(unittest.TestCase):
    def test_successful_recovery_returns_repaired_receipt(self) -> None:
        engine = OuroborosRepairEngine[dict](
            retry_budget=2,
            timeout_budget_seconds=5,
            clock=SequenceClock([0, 0, 0]),
        )

        result = engine.run(
            fault=FAULT,
            degraded_state={"healthy": False, "generation": 2},
            last_verified_state={"healthy": True, "generation": 1},
            propose=lambda *_: RepairCandidate("candidate-1", "restore health"),
            apply=lambda _candidate, state: {**state, "healthy": True},
            validate=lambda state: state["healthy"] is True,
        )

        self.assertEqual(result.receipt.outcome, RepairOutcome.REPAIRED)
        self.assertTrue(result.state["healthy"])
        self.assertEqual(result.receipt.attempts[0].status, AttemptStatus.APPLIED)
        self.assertFalse(result.receipt.attempts[0].rolled_back)
        self.assertFalse(result.receipt.authority)
        self.assertTrue(result.receipt.human_review_required)
        self.assertEqual(len(result.receipt.receipt_sha256), 64)

    def test_repeated_invalid_repairs_exhaust_and_rollback(self) -> None:
        engine = OuroborosRepairEngine[dict](
            retry_budget=2,
            timeout_budget_seconds=5,
            clock=SequenceClock([0, 0, 0, 0, 0]),
        )
        baseline = {"healthy": True, "generation": 1}

        result = engine.run(
            fault=FAULT,
            degraded_state={"healthy": False, "generation": 2},
            last_verified_state=baseline,
            propose=lambda _fault, index, _state: RepairCandidate(
                f"candidate-{index}", "invalid repair"
            ),
            apply=lambda _candidate, state: {**state, "healthy": False},
            validate=lambda state: state["healthy"] is True,
        )

        self.assertEqual(result.receipt.outcome, RepairOutcome.EXHAUSTED)
        self.assertEqual(result.state, baseline)
        self.assertEqual(len(result.receipt.attempts), 2)
        self.assertTrue(all(a.status is AttemptStatus.INVALID for a in result.receipt.attempts))
        self.assertTrue(all(a.rolled_back for a in result.receipt.attempts))

    def test_persistent_mutation_is_rejected_by_default(self) -> None:
        engine = OuroborosRepairEngine[dict](
            retry_budget=1,
            timeout_budget_seconds=5,
            clock=SequenceClock([0, 0]),
        )
        baseline = {"healthy": True}

        result = engine.run(
            fault=FAULT,
            degraded_state={"healthy": False},
            last_verified_state=baseline,
            propose=lambda *_: RepairCandidate(
                "candidate-persistent",
                "rewrite configuration",
                persistent_paths=("config/runtime.yaml",),
            ),
            apply=lambda _candidate, state: {**state, "healthy": True},
            validate=lambda state: state["healthy"] is True,
        )

        self.assertEqual(result.receipt.outcome, RepairOutcome.EXHAUSTED)
        self.assertEqual(result.state, baseline)
        self.assertEqual(
            result.receipt.attempts[0].status,
            AttemptStatus.REJECTED_PERSISTENT_CHANGE,
        )

    def test_unrepairable_fault_enters_hold_without_attempt(self) -> None:
        engine = OuroborosRepairEngine[dict](
            retry_budget=2,
            timeout_budget_seconds=5,
            clock=SequenceClock([0]),
        )
        fault = FaultRecord(
            fault_id="fault-002",
            fault_class="unknown",
            summary="no bounded repair is known",
            evidence_hash="b" * 64,
            repairable=False,
        )
        baseline = {"healthy": True}

        result = engine.run(
            fault=fault,
            degraded_state={"healthy": False},
            last_verified_state=baseline,
            propose=lambda *_: None,
            apply=lambda _candidate, state: state,
            validate=lambda _state: False,
        )

        self.assertEqual(result.receipt.outcome, RepairOutcome.HOLD)
        self.assertEqual(result.receipt.attempts, ())
        self.assertEqual(result.state, baseline)

    def test_timeout_exhausts_and_rolls_back(self) -> None:
        engine = OuroborosRepairEngine[dict](
            retry_budget=2,
            timeout_budget_seconds=1,
            clock=SequenceClock([0, 0, 2]),
        )
        baseline = {"healthy": True}

        result = engine.run(
            fault=FAULT,
            degraded_state={"healthy": False},
            last_verified_state=baseline,
            propose=lambda *_: RepairCandidate("candidate-slow", "slow repair"),
            apply=lambda _candidate, state: {**state, "healthy": True},
            validate=lambda state: state["healthy"] is True,
        )

        self.assertEqual(result.receipt.outcome, RepairOutcome.EXHAUSTED)
        self.assertEqual(result.state, baseline)
        self.assertEqual(result.receipt.attempts[0].status, AttemptStatus.TIMED_OUT)
        self.assertTrue(result.receipt.attempts[0].rolled_back)

    def test_apply_exception_becomes_evidence_and_rolls_back(self) -> None:
        engine = OuroborosRepairEngine[dict](
            retry_budget=1,
            timeout_budget_seconds=5,
            clock=SequenceClock([0, 0]),
        )
        baseline = {"healthy": True}

        def explode(_candidate: RepairCandidate, _state: dict) -> dict:
            raise RuntimeError("repair failed")

        result = engine.run(
            fault=FAULT,
            degraded_state={"healthy": False},
            last_verified_state=baseline,
            propose=lambda *_: RepairCandidate("candidate-bad", "raises"),
            apply=explode,
            validate=lambda _state: False,
        )

        self.assertEqual(result.receipt.outcome, RepairOutcome.EXHAUSTED)
        self.assertEqual(result.state, baseline)
        self.assertEqual(result.receipt.attempts[0].status, AttemptStatus.APPLY_FAILED)
        self.assertIn("RuntimeError", result.receipt.attempts[0].detail)

    def test_identical_runs_emit_identical_receipts(self) -> None:
        def run_once():
            engine = OuroborosRepairEngine[dict](
                retry_budget=1,
                timeout_budget_seconds=5,
                clock=SequenceClock([0, 0, 0]),
            )
            return engine.run(
                fault=FAULT,
                degraded_state={"healthy": False},
                last_verified_state={"healthy": True},
                propose=lambda *_: RepairCandidate("candidate-1", "restore"),
                apply=lambda _candidate, state: {**state, "healthy": True},
                validate=lambda state: state["healthy"] is True,
            ).receipt

        first = run_once()
        second = run_once()
        self.assertEqual(first.canonical_json(), second.canonical_json())
        self.assertEqual(first.receipt_sha256, second.receipt_sha256)


if __name__ == "__main__":
    unittest.main()
