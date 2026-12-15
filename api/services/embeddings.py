"""Embeddings de texto de 512 dimensiones por miniatura (MiniBase MB-2).

Proveedores (env EMBEDDING_PROVIDER=auto|openai|local|hash-dev):
- openai : text-embedding-3-small con dimensions=512 (OPENAI_API_KEY). SDK si está
  instalado; si no, HTTPS directo con urllib (sin dependencia dura).
- local  : sentence-transformers/distiluse-base-multilingual-cased-v2 (512 dims).
  Solo se importa si se usa de verdad (extra opcional, pesado).
- hash-dev: vector determinista desde SHA256. SOLO desarrollo; se rechaza si
  ENV/APP_ENV/ENVIRONMENT=production. embedding_model="hash-dev".
- auto   : openai si hay clave; local si está instalado; hash-dev si no.

Idempotencia: cada vector guarda embedding_source_hash = sha256 del texto
compuesto. Si el texto no cambió y el modelo es el actual, no se recalcula.
Un embedding "hash-dev" SÍ se recalcula cuando llega un proveedor real
aunque only_missing=True (nunca queda bloqueado un vector falso).

Nunca romper la escritura principal: los hooks envuelven esto en try/except;
aquí los errores se propagan solo a quien llama (backfill los cuenta).
"""
import collections
import hashlib
import importlib.util
import json
import math
import os
import pathlib
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

EMBEDDING_DIM = 512
OPENAI_MODEL = "text-embedding-3-small"
LOCAL_MODEL = "sentence-transformers/distiluse-base-multilingual-cased-v2"
HASH_DEV_MODEL = "hash-dev"

# Orden estable del texto compuesto (test_embeddings_text lo fija).
TEXT_FIELDS = ("name", "aliases", "type", "bioform", "material", "main_color",
               "secondary_color", "size_category", "role", "tags",
               "character_origin", "story", "comment")
_MAX_TEXT = 6000

_errors: collections.deque = collections.deque(maxlen=50)
_local_model = None
_local_model_name: str | None = None


def _load_api_env() -> None:
  """Lee api/.env a os.environ sin pisar lo ya definido (nunca imprime valores)."""
  p = pathlib.Path(__file__).resolve().parent.parent / ".env"
  if not p.exists():
    return
  try:
    for line in p.read_text(encoding="utf-8").splitlines():
      line = line.strip()
      if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())
  except Exception:
    pass


def _record_error(where: str, exc: Exception) -> None:
  # Sin claves ni URLs firmadas: solo el primer tramo del mensaje.
  _errors.append({"at": datetime.now(timezone.utc).isoformat(),
                  "where": where, "error": str(exc)[:300]})


def last_errors(limit: int = 20) -> list[dict]:
  return list(_errors)[-limit:][::-1]


# ---------------------------------------------------------------- texto
def _as_text(v) -> str:
  if v is None:
    return ""
  if isinstance(v, (list, tuple, set)):
    parts = []
    for item in v:
      if isinstance(item, dict):
        item = item.get("name") or ""
      t = _as_text(item)
      if t:
        parts.append(t)
    return ", ".join(parts)
  return " ".join(str(v).split())


def build_mini_text(mini: dict) -> str:
  """Compone el texto embebible en orden fijo; espacios normalizados, ~6000 chars."""
  parts: list[str] = []
  for field in TEXT_FIELDS:
    t = _as_text((mini or {}).get(field))
    if t:
      parts.append(t)
  return " ".join(parts)[:_MAX_TEXT].strip()


def text_hash(text: str) -> str:
  return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- proveedores
def _is_production() -> bool:
  for k in ("ENV", "APP_ENV", "ENVIRONMENT"):
    if (os.getenv(k, "") or "").strip().lower() in ("production", "prod"):
      return True
  return False


def _resolve_provider(model_override: str | None = None) -> tuple[str, str]:
  """(provider, model) sin cargar librerías pesadas ni red."""
  _load_api_env()
  override = (model_override or os.getenv("EMBEDDING_MODEL") or "").strip()
  raw = (os.getenv("EMBEDDING_PROVIDER", "auto") or "auto").strip().lower()
  if raw not in ("auto", "openai", "local", "hash-dev"):
    raise ValueError(f"EMBEDDING_PROVIDER inválido: {raw!r} (usa auto|openai|local|hash-dev)")
  provider = raw
  if provider == "auto":
    if model_override:
      m = model_override.strip()
      if m == HASH_DEV_MODEL:
        provider = "hash-dev"
      elif m.startswith("text-embedding"):
        provider = "openai"
      else:
        provider = "local"
    elif os.getenv("OPENAI_API_KEY"):
      provider = "openai"
    elif importlib.util.find_spec("sentence_transformers") is not None:
      provider = "local"
    else:
      provider = "hash-dev"
  if provider == "openai":
    return provider, override or OPENAI_MODEL
  if provider == "local":
    return provider, override or LOCAL_MODEL
  # hash-dev
  if _is_production():
    raise RuntimeError("hash-dev (embeddings falsos) rechazado en producción: "
                       "configura OPENAI_API_KEY o EMBEDDING_PROVIDER=local")
  return provider, HASH_DEV_MODEL


def _normalize(vec) -> list[float]:
  v = [float(x) for x in vec]
  if len(v) != EMBEDDING_DIM:
    raise ValueError(f"dimensión {len(v)} != {EMBEDDING_DIM} (vector(512) en DB)")
  if not all(math.isfinite(x) for x in v):
    raise ValueError("vector con valores no finitos")
  norm = math.sqrt(sum(x * x for x in v))
  if norm == 0:
    raise ValueError("vector nulo")
  return [x / norm for x in v]


def _hash_vector(text: str) -> list[float]:
  """Determinista: expande SHA256(texto+i) a 512 floats en [-1, 1]. Solo dev."""
  out: list[float] = []
  counter = 0
  while len(out) < EMBEDDING_DIM:
    digest = hashlib.sha256(f"{text}\x00{counter}".encode("utf-8")).digest()
    for i in range(0, len(digest) - 1, 2):
      n = int.from_bytes(digest[i:i + 2], "big")
      out.append(n / 65535.0 * 2.0 - 1.0)
      if len(out) >= EMBEDDING_DIM:
        break
    counter += 1
  return _normalize(out[:EMBEDDING_DIM])


def _env_float(name: str, default: float) -> float:
  try:
    return float(os.getenv(name, "") or default)
  except (TypeError, ValueError):
    return default


def _env_int(name: str, default: int) -> int:
  try:
    return int(os.getenv(name, "") or default)
  except (TypeError, ValueError):
    return default


def _with_retries(fn, where: str):
  tries = max(1, _env_int("EMBEDDING_MAX_RETRIES", 3))
  backoff = max(0.0, _env_float("EMBEDDING_RETRY_BACKOFF_S", 0.5))
  last = None
  for i in range(tries):
    try:
      return fn()
    except Exception as e:  # HTTP/red/cuotas: reintenta con backoff exponencial
      last = e
      _record_error(where, e)
      if i + 1 < tries and backoff:
        time.sleep(backoff * (2 ** i))
  raise last


def _embed_openai(texts: list[str], model: str) -> list[list[float]]:
  key = os.getenv("OPENAI_API_KEY", "")
  if not key:
    raise RuntimeError("OPENAI_API_KEY no configurada y EMBEDDING_PROVIDER=openai/auto")
  try:
    from openai import OpenAI
    client = OpenAI(api_key=key)
    resp = client.embeddings.create(input=texts, model=model, dimensions=EMBEDDING_DIM)
    data = sorted(resp.data, key=lambda d: d.index)
    return [list(d.embedding) for d in data]
  except ImportError:
    # Sin SDK: HTTPS directo (la clave jamás se loguea).
    body = json.dumps({"input": texts, "model": model,
                       "dimensions": EMBEDDING_DIM}).encode("utf-8")
    req = urllib.request.Request(
      "https://api.openai.com/v1/embeddings", data=body, method="POST",
      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
      payload = json.loads(r.read().decode("utf-8"))
    data = sorted(payload["data"], key=lambda d: d["index"])
    return [list(d["embedding"]) for d in data]


def _embed_local(texts: list[str], model: str) -> list[list[float]]:
  global _local_model, _local_model_name
  try:
    from sentence_transformers import SentenceTransformer
  except ImportError as e:
    raise RuntimeError("sentence-transformers no instalado (extra opcional): "
                       "pip install sentence-transformers") from e
  if _local_model is None or _local_model_name != model:
    _local_model = SentenceTransformer(model)
    _local_model_name = model
  vecs = _local_model.encode(texts, normalize_embeddings=True,
                             show_progress_bar=False)
  return [[float(x) for x in v] for v in vecs]


def _embed(provider: str, model: str, texts: list[str]) -> list[list[float]]:
  batch = max(1, _env_int("EMBEDDING_BATCH_SIZE", 32))
  interval = max(0.0, _env_float("EMBEDDING_MIN_INTERVAL_S", 0.0))
  out: list[list[float]] = []
  for i in range(0, len(texts), batch):
    chunk = texts[i:i + batch]
    if provider == "openai":
      vecs = _with_retries(lambda c=chunk: _embed_openai(c, model), "openai")
    elif provider == "local":
      vecs = _with_retries(lambda c=chunk: _embed_local(c, model), "local")
    else:
      vecs = [_hash_vector(t) for t in chunk]
    if len(vecs) != len(chunk):
      raise RuntimeError(f"proveedor devolvió {len(vecs)} vectores para {len(chunk)} textos")
    out.extend(_normalize(v) for v in vecs)
    if interval and i + batch < len(texts):
      time.sleep(interval)  # rate limit básico entre lotes
  return out


def embed_texts(texts: list[str], model: str | None = None) -> list[list[float]]:
  """Embebe textos (512d, normalizados). Provider por env / auto (ver docstring módulo)."""
  if not texts:
    return []
  provider, resolved = _resolve_provider(model)
  return _embed(provider, resolved, [str(t) for t in texts])


def _embed_with_model(texts: list[str], model: str | None = None):
  if not texts:
    provider, resolved = _resolve_provider(model)
    return [], provider, resolved
  provider, resolved = _resolve_provider(model)
  return _embed(provider, resolved, [str(t) for t in texts]), provider, resolved


# ---------------------------------------------------------------- acceso a datos
def _get_client(client=None):
  """(sb, inyectado). Sin cliente inyectado usa services.db (service role)."""
  if client is not None:
    return client, True
  from services import db as _db
  sb = _db.client()
  if sb is None:
    raise RuntimeError("Supabase no configurado (SUPABASE_URL/SUPABASE_SECRET_KEY)")
  return sb, False


def _flatten(row: dict) -> dict:
  """Aplana joins PostgREST (visual/lore/rpg/tags) o deja tal cual lo plano."""
  m = {k: v for k, v in (row or {}).items()
       if k not in ("visual_metadata", "lore", "rpg_profile", "miniature_tags")}
  for sub in ("visual_metadata", "lore", "rpg_profile"):
    v = row.get(sub)
    if isinstance(v, list):
      v = v[0] if v else None
    if isinstance(v, dict):
      for k, val in v.items():
        if val is not None and m.get(k) is None:
          m[k] = val
  mt = row.get("miniature_tags") or []
  tags = m.get("tags")
  if not isinstance(tags, list) or (tags and isinstance(tags[0], dict)):
    names = []
    for t in mt:
      name = None
      if isinstance(t, dict):
        tg = t.get("tags")
        name = tg.get("name") if isinstance(tg, dict) else t.get("name")
      if name:
        names.append(name)
    if names:
      m["tags"] = names
  return m


def _fetch_mini(sb, mid: str, injected: bool, mini: dict | None = None) -> dict:
  if mini is not None:
    return _flatten(mini)
  if not injected:
    from services import db as _db
    return _db.sb_get_mini(mid)
  rows = sb.table("miniatures").select("*").eq("id", mid).limit(1).execute().data or []
  if not rows:
    raise LookupError(f"miniatura no existe: {mid}")
  out = _flatten(rows[0])
  v = sb.table("visual_metadata").select("*").eq("miniature_id", mid).limit(1).execute().data or []
  if v:
    out.update({k: val for k, val in v[0].items() if val is not None})
  lo = sb.table("lore").select("*").eq("miniature_id", mid).limit(1).execute().data or []
  if lo:
    out.update({k: val for k, val in lo[0].items() if val is not None})
  rp = sb.table("rpg_profile").select("system,faction,role").eq("miniature_id", mid).limit(1).execute().data or []
  if rp:
    for k in ("system", "faction", "role"):
      if rp[0].get(k) is not None:
        out[k] = rp[0][k]
  if not out.get("tags"):
    names = []
    for row in sb.table("miniature_tags").select("tag_id").eq("miniature_id", mid).execute().data or []:
      t = sb.table("tags").select("name").eq("id", row["tag_id"]).limit(1).execute().data or []
      if t:
        names.append(t[0]["name"])
    out["tags"] = names
  return out


def _list_light(sb, collection_id: str | None) -> list[dict]:
  cols = "id,collection_id,name,embedding,embedding_model,embedding_source_hash,embedding_updated_at"
  rows: list[dict] = []
  off = 0
  while True:
    q = sb.table("miniatures").select(cols).order("id")
    if collection_id:
      q = q.eq("collection_id", collection_id)
    page = q.range(off, off + 999).execute().data or []
    if not page:
      break
    rows.extend(page)
    off += len(page)
    if len(page) < 1000:
      break
  return rows


def _fetch_many(sb, mids: list[str], injected: bool) -> dict[str, dict]:
  if not mids:
    return {}
  if not injected:
    sel = ("*,visual_metadata(*),lore(*),rpg_profile(system,faction,role),"
           "miniature_tags(tags(name))")
    found: dict[str, dict] = {}
    for i in range(0, len(mids), 200):
      rows = sb.table("miniatures").select(sel).in_("id", mids[i:i + 200]).execute().data or []
      for r in rows:
        found[r["id"]] = _flatten(r)
    return found
  return {mid: _fetch_mini(sb, mid, True) for mid in mids}


def _update_mini_embedding(sb, mid: str, vector: list[float], model: str, h: str) -> None:
  sb.table("miniatures").update({
    "embedding": [float(x) for x in vector],
    "embedding_model": model,
    "embedding_updated_at": datetime.now(timezone.utc).isoformat(),
    "embedding_source_hash": h,
  }).eq("id", mid).execute()


# ---------------------------------------------------------------- API pública
def embed_mini(mid: str, force: bool = False, client=None, mini: dict | None = None) -> dict:
  """Embebe una mini si su texto cambió (o force). Lanza si falla el proveedor/DB;
  los hooks en db.py lo envuelven en try/except para no romper la escritura."""
  sb, injected = _get_client(client)
  fetched = _fetch_mini(sb, mid, injected, mini)
  text = build_mini_text(fetched)
  h = text_hash(text)
  try:
    provider, model = _resolve_provider()
  except Exception as e:
    _record_error("embed_mini:resolve", e)
    raise
  if not text:
    return {"miniature_id": mid, "status": "skipped", "reason": "empty_text",
            "model": model, "source_hash": h}
  if (not force and fetched.get("embedding") is not None
      and fetched.get("embedding_source_hash") == h
      and fetched.get("embedding_model") == model):
    return {"miniature_id": mid, "status": "skipped", "reason": "unchanged",
            "model": model, "source_hash": h}
  try:
    vecs = _embed(provider, model, [text])
    _update_mini_embedding(sb, mid, vecs[0], model, h)
  except Exception as e:
    _record_error("embed_mini", e)
    raise
  return {"miniature_id": mid, "status": "embedded", "provider": provider,
          "model": model, "dim": EMBEDDING_DIM, "source_hash": h}


def queue_backfill_task(collection_id: str | None, client=None,
                        only_missing: bool = True) -> dict:
  """Deja una fila agent_tasks(embedding_backfill, pending) para importación masiva.
  Best-effort: si ya hay una pendiente de la misma colección, no duplica."""
  try:
    sb, _ = _get_client(client)
    if collection_id:
      pending = sb.table("agent_tasks").select("id").eq("task_type", "embedding_backfill") \
        .eq("collection_id", collection_id).eq("status", "pending").limit(1).execute().data or []
      if pending:
        return {"queued": False, "reason": "already_pending", "task_id": pending[0]["id"]}
    row = sb.table("agent_tasks").insert({
      "collection_id": collection_id, "task_type": "embedding_backfill",
      "status": "pending",
      "input": {"collection_id": collection_id, "only_missing": bool(only_missing),
                "queued_by": "import"}}).execute().data
    return {"queued": True, "task_id": row[0]["id"] if row else None}
  except Exception as e:
    _record_error("queue_backfill_task", e)
    return {"queued": False, "reason": str(e)[:200]}


def backfill(collection_id: str | None = None, only_missing: bool = True,
             force: bool = False, limit: int | None = None, dry_run: bool = False,
             client=None, sleep: float = 0.0) -> dict:
  """Backfill idempotente. En dry_run no llama al proveedor ni escribe nada."""
  sb, injected = _get_client(client)
  light = _list_light(sb, collection_id)
  try:
    provider, model = _resolve_provider()
  except Exception:
    provider, model = None, None  # dry-run puede contar sin proveedor usable
    if not dry_run:
      raise
  scanned = skipped = 0
  errors: list[dict] = []
  candidate_ids: list[str] = []
  light_by_id: dict[str, dict] = {}
  for row in light:
    if limit is not None and scanned >= int(limit):
      break
    scanned += 1
    light_by_id[row["id"]] = row
    has_emb = row.get("embedding") is not None
    stale_hash_dev = (row.get("embedding_model") == HASH_DEV_MODEL
                      and model not in (None, HASH_DEV_MODEL))
    if has_emb and not force and only_missing and not stale_hash_dev:
      skipped += 1
      continue
    candidate_ids.append(row["id"])

  full = _fetch_many(sb, candidate_ids, injected) if candidate_ids else {}
  candidates: list[tuple[str, str, str]] = []  # (mid, texto, hash)
  for mid in candidate_ids:
    row = light_by_id[mid]
    mini = full.get(mid)
    if mini is None:
      skipped += 1
      continue
    text = build_mini_text(mini)
    if not text:
      skipped += 1
      continue
    h = text_hash(text)
    if (row.get("embedding") is not None and not force
        and row.get("embedding_source_hash") == h
        and (model is None or row.get("embedding_model") == model)):
      skipped += 1  # texto y modelo iguales: re-ejecutar no duplica trabajo
      continue
    candidates.append((mid, text, h))

  result = {"processed": 0, "skipped": skipped, "failed": 0,
            "would_process": len(candidates), "total": scanned,
            "dry_run": bool(dry_run), "provider": provider, "model": model,
            "errors": errors}
  if dry_run:
    return result

  batch = max(1, _env_int("EMBEDDING_BATCH_SIZE", 32))
  for i in range(0, len(candidates), batch):
    chunk = candidates[i:i + batch]
    try:
      vecs = _embed(provider, model, [t for _, t, _ in chunk])
      for (mid, _t, h), vec in zip(chunk, vecs):
        _update_mini_embedding(sb, mid, vec, model, h)
        result["processed"] += 1
    except Exception as e:
      _record_error("backfill", e)
      result["failed"] += len(chunk)
      for mid, _t, _h in chunk:
        if len(errors) < 20:
          errors.append({"miniature_id": mid, "error": str(e)[:200]})
    if sleep and i + batch < len(candidates):
      time.sleep(float(sleep))
  result["would_process"] = result["processed"] + result["failed"]
  return result


def get_status(collection_id: str | None = None, client=None) -> dict:
  """Conteos reales con/sin embedding, modelos usados y últimos errores."""
  sb, _injected = _get_client(client)
  rows = _list_light(sb, collection_id)
  models: collections.Counter = collections.Counter()
  with_emb = 0
  for r in rows:
    if r.get("embedding") is not None:
      with_emb += 1
      models[r.get("embedding_model") or "unknown"] += 1
  try:
    provider, model = _resolve_provider()
  except Exception:
    provider, model = (os.getenv("EMBEDDING_PROVIDER", "auto").lower(), None)
  recent_tasks: list[dict] = []
  try:
    q = sb.table("agent_tasks").select("id,status,created_at,finished_at,output") \
      .eq("task_type", "embedding_backfill").order("created_at", desc=True).limit(5)
    if collection_id:
      q = q.eq("collection_id", collection_id)
    for t in q.execute().data or []:
      out = t.get("output") or {}
      recent_tasks.append({"id": t.get("id"), "status": t.get("status"),
                           "created_at": t.get("created_at"),
                           "finished_at": t.get("finished_at"),
                           "processed": out.get("processed"),
                           "skipped": out.get("skipped"),
                           "failed": out.get("failed")})
  except Exception:
    pass
  return {"collection_id": collection_id, "total": len(rows),
          "with_embedding": with_emb, "without_embedding": len(rows) - with_emb,
          "models": dict(models), "provider": provider, "model": model,
          "last_errors": last_errors(10), "recent_tasks": recent_tasks}
