from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4


class Outcome(StrEnum):
    NO_ISSUE = "no_issue"
    NEEDS_CLARIFICATION = "needs_clarification"
    POLICY_VIOLATION = "policy_violation"


@dataclass(frozen=True, slots=True)
class TeacherDecision:
    report_id: str
    teacher_id: str
    outcome: Outcome
    rationale: str | None = None
    decision_id: str = field(default_factory=lambda: str(uuid4()))
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        object.__setattr__(self, "outcome", Outcome(self.outcome))
        reason = (self.rationale or "").strip() or None
        if self.outcome == Outcome.POLICY_VIOLATION and not reason:
            raise ValueError("Укажите обоснование нарушения")
        if reason and "\x00" in reason:
            raise ValueError("Недопустимый символ в обосновании")
        object.__setattr__(self, "rationale", reason)
