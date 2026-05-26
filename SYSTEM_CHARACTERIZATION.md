# System Characterization

## Purpose

The system is a Telegram calorie-tracking assistant. It helps a user create a goal-based nutrition plan, analyze meal photos, store confirmed calorie and macro data, receive reminders, request meal suggestions, and check the 6-hour meat-to-dairy interval for religious practice.

## Actors

- User: Telegram user tracking food intake.
- Telegram Bot: Conversational interface and photo intake.
- OpenAI API: Generates plans, identifies meal content, estimates nutrition, and suggests meals.
- Open Food Facts: Free/open nutrition enrichment source.
- Supabase: Primary database for user profiles, plans, meals, values, suggestions, feedback, reminders, and events.

## Main Workflows

1. Onboarding
   - User runs `/start`.
   - Bot asks language, name, height, weight, goal, weekly training count, abs reminder preference, and food preferences/allergies.
   - AI generates a plan.
   - User accepts or requests changes.
   - Accepted plan is stored in Supabase.

2. Meal Tracking
   - User sends a meal photo.
   - AI identifies visible foods and portions.
   - Open Food Facts enriches matching foods where possible.
   - AI reconciles data into a final analysis.
   - User accepts or corrects.
   - Confirmed meal is stored in `foods` and `food_values`.

3. Meal Suggestions
   - User runs `/plan_food`.
   - AI uses profile, active plan, meals eaten today, prior feedback, and time of day.
   - Bot returns exactly 3 options.
   - User response is saved as feedback.

4. Halavi Check
   - User runs `/halavi`.
   - Bot finds the latest confirmed `meat` meal.
   - Bot reports whether 6 hours have passed.

5. Reminders
   - Regular water and morale reminders are scheduled.
   - AI meal nudges point users to `/plan_food`.
   - Abs reminders run 3 times daily only for users who opted in.

## Trust Boundaries

- Telegram input is untrusted and must be validated.
- AI output is untrusted until parsed through Pydantic schemas.
- Open Food Facts data is user-contributed and treated as estimated.
- Supabase service role key must stay server-side only.
- Meal photo analysis must be confirmed by the user before persistence.

## Important Constraints

- v1 runs with Telegram polling.
- Units are centimeters and kilograms.
- Nutrition values are estimates.
- The bot should reject unsafe or goal-breaking plan changes.
- Database writes happen only after explicit user acceptance for plans and meals.

## Future Improvements

- Webhook deployment with FastAPI.
- Durable conversation state in Supabase instead of in-memory runtime state.
- Admin dashboard for logs and failed AI calls.
- Barcode scanning for packaged food.
- More granular reminder preferences.
- Nutrition-data confidence scoring with multiple Open Food Facts candidates.
