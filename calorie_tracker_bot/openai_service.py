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
    FoodAnalysis,
    FreeTextIntent,
    MealIdentification,
    MealSuggestionResponse,
    OpenFoodFactsMatch,
    PlanContent,
    PlanRevision,
    UserProfile,
)
from .plan_formula import CalorieTarget, compute_calorie_target
from .plan_policy import evaluate_plan_change_request

T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger(__name__)


class OpenAIService:
    def __init__(
        self,
        api_key: str,
        model: str,
        high_accuracy_model: str,
    ) -> None:
        from openai import AsyncOpenAI

        self.client = AsyncOpenAI(api_key=api_key)
        self.model = model
        self.high_accuracy_model = high_accuracy_model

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
            model=self.high_accuracy_model,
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
            model=self.high_accuracy_model,
            prompt=prompt,
            output_model=PlanRevision,
            schema_name="plan_revision",
        )

    async def identify_meal(
        self,
        image_bytes: bytes,
        mime_type: str,
        profile: UserProfile,
        plan: DietPlan,
    ) -> MealIdentification:
        logger.info(
            "OpenAI identify_meal requested | telegram_id=%s | image_bytes=%s",
            profile.telegram_id,
            len(image_bytes),
        )
        data_url = _to_data_url(image_bytes, mime_type)
        prompt = f"""Identify all visible food and drink items in the photo. Reason step-by-step before returning results.

Step 1 — Identification: Name every visible food and drink item as specifically as possible (dish name, brand, cooking method).
Step 2 — Portion estimation: For each item, estimate portion in grams using visual cues — plate/bowl size, utensil scale, standard serving conventions, food thickness and spread.
Step 3 — Ingredients: List likely ingredients for each item (matters for allergens and macro accuracy).
Step 4 — Confidence: Assign confidence per item based on visibility and ambiguity.
Step 5 — Verify: Confirm no significant items were missed before finalizing.

Return:
- visible_items: each item with name, estimated portion in grams, likely ingredients, and confidence
- search_terms: English names suitable for Open Food Facts (prefer common or branded names)
- notes: any relevant observations (e.g. cooking method, hidden sauces, obscured items, uncertain portions)

Do not estimate final nutrition here — that happens in the next step.

User preferences to consider: {profile.preferences}
Plan restrictions: {plan.restrictions}
"""
        return await self._json_response(
            model=self.high_accuracy_model,
            prompt=prompt,
            output_model=MealIdentification,
            schema_name="meal_identification",
            image_url=data_url,
        )

    async def analyze_meal(
        self,
        identification: MealIdentification,
        open_food_facts_matches: list[OpenFoodFactsMatch],
        profile: UserProfile,
        plan: DietPlan,
        user_remarks: str = "",
        now: datetime | None = None,
        today_totals: dict[str, Any] | None = None,
        recent_meals: list[dict[str, Any]] | None = None,
    ) -> FoodAnalysis:
        logger.info(
            "OpenAI analyze_meal requested | telegram_id=%s | items=%s | off_matches=%s | remarks_length=%s",
            profile.telegram_id,
            len(identification.visible_items),
            len(open_food_facts_matches),
            len(user_remarks),
        )
        prompt = _analyze_meal_prompt(
            identification=identification,
            open_food_facts_matches=open_food_facts_matches,
            profile=profile,
            plan=plan,
            user_remarks=user_remarks,
            now=now,
            today_totals=today_totals,
            recent_meals=recent_meals,
        )
        return await self._json_response(
            model=self.high_accuracy_model,
            prompt=prompt,
            output_model=FoodAnalysis,
            schema_name="food_analysis",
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
            model=self.high_accuracy_model,
            prompt=prompt,
            output_model=MealSuggestionResponse,
            schema_name="meal_suggestions",
        )

    async def identify_meal_from_text(
        self,
        text: str,
        profile: UserProfile,
        plan: DietPlan,
    ) -> MealIdentification:
        logger.info(
            "OpenAI identify_meal_from_text requested | telegram_id=%s | text_length=%s",
            profile.telegram_id,
            len(text),
        )
        prompt = f"""Parse the following meal description into structured food items.

Return:
- visible_items: each item with name, estimated portion in grams, likely ingredients, and confidence
- search_terms: English names suitable for Open Food Facts (prefer common or branded names)
- notes: any relevant observations (e.g. unclear portion, approximate amount)

Meal description: "{text}"

User preferences to consider: {profile.preferences}
Plan restrictions: {plan.restrictions}
"""
        return await self._json_response(
            model=self.high_accuracy_model,
            prompt=prompt,
            output_model=MealIdentification,
            schema_name="meal_identification",
        )

    async def identify_meal_multi(
        self,
        images: list[tuple[bytes, str]],
        profile: UserProfile,
        plan: DietPlan,
    ) -> MealIdentification:
        logger.info(
            "OpenAI identify_meal_multi requested | telegram_id=%s | images=%s",
            profile.telegram_id,
            len(images),
        )
        if len(images) == 1:
            return await self.identify_meal(images[0][0], images[0][1], profile, plan)
        data_urls = [_to_data_url(img_bytes, mime) for img_bytes, mime in images]
        prompt = f"""Identify all visible food and drink items across all {len(images)} photos. These photos are all part of the same meal. Reason step-by-step before returning results.

Step 1 — Identification: For each photo, name every visible food and drink item as specifically as possible (dish name, brand, cooking method).
Step 2 — Deduplication: Items appearing in multiple photos are the same physical item — count them once.
Step 3 — Portion estimation: Estimate portion in grams using visual cues — plate/bowl size, utensil scale, standard serving conventions, food thickness and spread.
Step 4 — Ingredients: List likely ingredients for each item (matters for allergens and macro accuracy).
Step 5 — Confidence: Assign confidence per item based on visibility and ambiguity.
Step 6 — Verify: Confirm all significant items across all photos are included before finalizing.

Return:
- visible_items: all items from all photos combined, each with name, estimated portion in grams, likely ingredients, and confidence
- search_terms: English names suitable for Open Food Facts (prefer common or branded names)
- notes: any relevant observations (e.g. cooking method, hidden sauces, obscured items, uncertain portions)

Do not estimate final nutrition here — that happens in the next step.

User preferences to consider: {profile.preferences}
Plan restrictions: {plan.restrictions}
"""
        return await self._json_response(
            model=self.high_accuracy_model,
            prompt=prompt,
            output_model=MealIdentification,
            schema_name="meal_identification",
            image_urls=data_urls,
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
- כשרלוונטי — ציין את פקודת הבוט שעוזרת לנושא

## פקודות הבוט הזמינות (ציין כשרלוונטי):
/today — סיכום קלוריות ומאקרואים של היום
/week — סיכום שבועי
/stats — סטטיסטיקות כל הזמנים
/log — תיעוד ארוחה בטקסט
/plan_food — הצעות ארוחה מותאמות אישית
/weight — רישום משקל
/edit — עריכת הארוחה האחרונה
/delete — מחיקת הארוחה האחרונה
/reset — יצירת תוכנית תזונה חדשה
/help — כל הפקודות
📸 שליחת תמונה — ניתוח ארוחה מתמונה

## פרטי המשתמש
שם: {profile.name} | מטרה: {goal_label}
יעד יומי: {plan.daily_calories} קק״ל | חלבון {plan.protein_g:.0f}ג׳ | פחמימות {plan.carbs_g:.0f}ג׳ | שומן {plan.fat_g:.0f}ג׳
העדפות: {', '.join(profile.preferences) or 'ללא'}{today_context}

## הוראות סיווג
סווג את ההודעה:
- "food_log": תיאור אוכל שהמשתמש אכל או רוצה לתעד (ארוחה, מנה, "אכלתי X", "היה לי X", כמות + מזון)
- "chat": כל שאר — שאלה, ברכה, בקשת עזרה, שאלת תזונה, עידוד, בלבול

עבור "food_log":
- reply = אישור קצר בעברית (כגון "יאללה, מנתח! 🍽️")
- food_identification: מלא את כל שדות הזיהוי
  - visible_items: רשימת פריטי מזון — לכל פריט: name, estimated_portion_g (גרמים), likely_ingredients, confidence (0-1)
  - search_terms: שמות באנגלית מתאימים ל-Open Food Facts (לדוגמה: "chicken breast", "white rice")
  - notes: הערות רלוונטיות (כמות משוערת, אי-ודאות)

עבור "chat":
- reply = תשובה מועילה, ספציפית, ממוקדת בעברית. הסתמך על ההיסטוריה אם יש כזו.
- food_identification = null

הודעת המשתמש: "{text}"
"""
        return await self._json_response(
            model=self.high_accuracy_model,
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
            "OpenAI request started | schema=%s | model=%s | has_image=%s | history_turns=%s",
            schema_name,
            model,
            bool(image_url),
            len(history) // 2 if history else 0,
        )
        try:
            response = await self.client.responses.create(
                model=model,
                input=input_messages,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": schema_name,
                        "schema": schema,
                        "strict": True,
                    }
                },
            )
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
        except Exception:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            logger.exception("OpenAI request failed | schema=%s | elapsed_ms=%s", schema_name, elapsed_ms)
            raise

        text = _extract_output_text(response)
        try:
            parsed = output_model.model_validate_json(text)
        except ValidationError:
            logger.warning("OpenAI JSON validation required object extraction fallback | schema=%s", schema_name)
            parsed = output_model.model_validate(json.loads(_extract_json_object(text)))

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "OpenAI request completed | schema=%s | elapsed_ms=%s | output_chars=%s",
            schema_name,
            elapsed_ms,
            len(text),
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


def _analyze_meal_prompt(
    identification: MealIdentification,
    open_food_facts_matches: list[OpenFoodFactsMatch],
    profile: UserProfile,
    plan: DietPlan,
    user_remarks: str,
    now: datetime | None,
    today_totals: dict[str, Any] | None,
    recent_meals: list[dict[str, Any]] | None,
) -> str:
    now_str = (now or datetime.utcnow()).isoformat()

    today_context = ""
    if today_totals and today_totals.get("meals", 0) > 0:
        eaten = today_totals.get("calories", 0)
        remaining = max(0, plan.daily_calories - eaten)
        today_context = (
            f"\nToday so far: {eaten:.0f} kcal eaten across {today_totals['meals']} meals "
            f"(~{remaining:.0f} kcal remaining toward {plan.daily_calories} kcal target). "
            f"Protein: {today_totals.get('protein_g', 0):.0f}g | "
            f"Carbs: {today_totals.get('carbs_g', 0):.0f}g | "
            f"Fat: {today_totals.get('fat_g', 0):.0f}g"
        )

    recent_context = ""
    if recent_meals:
        names = [f.get("name", "?") for f in recent_meals[:3]]
        recent_context = f"\nRecent meals (for context, avoid duplicate logging): {', '.join(names)}"

    correction_block = ""
    if user_remarks:
        correction_block = f"""⚠️ USER CORRECTION — READ THIS FIRST ⚠️
The user explicitly corrected this meal after seeing the initial analysis.
Correction: "{user_remarks}"
→ Apply this correction precisely. Override any conflicting part of the original identification below.
→ If the user states a different food name, portion size, or quantity — use their version, not the original.
→ Do NOT anchor to the original identification for anything the correction addresses.

"""

    return f"""{correction_block}Compute the final nutrition analysis for this meal.

Use Open Food Facts data when available and relevant. Fall back to AI estimate when not.
If both sources used, set source to mixed. Classify kosher_type as meat, dairy, pareve, or unknown.
Give conservative estimates. Confidence should reflect data quality.
Write ai_notes in Hebrew — 1 short sentence only if there is something genuinely noteworthy (e.g. unusual portion, unclear item). Leave empty otherwise.

For each item in `items`, fill:
- portion_assumption: brief Hebrew explanation of how the portion was estimated (e.g. "חצי קערה בינונית, ~150g", "חזה עוף בינוני ללא עצם")
- calories_estimate, protein_g_estimate, carbs_g_estimate, fat_g_estimate: this item's contribution to total nutrition
The sum of all items' estimates should approximately equal the meal totals.

Current time: {now_str}
{today_context}
{recent_context}

User: {json.dumps(_profile_for_prompt(profile), ensure_ascii=False, indent=2)}
Plan: daily {plan.daily_calories} kcal | protein {plan.protein_g:.0f}g | carbs {plan.carbs_g:.0f}g | fat {plan.fat_g:.0f}g
Restrictions: {plan.restrictions}

Original meal identification{' (may be partially wrong — apply user correction above)' if user_remarks else ''}:
{identification.model_dump_json(indent=2)}

Open Food Facts matches:
{json.dumps([m.model_dump() for m in open_food_facts_matches], ensure_ascii=False, indent=2)}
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
