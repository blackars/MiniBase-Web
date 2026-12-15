-- 011_search.sql — Búsqueda híbrida de /api/agent/search (MB-1).
-- Idempotente: índice IF NOT EXISTS + create or replace. Corre en Supabase
-- SQL Editor tras 010_embeddings.sql. La dimensión 512 NO se toca (001:40).

-- 1. Índice HNSW coseno sobre embedding (ya creado en 010; se reafirma por si
--    011 se aplica en una base donde 010 no corrió completo).
create index if not exists idx_minis_embedding_hnsw
  on public.miniatures using hnsw (embedding vector_cosine_ops);

-- 2. Búsqueda por similitud coseno acotada a UNA colección.
--    Devuelve miniature_id + similarity = 1 - distancia coseno, ordenado por
--    distancia ascendente (mayor similitud primero). Sin vectores -> 0 filas,
--    y la API degrada a búsqueda de solo texto (degraded=true).
create or replace function public.match_miniatures(
  p_collection_id uuid,
  p_embedding vector(512),
  p_limit int default 100
)
returns table(miniature_id uuid, similarity double precision)
language sql
stable
as $$
  select
    m.id as miniature_id,
    1 - (m.embedding <=> p_embedding) as similarity
  from public.miniatures m
  where m.collection_id = p_collection_id
    and m.embedding is not null
  order by m.embedding <=> p_embedding
  limit greatest(1, least(coalesce(p_limit, 100), 500));
$$;

comment on function public.match_miniatures(uuid, vector, int) is
  'MB-1: top-N por similitud coseno dentro de una colección; usado por /api/agent/search.';
