"""/start, the password gate, onboarding questions, plan review and plan reset."""
from __future__ import annotations

import asyncio
import hmac
import logging
from typing import Any

from telegram import Update
from telegram.ext import ContextTypes

from ..formatting import format_plan
from ..localization import message, prompt
from ..onboarding import OnboardingDraft, OnboardingStep, apply_answer, first_step
from ..reminders import restore_user_reminders
from ..services import (
    AI_QUOTA_MESSAGE,
    Services,
    get_services,
    is_accept,
    is_openai_quota_error,
    load_profile,
    telegram_id_of,
)
from .keyboards import plan_keyboard, reset_keyboard

logger = logging.getLogger(__name__)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    logger.info("Command /start received | telegram_id=%s", telegram_id)
    row = await services.repo.get_user_by_telegram_id(telegram_id)
    if row and await services.repo.get_active_plan(row["id"]):
        await update.effective_message.reply_text(message("welcome_back"))
        return

    if not row:
        if not services.settings.bot_password:
            logger.info("New user rejected — registration closed (BOT_PASSWORD unset) | telegram_id=%s", telegram_id)
            await update.effective_message.reply_text(message("registration_closed"))
            return
        services.state.pending_password.add(telegram_id)
        await services.store.onboarding(telegram_id)
        logger.info("New user — password gate | telegram_id=%s", telegram_id)
        await update.effective_message.reply_text(message("password_prompt"))
        return

    await _begin_onboarding(update.effective_message, services, telegram_id)


def password_matches(services: Services, text: str) -> bool:
    expected = services.settings.bot_password
    return bool(expected) and hmac.compare_digest(text.strip().encode(), expected.encode())


async def handle_password(update: Update, services: Services, telegram_id: int, text: str) -> None:
    if password_matches(services, text):
        services.state.pending_password.discard(telegram_id)
        logger.info("Password accepted — starting onboarding | telegram_id=%s", telegram_id)
        await _begin_onboarding(update.effective_message, services, telegram_id)
    else:
        logger.info("Password rejected | telegram_id=%s", telegram_id)
        await update.effective_message.reply_text(message("password_wrong"))


async def _begin_onboarding(msg: Any, services: Services, telegram_id: int) -> None:
    draft = OnboardingDraft(telegram_id=str(telegram_id))
    services.state.onboarding_drafts[telegram_id] = draft
    services.state.onboarding_steps[telegram_id] = first_step()
    await asyncio.gather(
        services.store.onboarding(telegram_id),
        msg.reply_text(message("welcome_new") + "\n\n" + prompt(first_step(), draft=draft)),
    )


async def handle_onboarding_text(update: Update, services: Services, telegram_id: int, text: str) -> None:
    draft = services.state.onboarding_drafts[telegram_id]
    step = services.state.onboarding_steps[telegram_id]
    try:
        next_step_val = apply_answer(draft, step, text)
    except ValueError as exc:
        await update.effective_message.reply_text(str(exc))
        return

    if next_step_val != OnboardingStep.COMPLETE:
        services.state.onboarding_steps[telegram_id] = next_step_val
        await asyncio.gather(
            services.store.onboarding(telegram_id),
            update.effective_message.reply_text(prompt(next_step_val, draft)),
        )
        return

    profile = draft.to_profile()
    logger.info("Onboarding complete; generating plan | telegram_id=%s", telegram_id)
    await update.effective_message.reply_text(message("building_plan"))
    try:
        plan = await services.ai.generate_plan(profile)
    except Exception as exc:
        if is_openai_quota_error(exc):
            await update.effective_message.reply_text(AI_QUOTA_MESSAGE)
            return
        raise

    await services.repo.upsert_user(profile)
    services.state.onboarding_drafts.pop(telegram_id, None)
    services.state.onboarding_steps.pop(telegram_id, None)
    services.state.pending_plans[telegram_id] = plan
    await asyncio.gather(services.store.onboarding(telegram_id), services.store.pending_plan(telegram_id))
    await update.effective_message.reply_text(
        f"{format_plan(plan)}\n\n{message('plan_review')}",
        reply_markup=plan_keyboard(),
    )


async def handle_plan_review_text(update: Update, services: Services, telegram_id: int, text: str) -> None:
    loaded = await load_profile(services, telegram_id)
    if not loaded:
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    _user_row, profile = loaded
    if is_accept(text):
        await process_plan_accept(update.effective_message, services, telegram_id)
        return

    revision = await services.ai.revise_plan(profile, services.state.pending_plans[telegram_id], text)
    services.state.pending_plans[telegram_id] = revision.revised_plan
    await services.store.pending_plan(telegram_id)
    prefix = "" if revision.accepted else f"{revision.rejection_reason}\n\n"
    await update.effective_message.reply_text(
        f"{prefix}{format_plan(revision.revised_plan)}\n\n{message('plan_review')}",
        reply_markup=plan_keyboard(),
    )


async def process_plan_accept(msg: Any, services: Services, telegram_id: int) -> None:
    loaded = await load_profile(services, telegram_id)
    if not loaded or telegram_id not in services.state.pending_plans:
        await msg.reply_text(message("need_onboarding"))
        return
    user_row, _profile = loaded
    await services.repo.insert_plan(user_row["id"], services.state.pending_plans[telegram_id])
    services.state.pending_plans.pop(telegram_id, None)
    await services.store.pending_plan(telegram_id)
    await restore_user_reminders(services.repo, services.reminders, user_row)
    logger.info("Plan saved and reminders scheduled | telegram_id=%s", telegram_id)
    await msg.reply_text(message("plan_saved"))


async def reset_plan_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    services = get_services(context)
    telegram_id = telegram_id_of(update)
    if not await load_profile(services, telegram_id):
        await update.effective_message.reply_text(message("need_onboarding"))
        return
    await update.effective_message.reply_text(message("reset_plan_warning"), reply_markup=reset_keyboard())


async def process_reset_plan(msg: Any, services: Services, telegram_id: int) -> None:
    loaded = await load_profile(services, telegram_id)
    if not loaded:
        await msg.reply_text(message("need_onboarding"))
        return
    _user_row, profile = loaded
    await msg.reply_text(message("reset_plan_building"))
    try:
        plan = await services.ai.generate_plan(profile)
    except Exception as exc:
        if is_openai_quota_error(exc):
            await msg.reply_text(AI_QUOTA_MESSAGE)
            return
        raise
    services.state.pending_plans[telegram_id] = plan
    await services.store.pending_plan(telegram_id)
    await msg.reply_text(f"{format_plan(plan)}\n\n{message('plan_review')}", reply_markup=plan_keyboard())
