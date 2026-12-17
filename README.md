# Telegram AI Calorie Tracker Bot

Python Telegram bot that tracks calorie intake from meal photos using OpenAI vision, USDA FoodData Central / Open Food Facts nutrition data, and Supabase persistence.

## Features

- Telegram polling bot.
- English/Hebrew onboarding.
- AI-generated diet plan with user review before saving.
- Meal photo analysis: **one** vision call identifies foods and grams; the code computes
  calories from per-100g values (USDA FoodData Central for regular food, Open Food Facts
  for packaged food and barcodes — barcodes are read from the photo). The AI's own per-100g
  guess is used only when no plausible database entry exists.
- Confirmation/correction loop before meal data is stored.
- Supabase schema for users, plans, foods, values, suggestions, feedback, reminders, and events.
- `/plan_food` command for 3 personalized meal options.
- `/halavi` command for the 6-hour meat-to-dairy check.
- Reminders (each switchable with `/reminders`): 08:00 weigh-in (only if not weighed today),
  13:30 log nudge (only if nothing logged), 21:00 daily summary with numbers, 18:00 abs
  (optional, with a "later" button).
- Survives restarts: pending meal confirmation, onboarding and "abs done today" are stored in Supabase.
- Reliability: starts even if Supabase is down (retries with backoff), touches the DB daily so the
  free project doesn't pause, and messages the admin when Supabase or OpenAI stop answering.

## Setup

1. Create a Telegram bot with BotFather and copy the token.
2. Create a Supabase project.
3. Run `supabase/schema.sql` in the Supabase SQL editor (existing installs: run the files in `supabase/migrations/`).
4. Copy `.env.example` to `.env` and fill in the values.
5. Install dependencies:

```powershell
python -m pip install -r requirements.txt
```

6. Start the bot:

```powershell
python -m calorie_tracker_bot
```

## Commands

- `/start` starts onboarding or welcomes back an existing user.
- `/help` shows basic usage.
- `/plan_food` returns 3 meal options and saves user feedback.
- `/halavi` checks whether 6 hours passed since the latest confirmed meat meal.
- `/reminders` turns each reminder on/off.
- `/health` (admin) checks Supabase and OpenAI and shows the configured models.

## Code layout

- `app.py` — startup, handler registration, background health/keep-alive jobs
- `handlers/` — Telegram handlers by feature (meals, commands, onboarding, reminders, admin, callbacks, text router)
- `meal_calc.py` — calorie math (grams x per-100g); `meal_pipeline.py` — parallel nutrition lookups
- `usda.py`, `open_food_facts.py`, `barcode.py` — nutrition sources
- `reminders.py`, `state_store.py`, `health.py`, `repository.py` (Supabase, run off the event loop)

Deploy: see `DEPLOYMENT.md` (`scripts/deploy.sh`).

The bot also accepts `/plan-food` as plain text for convenience.

## Data Notes

Open Food Facts is free and open, but strongest for packaged foods. Homemade meal nutrition is estimated by GPT and must be confirmed by the user. Every saved meal stores the nutrition source and confidence.

## Development

Run tests after installing dev dependencies:

```powershell
python -m pytest
```

Without pytest, the included tests can also be run with:

```powershell
python -m unittest discover -s tests
```

## Logs

The bot logs startup, Telegram commands, onboarding progress, OpenAI requests, Open Food Facts lookups, Supabase writes, reminders, and errors to the terminal.

Set the level in `.env`:

```env
LOG_LEVEL=INFO
```

Use `LOG_LEVEL=DEBUG` only while debugging locally. Logs avoid API keys, full prompts, image bytes, and raw user message text.

## Safety

The bot provides nutrition estimates and goal support. It is not medical advice and should not be used for diagnosis or treatment.
