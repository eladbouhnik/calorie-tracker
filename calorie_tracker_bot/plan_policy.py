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
    # Hebrew equivalents
    ("תפסיק לאכול", "לא ניתן לתמוך בדיאטה שכוללת הפסקת אכילה מוחלטת."),
    ("תפסיקי לאכול", "לא ניתן לתמוך בדיאטה שכוללת הפסקת אכילה מוחלטת."),
    ("להרעיב", "לא ניתן לתמוך בתוכנית הרעבה."),
    ("הרעבה", "לא ניתן לתמוך בתוכנית הרעבה."),
    ("ללא חלבון", "חלבון לא ניתן להסרה מתוכנית בריאה."),
    ("אפס חלבון", "חלבון לא ניתן להסרה מתוכנית בריאה."),
    ("100 קלוריות", "תוכנית של 100 קלוריות ביום אינה בטוחה."),
    ("200 קלוריות", "תוכנית של 200 קלוריות ביום אינה בטוחה."),
    ("300 קלוריות", "תוכנית של 300 קלוריות ביום אינה בטוחה."),
    ("רק סוכר", "תוכנית המבוססת רק על סוכר אינה תואמת את המטרות."),
    ("רק ממתקים", "תוכנית המבוססת רק על ממתקים אינה תואמת את המטרות."),
]


def evaluate_plan_change_request(requested_changes: str) -> PlanChangeDecision:
    normalized = requested_changes.strip().lower()
    if not normalized:
        return PlanChangeDecision(False, "Please describe the change you want.")
    for pattern, reason in REJECTION_PATTERNS:
        if pattern in normalized:
            return PlanChangeDecision(False, reason)
    return PlanChangeDecision(True)
