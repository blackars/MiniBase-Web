-- 012_universes_factions.sql - Universo y faccion como entidades (MB-4).
-- Pegar en SQL Editor -> Run tras 011_search.sql. Idempotente.
-- NOTA: archivo en ASCII puro a proposito (tildes/utf8 rompen el pegado).
--
-- Decision de diseno (documentada en README): una faccion importada sin
-- universo NO queda con universe_id null en el camino normal; se crea/resuelve
-- el universo "Sin universo" (slug sin-universo) por coleccion y la faccion
-- cuelga de el. Asi unique(universe_id, slug) funciona (en Postgres los NULL
-- nunca colisionan) y el aislamiento por usuario se conserva. La columna
-- universe_id admite NULL solo para creaciones API explicitas sin universo.
-- NO se borra tags, miniature_tags ni rpg_profile: siguen existiendo. La
-- fuente de verdad de la faccion pasa a miniature_factions; rpg_profile.faction
-- se sigue escribiendo como string por compatibilidad.
-- No se convierte ningun tag existente: ver scripts/backfill_universes_factions.py.

create extension if not exists "pgcrypto";

-- Universos: pertenecen a una coleccion (un usuario nunca ve los de otro).
create table if not exists public.universes (
  id uuid primary key default gen_random_uuid(),
  collection_id uuid not null references public.collections(id) on delete cascade,
  name text not null,
  slug text not null,
  description text,
  genre text,
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  unique(collection_id, slug)
);
create index if not exists idx_universes_collection on public.universes(collection_id);

-- Facciones: cuelgan de un universo; jerarquia opcional via parent_faction_id.
create table if not exists public.factions (
  id uuid primary key default gen_random_uuid(),
  universe_id uuid references public.universes(id) on delete cascade,
  name text not null,
  slug text not null,
  description text,
  color text,
  parent_faction_id uuid references public.factions(id) on delete set null,
  created_at timestamptz default now(),
  updated_at timestamptz default now(),
  unique(universe_id, slug)
);
create index if not exists idx_factions_universe on public.factions(universe_id);
create index if not exists idx_factions_parent on public.factions(parent_faction_id);

-- Enlaces mini <-> universo / faccion (fuente de verdad MB-4).
create table if not exists public.miniature_universes (
  miniature_id uuid not null references public.miniatures(id) on delete cascade,
  universe_id uuid not null references public.universes(id) on delete cascade,
  source text,
  confidence numeric check (confidence is null or (confidence >= 0 and confidence <= 1)),
  primary key (miniature_id, universe_id)
);
create index if not exists idx_mini_universes_universe
  on public.miniature_universes(universe_id);
create index if not exists idx_mini_universes_miniature
  on public.miniature_universes(miniature_id);

create table if not exists public.miniature_factions (
  miniature_id uuid not null references public.miniatures(id) on delete cascade,
  faction_id uuid not null references public.factions(id) on delete cascade,
  role text,
  source text,
  confidence numeric check (confidence is null or (confidence >= 0 and confidence <= 1)),
  primary key (miniature_id, faction_id)
);
create index if not exists idx_mini_factions_faction
  on public.miniature_factions(faction_id);
create index if not exists idx_mini_factions_miniature
  on public.miniature_factions(miniature_id);

-- updated_at automatico en universes/factions.
create or replace function public.touch_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists trg_universes_updated_at on public.universes;
create trigger trg_universes_updated_at
  before update on public.universes
  for each row execute function public.touch_updated_at();

drop trigger if exists trg_factions_updated_at on public.factions;
create trigger trg_factions_updated_at
  before update on public.factions
  for each row execute function public.touch_updated_at();

-- RLS analoga a miniatures (001): el dueno de la coleccion ve y edita.
alter table public.universes enable row level security;
alter table public.factions enable row level security;
alter table public.miniature_universes enable row level security;
alter table public.miniature_factions enable row level security;

drop policy if exists "own universes" on public.universes;
create policy "own universes" on public.universes for all using (
  exists (select 1 from public.collections c
          where c.id = collection_id and c.user_id = auth.uid()));

drop policy if exists "own factions" on public.factions;
create policy "own factions" on public.factions for all using (
  exists (select 1 from public.universes u
          join public.collections c on c.id = u.collection_id
          where u.id = universe_id and c.user_id = auth.uid()));

drop policy if exists "own mini universes" on public.miniature_universes;
create policy "own mini universes" on public.miniature_universes for all using (
  exists (select 1 from public.miniatures m
          join public.collections c on c.id = m.collection_id
          where m.id = miniature_id and c.user_id = auth.uid()));

drop policy if exists "own mini factions" on public.miniature_factions;
create policy "own mini factions" on public.miniature_factions for all using (
  exists (select 1 from public.miniatures m
          join public.collections c on c.id = m.collection_id
          where m.id = miniature_id and c.user_id = auth.uid()));
