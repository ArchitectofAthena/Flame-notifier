from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from enum import StrEnum
import hashlib
import json
import time
from typing import Any, Callable, Generic, Protocol, TypeVar

StateT = TypeVar("StateT")


class RepairOutcome(StrEnum):
    REPAIRED = "REPAIRED"
    HOLD = "HOLD"
    EXHAUSTED = "EXHAUSTED"


class AttemptStatus(StrEnum):
    APPLIED = "APPLIED"
    INVALID = "INVALID"
    APPLY_FAILED = "APPLY_FAILED"
    REJECTED_PERSISTENT_CHANGE = "REJECTED_PERSISTENT_CHANGE"
    TIMED_OUT = "TIMED_OUT"


@dataclass(frozen=True, slots=True)
class FaultRecord:
    fault_id: str
    fault_class: str
    summary: str
    evidence_hash: str
    repairable: bool = True


@dataclass(frozen=True, slots=True)
class RepairCandidate:
    candidate_id: str
    description: str
    persistent_paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class RepairAttempt:
    attempt_index: int
    candidate_id: str
    status: AttemptStatus
    detail: str
    rolled_back: bool


@dataclass(frozen=True, slots=True)
class RepairReceipt:
    schema_version: str
    fault: FaultRecord
    outcome: RepairOutcome
    retry_budget: int
    timeout_budget_seconds: float
    attempts: tuple[RepairAttempt, ...]
    final_state_hash: str
    authority: bool = False
    human_review_required: bool = True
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

    def with_digest(self) -> "RepairReceipt":
        digest = hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()
        return RepairReceipt(**self.canonical_payload(), receipt_sha256=digest)


class Proposer(Protocol[StateT]):
    def __call__(
        self,
        fault: FaultRecord,
        attempt_index: int,
        state: StateT,
    ) -> RepairCandidate | None: ...


class Applier(Protocol[StateT]):
    def __call__(self, candidate: RepairCandidate, state: StateT) -> StateT: ...


class Validator(Protocol[StateT]):
    def __call__(self, state: StateT) -> bool: ...


class Rollback(Protocol[StateT]):
    def __call__(self, last_verified_state: StateT) -> StateT: ...


@dataclass(frozen=True, slots=True)
class RepairResult(Generic[StateT]):
    state: StateT
    receipt: RepairReceipt


def canonical_state_hash(state: Any) -> str:
    try:
        payload = json.dumps(
            state,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=repr,
        )
    except (TypeError, ValueError):
        payload = repr(state)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class OuroborosRepairEngine(Generic[StateT]):
    """Bounded repair loop with explicit rollback and deterministic receipts.

    The engine never writes files or mutates configuration by itself. Persistent
    paths declared by a candidate are rejected unless a caller explicitly opts
    in, and even then the engine only records that permission. The supplied
    applier remains responsible for any effect and for human review.
    """

    def __init__(
        self,
        *,
        retry_budget: int = 3,
        timeout_budget_seconds: float = 5.0,
        allow_persistent_changes: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if retry_budget < 1:
            raise ValueError("retry_budget must be at least 1")
        if timeout_budget_seconds <= 0:
            raise ValueError("timeout_budget_seconds must be positive")
        self.retry_budget = retry_budget
        self.timeout_budget_seconds = timeout_budget_seconds
        self.allow_persistent_changes = allow_persistent_changes
        self.clock = clock

    def run(
        self,
        *,
        fault: FaultRecord,
        degraded_state: StateT,
        last_verified_state: StateT,
        propose: Proposer[StateT],
        apply: Applier[StateT],
        validate: Validator[StateT],
        rollback: Rollback[StateT] | None = None,
    ) -> RepairResult[StateT]:
        rollback_fn = rollback or (lambda state: deepcopy(state))
        stable_state = deepcopy(last_verified_state)
        current_state = deepcopy(degraded_state)
        attempts: list[RepairAttempt] = []
        started = self.clock()

        if not fault.repairable:
            return self._finish(
                fault=fault,
                outcome=RepairOutcome.HOLD,
                attempts=attempts,
                state=stable_state,
            )

        for attempt_index in range(1, self.retry_budget + 1):
            if self._timed_out(started):
                attempts.append(
                    RepairAttempt(
                        attempt_index=attempt_index,
                        candidate_id="<none>",
                        status=AttemptStatus.TIMED_OUT,
                        detail="timeout budget exhausted before proposal",
                        rolled_back=True,
                    )
                )
                stable_state = rollback_fn(last_verified_state)
                return self._finish(
                    fault=fault,
                    outcome=RepairOutcome.EXHAUSTED,
                    attempts=attempts,
                    state=stable_state,
                )

            candidate = propose(fault, attempt_index, deepcopy(current_state))
            if candidate is None:
                stable_state = rollback_fn(last_verified_state)
                return self._finish(
                    fault=fault,
                    outcome=RepairOutcome.HOLD,
                    attempts=attempts,
                    state=stable_state,
                )

            if candidate.persistent_paths and not self.allow_persistent_changes:
                stable_state = rollback_fn(last_verified_state)
                attempts.append(
                    RepairAttempt(
                        attempt_index=attempt_index,
                        candidate_id=candidate.candidate_id,
                        status=AttemptStatus.REJECTED_PERSISTENT_CHANGE,
                        detail="persistent mutation requires explicit opt-in and human review",
                        rolled_back=True,
                    )
                )
                current_state = deepcopy(stable_state)
                continue

            try:
                proposed_state = apply(candidate, deepcopy(current_state))
            except Exception as exc:  # boundary converts effect failure into evidence
                stable_state = rollback_fn(last_verified_state)
                attempts.append(
                    RepairAttempt(
                        attempt_index=attempt_index,
                        candidate_id=candidate.candidate_id,
                        status=AttemptStatus.APPLY_FAILED,
                        detail=f"{type(exc).__name__}: {exc}",
                        rolled_back=True,
                    )
                )
                current_state = deepcopy(stable_state)
                continue

            if self._timed_out(started):
                stable_state = rollback_fn(last_verified_state)
                attempts.append(
                    RepairAttempt(
                        attempt_index=attempt_index,
                        candidate_id=candidate.candidate_id,
                        status=AttemptStatus.TIMED_OUT,
                        detail="timeout budget exhausted during repair attempt",
                        rolled_back=True,
                    )
                )
                return self._finish(
                    fault=fault,
                    outcome=RepairOutcome.EXHAUSTED,
                    attempts=attempts,
                    state=stable_state,
                )

            if validate(proposed_state):
                attempts.append(
                    RepairAttempt(
                        attempt_index=attempt_index,
                        candidate_id=candidate.candidate_id,
                        status=AttemptStatus.APPLIED,
                        detail="repair validated in isolation",
                        rolled_back=False,
                    )
                )
                return self._finish(
                    fault=fault,
                    outcome=RepairOutcome.REPAIRED,
                    attempts=attempts,
                    state=proposed_state,
                )

            stable_state = rollback_fn(last_verified_state)
            attempts.append(
                RepairAttempt(
                    attempt_index=attempt_index,
                    candidate_id=candidate.candidate_id,
                    status=AttemptStatus.INVALID,
                    detail="candidate failed validation",
                    rolled_back=True,
                )
            )
            current_state = deepcopy(stable_state)

        return self._finish(
            fault=fault,
            outcome=RepairOutcome.EXHAUSTED,
            attempts=attempts,
            state=stable_state,
        )

    def _timed_out(self, started: float) -> bool:
        return self.clock() - started >= self.timeout_budget_seconds

    def _finish(
        self,
        *,
        fault: FaultRecord,
        outcome: RepairOutcome,
        attempts: list[RepairAttempt],
        state: StateT,
    ) -> RepairResult[StateT]:
        receipt = RepairReceipt(
            schema_version="ouroboros-repair-receipt-v0.1",
            fault=fault,
            outcome=outcome,
            retry_budget=self.retry_budget,
            timeout_budget_seconds=self.timeout_budget_seconds,
            attempts=tuple(attempts),
            final_state_hash=canonical_state_hash(state),
        ).with_digest()
        return RepairResult(state=state, receipt=receipt)
