from __future__ import annotations

import base64
import json
import logging
import time
from datetime import datetime
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .domain import (
    DietPlan,
    FreeTextIntent,
    MealItems,
    MealSuggestionResponse,
    PlanContent,
    PlanRevision,
    UserProfile,
)
from .plan_formula import CalorieTarget, compute_calorie_target
from .plan_policy import evaluate_plan_change_request

T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger(__name__)


class OpenAIService:
    """All OpenAI calls.

    vision_model: the single call per meal photo (identify foods + grams only).
    chat_model:   cheap model for chat/classification, text meals and corrections.
    plan_model:   plan writing and meal suggestions (rare calls).
    """

    def __init__(
        self,
        api_key: str,
        vision_model: str,
        chat_model: str,
        plan_model: str,
        health: Any = None,
        reasoning_effort: str | None = "low",
        timeout_seconds: float = 90,
    ) -> None:
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(api_key=api_key, timeout=timeout_seconds, max_retries=1)
        self.vision_model = vision_model
        self.chat_model = chat_model
        self.plan_model = plan_model
        self.health = health
        self.reasoning_effort = reasoning_effort
        self._no_reasoning_models: set[str] = set()
        self.last_usage: tuple[int, int] | None = None  # (input_tokens, output_tokens) of the last call

    async def ping(self) -> None:
        """Health check: costs no tokens; raises if OpenAI, the key or the model is unusable.

        The caller (the periodic health job) records the outcome.
        """
        await self.client.models.retrieve(self.vision_model)

    def _record(self, exc: BaseException | None) -> None:
        if self.health is None:
            return
        if exc is None:
            self.health.record_success("openai")
        elif _is_outage_error(exc):
            self.health.record_failure("openai", exc)

    async def generate_plan(self, profile: UserProfile) -> DietPlan:
        logger.info("OpenAI generate_plan requested | telegram_id=%s", profile.telegram_id)

        target = compute_calorie_target(
            weight_kg=profile.weight_kg,
            height_cm=profile.height_cm,
            age=profile.age,
            sex=profile.sex.value,
            trainings_per_week=profile.trainings_per_week,
            goal_type=profile.goal_type.value,
            goal_rate_kg_per_week=profile.goal_rate_kg_per_week,
        )
        logger.info(
            "Calorie target computed | telegram_id=%s | bmr=%.0f | tdee=%.0f | target=%s | protein=%.0fg | carbs=%.0fg | fat=%.0fg",
            profile.telegram_id,
            target.bmr,
            target.tdee,
            target.daily_calories,
            target.protein_g,
            target.carbs_g,
            target.fat_g,
        )

        prompt = _generate_plan_prompt(profile, target)
        content = await self._json_response(
            model=self.plan_model,
            prompt=prompt,
            output_model=PlanContent,
            schema_name="plan_content",
        )

        return DietPlan(
            daily_calories=target.daily_calories,
            protein_g=target.protein_g,
            carbs_g=target.carbs_g,
            fat_g=target.fat_g,
            allowed_foods=content.allowed_foods,
            preferred_foods=content.preferred_foods,
            restrictions=content.restrictions,
            plan_text=content.plan_text,
            ai_reasoning_summary=content.ai_reasoning_summary,
        )

    async def revise_plan(
        self,
        profile: UserProfile,
        current_plan: DietPlan,
        requested_changes: str,
    ) -> PlanRevision:
        logger.info(
            "OpenAI revise_plan requested | telegram_id=%s | request_length=%s",
            profile.telegram_id,
            len(requested_changes),
        )
        policy = evaluate_plan_change_request(requested_changes)
        if not policy.allowed:
            logger.info(
                "Plan revision blocked by local policy | telegram_id=%s | reason=%s",
                profile.telegram_id,
                policy.reason,
            )
            return PlanRevision(
                accepted=False,
                rejection_reason=policy.reason,
                revised_plan=current_plan,
            )

        prompt = f"""Revise the diet plan below based on the requested changes.
Only change what was requested. Keep all calorie and macro numbers unchanged unless specifically asked.
If a request would harm the user's goal or safety, reject it and explain why.
Write all text fields in Hebrew.

User profile:
{json.dumps(_profile_for_prompt(profile), ensure_ascii=False, indent=2)}

Current plan:
{current_plan.model_dump_json(indent=2)}

Requested changes:
{requested_changes}
"""
        return await self._json_response(
            model=self.plan_model,
            prompt=prompt,
            output_model=PlanRevision,
            schema_name="plan_revision",
        )

    async def identify_meal(
        self,
        images: list[tuple[bytes, str]],
        profile: UserProfile,
    ) -> MealItems:
        """The one vision call per meal: what is on the plate and how many grams."""
        logger.info(
            "OpenAI identify_meal requested | telegram_id=%s | images=%s | bytes=%s",
            profile.telegram_id,
            len(images),
            sum(len(b) for b, _ in images),
        )
        many = len(images) > 1
        prompt = f"""{"These " + str(len(images)) + " photos all show the SAME meal; count an item seen in several photos once." if many else "Identify the meal in the photo."}

Your job is ONLY to identify foods and estimate grams. Do NOT compute meal calories — the
code computes them from a nutrition database.

For every distinct food or drink:
- name: short Hebrew name.
- search_term: English, USDA FoodData Central style, including preparation state, e.g.
  "rice, white, cooked", "chicken breast, grilled", "bread, pita, white", "hummus",
  "egg, whole, fried", "olive oil". Use the cooked/as-eaten form, never raw/dry unless it is eaten raw.
- grams: edible weight as eaten. Use plate (~26 cm) / bowl / cutlery / hand size as scale.
  Include visible oil, sauce and dressing as their own items when they add calories.
- is_packaged + brand: true only for a packaged/branded product (yogurt cup, protein bar, can, bottle).
- confidence: 0-1 for this item's identity and weight.
- fallback_per_100g: typical nutrition per 100 g of this item as eaten. Only used if the
  database has no entry, so give realistic values.

Also:
- barcode: the digits of a product barcode if one is clearly readable in the photo, else "".
- meal_name: short Hebrew name for the whole meal.
- meal_type: breakfast/lunch/dinner/snack/unknown. kosher_type: meat/dairy/pareve/unknown.
- notes: one short Hebrew sentence only if something is genuinely uncertain, else "".

User dietary notes: {", ".join(profile.preferences) or "none"}
"""
        return await self._json_response(
            model=self.vision_model,
            prompt=prompt,
            output_model=MealItems,
            schema_name="meal_items",
            image_urls=[_to_data_url(b, m) for b, m in images],
        )

    async def parse_text_meal(self, text: str, profile: UserProfile) -> MealItems:
        logger.info(
            "OpenAI parse_text_meal requested | telegram_id=%s | text_length=%s",
            profile.telegram_id,
            len(text),
        )
        prompt = f"""Turn this meal description into a list of foods with grams.
Do NOT compute meal calories — the code does that from a nutrition database.

{_ITEM_FIELD_RULES}

Meal description: "{text}"
User dietary notes: {", ".join(profile.preferences) or "none"}
"""
        return await self._json_response(
            model=self.chat_model,
            prompt=prompt,
            output_model=MealItems,
            schema_name="meal_items",
        )

    async def correct_meal(self, current: MealItems, correction: str, profile: UserProfile) -> MealItems:
        """Apply the user's correction to the item list (text only — cheap model)."""
        logger.info(
            "OpenAI correct_meal requested | telegram_id=%s | items=%s | correction_length=%s",
            profile.telegram_id,
            len(current.items),
            len(correction),
        )
        prompt = f"""The user corrected a logged meal. Return the full corrected item list.
- Apply the correction exactly: changed names, grams, added or removed items.
- Keep every item the correction does not mention unchanged.
- If the user gives a quantity like "2 slices" or "a cup", convert it to grams.
- Do NOT compute meal calories.

{_ITEM_FIELD_RULES}

Current meal (JSON):
{current.model_dump_json(indent=1)}

User correction: "{correction}"
"""
        return await self._json_response(
            model=self.chat_model,
            prompt=prompt,
            output_model=MealItems,
            schema_name="meal_items",
        )

    async def suggest_meals(
        self,
        profile: UserProfile,
        plan: DietPlan,
        today_foods: list[dict[str, Any]],
        recent_suggestion_feedback: list[dict[str, Any]],
        now: datetime,
        recent_history: list[dict[str, Any]] | None = None,
    ) -> MealSuggestionResponse:
        logger.info(
            "OpenAI suggest_meals requested | telegram_id=%s | today_foods=%s | feedback_rows=%s | history_rows=%s",
            profile.telegram_id,
            len(today_foods),
            len(recent_suggestion_feedback),
            len(recent_history or []),
        )
        today_calories = sum(
            float((fv.get("calories") or 0))
            for f in today_foods
            for fv in (f.get("food_values") or [])
        )
        remaining = max(0, plan.daily_calories - today_calories)

        history_rows = [
            {"name": f.get("name"), "meal_type": f.get("meal_type"), "calories": _food_calories(f), "date": f.get("date")}
            for f in (recent_history or [])
        ]

        prompt = f"""Suggest exactly 3 meal options for right now.

Rules:
- Respect all allergies and dietary restrictions strictly.
- Each option must be realistic, practical, and fit within remaining calories.
- Incorporate feedback from previous suggestions.
- Use the user's meal history to understand their eating habits and preferences — suggest foods they actually eat.
- Vary options (don't repeat the same meal types or today's meals).
- Write all text fields (title, description, why_it_fits, notes) in Hebrew.
- Keep title short (3-5 words) and description concise (1-2 sentences).

Current time: {now.isoformat()}
User: {json.dumps(_profile_for_prompt(profile), ensure_ascii=False, indent=2)}
Plan target: {plan.daily_calories} kcal/day | protein {plan.protein_g:.0f}g | carbs {plan.carbs_g:.0f}g | fat {plan.fat_g:.0f}g
Restrictions: {plan.restrictions}

Today so far: {today_calories:.0f} kcal eaten ({len(today_foods)} meals)
Remaining today: ~{remaining:.0f} kcal

Meals eaten today:
{json.dumps([{"name": f.get("name"), "meal_type": f.get("meal_type"), "calories": _food_calories(f)} for f in today_foods], ensure_ascii=False, indent=2)}

Meal history (past 20 meals — reveals actual eating patterns and preferences):
{json.dumps(history_rows, ensure_ascii=False, indent=2)}

Previous suggestion feedback (use to avoid repeated choices and honour preferences):
{json.dumps(recent_suggestion_feedback[-10:], ensure_ascii=False, indent=2)}
"""
        return await self._json_response(
            model=self.plan_model,
            prompt=prompt,
            output_model=MealSuggestionResponse,
            schema_name="meal_suggestions",
        )

    async def classify_and_respond(
        self,
        text: str,
        profile: UserProfile,
        plan: DietPlan,
        today_totals: dict[str, Any] | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> FreeTextIntent:
        logger.info(
            "OpenAI classify_and_respond requested | telegram_id=%s | text_length=%s | history_turns=%s",
            profile.telegram_id,
            len(text),
            len(history) // 2 if history else 0,
        )
        today_context = ""
        if today_totals and today_totals.get("meals", 0) > 0:
            eaten = today_totals.get("calories", 0)
            remaining = max(0, plan.daily_calories - eaten)
            today_context = (
                f"\nToday so far: {eaten:.0f} kcal eaten across {today_totals['meals']} meals "
                f"({today_totals.get('protein_g', 0):.0f}g protein | {today_totals.get('carbs_g', 0):.0f}g carbs | {today_totals.get('fat_g', 0):.0f}g fat). "
                f"~{remaining:.0f} kcal remaining."
            )

        goal_label = {
            "lose_fat": f"ירידה בשומן ({profile.goal_rate_kg_per_week} ק״ג/שבוע)",
            "gain_muscle": f"עלייה במסה ({profile.goal_rate_kg_per_week} ק״ג/שבוע)",
            "maintain": "שמירה על משקל",
        }.get(profile.goal_type.value, profile.goal_type.value)

        prompt = f"""אתה עוזר תזונה חכם ואישי בבוט טלגרם למעקב קלוריות. אתה מכיר היטב את המשתמש ואת המטרות שלו.

## זהות ודרך תקשורת
- דבר בעברית טבעית, ישירה, חמה אבל לא מתחנפת
- תן תשובות קצרות וממוקדות (2-4 משפטים בד״כ)
- כשיש שאלה ספציפית — ענה עליה ישירות עם עצה מעשית
- כשרלוונטי — ציין פקודת בוט רלוונטית (/today, /log, /plan_food, /weight, /edit, /stats)

## פרטי המשתמש
שם: {profile.name} | מטרה: {goal_label}
יעד יומי: {plan.daily_calories} קק״ל | חלבון {plan.protein_g:.0f}ג׳ | פחמימות {plan.carbs_g:.0f}ג׳ | שומן {plan.fat_g:.0f}ג׳
העדפות: {', '.join(profile.preferences) or 'ללא'}{today_context}

## הוראות סיווג
סווג את ההודעה לכוונה אחת. כשהמשתמש מבקש מידע שיש לבוט פקודה בשבילו — בחר את הכוונה של הפקודה, לא "chat":
- "food_log": תיאור אוכל שהמשתמש אכל או רוצה לתעד (ארוחה, מנה, "אכלתי X", "היה לי X", כמות + מזון)
- "show_today": מה אכל היום / כמה קלוריות היום / כמה נשאר לי היום / סיכום יומי / כמה חלבון אכלתי היום
- "show_week": סיכום שבועי / איך היה השבוע / השבוע האחרון
- "show_stats": התקדמות כללית, סטטיסטיקות, רצף ימים, מגמת משקל לאורך זמן, "כמה ירדתי"
- "log_weight": המשתמש מדווח משקל עם מספר ("שוקל 73.5", "המשקל היום 80") — מלא weight_kg
- "weight_prompt": רוצה לרשום משקל אבל בלי מספר ("אני רוצה להישקל", "לרשום משקל")
- "suggest_meal": מה לאכול עכשיו / רעיון לארוחה / הצעות לארוחת ערב
- "halavi": האם אפשר לאכול חלבי / כמה זמן עבר מבשרי / מתי אפשר חלב
- "chat": רק שאלה אמיתית שאין לה פקודה — שאלת תזונה כללית, עצה, ברכה, עידוד, בלבול

עבור "food_log":
- reply = אישור קצר בעברית (כגון "יאללה, מנתח! 🍽️")
- food_identification: רשימת המזונות והגרמים בלבד (בלי לחשב קלוריות לארוחה):
{_ITEM_FIELD_RULES}

עבור "chat":
- reply = תשובה מועילה, ספציפית, ממוקדת בעברית. הסתמך על ההיסטוריה אם יש כזו.

עבור כל שאר הכוונות: reply = משפט קצר מאוד או ריק (הבוט ישלח את הנתונים בעצמו).
food_identification = null בכל כוונה חוץ מ-"food_log". weight_kg = null בכל כוונה חוץ מ-"log_weight".

הודעת המשתמש: "{text}"
"""
        return await self._json_response(
            model=self.chat_model,
            prompt=prompt,
            output_model=FreeTextIntent,
            schema_name="free_text_intent",
            history=history,
        )

    async def _json_response(
        self,
        model: str,
        prompt: str,
        output_model: type[T],
        schema_name: str,
        image_url: str | None = None,
        image_urls: list[str] | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> T:
        content: list[dict[str, str]] = [{"type": "input_text", "text": prompt}]
        if image_urls:
            for url in image_urls:
                content.append({"type": "input_image", "image_url": url})
        elif image_url:
            content.append({"type": "input_image", "image_url": image_url})

        if history:
            input_messages: list[dict[str, Any]] = []
            for msg in history:
                if msg["role"] == "user":
                    input_messages.append({"role": "user", "content": [{"type": "input_text", "text": msg["content"]}]})
                else:
                    input_messages.append({"role": "assistant", "content": [{"type": "output_text", "text": msg["content"]}]})
            input_messages.append({"role": "user", "content": content})
        else:
            input_messages = [{"role": "user", "content": content}]

        schema = _openai_strict_schema(output_model.model_json_schema())
        started = time.perf_counter()
        logger.info(
            "OpenAI request started | schema=%s | model=%s | images=%s | history_turns=%s",
            schema_name,
            model,
            len(image_urls or []) + (1 if image_url else 0),
            len(history) // 2 if history else 0,
        )
        request: dict[str, Any] = {
            "model": model,
            "input": input_messages,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "schema": schema,
                    "strict": True,
                }
            },
        }
        if self.reasoning_effort and model not in self._no_reasoning_models:
            request["reasoning"] = {"effort": self.reasoning_effort}
        try:
            try:
                response = await self.client.responses.create(**request)
            except Exception as exc:
                # Some models don't accept a reasoning setting: remember and retry without it.
                if "reasoning" in request and "reasoning" in str(exc).lower() and _status(exc) == 400:
                    logger.info("Model rejects reasoning.effort; retrying without | model=%s", model)
                    self._no_reasoning_models.add(model)
                    request.pop("reasoning")
                    response = await self.client.responses.create(**request)
                else:
                    raise
        except TypeError:
            logger.warning(
                "OpenAI SDK rejected structured text format; retrying schema-in-prompt fallback | schema=%s",
                schema_name,
            )
            fallback_messages = input_messages[:-1] + [
                {
                    "role": "user",
                    "content": content
                    + [
                        {
                            "type": "input_text",
                            "text": f"Return only valid JSON matching this schema: {json.dumps(schema)}",
                        }
                    ],
                }
            ]
            response = await self.client.responses.create(
                model=model,
                input=fallback_messages,
            )
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.exception("OpenAI request failed | schema=%s | elapsed_ms=%s", schema_name, elapsed_ms)
            self._record(exc)
            raise
        self._record(None)

        text = _extract_output_text(response)
        try:
            parsed = output_model.model_validate_json(text)
        except ValidationError:
            logger.warning("OpenAI JSON validation required object extraction fallback | schema=%s", schema_name)
            parsed = output_model.model_validate(json.loads(_extract_json_object(text)))

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        usage = getattr(response, "usage", None)
        self.last_usage = (int(getattr(usage, "input_tokens", 0) or 0), int(getattr(usage, "output_tokens", 0) or 0))
        logger.info(
            "OpenAI request completed | schema=%s | model=%s | elapsed_ms=%s | input_tokens=%s | output_tokens=%s",
            schema_name,
            model,
            elapsed_ms,
            getattr(usage, "input_tokens", None),
            getattr(usage, "output_tokens", None),
        )
        return parsed


# ── Prompt builders ──────────────────────────────────────────────────────────

def _generate_plan_prompt(profile: UserProfile, target: CalorieTarget) -> str:
    goal_label = {
        "lose_fat": f"lose fat at {profile.goal_rate_kg_per_week} kg/week",
        "gain_muscle": f"gain muscle at {profile.goal_rate_kg_per_week} kg/week",
        "maintain": "maintain current weight",
    }.get(profile.goal_type.value, profile.goal)

    return f"""Write a personalized nutrition plan explanation for this user.

The calorie and macro targets are fixed — do NOT change them.
Write plan_text in Hebrew. Be warm, concise, and practical. Address the user by first name.
Briefly explain why these numbers fit their goal. Do not include the raw numbers in plan_text (they're shown separately). Do not give medical advice.

Fixed targets:
- Daily calories: {target.daily_calories} kcal
- Protein: {target.protein_g:.0f}g | Carbs: {target.carbs_g:.0f}g | Fat: {target.fat_g:.0f}g
- BMR: {target.bmr:.0f} kcal | TDEE: {target.tdee:.0f} kcal

User:
- Name: {profile.name}
- Age: {profile.age} | Sex: {profile.sex.value} | Height: {profile.height_cm:.0f}cm | Weight: {profile.weight_kg:.1f}kg
- Goal: {goal_label}
- Training: {profile.trainings_per_week}x/week
- Dietary notes: {', '.join(profile.preferences) or 'none'}

Write all text fields in Hebrew (plan_text, ai_reasoning_summary).
Suggest 8-12 preferred_foods and list clear restrictions based on their goal and dietary notes.
"""


def _profile_for_prompt(profile: UserProfile) -> dict[str, Any]:
    return {
        "name": profile.name,
        "age": profile.age,
        "sex": profile.sex.value,
        "height_cm": profile.height_cm,
        "weight_kg": profile.weight_kg,
        "goal_type": profile.goal_type.value,
        "goal_rate_kg_per_week": profile.goal_rate_kg_per_week,
        "goal": profile.goal,
        "trainings_per_week": profile.trainings_per_week,
        "preferences": profile.preferences,
    }


def _food_calories(food: dict[str, Any]) -> float:
    for fv in (food.get("food_values") or []):
        return float(fv.get("calories") or 0)
    return 0.0


# ── Helpers ──────────────────────────────────────────────────────────────────

_ITEM_FIELD_RULES = """For every food: name (short Hebrew), search_term (English, USDA FoodData Central
style incl. preparation, e.g. "rice, white, cooked", "chicken breast, grilled"), grams (as eaten),
is_packaged + brand (true only for a branded packaged product), confidence (0-1), and
fallback_per_100g (typical nutrition per 100 g as eaten — used only if the database has no entry).
Also: meal_name (Hebrew), meal_type, kosher_type (meat/dairy/pareve/unknown), barcode ("" unless
digits were given), notes (one short Hebrew sentence or "")."""


def _status(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    return int(status) if isinstance(status, int) else None


def _is_outage_error(exc: BaseException) -> bool:
    """Errors that mean 'OpenAI is not answering us' (vs. a bad request from our side)."""
    name = type(exc).__name__
    if name in {
        "APIConnectionError",
        "APITimeoutError",
        "InternalServerError",
        "RateLimitError",
        "AuthenticationError",
        "PermissionDeniedError",
    }:
        return True
    status = _status(exc)
    return status is not None and (status >= 500 or status in (401, 403, 429))


def _to_data_url(image_bytes: bytes, mime_type: str) -> str:
    encoded = base64.b64encode(image_bytes).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _extract_output_text(response: Any) -> str:
    output_text = getattr(response, "output_text", None)
    if output_text:
        return str(output_text)

    if hasattr(response, "model_dump"):
        payload = response.model_dump()
    elif isinstance(response, dict):
        payload = response
    else:
        payload = json.loads(response.model_dump_json())

    texts: list[str] = []
    for item in payload.get("output", []):
        for content in item.get("content", []):
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                texts.append(content["text"])
    if texts:
        return "\n".join(texts)
    raise RuntimeError("OpenAI response did not include output text.")


def _extract_json_object(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return stripped
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("No JSON object found in OpenAI response.")
    return stripped[start : end + 1]


def _openai_strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    cleaned = json.loads(json.dumps(schema))
    _sanitize_schema_node(cleaned)
    return cleaned


def _sanitize_schema_node(node: Any) -> None:
    if isinstance(node, dict):
        for key in [
            "default", "examples", "title", "format",
            "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
            "minLength", "maxLength", "minItems", "maxItems", "pattern",
        ]:
            node.pop(key, None)

        if node.get("type") == "object" or "properties" in node or "additionalProperties" in node:
            properties = node.get("properties")
            if isinstance(properties, dict):
                node["required"] = list(properties.keys())
                for child in properties.values():
                    _sanitize_schema_node(child)
                node["additionalProperties"] = False
            else:
                node["type"] = "object"
                node["properties"] = {
                    "note": {
                        "type": "string",
                        "description": "Short JSON-like summary for values that do not fit the strict schema.",
                    }
                }
                node["required"] = ["note"]
                node["additionalProperties"] = False
                _sanitize_schema_node(node["properties"]["note"])
                return

        for key in ("$defs", "definitions"):
            definitions = node.get(key)
            if isinstance(definitions, dict):
                for child in definitions.values():
                    _sanitize_schema_node(child)

        for key in ("anyOf", "oneOf", "allOf"):
            variants = node.get(key)
            if isinstance(variants, list):
                for child in variants:
                    _sanitize_schema_node(child)

        items = node.get("items")
        if isinstance(items, dict):
            _sanitize_schema_node(items)

        additional = node.get("additionalProperties")
        if isinstance(additional, dict):
            _sanitize_schema_node(additional)

    elif isinstance(node, list):
        for child in node:
            _sanitize_schema_node(child)
