"""MB-4: CRUD de universos y facciones + facetas.

Rutas (registradas con prefix /api en main.py):
  GET/POST          /api/universes
  GET/PATCH/DELETE  /api/universes/{id}
  GET/POST          /api/factions
  GET/PATCH/DELETE  /api/factions/{id}
  GET               /api/facets/universes | /api/facets/factions
                    (alias: /api/minis/facets/universes|factions)

Con Supabase configurado TODAS exigen Bearer valido y operan solo sobre la
coleccion del usuario (401 sin token, 404 si la entidad es de otro).
Sin Supabase: store demo local en memoria (mismo patron que minis.py).

Slug: slugify del nombre; en colision sufijo -v2, -v3... El slug se puede
fijar en POST/PATCH (slug explicito); renombrar sin slug conserva el slug
(estable). Importar/excel NO usa esta regla: upserta por slug (reusa fila).
"""
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from typing import Optional

from services.world import slugify

router = APIRouter()

# Tienda demo (sin Supabase), patron DEMO_STORE de minis.py.
DEMO_UNIVERSES: dict = {}
DEMO_FACTIONS: dict = {}


class UniverseIn(BaseModel):
  name: str
  slug: Optional[str] = None
  description: Optional[str] = None
  genre: Optional[str] = None


class UniversePatch(BaseModel):
  name: Optional[str] = None
  slug: Optional[str] = None
  description: Optional[str] = None
  genre: Optional[str] = None


class FactionIn(BaseModel):
  name: str
  slug: Optional[str] = None
  universe_id: Optional[str] = None
  universe: Optional[str] = None  # nombre: upsert en la coleccion
  description: Optional[str] = None
  color: Optional[str] = None
  parent_faction_id: Optional[str] = None


class FactionPatch(BaseModel):
  name: Optional[str] = None
  slug: Optional[str] = None
  universe_id: Optional[str] = None
  description: Optional[str] = None
  color: Optional[str] = None
  parent_faction_id: Optional[str] = None


def _use_sb() -> bool:
  try:
    from services import db as _db
    return _db.is_configured()
  except Exception:
    return False


def _uid_required(request: Request) -> str:
  """Con Supabase configurado exige Bearer valido (401); en demo devuelve ''."""
  from routers.minis import _require_uid, _caller_uid
  if _use_sb():
    return _require_uid(request)
  return _caller_uid(request) or ""


def _col(request: Request):
  from services import db as _db
  uid = _uid_required(request)
  col_id, _owner = _db.get_user_collection(uid)
  return uid, col_id


def _sb():
  from services import db as _db
  return _db.client()


# ---------------------------------------------------------------- demo-local
def _demo_universe_list():
  out = []
  for u in DEMO_UNIVERSES.values():
    n = sum(1 for f in DEMO_FACTIONS.values() if f.get("universe_id") == u["id"])
    out.append({**u, "faction_count": n, "mini_count": 0})
  return sorted(out, key=lambda x: x["name"])


def _demo_faction_list(universe_id=None):
  out = []
  for f in DEMO_FACTIONS.values():
    if universe_id and f.get("universe_id") != universe_id:
      continue
    u = DEMO_UNIVERSES.get(f.get("universe_id") or "", {})
    out.append({**f, "universe_name": (u or {}).get("name"), "mini_count": 0})
  return sorted(out, key=lambda x: x["name"])


def _unique_slug_demo(store: dict, scope_key, scope_val, desired, exclude_id=None):
  slug, n = desired or "sin-nombre", 2
  while True:
    clash = any(r.get("slug") == slug and r.get(scope_key) == scope_val
                and r["id"] != exclude_id for r in store.values())
    if not clash:
      return slug
    slug = f"{desired}-v{n}"
    n += 1


# --------------------------------------------------------------- universos
@router.get("/universes")
def list_universes(request: Request):
  if not _use_sb():
    return {"items": _demo_universe_list(), "mode": "demo-local"}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    return {"items": _w.list_universes(_sb(), col_id), "mode": "supabase"}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"universes falló: {e}")


@router.post("/universes")
def create_universe(body: UniverseIn, request: Request):
  if not (body.name or "").strip():
    raise HTTPException(400, "name requerido")
  if not _use_sb():
    _uid_required(request)
    slug = _unique_slug_demo(DEMO_UNIVERSES, "scope", "demo",
                             slugify(body.slug or body.name))
    rec = {"id": str(uuid.uuid4()), "scope": "demo", "name": body.name.strip(),
           "slug": slug, "description": body.description, "genre": body.genre}
    DEMO_UNIVERSES[rec["id"]] = rec
    return {**rec, "mini_count": 0}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    sb = _sb()
    desired = slugify(body.slug or body.name) or "sin-nombre"
    slug = _w.resolve_unique_slug(sb, "universes",
                                  {"collection_id": col_id}, desired)
    ins = sb.table("universes").insert({
      "collection_id": col_id, "name": body.name.strip(), "slug": slug,
      "description": body.description, "genre": body.genre}).execute().data
    if not ins:
      raise HTTPException(500, "no se pudo crear el universo")
    return {**ins[0], "mini_count": 0}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"crear universo falló: {e}")


@router.get("/universes/{universe_id}")
def get_universe(universe_id: str, request: Request):
  if not _use_sb():
    _uid_required(request)
    rec = DEMO_UNIVERSES.get(universe_id)
    if not rec:
      raise HTTPException(404, "universo no existe")
    return {**rec, "mini_count": 0}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    rec = _w.get_universe(_sb(), col_id, universe_id)
    if not rec:
      raise HTTPException(404, "universo no existe")
    items = _w.list_universes(_sb(), col_id)
    return next((x for x in items if x["id"] == universe_id), rec)
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"universo falló: {e}")


@router.patch("/universes/{universe_id}")
def patch_universe(universe_id: str, body: UniversePatch, request: Request):
  updates = {k: v for k, v in body.model_dump().items() if v is not None}
  if not _use_sb():
    _uid_required(request)
    rec = DEMO_UNIVERSES.get(universe_id)
    if not rec:
      raise HTTPException(404, "universo no existe")
    if "slug" in updates:
      updates["slug"] = _unique_slug_demo(
        DEMO_UNIVERSES, "scope", "demo", slugify(updates["slug"]), universe_id)
    rec.update(updates)
    return {**rec, "mini_count": 0}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    sb = _sb()
    if not _w.get_universe(sb, col_id, universe_id):
      raise HTTPException(404, "universo no existe")
    if "slug" in updates:
      updates["slug"] = _w.resolve_unique_slug(
        sb, "universes", {"collection_id": col_id},
        slugify(updates["slug"]) or "sin-nombre", exclude_id=universe_id)
    upd = sb.table("universes").update(updates).eq("id", universe_id) \
      .eq("collection_id", col_id).execute().data or []
    if not upd:
      raise HTTPException(404, "universo no existe")
    return upd[0]
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"editar universo falló: {e}")


@router.delete("/universes/{universe_id}")
def delete_universe(universe_id: str, request: Request):
  if not _use_sb():
    _uid_required(request)
    if universe_id not in DEMO_UNIVERSES:
      raise HTTPException(404, "universo no existe")
    del DEMO_UNIVERSES[universe_id]
    for fid in [k for k, f in DEMO_FACTIONS.items()
                if f.get("universe_id") == universe_id]:
      del DEMO_FACTIONS[fid]
    return {"deleted": universe_id, "mode": "demo-local"}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    sb = _sb()
    if not _w.get_universe(sb, col_id, universe_id):
      raise HTTPException(404, "universo no existe")
    # FK cascade: se borran facciones del universo y enlaces a minis.
    sb.table("universes").delete().eq("id", universe_id) \
      .eq("collection_id", col_id).execute()
    return {"deleted": universe_id, "mode": "supabase"}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"borrar universo falló: {e}")


# --------------------------------------------------------------- facciones
@router.get("/factions")
def list_factions(request: Request, universe_id: str = ""):
  if not _use_sb():
    return {"items": _demo_faction_list(universe_id or None), "mode": "demo-local"}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    return {"items": _w.list_factions(_sb(), col_id, universe_id or None),
            "mode": "supabase"}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"factions falló: {e}")


def _resolve_universe_for_faction(sb, col_id, body) -> dict:
  from services import world as _w
  uni = None
  if body.universe_id:
    uni = _w.get_universe(sb, col_id, body.universe_id)
    if not uni:
      raise HTTPException(404, "universo no existe en tu colección")
  elif body.universe:
    uni = _w.ensure_universe(sb, col_id, name=body.universe)
  if uni is None:
    # Sin universo explicito: reserva por coleccion (decision MB-4).
    uni = _w.ensure_sin_universo(sb, col_id)
  return uni


@router.post("/factions")
def create_faction(body: FactionIn, request: Request):
  if not (body.name or "").strip():
    raise HTTPException(400, "name requerido")
  if not _use_sb():
    _uid_required(request)
    uni = None
    if body.universe_id:
      uni = DEMO_UNIVERSES.get(body.universe_id)
      if not uni:
        raise HTTPException(404, "universo no existe")
    elif body.universe:
      slug_u = slugify(body.universe)
      uni = next((u for u in DEMO_UNIVERSES.values() if u.get("slug") == slug_u), None)
      if uni is None:
        uni = {"id": str(uuid.uuid4()), "scope": "demo",
               "name": body.universe.strip(), "slug": slug_u,
               "description": None, "genre": None}
        DEMO_UNIVERSES[uni["id"]] = uni
    if uni is None:
      uni = next((u for u in DEMO_UNIVERSES.values()
                  if u.get("slug") == "sin-universo"), None)
      if uni is None:
        uni = {"id": str(uuid.uuid4()), "scope": "demo", "name": "Sin universo",
               "slug": "sin-universo", "description": None, "genre": None}
        DEMO_UNIVERSES[uni["id"]] = uni
    slug = _unique_slug_demo(DEMO_FACTIONS, "universe_id", uni["id"],
                             slugify(body.slug or body.name))
    rec = {"id": str(uuid.uuid4()), "universe_id": uni["id"], "name": body.name.strip(),
           "slug": slug, "description": body.description, "color": body.color,
           "parent_faction_id": body.parent_faction_id}
    DEMO_FACTIONS[rec["id"]] = rec
    return {**rec, "universe_name": uni.get("name"), "mini_count": 0}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    sb = _sb()
    uni = _resolve_universe_for_faction(sb, col_id, body)
    if body.parent_faction_id and \
        not _w.get_faction_in_collection(sb, col_id, body.parent_faction_id):
      raise HTTPException(404, "facción padre no existe en tu colección")
    desired = slugify(body.slug or body.name) or "sin-faccion"
    slug = _w.resolve_unique_slug(sb, "factions", {"universe_id": uni["id"]}, desired)
    ins = sb.table("factions").insert({
      "universe_id": uni["id"], "name": body.name.strip(), "slug": slug,
      "description": body.description, "color": body.color,
      "parent_faction_id": body.parent_faction_id}).execute().data
    if not ins:
      raise HTTPException(500, "no se pudo crear la facción")
    return {**ins[0], "universe_name": uni.get("name"), "mini_count": 0}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"crear facción falló: {e}")


@router.get("/factions/{faction_id}")
def get_faction(faction_id: str, request: Request):
  if not _use_sb():
    _uid_required(request)
    rec = DEMO_FACTIONS.get(faction_id)
    if not rec:
      raise HTTPException(404, "facción no existe")
    return {**rec, "mini_count": 0}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    rec = _w.get_faction_in_collection(_sb(), col_id, faction_id)
    if not rec:
      raise HTTPException(404, "facción no existe")
    return {**rec, "mini_count": 0}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"facción falló: {e}")


@router.patch("/factions/{faction_id}")
def patch_faction(faction_id: str, body: FactionPatch, request: Request):
  updates = {k: v for k, v in body.model_dump().items() if v is not None}
  if not _use_sb():
    _uid_required(request)
    rec = DEMO_FACTIONS.get(faction_id)
    if not rec:
      raise HTTPException(404, "facción no existe")
    if body.universe_id and body.universe_id not in DEMO_UNIVERSES:
      raise HTTPException(404, "universo no existe")
    if "slug" in updates:
      updates["slug"] = _unique_slug_demo(
        DEMO_FACTIONS, "universe_id",
        updates.get("universe_id", rec.get("universe_id")),
        slugify(updates["slug"]), faction_id)
    rec.update(updates)
    return {**rec, "mini_count": 0}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    sb = _sb()
    rec = _w.get_faction_in_collection(sb, col_id, faction_id)
    if not rec:
      raise HTTPException(404, "facción no existe")
    if "universe_id" in updates and \
        not _w.get_universe(sb, col_id, updates["universe_id"]):
      raise HTTPException(404, "universo no existe en tu colección")
    if "slug" in updates:
      updates["slug"] = _w.resolve_unique_slug(
        sb, "factions", {"universe_id": updates.get("universe_id", rec.get("universe_id"))},
        slugify(updates["slug"]) or "sin-faccion", exclude_id=faction_id)
    upd = sb.table("factions").update(updates).eq("id", faction_id).execute().data or []
    if not upd:
      raise HTTPException(404, "facción no existe")
    return upd[0]
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"editar facción falló: {e}")


@router.delete("/factions/{faction_id}")
def delete_faction(faction_id: str, request: Request):
  if not _use_sb():
    _uid_required(request)
    if faction_id not in DEMO_FACTIONS:
      raise HTTPException(404, "facción no existe")
    del DEMO_FACTIONS[faction_id]
    return {"deleted": faction_id, "mode": "demo-local"}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    sb = _sb()
    if not _w.get_faction_in_collection(sb, col_id, faction_id):
      raise HTTPException(404, "facción no existe")
    sb.table("factions").delete().eq("id", faction_id).execute()
    return {"deleted": faction_id, "mode": "supabase"}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"borrar facción falló: {e}")


# ------------------------------------------------------------------ facetas
def _facets_payload(request: Request, universe_only: bool = True) -> dict:
  if not _use_sb():
    if universe_only:
      return {"universes": _demo_universe_list(), "mode": "demo-local"}
    return {"factions": _demo_faction_list(), "mode": "demo-local"}
  _uid, col_id = _col(request)
  try:
    from services import world as _w
    sb = _sb()
    if universe_only:
      items = _w.list_universes(sb, col_id)
      return {"universes": items, "items": items, "mode": "supabase"}
    items = _w.list_factions(sb, col_id)
    return {"factions": items, "items": items, "mode": "supabase"}
  except HTTPException:
    raise
  except Exception as e:
    raise HTTPException(500, f"facets falló: {e}")


@router.get("/facets/universes")
def universe_facets(request: Request):
  return _facets_payload(request, universe_only=True)


@router.get("/facets/factions")
def faction_facets(request: Request):
  return _facets_payload(request, universe_only=False)
