from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CalorieTarget:
    daily_calories: int
    protein_g: float
    carbs_g: float
    fat_g: float
    bmr: float
    tdee: float


def compute_bmr(weight_kg: float, height_cm: float, age: int, sex: str) -> float:
    """Mifflin-St Jeor equation."""
    base = 10.0 * weight_kg + 6.25 * height_cm - 5.0 * age
    return base + 5 if sex == "male" else base - 161


def _activity_multiplier(trainings_per_week: int) -> float:
    if trainings_per_week == 0:
        return 1.2
    if trainings_per_week <= 2:
        return 1.375
    if trainings_per_week <= 4:
        return 1.55
    if trainings_per_week <= 6:
        return 1.725
    return 1.9


def _protein_per_kg(goal_type: str, trainings_per_week: int) -> float:
    if trainings_per_week == 0:
        return {"lose_fat": 1.4, "gain_muscle": 1.4, "maintain": 1.0}.get(goal_type, 1.0)
    if trainings_per_week <= 3:
        return {"lose_fat": 1.8, "gain_muscle": 1.6, "maintain": 1.4}.get(goal_type, 1.4)
    return {"lose_fat": 2.2, "gain_muscle": 1.8, "maintain": 1.6}.get(goal_type, 1.6)


def _fat_ratio(goal_type: str) -> float:
    # lose_fat: lower fat frees calories for protein/carbs, better satiety
    # gain_muscle: higher fat supports hormone production
    return {"lose_fat": 0.22, "gain_muscle": 0.30, "maintain": 0.27}.get(goal_type, 0.27)


def compute_calorie_target(
    weight_kg: float,
    height_cm: float,
    age: int,
    sex: str,
    trainings_per_week: int,
    goal_type: str,
    goal_rate_kg_per_week: float,
) -> CalorieTarget:
    bmr = compute_bmr(weight_kg, height_cm, age, sex)
    tdee = bmr * _activity_multiplier(trainings_per_week)

    # 7700 kcal ≈ 1 kg body mass; cap deficit/surplus to safe ranges
    daily_adjustment = goal_rate_kg_per_week * 7700.0 / 7.0

    if goal_type == "lose_fat":
        target_kcal = tdee - min(daily_adjustment, 1000.0)
    elif goal_type == "gain_muscle":
        target_kcal = tdee + min(daily_adjustment, 500.0)
    else:
        target_kcal = tdee

    # Never go below BMR; absolute sex minimums protect very small people
    min_calories = max(1200.0 if sex == "female" else 1500.0, bmr)
    target_kcal = max(min_calories, round(target_kcal))

    protein_per_kg = _protein_per_kg(goal_type, trainings_per_week)
    protein_g = round(weight_kg * protein_per_kg)

    fat_g = round(target_kcal * _fat_ratio(goal_type) / 9)

    carbs_kcal = target_kcal - protein_g * 4 - fat_g * 9
    if carbs_kcal < 50 * 4:
        # Protein too high to fit minimum carbs — trim fat to compensate
        min_carbs_g = 50
        fat_kcal = target_kcal - protein_g * 4 - min_carbs_g * 4
        fat_g = max(20, round(fat_kcal / 9))
        carbs_kcal = target_kcal - protein_g * 4 - fat_g * 9

    carbs_g = max(0, round(carbs_kcal / 4))

    return CalorieTarget(
        daily_calories=int(target_kcal),
        protein_g=float(protein_g),
        carbs_g=float(carbs_g),
        fat_g=float(fat_g),
        bmr=round(bmr, 1),
        tdee=round(tdee, 1),
    )


def goal_text(goal_type: str, goal_rate_kg_per_week: float) -> str:
    if goal_type == "lose_fat":
        return f"Lose fat at {goal_rate_kg_per_week} kg/week"
    if goal_type == "gain_muscle":
        return f"Gain muscle at {goal_rate_kg_per_week} kg/week"
    return "Maintain current weight"


def check_weight_divergence(
    weights: list[dict],
    goal_type: str,
    goal_rate: float,
) -> str | None:
    """Return a divergence message if weight trend deviates significantly from plan target, else None."""
    if len(weights) < 4:
        return None

    from datetime import datetime

    sorted_w = sorted(weights, key=lambda x: x["logged_at"])
    first_date = datetime.fromisoformat(str(sorted_w[0]["logged_at"]).replace("Z", "+00:00"))
    last_date = datetime.fromisoformat(str(sorted_w[-1]["logged_at"]).replace("Z", "+00:00"))
    days = (last_date - first_date).days
    if days < 14:
        return None

    first_weight = float(sorted_w[0]["weight_kg"])
    last_weight = float(sorted_w[-1]["weight_kg"])
    actual_weekly = (last_weight - first_weight) / days * 7

    if goal_type == "maintain":
        if abs(actual_weekly) > 0.3:
            direction = "עולה" if actual_weekly > 0 else "יורד"
            kcal_off = int(abs(actual_weekly) * 7700 / 7)
            return (
                f"בדיקת משקל: המגמה {direction} {abs(actual_weekly):.2f} ק״ג לשבוע "
                f"אבל המטרה היא שמירה על משקל. ייתכן שאתה ~{kcal_off} קק״ל ליום מעל/מתחת ליעד."
            )
        return None

    if goal_type == "lose_fat":
        # target is negative (losing); trigger if losing less than 50% of target rate
        target = -goal_rate
        if actual_weekly > target * 0.5:
            if actual_weekly >= 0:
                # gaining while trying to lose — full gap = goal_rate + actual_weekly
                kcal_gap = int((goal_rate + actual_weekly) * 7700 / 7)
                return (
                    f"בדיקת משקל: עולה {actual_weekly:.2f} ק״ג לשבוע "
                    f"אבל המטרה היא לרדת {goal_rate:.2f} ק״ג לשבוע. "
                    f"ייתכן שאתה ~{kcal_gap} קק״ל ליום מעל היעד. "
                    f"רוצה לחשב מחדש את התוכנית? השתמש ב-/start."
                )
            else:
                # losing but slower than target
                kcal_gap = max(0, int((goal_rate - abs(actual_weekly)) * 7700 / 7))
                return (
                    f"בדיקת משקל: מאבד {abs(actual_weekly):.2f} ק״ג לשבוע, "
                    f"היעד הוא {goal_rate:.2f} ק״ג לשבוע. "
                    f"ייתכן שאתה ~{kcal_gap} קק״ל ליום מעל היעד. "
                    f"רוצה לחשב מחדש את התוכנית? השתמש ב-/start."
                )
        if actual_weekly < target * 1.5:
            return (
                f"בדיקת משקל: מאבד {abs(actual_weekly):.2f} ק״ג לשבוע, "
                f"מהר יותר מהתכנון ({goal_rate:.2f} ק״ג לשבוע). "
                f"שקול לאכול קצת יותר כדי לשמור על מסת שריר."
            )
        return None

    if goal_type == "gain_muscle":
        if actual_weekly <= 0:
            # losing weight while trying to gain — full gap = goal_rate + abs(actual_weekly)
            kcal_gap = int((goal_rate + abs(actual_weekly)) * 7700 / 7)
            return (
                f"בדיקת משקל: יורד {abs(actual_weekly):.2f} ק״ג לשבוע "
                f"אבל המטרה היא לעלות {goal_rate:.2f} ק״ג לשבוע. "
                f"ייתכן שחסרים ~{kcal_gap} קק״ל ליום."
            )
        if actual_weekly < goal_rate * 0.5:
            return (
                f"בדיקת משקל: עולה {actual_weekly:.2f} ק״ג לשבוע, "
                f"היעד הוא {goal_rate:.2f} ק״ג לשבוע. ייתכן שצריך יותר קלוריות."
            )
        if actual_weekly > goal_rate * 1.5:
            return (
                f"בדיקת משקל: עולה {actual_weekly:.2f} ק״ג לשבוע, "
                f"מהר יותר מהתכנון. ייתכן שיש צבירת שומן מיותרת."
            )

    return None
