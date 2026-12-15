-- 010_embeddings.sql — Embeddings 512d + pHash: columnas de estado y índice HNSW.
-- Idempotente (IF NOT EXISTS): no borra columnas ni datos. Corre en Supabase SQL Editor
-- o vía api/services/pg.py run_sql_file. La dimensión 512 NO se toca (001_init.sql:40).

-- 1. Estado del embedding en miniatures (vector(512) ya existe desde 001)
alter table public.miniatures
  add column if not exists embedding_model text;

alter table public.miniatures
  add column if not exists embedding_updated_at timestamptz;

alter table public.miniatures
  add column if not exists embedding_source_hash text;

-- Búsqueda por similitud coseno (agent/search); parcial no: indexa solo filas con vector
create index if not exists idx_minis_embedding_hnsw
  on public.miniatures using hnsw (embedding vector_cosine_ops);

-- 2. Estado del pHash en images (phash text ya existe desde 001)
alter table public.images
  add column if not exists phash_updated_at timestamptz;

alter table public.images
  add column if not exists phash_algorithm text default 'phash';
