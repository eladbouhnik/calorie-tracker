"""Meal logging: photo / text -> AI items -> database calorie math -> user confirmation."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from telegram import Update
from telegram.ext import ContextTypes

from ..barcode import decode_image
from ..domain import FoodAnalysis, MealItems, UserProfile
from ..formatting import format_food_analysis
from ..localization import message
from ..meal_calc import items_from_saved_analysis
from ..runtime_state import PendingMeal
from ..services import (
    Services,
    get_services,
    is_accept,
    load_profile_and_plan,
    missing_profile_or_plan_message,
    short_id,
    telegram_id_of,
)
from .keyboards import date_picker_keyboard, delete_keyboard, dismiss_keyboard, meal_keyboard

logger = logging.getLogger(__name__)

MIME_JPEG = "image/jpeg"


# ── Photo ────────────────────────────────────────────────────────────────────

async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    file_id = _photo_file_id(update)
    logger.info("Photo received | telegram_id=%s | file_id=%s", telegram_id, short_id(file_id))

    loaded = await load_profile_and_plan(services, telegram_id)
    if not loaded:
        services.state.pending_photo_groups.pop(telegram_id, None)
        await update.effective_message.reply_text(await missing_profile_or_plan_message(services, telegram_id))
        return
    _user_row, profile, _plan = loaded

    previous = services.state.pending_photo_groups.pop(telegram_id, None)
    file_ids = [*(previous or []), file_id]
    edit_food_id = None
    if previous is not None:
        pending = services.state.pending_meals.get(telegram_id)
        edit_food_id = pending.edit_food_id if pending else None
        await update.effective_message.reply_text(message("photo_analyzing_multi").format(count=len(file_ids)))
    else:
        await update.effective_message.reply_text(message("photo_processing"))

    meal, analysis = await analyze_photos(services, context, file_ids, profile)
    pending = PendingMeal(items=meal, analysis=analysis, telegram_file_ids=file_ids, edit_food_id=edit_food_id)
    await _set_pending_and_show(update.effective_message, services, telegram_id, pending)


async def analyze_photos(
    services: Services,
    context: ContextTypes.DEFAULT_TYPE,
    file_ids: list[str],
    profile: UserProfile,
) -> tuple[MealItems, FoodAnalysis]:
    images = await asyncio.gather(*[_download(context, fid) for fid in file_ids])
    # Barcode decode (local, in a thread) runs at the same time as the single vision call.
    decode_task = asyncio.gather(*[asyncio.to_thread(decode_image, img) for img in images])
    meal = await services.ai.identify_meal([(img, MIME_JPEG) for img in images], profile)
    decoded = next((code for code in await decode_task if code), None)
    analysis = await services.resolver.analyze(meal, decoded_barcode=decoded)
    return meal, analysis


async def _download(context: ContextTypes.DEFAULT_TYPE, file_id: str) -> bytes:
    telegram_file = await context.bot.get_file(file_id)
    return bytes(await telegram_file.download_as_bytearray())


def _photo_file_id(update: Update) -> str:
    msg = update.effective_message
    if msg.photo:
        return msg.photo[-1].file_id
    if msg.document:
        return msg.document.file_id
    raise ValueError("No image file found.")


# ── Text meals ───────────────────────────────────────────────────────────────

async def process_text_meal(
    update: Update,
    services: Services,
    telegram_id: int,
    profile: UserProfile,
    text: str,
    meal: MealItems | None = None,
) -> None:
    await update.effective_message.reply_text(message("log_processing"))
    if meal is None or not meal.items:
        meal = await services.ai.parse_text_meal(text, profile)
    analysis = await services.resolver.analyze(meal)
    pending = PendingMeal(items=meal, analysis=analysis)
    await _set_pending_and_show(update.effective_message, services, telegram_id, pending)


async def handle_text_meal_prompt_reply(update: Update, services: Services, telegram_id: int, text: str) -> None:
    loaded = await load_profile_and_plan(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(await missing_profile_or_plan_message(services, telegram_id))
        return
    await process_text_meal(update, services, telegram_id, loaded[1], text)


# ── Review / correction ──────────────────────────────────────────────────────

async def handle_meal_review_text(update: Update, services: Services, telegram_id: int, text: str) -> None:
    if is_accept(text):
        await process_meal_accept(update.effective_message, services, telegram_id)
        return
    loaded = await load_profile_and_plan(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(await missing_profile_or_plan_message(services, telegram_id))
        return
    profile = loaded[1]
    pending: PendingMeal = services.state.pending_meals[telegram_id]
    logger.info("Meal correction received | telegram_id=%s | length=%s", telegram_id, len(text))
    corrected = await services.ai.correct_meal(pending.items, text, profile)
    # Keep the original time (matters when editing an already-saved meal).
    analysis = await services.resolver.analyze(
        corrected, consumed_at=pending.analysis.consumed_at, user_remarks=text
    )
    updated = PendingMeal(
        items=corrected,
        analysis=analysis,
        telegram_file_ids=pending.telegram_file_ids,
        edit_food_id=pending.edit_food_id,
        consumed_at_override=pending.consumed_at_override,
    )
    await _set_pending_and_show(update.effective_message, services, telegram_id, updated)


async def _set_pending_and_show(msg: Any, services: Services, telegram_id: int, pending: PendingMeal) -> None:
    services.state.pending_meals[telegram_id] = pending
    logger.info(
        "Meal ready for confirmation | telegram_id=%s | calories=%s | source=%s | confidence=%.2f",
        telegram_id,
        pending.analysis.calories,
        pending.analysis.nutrition_source.value,
        pending.analysis.confidence,
    )
    await asyncio.gather(
        services.store.pending_meal(telegram_id),
        msg.reply_text(
            f"{format_food_analysis(pending.analysis)}\n\n{message('analysis_review')}",
            reply_markup=meal_keyboard(),
        ),
    )


async def process_meal_accept(msg: Any, services: Services, telegram_id: int) -> None:
    pending: PendingMeal | None = services.state.pending_meals.get(telegram_id)
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if not row or pending is None:
        await msg.reply_text(await missing_profile_or_plan_message(services, telegram_id))
        return
    analysis = pending.analysis
    if pending.consumed_at_override:
        analysis = analysis.model_copy(update={"consumed_at": pending.consumed_at_override})
    elif analysis.consumed_at is None and not pending.edit_food_id:
        analysis = analysis.model_copy(update={"consumed_at": services.now()})

    if pending.edit_food_id:
        await services.repo.update_food(pending.edit_food_id, analysis)
        reply = message("meal_updated")
    else:
        await services.repo.insert_food_analysis(row["id"], analysis, pending.telegram_file_id or None)
        reply = message("meal_saved")
    services.state.pending_meals.pop(telegram_id, None)
    logger.info("Meal saved | telegram_id=%s | edit=%s | calories=%s", telegram_id, bool(pending.edit_food_id), analysis.calories)
    await asyncio.gather(services.store.pending_meal(telegram_id), msg.reply_text(reply))


# ── Edit / delete ────────────────────────────────────────────────────────────

def food_analysis_from_row(food: dict[str, Any]) -> FoodAnalysis:
    fv = (food.get("food_values") or [{}])[0]
    raw = fv.get("raw_values") or {}
    base: dict[str, Any] = {}
    if isinstance(raw, dict) and raw.get("name"):
        try:
            base = FoodAnalysis.model_validate(raw).model_dump()
        except Exception:
            base = {}
    base.update(
        name=food.get("name") or "ארוחה",
        meal_type=food.get("meal_type") or "unknown",
        kosher_type=food.get("food_type") or "unknown",
        consumed_at=datetime.fromisoformat(food["date"].replace("Z", "+00:00")) if food.get("date") else None,
        calories=float(fv.get("calories") or 0),
        protein_g=float(fv.get("protein_g") or 0),
        carbs_g=float(fv.get("carbs_g") or 0),
        fat_g=float(fv.get("fat_g") or 0),
        sugar_g=float(fv.get("sugar_g") or 0),
        fiber_g=float(fv.get("fiber_g") or 0),
        sodium_mg=float(fv.get("sodium_mg") or 0),
        confidence=float(food.get("confidence") or 0.5),
        nutrition_source=food.get("nutrition_source") or "ai_estimate",
        serving_description=food.get("serving_description") or "",
        serving_size_g=food.get("serving_size_g"),
        ai_notes=food.get("ai_notes") or "",
        user_remarks=food.get("user_remarks") or "",
    )
    return FoodAnalysis.model_validate(base)


async def do_edit_meal(msg: Any, services: Services, telegram_id: int, food: dict[str, Any]) -> None:
    analysis = food_analysis_from_row(food)
    pending = PendingMeal(
        items=items_from_saved_analysis(analysis),
        analysis=analysis,
        telegram_file_ids=[food["telegram_file_id"]] if food.get("telegram_file_id") else [],
        edit_food_id=food["id"],
    )
    services.state.pending_meals[telegram_id] = pending
    logger.info("Edit meal loaded | telegram_id=%s | food_id=%s", telegram_id, food["id"])
    await asyncio.gather(
        services.store.pending_meal(telegram_id),
        msg.reply_text(
            message("edit_meal_loaded").format(summary=format_food_analysis(analysis)),
            reply_markup=meal_keyboard(),
        ),
    )


async def do_delete_confirm(msg: Any, services: Services, telegram_id: int, food: dict[str, Any]) -> None:
    fv = (food.get("food_values") or [{}])[0]
    services.state.pending_delete[telegram_id] = food["id"]
    await msg.reply_text(
        message("delete_confirm_prompt").format(name=food.get("name", "ארוחה"), calories=float(fv.get("calories") or 0)),
        reply_markup=delete_keyboard(),
    )


# ── Meal callback buttons ────────────────────────────────────────────────────

async def handle_meal_callback(query: Any, services: Services, telegram_id: int, data: str) -> bool:
    """Returns True if ``data`` was a meal button."""
    state = services.state
    if data == "meal_accept":
        await dismiss_keyboard(query)
        await process_meal_accept(query.message, services, telegram_id)
    elif data == "meal_correct":
        await dismiss_keyboard(query)
        pending = state.pending_meals.get(telegram_id)
        current = f"נוכחי: {pending.analysis.name} | {pending.analysis.calories:g} קק״ל\n\n" if pending else ""
        await query.message.reply_text(f"{current}{message('meal_correct_prompt')}")
    elif data == "meal_cancel":
        await dismiss_keyboard(query)
        state.pending_meals.pop(telegram_id, None)
        state.pending_photo_groups.pop(telegram_id, None)
        await services.store.pending_meal(telegram_id)
        await query.message.reply_text("הארוחה בוטלה ולא נשמרה.")
    elif data == "meal_date_picker":
        if telegram_id in state.pending_meals:
            await query.edit_message_reply_markup(reply_markup=date_picker_keyboard())
    elif data == "meal_date_cancel":
        if telegram_id in state.pending_meals:
            await query.edit_message_reply_markup(reply_markup=meal_keyboard())
    elif data in ("meal_date_1", "meal_date_2", "meal_date_3"):
        pending = state.pending_meals.get(telegram_id)
        if pending is None:
            return True
        days_back = int(data.split("_")[-1])
        now = services.now()
        target = datetime(now.year, now.month, now.day, 12, 0, tzinfo=services.tz) - timedelta(days=days_back)
        pending.consumed_at_override = target
        await services.store.pending_meal(telegram_id)
        label = {1: "אתמול", 2: "לפני יומיים", 3: "לפני 3 ימים"}[days_back]
        await query.edit_message_reply_markup(reply_markup=meal_keyboard())
        await query.message.reply_text(f"📅 תאריך שונה ל{label} ({target.strftime('%d/%m/%Y')}) ✅\nעכשיו לחץ שמור ארוחה.")
    elif data == "meal_delete_confirm":
        await dismiss_keyboard(query)
        food_id = state.pending_delete.pop(telegram_id, None)
        if food_id:
            await services.repo.delete_food(food_id)
            logger.info("Meal deleted | telegram_id=%s | food_id=%s", telegram_id, food_id)
        await query.message.reply_text(message("meal_deleted"))
    elif data == "meal_delete_cancel":
        await dismiss_keyboard(query)
        state.pending_delete.pop(telegram_id, None)
    elif data == "photo_add_more":
        pending = state.pending_meals.get(telegram_id)
        if pending is None:
            return True
        # Keep the pending meal until the next photo arrives; then all photos are re-analysed together.
        state.pending_photo_groups[telegram_id] = list(pending.telegram_file_ids)
        await dismiss_keyboard(query)
        await query.message.reply_text(message("photo_add_more_prompt"))
    elif data.startswith("edit_sel_") or data.startswith("del_sel_"):
        await dismiss_keyboard(query)
        editing = data.startswith("edit_sel_")
        idx = int(data.split("_")[-1])
        food_ids = (state.pending_edit_list if editing else state.pending_delete_list).pop(telegram_id, [])
        food = await services.repo.get_food_by_id(food_ids[idx]) if idx < len(food_ids) else None
        if not food:
            await query.message.reply_text("ארוחה לא נמצאה.")
        elif editing:
            await do_edit_meal(query.message, services, telegram_id, food)
        else:
            await do_delete_confirm(query.message, services, telegram_id, food)
    else:
        return False
    return True
