from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .domain import DietPlan, FoodAnalysis, MealSuggestionResponse

_MEAL_TYPE_HE: dict[str, str] = {
    "breakfast": "ארוחת בוקר",
    "lunch": "ארוחת צהריים",
    "dinner": "ארוחת ערב",
    "snack": "חטיף",
    "unknown": "ארוחה",
}

_KOSHER_TYPE_HE: dict[str, str] = {
    "meat": "בשרי",
    "dairy": "חלבי",
    "pareve": "פרווה",
    "unknown": "",
}

_WEEKDAY_HE = ["ב׳", "ג׳", "ד׳", "ה׳", "ו׳", "ש׳", "א׳"]  # Mon(0)–Sun(6)


def format_plan(plan: DietPlan) -> str:
    return (
        f"יעד יומי: {plan.daily_calories:,} קק״ל\n"
        f"חלבון: {plan.protein_g:g}g  |  פחמימות: {plan.carbs_g:g}g  |  שומן: {plan.fat_g:g}g\n\n"
        f"{plan.plan_text}\n\n"
        "⚠️ אלו הערכות בלבד, לא ייעוץ רפואי."
    )


def format_food_analysis(analysis: FoodAnalysis) -> str:
    kosher = _KOSHER_TYPE_HE.get(analysis.kosher_type.value, "")
    name_line = f"{analysis.name}  |  {kosher}" if kosher else analysis.name
    serving = analysis.serving_description or "מנה משוערת"

    confidence_icon = "🟢" if analysis.confidence >= 0.8 else "🟡" if analysis.confidence >= 0.6 else "🔴"
    info_parts = [f"{confidence_icon} {analysis.confidence:.0%}"]
    if analysis.ai_notes:
        info_parts.append(analysis.ai_notes)
    admin_line = "  |  ".join(info_parts)

    lines = [
        name_line,
        f"מנה: {serving}",
        "",
        f"קלוריות: {analysis.calories:g} קק״ל",
        f"חלבון: {analysis.protein_g:g}g  |  פחמימות: {analysis.carbs_g:g}g  |  שומן: {analysis.fat_g:g}g",
        f"סוכר: {analysis.sugar_g:g}g  |  סיבים: {analysis.fiber_g:g}g  |  נתרן: {analysis.sodium_mg:g}mg",
    ]

    if analysis.items:
        lines.append("")
        lines.append("📋 פירוט:")
        for item in analysis.items:
            portion = f"{item.estimated_portion_g:g}g" if item.estimated_portion_g else "?"
            icon = _SOURCE_ICON.get(item.nutrition_source, "")
            lines.append(f"• {item.name} ({portion}) {icon}".rstrip())
            if item.calories_estimate or item.protein_g_estimate or item.carbs_g_estimate or item.fat_g_estimate:
                lines.append(
                    f"  {item.calories_estimate:g} קק״ל  |  חלבון {item.protein_g_estimate:g}g  |  "
                    f"פחמ׳ {item.carbs_g_estimate:g}g  |  שומן {item.fat_g_estimate:g}g"
                )
        if any(item.nutrition_source for item in analysis.items):
            lines.append("📚 = מאגר USDA  |  🏷️ = לפי ברקוד/מוצר  |  🤖 = הערכת AI")

    lines.extend(["", admin_line])
    return "\n".join(lines)


_SOURCE_ICON = {"usda": "📚", "open_food_facts": "🏷️", "ai_estimate": "🤖"}


def format_daily_reminder_summary(
    totals: dict[str, Any],
    plan: DietPlan,
    meals: list[dict[str, Any]],
) -> str:
    """The 21:00 reminder: the day in numbers."""
    if not meals:
        return (
            "📊 סיכום יומי\n\n"
            "לא נרשמו ארוחות היום.\n"
            "אם אכלת — אפשר עדיין לרשום עכשיו: שלח תמונה או /log."
        )
    eaten = float(totals.get("calories", 0))
    target = plan.daily_calories
    diff = target - eaten
    protein = float(totals.get("protein_g", 0))
    if abs(diff) <= target * 0.05:
        verdict = "🎯 בול ביעד!"
    elif diff > 0:
        verdict = f"נותרו {diff:,.0f} קק״ל עד היעד."
    else:
        verdict = f"⚠️ {abs(diff):,.0f} קק״ל מעל היעד."
    protein_line = f"חלבון: {protein:.0f}g / {plan.protein_g:.0f}g"
    if plan.protein_g and protein < plan.protein_g * 0.8:
        protein_line += f" — חסרים {plan.protein_g - protein:.0f}g"
    elif plan.protein_g and protein >= plan.protein_g:
        protein_line += " ✅"
    pct = eaten / target if target else 0
    return "\n".join([
        "📊 סיכום יומי",
        "",
        f"קלוריות: {eaten:,.0f} / {target:,} קק״ל ({pct:.0%})",
        _progress_bar(min(1.0, pct), width=16),
        verdict,
        "",
        protein_line,
        f"פחמימות: {float(totals.get('carbs_g', 0)):.0f}g / {plan.carbs_g:.0f}g  |  שומן: {float(totals.get('fat_g', 0)):.0f}g / {plan.fat_g:.0f}g",
        f"ארוחות שנרשמו: {len(meals)}",
        "",
        "לפירוט מלא: /today",
    ])


def format_meal_suggestions(response: MealSuggestionResponse) -> str:
    lines = [
        f"נותר להיום: ~{response.remaining_calories_estimate:g} קק״ל",
        "",
    ]
    for index, option in enumerate(response.options, start=1):
        lines.extend(
            [
                f"{index}. {option.title}",
                option.description,
                f"{option.calories:g} קק״ל  |  חלבון {option.protein_g:g}g  |  פחמימות {option.carbs_g:g}g  |  שומן {option.fat_g:g}g",
                "",
            ]
        )
    if response.notes:
        lines.append(response.notes)
        lines.append("")
    return "\n".join(lines).strip()


def format_today_summary(
    totals: dict[str, Any],
    plan: DietPlan,
    meals: list[dict[str, Any]],
    now: datetime | None = None,
) -> str:
    eaten = totals.get("calories", 0)
    target = plan.daily_calories
    pct = min(1.0, eaten / target) if target else 0
    remaining = max(0, target - eaten)
    bar = _progress_bar(pct, width=16)

    protein_eaten = totals.get("protein_g", 0)
    carbs_eaten = totals.get("carbs_g", 0)
    fat_eaten = totals.get("fat_g", 0)
    fiber_eaten = totals.get("fiber_g", 0)
    sugar_eaten = totals.get("sugar_g", 0)
    sodium_eaten = totals.get("sodium_mg", 0)

    lines = [
        "היום",
        "",
        f"קלוריות: {eaten:,.0f} / {target:,} קק״ל",
        f"{bar} {pct:.0%}",
        f"נותר: {remaining:,.0f} קק״ל",
    ]

    if now is not None:
        hour_frac = now.hour + now.minute / 60
        if 7 <= hour_frac <= 22:
            expected = target * max(0.0, min(1.0, (hour_frac - 7) / 15))
            if expected > 0:
                ratio = eaten / expected
                if ratio < 0.85:
                    lines.append("⚠️ מאחור")
                elif ratio > 1.15:
                    lines.append("🔥 מעל הקצב")
                else:
                    lines.append("✅ בקצב טוב")

    lines.extend([
        "",
        f"חלבון:     {protein_eaten:.0f}g / {plan.protein_g:.0f}g  {_progress_bar(protein_eaten / plan.protein_g if plan.protein_g else 0, width=10)}",
        f"פחמימות:  {carbs_eaten:.0f}g / {plan.carbs_g:.0f}g  {_progress_bar(carbs_eaten / plan.carbs_g if plan.carbs_g else 0, width=10)}",
        f"שומן:      {fat_eaten:.0f}g / {plan.fat_g:.0f}g  {_progress_bar(fat_eaten / plan.fat_g if plan.fat_g else 0, width=10)}",
        f"סיבים: {fiber_eaten:.0f}g  |  סוכר: {sugar_eaten:.0f}g  |  נתרן: {sodium_eaten:.0f}mg",
        "",
    ])

    tz = now.tzinfo if now is not None else None
    if meals:
        lines.append(f"ארוחות ({len(meals)}):")
        lines.extend(_format_meals_detail(meals, tz))
    else:
        lines.append("אין ארוחות מתועדות עדיין.")

    return "\n".join(lines)


def format_day_detail(
    date_label: str,
    totals: dict[str, Any],
    plan: DietPlan,
    meals: list[dict[str, Any]],
    tz: ZoneInfo | None = None,
) -> str:
    eaten = totals.get("calories", 0)
    target = plan.daily_calories
    pct = min(1.0, eaten / target) if target else 0
    remaining = max(0, target - eaten)
    bar = _progress_bar(pct, width=16)

    protein_eaten = totals.get("protein_g", 0)
    carbs_eaten = totals.get("carbs_g", 0)
    fat_eaten = totals.get("fat_g", 0)
    fiber_eaten = totals.get("fiber_g", 0)
    sugar_eaten = totals.get("sugar_g", 0)
    sodium_eaten = totals.get("sodium_mg", 0)

    lines = [
        date_label,
        "",
        f"קלוריות: {eaten:,.0f} / {target:,} קק״ל",
        f"{bar} {pct:.0%}",
        f"נותר: {remaining:,.0f} קק״ל",
        "",
        f"חלבון:     {protein_eaten:.0f}g / {plan.protein_g:.0f}g  {_progress_bar(protein_eaten / plan.protein_g if plan.protein_g else 0, width=10)}",
        f"פחמימות:  {carbs_eaten:.0f}g / {plan.carbs_g:.0f}g  {_progress_bar(carbs_eaten / plan.carbs_g if plan.carbs_g else 0, width=10)}",
        f"שומן:      {fat_eaten:.0f}g / {plan.fat_g:.0f}g  {_progress_bar(fat_eaten / plan.fat_g if plan.fat_g else 0, width=10)}",
        f"סיבים: {fiber_eaten:.0f}g  |  סוכר: {sugar_eaten:.0f}g  |  נתרן: {sodium_eaten:.0f}mg",
        "",
    ]

    if meals:
        lines.append(f"ארוחות ({len(meals)}):")
        lines.extend(_format_meals_detail(meals, tz))
    else:
        lines.append("אין ארוחות מתועדות.")

    return "\n".join(lines)


def format_week_summary(daily_data: list[dict[str, Any]], plan: DietPlan) -> str:
    target = plan.daily_calories
    lines = ["השבוע", ""]

    days_with_data = 0
    total_cal = 0.0

    for day in daily_data:
        date_str = day.get("date", "")
        day_label = _short_day_he(date_str)
        cal = day.get("calories", 0)
        meals = day.get("meals", 0)

        if meals == 0:
            lines.append(f"{day_label}   אין נתונים")
            continue

        days_with_data += 1
        total_cal += cal
        adhere_pct = cal / target if target else 0
        if 0.85 <= adhere_pct <= 1.15:
            icon = "✓"
        elif adhere_pct < 0.7:
            icon = "↓"
        else:
            icon = "↑"
        lines.append(f"{day_label}   {cal:>5,.0f} קק״ל  {adhere_pct:.0%}  {icon}")

    lines.append("")
    if days_with_data:
        avg = total_cal / days_with_data
        lines.append(f"ממוצע: {avg:,.0f} קק״ל ב-{days_with_data} ימים")
        lines.append(f"יעד: {target:,} קק״ל ליום")
    else:
        lines.append("אין נתוני ארוחות השבוע.")

    return "\n".join(lines)


def format_all_time_stats(stats: dict[str, Any], plan: DietPlan) -> str:
    if not stats.get("has_data"):
        return "אין נתונים עדיין."

    lines = ["סטטיסטיקות כלליות", ""]

    since = stats.get("tracking_since") or "?"
    lines.append(f"מאז: {since}")
    lines.append(f"ארוחות מתועדות: {stats.get('total_meals', 0)}")
    lines.append(f"ימים עם ארוחות: {stats.get('days_tracked', 0)}")
    lines.append(f"ממוצע יומי: {stats.get('avg_daily_calories', 0):,} קק״ל  (יעד: {plan.daily_calories:,})")

    streak = stats.get("current_streak", 0)
    lines.append(f"רצף נוכחי: {streak} {'ימים' if streak != 1 else 'יום'}")
    lines.append("")

    w_start = stats.get("weight_start")
    w_now = stats.get("weight_current")
    if w_start and w_now:
        change = w_now - w_start
        sign = "+" if change >= 0 else ""
        lines.append(f"משקל: {w_start:.1f} ק״ג ← {w_now:.1f} ק״ג  ({sign}{change:.1f} ק״ג)")
    else:
        lines.append("משקל: אין רישומים עדיין. השתמש ב-/weight לרישום.")

    return "\n".join(lines)


def format_weight_logged(weight_kg: float, recent_weights: list[dict[str, Any]]) -> str:
    lines = [f"משקל נרשם: {weight_kg:.1f} ק״ג ✅"]

    if len(recent_weights) >= 2:
        sorted_w = sorted(recent_weights, key=lambda x: x["logged_at"])
        prev = float(sorted_w[-2]["weight_kg"]) if len(sorted_w) >= 2 else None
        if prev is not None:
            delta = weight_kg - prev
            sign = "+" if delta >= 0 else ""
            lines.append(f"שינוי מהפעם הקודמת: {sign}{delta:.1f} ק״ג")

    return "\n".join(lines)


def format_timedelta(value: timedelta | None) -> str:
    if value is None:
        return "לא זמין עדיין"
    total_minutes = int(value.total_seconds() // 60)
    hours, minutes = divmod(max(0, total_minutes), 60)
    return f"{hours}ש׳ {minutes}ד׳"


def _meal_time_str(food: dict[str, Any], tz: Any) -> str:
    raw = food.get("date", "")
    if not raw or tz is None:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(tz)
        return dt.strftime("%H:%M")
    except (ValueError, AttributeError):
        return ""


def _meal_macros(food: dict[str, Any]) -> tuple[float, float, float]:
    for fv in (food.get("food_values") or []):
        return float(fv.get("protein_g") or 0), float(fv.get("carbs_g") or 0), float(fv.get("fat_g") or 0)
    return 0.0, 0.0, 0.0


def _format_meals_detail(meals: list[dict[str, Any]], tz: Any) -> list[str]:
    lines = []
    for meal in meals:
        cal = _food_calories(meal)
        meal_label = _MEAL_TYPE_HE.get(meal.get("meal_type", "unknown"), "ארוחה")
        time_str = _meal_time_str(meal, tz)
        protein, carbs, fat = _meal_macros(meal)
        prefix = f"{time_str}  " if time_str else "  "
        lines.append(f"{prefix}{meal_label} — {meal.get('name', '?')} ({cal:.0f} קק״ל)")
        lines.append(f"   {protein:.0f}g חלבון  |  {carbs:.0f}g פחמ׳  |  {fat:.0f}g שומן")
    return lines


def _progress_bar(fraction: float, width: int = 12) -> str:
    fraction = max(0.0, min(1.0, fraction))
    filled = round(fraction * width)
    return "█" * filled + "░" * (width - filled)


def _short_day_he(date_iso: str) -> str:
    try:
        d = date.fromisoformat(date_iso)
        day_he = _WEEKDAY_HE[d.weekday()]
        return f"{day_he} {d.day:02d}"
    except (ValueError, AttributeError):
        return date_iso[:10] if len(date_iso) >= 10 else date_iso


def _food_calories(food: dict[str, Any]) -> float:
    for fv in (food.get("food_values") or []):
        return float(fv.get("calories") or 0)
    return 0.0
