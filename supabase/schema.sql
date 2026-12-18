create extension if not exists "pgcrypto";

create or replace function set_updated_at()
returns trigger as $$
begin
  new.updated_at = now();
  return new;
end;
$$ language plpgsql;

create table if not exists users (
  id uuid primary key default gen_random_uuid(),
  telegram_id text not null unique,
  name text not null,
  language text not null default 'en' check (language in ('en', 'he')),
  plan_id uuid null,
  height_cm numeric(6,2) not null,
  weight_kg numeric(6,2) not null,
  goal text not null,
  num_of_trainings integer not null default 0 check (num_of_trainings between 0 and 14),
  abs_workout boolean not null default false,
  preferences jsonb not null default '[]'::jsonb,
  description text not null default '',
  is_admin boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table users add column if not exists is_admin boolean not null default false;

create table if not exists plans (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  daily_calories integer not null check (daily_calories between 500 and 7000),
  protein_g numeric(8,2) not null default 0,
  carbs_g numeric(8,2) not null default 0,
  fat_g numeric(8,2) not null default 0,
  allowed_foods jsonb not null default '[]'::jsonb,
  preferred_foods jsonb not null default '[]'::jsonb,
  restrictions jsonb not null default '[]'::jsonb,
  plan_text text not null,
  ai_reasoning_summary text not null default '',
  status text not null default 'active' check (status in ('active', 'archived')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table users
  drop constraint if exists users_plan_id_fkey;

alter table users
  add constraint users_plan_id_fkey foreign key (plan_id) references plans(id) on delete set null;

create table if not exists foods (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  name text not null,
  date timestamptz not null default now(),
  meal_type text not null default 'unknown' check (meal_type in ('breakfast', 'lunch', 'dinner', 'snack', 'unknown')),
  food_type text not null default 'unknown' check (food_type in ('meat', 'dairy', 'pareve', 'unknown')),
  serving_description text not null default '',
  serving_size_g numeric(10,2) null,
  confidence numeric(4,3) not null default 0 check (confidence between 0 and 1),
  nutrition_source text not null check (nutrition_source in ('open_food_facts', 'ai_estimate', 'mixed', 'manual')),
  source_metadata jsonb not null default '{}'::jsonb,
  ai_notes text not null default '',
  user_remarks text not null default '',
  telegram_file_id text null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists food_values (
  id uuid primary key default gen_random_uuid(),
  food_id uuid not null unique references foods(id) on delete cascade,
  calories numeric(10,2) not null default 0,
  protein_g numeric(10,2) not null default 0,
  carbs_g numeric(10,2) not null default 0,
  fat_g numeric(10,2) not null default 0,
  sugar_g numeric(10,2) not null default 0,
  fiber_g numeric(10,2) not null default 0,
  sodium_mg numeric(10,2) not null default 0,
  vitamins jsonb not null default '{}'::jsonb,
  minerals jsonb not null default '{}'::jsonb,
  raw_values jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists meal_suggestions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  options jsonb not null,
  context jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create table if not exists meal_suggestion_feedback (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  suggestion_id uuid not null references meal_suggestions(id) on delete cascade,
  selected_option_index integer null check (selected_option_index between 0 and 2),
  feedback_text text not null default '',
  created_at timestamptz not null default now()
);

create table if not exists reminders (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  reminder_type text not null,
  schedule text not null,
  enabled boolean not null default true,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (user_id, reminder_type)
);

create table if not exists user_events (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  event_type text not null,
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_foods_user_date on foods(user_id, date desc);
create index if not exists idx_foods_user_type_date on foods(user_id, food_type, date desc);
create index if not exists idx_plans_user_status_created on plans(user_id, status, created_at desc);
create index if not exists idx_feedback_user_created on meal_suggestion_feedback(user_id, created_at desc);

drop trigger if exists users_set_updated_at on users;
create trigger users_set_updated_at before update on users
for each row execute function set_updated_at();

drop trigger if exists plans_set_updated_at on plans;
create trigger plans_set_updated_at before update on plans
for each row execute function set_updated_at();

drop trigger if exists foods_set_updated_at on foods;
create trigger foods_set_updated_at before update on foods
for each row execute function set_updated_at();

drop trigger if exists food_values_set_updated_at on food_values;
create trigger food_values_set_updated_at before update on food_values
for each row execute function set_updated_at();

drop trigger if exists reminders_set_updated_at on reminders;
create trigger reminders_set_updated_at before update on reminders
for each row execute function set_updated_at();

-- Phase 1: deterministic plan formula fields
alter table users add column if not exists age integer null check (age between 10 and 120);
alter table users add column if not exists sex text null check (sex in ('male', 'female'));
alter table users add column if not exists goal_type text null check (goal_type in ('lose_fat', 'gain_muscle', 'maintain'));
alter table users add column if not exists goal_rate_kg_per_week numeric(4,2) not null default 0;

-- Phase 4: weight tracking
create table if not exists weight_logs (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references users(id) on delete cascade,
  weight_kg numeric(6,2) not null check (weight_kg between 25 and 400),
  logged_at timestamptz not null default now(),
  notes text not null default '',
  created_at timestamptz not null default now()
);

create index if not exists idx_weight_logs_user_logged_at on weight_logs(user_id, logged_at desc);

-- 2026-12: durable bot state + USDA source (same as migrations/2026_12_bot_state_and_usda.sql)
create table if not exists bot_state (
  telegram_id text not null,
  key text not null,
  value jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  primary key (telegram_id, key)
);
alter table bot_state enable row level security;
alter table foods drop constraint if exists foods_nutrition_source_check;
alter table foods add constraint foods_nutrition_source_check
  check (nutrition_source in ('open_food_facts', 'usda', 'ai_estimate', 'mixed', 'manual'));
