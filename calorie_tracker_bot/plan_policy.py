from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class PlanChangeDecision:
    allowed: bool
    reason: str = ""


REJECTION_PATTERNS = [
    ("starve", "I cannot support starvation-style diet changes."),
    ("stop eating", "I cannot support skipping food entirely."),
    ("no protein", "Protein cannot be removed from a safe goal-focused plan."),
    ("zero protein", "Protein cannot be removed from a safe goal-focused plan."),
    ("100 calories", "A 100 calorie daily plan is not safe or reasonable."),
    ("200 calories", "A 200 calorie daily plan is not safe or reasonable."),
    ("300 calories", "A 300 calorie daily plan is not safe or reasonable."),
    ("only candy", "A plan built only around candy is not goal-consistent."),
    ("only sugar", "A plan built only around sugar is not goal-consistent."),
]


def evaluate_plan_change_request(requested_changes: str) -> PlanChangeDecision:
    normalized = requested_changes.strip().lower()
    if not normalized:
        return PlanChangeDecision(False, "Please describe the change you want.")
    for pattern, reason in REJECTION_PATTERNS:
        if pattern in normalized:
            return PlanChangeDecision(False, reason)
    return PlanChangeDecision(True)
