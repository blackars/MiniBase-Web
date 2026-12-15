-- 013_table_state_v2.sql - Estado de mesa persistente por coleccion (MB-3).
-- Pegar en SQL Editor -> Run tras 012_universes_factions.sql. Idempotente.
-- NOTA: ASCII puro a proposito (el pegado en SQL Editor agradece).
--
-- Sustituye el _STATE en memoria de api/routers/table.py por una fila por
-- coleccion en public.table_state (ya creada en 001_init.sql:168-174).
-- Concurrencia optimista: la API incrementa `version` en cada escritura y
-- puede exigirla (.eq("version", version)); `updated_by` guarda el JWT del
-- escritor (dueno de la coleccion). `phase` acepta 'narrativa' (legacy
-- TTRPG-Assistant), pero la API guarda la forma canonica 'story'.
-- RLS: ya activa en 001 ("own tablestate": el dueno de la coleccion ve/edita).

create extension if not exists "pgcrypto";

alter table public.table_state
  add column if not exists version int not null default 1;
alter table public.table_state
  add column if not exists updated_by uuid references auth.users(id);
alter table public.table_state
  add column if not exists scene_id text;
alter table public.table_state
  add column if not exists lighting jsonb not null default '{}'::jsonb;
alter table public.table_state
  add column if not exists audio jsonb not null default '{}'::jsonb;
alter table public.table_state
  add column if not exists projector jsonb not null default '{}'::jsonb;

-- Ampliar el check de phase. En 001 el check iba inline sin nombre, asi que
-- Postgres lo llamo table_state_phase_check; se busca el constraint real por
-- su definicion antes de borrarlo (no se asume el nombre).
do $$
declare
  r record;
begin
  for r in
    select c.conname
    from pg_constraint c
    where c.conrelid = 'public.table_state'::regclass
      and c.contype = 'c'
      and pg_get_constraintdef(c.oid) ilike '%phase%'
  loop
    execute format('alter table public.table_state drop constraint %I', r.conname);
  end loop;
end $$;

alter table public.table_state
  add constraint table_state_phase_check
  check (phase in ('narrativa', 'story', 'movement', 'combat', 'downtime', 'ended'));

-- updated_at automatico (misma funcion que 012; create or replace inocuo).
create or replace function public.touch_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists trg_table_state_updated_at on public.table_state;
create trigger trg_table_state_updated_at
  before update on public.table_state
  for each row execute function public.touch_updated_at();

comment on table public.table_state is
  'MB-3: estado de mesa por coleccion (1 fila por collection_id). version = concurrencia optimista.';
