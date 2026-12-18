from __future__ import annotations

from datetime import date
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest


def plan_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ אישור", callback_data="plan_accept"),
            InlineKeyboardButton("✏️ שינויים", callback_data="plan_change"),
        ]
    ])


def meal_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ שמור ארוחה", callback_data="meal_accept"),
            InlineKeyboardButton("✏️ תיקון", callback_data="meal_correct"),
        ],
        [
            InlineKeyboardButton("📅 תאריך אחר", callback_data="meal_date_picker"),
            InlineKeyboardButton("📸 הוסף תמונה", callback_data="photo_add_more"),
        ],
        [
            InlineKeyboardButton("🗑️ ביטול", callback_data="meal_cancel"),
        ],
    ])


def date_picker_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("אתמול", callback_data="meal_date_1"),
            InlineKeyboardButton("לפני יומיים", callback_data="meal_date_2"),
            InlineKeyboardButton("לפני 3 ימים", callback_data="meal_date_3"),
        ],
        [
            InlineKeyboardButton("❌ ביטול", callback_data="meal_date_cancel"),
        ],
    ])


def delete_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🗑️ מחק", callback_data="meal_delete_confirm"),
            InlineKeyboardButton("❌ ביטול", callback_data="meal_delete_cancel"),
        ]
    ])


def suggestion_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("1️⃣ אפשרות 1", callback_data="suggestion_pick_0"),
            InlineKeyboardButton("2️⃣ אפשרות 2", callback_data="suggestion_pick_1"),
            InlineKeyboardButton("3️⃣ אפשרות 3", callback_data="suggestion_pick_2"),
        ],
        [
            InlineKeyboardButton("✍️ משוב חופשי", callback_data="suggestion_feedback"),
            InlineKeyboardButton("🔄 הצע שוב", callback_data="suggestion_regenerate"),
            InlineKeyboardButton("✖️ סגור", callback_data="suggestion_dismiss"),
        ],
    ])


_MEAL_ICONS = {"breakfast": "🌅", "lunch": "🍽️", "dinner": "🌙", "snack": "🍎"}


def meal_selection_keyboard(meals: list[dict], action_prefix: str) -> InlineKeyboardMarkup:
    rows = []
    for i, meal in enumerate(meals):
        name = meal.get("name") or "ארוחה"
        if len(name) > 20:
            name = name[:18] + "…"
        fv = (meal.get("food_values") or [{}])[0]
        calories = int(float(fv.get("calories") or 0))
        icon = _MEAL_ICONS.get(meal.get("meal_type") or "", "🍴")
        rows.append([InlineKeyboardButton(f"{icon} {name} — {calories} קק״ל", callback_data=f"{action_prefix}_{i}")])
    return InlineKeyboardMarkup(rows)


def admin_keyboard(users: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    rows = []
    for user in users:
        name = user.get("name") or "משתמש"
        if len(name) > 24:
            name = name[:22] + "…"
        tg_id = user.get("telegram_id")
        rows.append([InlineKeyboardButton(f"👤 {name} ({tg_id})", callback_data=f"admin_pick_{tg_id}")])
    rows.append([InlineKeyboardButton("↩️ צא ממצב צפייה", callback_data="admin_exit")])
    return InlineKeyboardMarkup(rows)


def reset_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✅ אפס תוכנית", callback_data="reset_plan_confirm"),
            InlineKeyboardButton("❌ ביטול", callback_data="reset_plan_cancel"),
        ]
    ])


async def dismiss_keyboard(query: Any) -> None:
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except BadRequest:
        pass


_WD = ["ב׳", "ג׳", "ד׳", "ה׳", "ו׳", "ש׳", "א׳"]


def short_day_label(date_str: str) -> str:
    try:
        d = date.fromisoformat(date_str)
        return f"{_WD[d.weekday()]} {d.day:02d}/{d.month:02d}"
    except (ValueError, AttributeError):
        return date_str[:10]
