from __future__ import annotations

from .onboarding import OnboardingDraft, OnboardingStep, step_progress


PROMPTS: dict[OnboardingStep, str] = {
    OnboardingStep.NAME: "מה שמך?",
    OnboardingStep.SEX: "מין ביולוגי לחישוב קלוריות:\n1 — זכר\n2 — נקבה",
    OnboardingStep.AGE: "מה גילך? (למשל: 28)",
    OnboardingStep.HEIGHT: "מה הגובה שלך בסנטימטרים? (למשל: 180)",
    OnboardingStep.WEIGHT: "מה המשקל הנוכחי שלך בקילוגרמים? (למשל: 80.5)",
    OnboardingStep.GOAL_TYPE: (
        "מה המטרה שלך?\n"
        "1 — ירידה בשומן\n"
        "2 — עלייה במסת שריר\n"
        "3 — שמירה על משקל"
    ),
    OnboardingStep.GOAL_RATE: (
        "באיזה קצב?\n"
        "1 — איטי (0.25 ק״ג לשבוע)\n"
        "2 — מומלץ (0.5 ק״ג לשבוע)\n"
        "3 — מהיר (0.75 ק״ג לשבוע)\n\n"
        "אפשר גם להקליד מספר, למשל: 0.5"
    ),
    OnboardingStep.TRAININGS: "כמה אימונים אתה עושה בדרך כלל בשבוע? (0–14)",
    OnboardingStep.ABS_REMINDER: "תרצה תזכורת יומית לאימון בטן?\nכן / לא",
    OnboardingStep.PREFERENCES: (
        "יש העדפות תזונה, אלרגיות, כשרות, צמחונות/טבעונות, "
        "או מאכלים שאתה נמנע מהם?\n"
        "אם לא — כתוב אין"
    ),
}

MESSAGES: dict[str, str] = {
    "welcome_new": (
        "ברוך הבא לבוט המעקב הקלורי! 👋\n\n"
        "אני עוזר לך לעקוב אחרי תזונה בצורה חכמה:\n"
        "📸 שלח תמונת ארוחה — אנתח קלוריות ומאקרואים אוטומטית\n"
        "✏️ או רשום ארוחה בטקסט עם /log\n"
        "📊 קבל סיכומים יומיים ושבועיים\n"
        "🍽️ קבל הצעות ארוחה שמתאימות לתוכנית שלך\n\n"
        "קודם כל נבנה לך תוכנית אישית — זה לוקח כ-2 דקות:"
    ),
    "welcome_back": (
        "שמח לראותך בחזרה! 👋\n\n"
        "📸 שלח תמונת ארוחה לתיעוד מהיר\n"
        "📊 /today — סיכום היום  |  📅 /week — השבוע\n"
        "🍽️ /plan_food — הצעות ארוחה  |  ⚖️ /weight — משקל\n\n"
        "שלח /help לכל הפקודות."
    ),
    "building_plan": "מעולה! בונה לך תוכנית תזונה...",
    "plan_review": "הנה התוכנית שלך. לחץ אישור לשמירה, או לחץ שינויים וספר לי מה לעדכן.",
    "plan_saved": (
        "התוכנית נשמרה ✅\n\n"
        "🎉 הכל מוכן! הנה מה שאפשר לעשות:\n\n"
        "📸 שלח תמונת ארוחה — ניתוח קלוריות אוטומטי\n"
        "✏️ /log — רישום ארוחה בטקסט (ללא תמונה)\n"
        "📊 /today — סיכום קלורי להיום עם התקדמות\n"
        "📅 /week — סקירה שבועית\n"
        "🍽️ /plan_food — 3 הצעות ארוחה שמתאימות לתוכנית\n"
        "⚖️ /weight — רישום משקל ומעקב שינויים\n"
        "✏️ /edit — עריכת ארוחה אחרונה שנשמרה\n"
        "🗑️ /delete — מחיקת ארוחה אחרונה\n"
        "🔄 /reset — בניית תוכנית תזונה חדשה\n"
        "🥩 /halavi — בדיקת המתנה בשר-חלב\n"
        "📈 /stats — כל הסטטיסטיקות שלך\n\n"
        "מתחילים — שלח תמונת ארוחה ראשונה 👇"
    ),
    "photo_processing": "מנתח את הארוחה...",
    "analysis_review": "אם זה נראה נכון — לחץ שמור ארוחה. אם משהו לא מדויק — לחץ תיקון.",
    "meal_saved": "ארוחה נשמרה ✅",
    "meal_updated": "ארוחה עודכנה ✅",
    "need_onboarding": "עדיין לא הגדרת פרופיל. שלח /start — לוקח כ-2 דקות.",
    "need_plan": "אשר את תוכנית התזונה קודם, ואז אוכל לעקוב אחרי ארוחות.",
    "plan_food_intro": "הנה 3 אפשרויות שמתאימות להמשך היום:",
    "suggestion_saved": "נשמר ✅",
    "intro_no_profile": (
        "👋 נראה שעדיין לא הגדרת פרופיל.\n\n"
        "שלח /start כדי להתחיל — אני אבנה לך תוכנית תזונה אישית ואעקוב אחרי כל ארוחה."
    ),
    "intro_no_plan": "יש לך פרופיל אבל עדיין לא אישרת תוכנית. שלח /start להמשך ההגדרה.",
    "help": (
        "📋 כל הפקודות:\n\n"
        "📸 שלח תמונה — ניתוח ארוחה אוטומטי\n"
        "✏️ /log — רישום ארוחה בטקסט\n"
        "📊 /today — סיכום קלורי להיום\n"
        "📅 /week — סקירה שבועית\n"
        "📈 /stats — סטטיסטיקות כלליות\n"
        "🍽️ /plan_food — הצעות ארוחה מותאמות\n"
        "⚖️ /weight — רישום משקל\n"
        "✏️ /edit — עריכת ארוחה אחרונה\n"
        "🗑️ /delete — מחיקת ארוחה אחרונה\n"
        "🔄 /reset — איפוס תוכנית תזונה\n"
        "🥩 /halavi — בדיקת שעות בשר-חלב\n"
        "⚙️ /start — הגדרת פרופיל מחדש"
    ),
    "plan_change_prompt": "ספר לי מה לשנות ואעדכן את התוכנית.",
    "meal_correct_prompt": "ספר לי מה לתקן — גודל מנה, רכיב חסר, כל דבר.",
    "weight_entry_prompt": "מה המשקל שלך היום? שלח מספר בק״ג, למשל: 80.5",
    "weight_divergence": "{message}",
    "weight_no_data": "אין רישומי משקל עדיין. השתמש ב-/weight 80.5 לרישום.",
    "today_no_meals": "אין ארוחות מתועדות להיום. שלח תמונת ארוחה כדי להתחיל.",
    "week_no_data": "אין מספיק נתונים לסיכום שבועי. המשך לתעד ארוחות!",
    "stats_no_data": "אין נתונים עדיין. שלח תמונת ארוחה ראשונה כדי להתחיל.",
    "no_meal_to_delete": "אין ארוחות מתועדות לאחרונה למחיקה.",
    "delete_confirm_prompt": "למחוק את הארוחה האחרונה?\n{name} — {calories:.0f} קק״ל",
    "meal_deleted": "ארוחה נמחקה ✅",
    "log_prompt": "תאר את הארוחה שלך — למשל: '2 ביצים קשות ולחם עם גבינה'",
    "log_processing": "מנתח תיאור הארוחה...",
    "no_meal_to_edit": "אין ארוחות מתועדות לאחרונה לעריכה.",
    "edit_meal_loaded": "ארוחה אחרונה שנשמרה:\n\n{summary}\n\nמה לתקן? תאר שינויים (כמות, רכיב חסר וכו׳), או לחץ שמור ארוחה לשמירה ללא שינוי.",
    "reset_plan_warning": "🔄 לאפס את תוכנית התזונה?\nהתוכנית הנוכחית תיארכב ותיבנה תוכנית חדשה על בסיס הפרופיל הנוכחי שלך.",
    "reset_plan_building": "בונה תוכנית חדשה...",
    "photo_add_more_prompt": "שלח תמונה נוספת לאותה ארוחה.",
    "photo_group_prompt": "תמונה {count} נוספה 📸\nשלח עוד תמונה לאותה ארוחה, או לחץ נתח ארוחה להמשיך.",
    "photo_analyzing_multi": "מנתח {count} תמונות...",
    "meal_date_changed": "📅 תאריך שונה ל-{date} ✅\nעכשיו לחץ שמור ארוחה.",
    "meal_date_picker_prompt": "בחר תאריך לרישום הארוחה:",
    "password_prompt": "🔒 הבוט הזה פרטי. הכנס סיסמא כדי להמשיך:",
    "password_wrong": "❌ סיסמא שגויה. נסה שוב:",
    "admin_only": "⛔ פקודה זו זמינה למנהלים בלבד.",
    "admin_menu_title": "👑 מצב מנהל — בחר משתמש לצפייה:",
    "admin_no_users": "אין משתמשים רשומים.",
    "admin_now_viewing": "👁️ עכשיו צופה בנתונים של: {name}\nהשתמש ב-/today /week /stats /questions. לחזרה — /exit_view.",
    "admin_view_exited": "↩️ יצאת ממצב צפייה. הנתונים חזרו לחשבון שלך.",
    "admin_not_viewing": "אינך במצב צפייה כרגע.",
    "admin_viewing_banner": "👁️ צופה כ: {name}\n\n",
    "questions_header": "💬 שיחות אחרונות של {name}:\n\n",
    "questions_none": "אין שיחות שמורות עבור {name} (היסטוריית שיחה נשמרת בזיכרון בלבד ומתאפסת באתחול).",
}


def prompt(step: OnboardingStep, draft: OnboardingDraft | None = None) -> str:
    n, total = step_progress(step, draft)
    header = f"[{n}/{total}] " if n > 0 else ""
    return header + PROMPTS[step]


def message(key: str) -> str:
    return MESSAGES.get(key, key)
