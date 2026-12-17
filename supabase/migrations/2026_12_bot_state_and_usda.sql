-- Run once in the Supabase SQL editor BEFORE deploying this version.
-- Safe to run more than once.

-- 1) Durable conversation state (pending meal confirmation, "abs done today",
--    onboarding progress, plan awaiting approval) + daily keep-alive row.
create table if not exists bot_state (
  telegram_id text not null,
  key text not null,
  value jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  primary key (telegram_id, key)
);

-- Only the server (service role) touches this table.
alter table bot_state enable row level security;

-- 2) Allow 'usda' as a nutrition source (calories now come from USDA FoodData Central).
alter table foods drop constraint if exists foods_nutrition_source_check;
alter table foods add constraint foods_nutrition_source_check
  check (nutrition_source in ('open_food_facts', 'usda', 'ai_estimate', 'mixed', 'manual'));

-- 3) Speeds up the 08:00 "already weighed today?" check.
create index if not exists idx_weight_logs_user_logged_at on weight_logs(user_id, logged_at desc);
