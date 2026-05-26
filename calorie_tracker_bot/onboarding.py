from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from .domain import GoalType, Language, Sex, UserProfile
from .plan_formula import goal_text


class OnboardingStep(StrEnum):
    NAME = "name"
    SEX = "sex"
    AGE = "age"
    HEIGHT = "height"
    WEIGHT = "weight"
    GOAL_TYPE = "goal_type"
    GOAL_RATE = "goal_rate"
    TRAININGS = "trainings"
    ABS_REMINDER = "abs_reminder"
    PREFERENCES = "preferences"
    COMPLETE = "complete"


STEP_ORDER = [
    OnboardingStep.NAME,
    OnboardingStep.SEX,
    OnboardingStep.AGE,
    OnboardingStep.HEIGHT,
    OnboardingStep.WEIGHT,
    OnboardingStep.GOAL_TYPE,
    OnboardingStep.GOAL_RATE,
    OnboardingStep.TRAININGS,
    OnboardingStep.ABS_REMINDER,
    OnboardingStep.PREFERENCES,
]


@dataclass
class OnboardingDraft:
    telegram_id: str
    language: Language = Language.HEBREW
    name: str | None = None
    sex: str | None = None
    age: int | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    goal_type: str | None = None
    goal_rate_kg_per_week: float = 0.0
    trainings_per_week: int | None = None
    abs_reminder_enabled: bool | None = None
    preferences: list[str] = field(default_factory=list)
    description: str = ""

    def to_profile(self) -> UserProfile:
        missing = [
            name
            for name, value in [
                ("name", self.name),
                ("sex", self.sex),
                ("age", self.age),
                ("height_cm", self.height_cm),
                ("weight_kg", self.weight_kg),
                ("goal_type", self.goal_type),
                ("trainings_per_week", self.trainings_per_week),
                ("abs_reminder_enabled", self.abs_reminder_enabled),
            ]
            if value is None
        ]
        if missing:
            raise ValueError(f"Cannot build profile, missing: {', '.join(missing)}")

        g_type = self.goal_type or "maintain"
        g_rate = self.goal_rate_kg_per_week

        return UserProfile(
            telegram_id=self.telegram_id,
            language=self.language,  # type: ignore[arg-type]
            name=self.name or "",
            age=int(self.age or 30),
            sex=Sex(self.sex or "male"),
            height_cm=float(self.height_cm or 0),
            weight_kg=float(self.weight_kg or 0),
            goal_type=GoalType(g_type),
            goal_rate_kg_per_week=g_rate,
            goal=goal_text(g_type, g_rate),
            trainings_per_week=int(self.trainings_per_week or 0),
            abs_reminder_enabled=bool(self.abs_reminder_enabled),
            preferences=self.preferences,
            description=self.description,
        )


def first_step() -> OnboardingStep:
    return STEP_ORDER[0]


def _effective_order(draft: OnboardingDraft | None) -> list[OnboardingStep]:
    is_maintain = draft is not None and draft.goal_type == "maintain"
    return [s for s in STEP_ORDER if not (s == OnboardingStep.GOAL_RATE and is_maintain)]


def next_step(step: OnboardingStep, draft: OnboardingDraft | None = None) -> OnboardingStep:
    if step == OnboardingStep.COMPLETE:
        return OnboardingStep.COMPLETE
    effective = _effective_order(draft)
    if step not in effective:
        return OnboardingStep.COMPLETE
    idx = effective.index(step)
    if idx + 1 >= len(effective):
        return OnboardingStep.COMPLETE
    return effective[idx + 1]


def step_progress(step: OnboardingStep, draft: OnboardingDraft | None = None) -> tuple[int, int]:
    """Return (current_number, total) for display."""
    effective = _effective_order(draft)
    if step not in effective:
        return 0, len(effective)
    return effective.index(step) + 1, len(effective)


def apply_answer(draft: OnboardingDraft, step: OnboardingStep, raw_answer: str) -> OnboardingStep:
    answer = raw_answer.strip()

    if step == OnboardingStep.NAME:
        if len(answer) < 2:
            raise _validation_error(draft, "name")
        draft.name = answer

    elif step == OnboardingStep.SEX:
        normalized = answer.lower()
        if normalized in {"male", "m", "man", "זכר", "גבר", "1"}:
            draft.sex = "male"
        elif normalized in {"female", "f", "woman", "נקבה", "אישה", "2"}:
            draft.sex = "female"
        else:
            raise _validation_error(draft, "sex")

    elif step == OnboardingStep.AGE:
        draft.age = int(_parse_float_range(draft, answer, 10, 120, "age", "years", ""))

    elif step == OnboardingStep.HEIGHT:
        draft.height_cm = _parse_float_range(draft, answer, 80, 260, "height", "centimeters", "cm")

    elif step == OnboardingStep.WEIGHT:
        draft.weight_kg = _parse_float_range(draft, answer, 25, 400, "weight", "kilograms", "kg")

    elif step == OnboardingStep.GOAL_TYPE:
        normalized = answer.lower().strip()
        if normalized in {"1", "lose fat", "lose", "cut", "ירידה בשומן", "ירידה"}:
            draft.goal_type = "lose_fat"
        elif normalized in {"2", "gain muscle", "gain", "bulk", "עלייה במסת שריר", "עלייה"}:
            draft.goal_type = "gain_muscle"
        elif normalized in {"3", "maintain", "שמירה על משקל", "שמירה"}:
            draft.goal_type = "maintain"
            draft.goal_rate_kg_per_week = 0.0
        else:
            raise _validation_error(draft, "goal_type")

    elif step == OnboardingStep.GOAL_RATE:
        normalized = answer.lower().strip()
        rate_map = {
            "slow": 0.25, "איטי": 0.25, "1": 0.25,
            "moderate": 0.5, "medium": 0.5, "recommended": 0.5,
            "מומלץ": 0.5, "בינוני": 0.5, "2": 0.5,
            "fast": 0.75, "aggressive": 0.75, "מהיר": 0.75, "אגרסיבי": 0.75, "3": 0.75,
        }
        if normalized in rate_map:
            draft.goal_rate_kg_per_week = rate_map[normalized]
        else:
            try:
                rate = float(normalized.replace(",", "."))
                if 0.1 <= rate <= 1.5:
                    draft.goal_rate_kg_per_week = rate
                else:
                    raise _validation_error(draft, "goal_rate_range")
            except ValueError:
                raise _validation_error(draft, "goal_rate")

    elif step == OnboardingStep.TRAININGS:
        trainings = int(_parse_float_range(draft, answer, 0, 14, "workouts", "workouts per week", ""))
        draft.trainings_per_week = trainings

    elif step == OnboardingStep.ABS_REMINDER:
        draft.abs_reminder_enabled = _parse_bool(draft, answer)

    elif step == OnboardingStep.PREFERENCES:
        if answer.lower() in {"none", "no", "nothing", "אין", "לא"}:
            draft.description = ""
            draft.preferences = []
        else:
            draft.description = answer
            draft.preferences = [
                part.strip()
                for part in answer.replace("\n", ",").split(",")
                if part.strip()
            ]

    else:
        raise _validation_error(draft, "complete")

    return next_step(step, draft)


def _parse_float_range(
    draft: OnboardingDraft,
    value: str,
    minimum: float,
    maximum: float,
    key: str,
    label: str,
    unit: str,
) -> float:
    try:
        parsed = float(value.replace(",", "."))
    except ValueError as exc:
        raise _validation_error(draft, f"{key}_invalid") from exc
    if parsed < minimum or parsed > maximum:
        raise _validation_error(
            draft,
            f"{key}_range",
            minimum=f"{minimum:g}",
            maximum=f"{maximum:g}",
            label=label,
            unit=unit,
        )
    return parsed


def _parse_bool(draft: OnboardingDraft, value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"yes", "y", "true", "1", "כן", "בטח"}:
        return True
    if normalized in {"no", "n", "false", "0", "לא"}:
        return False
    raise _validation_error(draft, "yes_no")


def _validation_error(draft: OnboardingDraft, key: str, **kwargs: str) -> ValueError:
    return ValueError(_validation_message(key, **kwargs))


def _validation_message(key: str, **kwargs: str) -> str:
    template = VALIDATION_MESSAGES.get(key, VALIDATION_MESSAGES.get("complete", "קלט לא תקין."))
    return template.format(**kwargs)


VALIDATION_MESSAGES: dict[str, str] = {
    "name": "צריך שם באורך של לפחות 2 תווים.",
    "sex": "ענה 1 (זכר) או 2 (נקבה).",
    "age_invalid": "שלח את גילך כמספר, למשל 28.",
    "age_range": "הזן גיל בין {minimum} ל-{maximum}.",
    "height_invalid": "שלח את הגובה כמספר בסנטימטרים, למשל 180.",
    "height_range": "הגובה מחוץ לטווח. הזן מספר בין {minimum} ל-{maximum} {unit}.",
    "weight_invalid": "שלח את המשקל כמספר בקילוגרמים, למשל 80.5.",
    "weight_range": "המשקל מחוץ לטווח. הזן מספר בין {minimum} ל-{maximum} {unit}.",
    "goal_type": "ענה 1 (ירידה בשומן), 2 (עלייה במסת שריר) או 3 (שמירה על משקל).",
    "goal_rate": "ענה 1, 2, 3 — או הקלד מספר כמו 0.5.",
    "goal_rate_range": "הזן קצב בין 0.1 ל-1.5 ק״ג לשבוע.",
    "workouts_invalid": "שלח כמה אימונים אתה עושה בשבוע, למשל 3.",
    "workouts_range": "הזן מספר אימונים בין {minimum} ל-{maximum}.",
    "yes_no": "ענה כן או לא.",
    "complete": "ההגדרה כבר הושלמה. אפשר לשלוח תמונת ארוחה או /plan_food לרעיונות.",
}
