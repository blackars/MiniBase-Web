"""P3: búsqueda semántica + dataset para DM + ④ inbox de completitud."""
from fastapi import APIRouter, HTTPException, Request
router = APIRouter()

def _uid(request: Request) -> str:
  from services import db as _db
  auth = request.headers.get("authorization", "")
  if not auth.lower().startswith("bearer "):
    raise HTTPException(401, "login requerido")
  try:
    return _db.user_id_from_token(auth.split(" ", 1)[1].strip())
  except Exception:
    raise HTTPException(401, "token inválido")

@router.get("/missing")
def missing_inbox(request: Request, field: str = "", limit: int = 50, offset: int = 0,
                  mini_id: str = ""):
  """Cola de campos faltantes para completar poco a poco desde cualquier sitio.

  mini_id (opcional): limita la cola a una sola mini de la colección del
  usuario (p. ej. la página de detalle). Si esa mini no es suya, la cola
  sale vacía: nunca filtra ni revela minis ajenas."""
  from services import db as _db
  uid = _uid(request)
  sb = _db.client()
  col_id, _ = _db.get_user_collection(uid)
  # minis del usuario para mapear nombres (paginado liviano)
  names: dict[str, str] = {}
  off = 0
  while True:
    page = sb.table("miniatures").select("id,name").eq("collection_id", col_id) \
      .order("name").range(off, off + 999).execute().data or []
    if not page:
      break
    off += len(page)
    for r in page:
      names[r["id"]] = r["name"]
  ids = [mini_id] if (mini_id and mini_id in names) else (
      [] if mini_id else list(names.keys()))
  total = 0
  items = []
  # missing_fields con join manual por mini (paginado por bloques de minis)
  for i in range(0, len(ids), 100):
    chunk = ids[i:i + 100]
    q = sb.table("missing_fields").select("*").in_("miniature_id", chunk).eq("status", "open")
    if field:
      q = q.eq("field_name", field)
    rows = q.order("miniature_id").execute().data or []
    total += len(rows)
    for r in rows:
      r["miniature_name"] = names.get(r["miniature_id"], "?")
      items.append(r)
  items.sort(key=lambda r: (r["miniature_name"], r["field_name"]))
  return {"total": total, "items": items[offset:offset + limit],
          "fields": sorted({r["field_name"] for r in items})}

@router.post("/missing/{mid}/resolve")
def resolve_missing(mid: str, payload: dict, request: Request):
  """Guarda el valor en la mini, cierra el faltante y recalcula completitud."""
  from services import db as _db
  from routers.minis import MiniIn, completeness
  from routers.imports import clean_tags, clean_num, clean_int, clean_bool, clean_str
  uid = _uid(request)
  sb = _db.client()
  rows = sb.table("missing_fields").select("*").eq("id", mid).eq("status", "open") \
    .limit(1).execute().data
  if not rows:
    raise HTTPException(404, "faltante no existe o ya resuelto")
  miss = rows[0]
  mini = _db.sb_get_mini(miss["miniature_id"], user_id=uid)
  fname = miss["field_name"]
  raw = payload.get("value", "")
  if fname == "tags":
    mini[fname] = clean_tags(raw)
  elif fname in ("weight_g", "height_mm", "radius_of_base_mm"):
    mini[fname] = clean_num(raw)
  elif fname == "quantity":
    mini[fname] = clean_int(raw) or 1
  elif fname == "lore_is_canon":
    mini[fname] = clean_bool(raw)
  else:
    mini[fname] = clean_str(raw)
  merged = dict(mini)
  merged.update({"collection_id": "default", "stats": {}})
  m = MiniIn(**{k: merged.get(k) for k in MiniIn.model_fields})
  merged["completeness_score"] = completeness(m)
  updated = _db.sb_update_mini(mini["id"], merged, user_id=uid)
  sb.table("missing_fields").update({"status": "done"}).eq("id", mid).execute()
  return {"mini": updated, "closed": mid}

def _norm(s: str) -> str:
  import unicodedata
  return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()

SEEDS = [
  {"id": "demo-1", "slug": "dragon-rojo", "name": "Dragón Rojo", "type": "mini",
   "tags": ["Fantasy", "D&D"], "material": "resina", "main_color": "rojo",
   "completeness_score": 82, "story": "Guardián del paso norte"},
  {"id": "demo-2", "slug": "bosque-elfico", "name": "Bosque Élfico", "type": "scenery",
   "tags": ["Fantasy"], "material": "PLA", "main_color": "verde",
   "completeness_score": 64, "story": "Escenografía modular 3 piezas"},
  {"id": "demo-3", "slug": "token-trampa", "name": "Token Trampa", "type": "token",
   "tags": ["D&D"], "material": "cartón", "main_color": "marrón",
   "completeness_score": 45, "story": "Token reversible"},
]

@router.get("/embeddings/status")
def embeddings_status(request: Request):
  """Conteos reales con/sin embedding, modelos y últimos errores (MB-2)."""
  from services import db as _db
  if not _db.is_configured():
    return {"collection_id": None, "total": 0, "with_embedding": 0,
            "without_embedding": 0, "models": {}, "provider": None,
            "model": None, "last_errors": [], "recent_tasks": [],
            "mode": "demo-local"}
  uid = _uid(request)
  col_id, _ = _db.get_user_collection(uid)
  try:
    from services.embeddings import get_status
    out = get_status(collection_id=col_id)
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"embeddings/status falló: {e}")
  return {**out, "mode": "supabase"}

def _norm_query(s: str) -> str:
  return " ".join(_norm(s or "").split())

def _rrf(text_ids: list, vector_ids: list) -> list[tuple[str, float, str]]:
  """Reciprocal Rank Fusion: score = Σ 1/(60+rank) por lista (rank desde 1)."""
  scores: dict[str, float] = {}
  sources: dict[str, set] = {}
  for ids, tag in ((text_ids, "text"), (vector_ids, "vector")):
    for rank, mid in enumerate(ids, start=1):
      mid = str(mid)
      scores[mid] = scores.get(mid, 0.0) + 1.0 / (60 + rank)
      sources.setdefault(mid, set()).add(tag)
  out = []
  for mid, score in scores.items():
    src = sources[mid]
    match = "hybrid" if len(src) > 1 else next(iter(src))
    out.append((mid, score, match))
  out.sort(key=lambda t: -t[1])
  return out

def _snippet(row: dict, query: str) -> str:
  q = _norm_query(query)
  fields = [row.get("story"), row.get("character_origin"), row.get("comment"),
            row.get("name")]
  aliases = row.get("aliases") or []
  if aliases:
    fields.append(", ".join(str(a) for a in aliases))
  for f in fields:
    text = str(f or "").strip()
    if not text:
      continue
    idx = _norm_query(text).find(q) if q else -1
    if idx < 0:
      continue
    start = max(0, idx - 60)
    end = min(len(text), idx + len(q) + 100)
    snippet = text[start:end].strip()
    if start > 0:
      snippet = "…" + snippet
    if end < len(text):
      snippet += "…"
    return snippet
  for f in fields:
    text = str(f or "").strip()
    if text:
      return text[:160]
  return ""

def _matches_filters(row: dict, flt: dict) -> bool:
  if flt.get("type") and str(row.get("type") or "") != flt["type"]:
    return False
  if flt.get("size_category") and str(row.get("size_category") or "") != flt["size_category"]:
    return False
  if flt.get("paint_status") and str(row.get("paint_status") or "") != flt["paint_status"]:
    return False
  if flt.get("grid_cells") is not None:
    try:
      if int(row.get("grid_cells") or 0) != int(flt["grid_cells"]):
        return False
    except (TypeError, ValueError):
      return False
  # MB-4: universe_id/faction_id son ids de entidad si la fila trae los
  # enlaces (sb_get_minis_by_ids ya los aplana). Compat: si el valor no es
  # un id conocido (ej. "D&D"), sigue mapeando a system/faction por texto,
  # como antes de 012.
  universe = flt.get("universe_id") or flt.get("system") or ""
  if universe:
    uni = row.get("universe")
    uni_ids = {str(row.get("universe_id") or ""),
               str(uni.get("id") or "") if isinstance(uni, dict) else "",
               str(uni.get("slug") or "") if isinstance(uni, dict) else ""}
    if universe not in uni_ids and \
        _norm_query(row.get("system")) != _norm_query(universe) and \
        not (isinstance(uni, dict) and _norm_query(uni.get("name")) == _norm_query(universe)):
      return False
  faction = flt.get("faction_id") or flt.get("faction") or ""
  if faction:
    fac_ids = {str(row.get("faction_id") or "")}
    fac_names = set()
    for f in (row.get("factions") or []):
      if isinstance(f, dict):
        fac_ids.add(str(f.get("id") or ""))
        fac_ids.add(str(f.get("slug") or ""))
        fac_names.add(_norm_query(f.get("name")))
      else:
        fac_names.add(_norm_query(f))
    if faction not in fac_ids and _norm_query(row.get("faction")) != _norm_query(faction) \
        and _norm_query(faction) not in fac_names:
      return False
  wanted = [_norm_query(t) for t in (flt.get("tags") or []) if _norm_query(t)]
  if wanted:
    have = {_norm_query(t) for t in (row.get("tags") or [])}
    if not any(w in have for w in wanted):
      return False
  return True

def _serialize(row: dict, score: float, match: str, query: str) -> dict:
  try:
    completeness = int(row.get("completeness_score") or 0)
  except (TypeError, ValueError):
    completeness = 0
  return {
    "mini_id": str(row.get("id") or row.get("mini_id") or ""),
    "id": str(row.get("id") or row.get("mini_id") or ""),  # compat contrato previo
    "name": row.get("name") or "",
    "type": row.get("type") or "mini",
    "tags": list(row.get("tags") or []),
    "snippet": _snippet(row, query),
    "cover_url": row.get("cover_url"),
    "score": float(score),
    "match": match,
    "completeness_score": completeness,
  }

def _vector_candidates(_db, col_id: str, query: str, limit: int = 100):
  """(ids, degraded). Sin módulo de embeddings, sin proveedor o sin RPC
  (migración 011 no aplicada / sin vectores) degrada a solo texto."""
  try:
    from services import embeddings as _emb  # MB-2; puede no existir aún
    vecs = _emb.embed_texts([query])
    if not vecs:
      return [], True
    ids = _db.sb_vector_candidate_ids(col_id, vecs[0], limit=limit)
    return ids, not bool(ids)
  except Exception as e:
    print(f"[search] vector no disponible, modo texto: {e}")
    return [], True

def _demo_search(query, flt, limit, offset):
  try:
    from .minis import DEMO_STORE
  except Exception:
    DEMO_STORE = {}
  rows = list(DEMO_STORE.values()) or list(SEEDS)
  q = _norm_query(query)
  if q:
    def _hit(x):
      hay = _norm_query(" ".join([str(x.get("name", "")), str(x.get("slug", "")),
                                  " ".join(map(str, x.get("aliases") or [])),
                                  " ".join(map(str, x.get("tags") or [])),
                                  str(x.get("story", "")), str(x.get("character_origin", ""))]))
      return q in hay
    rows = [x for x in rows if _hit(x)]
  rows = [x for x in rows if _matches_filters(x, flt)]
  total = len(rows)
  items = [_serialize(x, 1.0 / (60 + i), "text", query)
           for i, x in enumerate(rows[offset:offset + limit], start=1)]
  return items, total

@router.get("/search")
def search(request: Request, query: str = "", collection_id: str = "default",
           limit: int = 12, offset: int = 0,
           type: str = "", tags: str = "", tag: str = "",
           universe_id: str = "", faction_id: str = "", system: str = "", faction: str = "",
           size_category: str = "", paint_status: str = "", grid_cells: int | None = None):
  """Búsqueda híbrida real (texto + vector) aislada por colección.

  Con Supabase configurado exige Bearer válido (401 sin token) y busca SOLO en
  la colección del usuario del token; `collection_id` del query string se
  acepta por compatibilidad pero se ignora como fuente de verdad. Sin
  Supabase configurado cae a demo-local (DEMO_STORE/SEEDS). Sin embeddings
  (módulo/proveedor/RPC no disponibles o colección sin vectores) responde
  200 con mode="text" y degraded=true. Query vacía: favoritas/recientes."""
  import time
  t0 = time.perf_counter()
  from services import db as _db
  limit = max(1, min(int(limit or 12), 50))
  offset = max(0, int(offset or 0))
  tag_list = [t.strip() for t in (tags.split(",") if tags else ([tag] if tag else [])) if t.strip()]
  flt = {"type": type, "tags": tag_list, "universe_id": universe_id,
         "faction_id": faction_id, "system": system, "faction": faction,
         "size_category": size_category, "paint_status": paint_status,
         "grid_cells": grid_cells}

  if not _db.is_configured():
    items, total = _demo_search(query, flt, limit, offset)
    return {"query": query, "items": items, "mode": "demo-local",
            "total": total, "degraded": True,
            "took_ms": round((time.perf_counter() - t0) * 1000, 2)}

  uid = _uid(request)  # 401 sin bearer válido
  col_id, _ = _db.get_user_collection(uid)
  candidate_limit = max(100, offset + limit)
  q_norm = _norm_query(query)
  if q_norm:
    try:
      text_ids = _db.sb_text_candidate_ids(col_id, query, limit=100)
    except Exception as e:
      raise HTTPException(500, f"búsqueda de texto falló: {e}")
    vector_ids, degraded = _vector_candidates(_db, col_id, query, limit=100)
  else:
    try:
      text_ids = _db.sb_browse_ids(col_id, limit=min(candidate_limit, 500))
    except Exception as e:
      raise HTTPException(500, f"búsqueda falló: {e}")
    vector_ids, degraded = [], True

  fused = _rrf([str(i) for i in text_ids], [str(i) for i in vector_ids])
  rows = _db.sb_get_minis_by_ids([m for m, _, _ in fused],
                                 user_id=uid, collection_id=col_id)
  by_id = {str(r.get("id")): r for r in rows}
  ranked = [(by_id[mid], score, match) for mid, score, match in fused
            if mid in by_id and _matches_filters(by_id[mid], flt)]
  total = len(ranked)
  items = [_serialize(row, score, match, query)
           for row, score, match in ranked[offset:offset + limit]]
  return {"query": query, "items": items,
          "mode": "hybrid" if vector_ids else "text",
          "total": total, "degraded": bool(degraded),
          "took_ms": round((time.perf_counter() - t0) * 1000, 2)}

@router.post("/scenario")
def scenario(payload: dict):
  # DM futuro: solo usa inventario real -> consulta minis + lore
  ids = payload.get("mini_ids", [])
  return {"title": "Escenario con tu inventario",
    "cast": ids, "beats": [],
    "note": "P3+: LLM genera historia solo con dataset de esos ids."}
