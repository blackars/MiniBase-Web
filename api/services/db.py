"""Persistencia Supabase real (secret en servidor) con fallback a memoria local.

Tablas: users > collections > miniatures + visual_metadata + lore + tags +
miniature_tags + rpg_profile. Lee api/.env (SUPABASE_URL + SUPABASE_SECRET_KEY).
Si Supabase no responde o no hay colección bootstrap, usa DEMO_STORE local.
"""
import os
import pathlib

SUPABASE_URL = ""
SUPABASE_SECRET = ""

def _load_env():
  global SUPABASE_URL, SUPABASE_SECRET
  p = pathlib.Path(__file__).parent.parent / ".env"
  if p.exists():
    for line in p.read_text(encoding="utf-8").splitlines():
      line = line.strip()
      if not line or line.startswith("#") or "=" not in line:
        continue
      k, v = line.split("=", 1)
      k, v = k.strip(), v.strip()
      if k == "SUPABASE_URL":
        SUPABASE_URL = v
      elif k in ("SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_KEY"):
        if v and not SUPABASE_SECRET:
          SUPABASE_SECRET = v
  SUPABASE_URL = os.getenv("SUPABASE_URL", SUPABASE_URL)
  SUPABASE_SECRET = os.getenv("SUPABASE_SECRET_KEY",
                      os.getenv("SUPABASE_SERVICE_KEY", SUPABASE_SECRET))

_load_env()

def is_configured() -> bool:
  """Hay claves (sin red). Barato: no hace requests."""
  return bool(SUPABASE_URL and SUPABASE_SECRET)

def client():
  """Cliente service FRESCO por llamada (evita 'Server disconnected' por keepalive).

  None si no hay claves/librería."""
  if not is_configured():
    return None
  try:
    from supabase import create_client
    return create_client(SUPABASE_URL, SUPABASE_SECRET)
  except Exception as e:
    print(f"[db] sin supabase: {e}")
    return None

def _with_retry(fn, tries: int = 3):
  """Reintenta la operación Supabase (la red a veces corta la conexión)."""
  last = None
  for i in range(tries):
    try:
      return fn(client())
    except Exception as e:
      last = e
      msg = str(e)
      # Un unique-violation (23505) es determinista: reintentar no lo arregla
      # y solo triplica el ruido en el log.
      if "23505" in msg or "duplicate key" in msg.lower():
        print(f"[db] error no reintentable (duplicado): {e}")
        raise
      print(f"[db] intento {i + 1}/{tries} falló: {e}")
  raise last

def is_live() -> bool:
  try:
    if not is_configured():
      return False
    _with_retry(lambda c: c.table("collections").select("id").limit(1).execute(), tries=2)
    return True
  except Exception as e:
    print(f"[db] no live: {e}")
    return False

def user_id_from_token(token: str) -> str:
  """Valida el JWT del frontend contra Supabase Auth. Lanza si inválido."""
  sb = client()
  assert sb is not None
  res = sb.auth.get_user(token)
  u = res.user if hasattr(res, "user") else res.get("user")
  uid = getattr(u, "id", None) or (u.get("id") if isinstance(u, dict) else None)
  assert uid, "token inválido"
  return uid

def get_user_collection(user_id: str):
  """Colección del usuario (crea 'Mi colección' si es su primer login)."""
  def _op(sb):
    r = sb.table("collections").select("id,user_id").eq("user_id", user_id).limit(1).execute()
    rows = r.data or []
    if rows:
      return rows[0]["id"], rows[0]["user_id"]
    ins = sb.table("collections").insert({
      "user_id": user_id, "name": "Mi colección",
      "description": "Colección principal MiniBase Web"}).execute()
    return ins.data[0]["id"], user_id
  return _with_retry(_op)

def get_default_collection():
  """Devuelve (collection_id, user_id) de la primera colección, o (None, None)."""
  if not is_configured():
    return None, None
  try:
    def _op(sb):
      r = sb.table("collections").select("id,user_id").limit(1).execute()
      rows = r.data or []
      if rows:
        return rows[0]["id"], rows[0]["user_id"]
      return None, None
    return _with_retry(_op)
  except Exception as e:
    print(f"[db] get_default_collection: {e}")
    return None, None

def _ensure_tags(sb, user_id: str, names: list[str]) -> list[str]:
  from services.tags import canon_tag, is_junk
  ids = []
  canon: list[str] = []
  for raw in names:
    if is_junk(raw):
      continue
    c = canon_tag(raw)
    if c and c not in canon:
      canon.append(c)
  for n in canon:
    ex = sb.table("tags").select("id").eq("user_id", user_id).eq("name", n).limit(1).execute()
    if ex.data:
      ids.append(ex.data[0]["id"])
    else:
      ins = sb.table("tags").insert(
        {"user_id": user_id, "name": n, "category": "general"}).execute()
      if ins.data:
        ids.append(ins.data[0]["id"])
  return ids

def _apply_world(sb, col_id, mid, payload: dict, source: str = "manual") -> dict:
  """MB-4: enlaza universo/faccion de la mini desde el payload.

  Campos: universe (str|dict), faction (str|dict), universe_id, faction_id.
  Solo actua si alguno viene no-vacio (un PUT viejo sin campos MB-4 conserva
  los enlaces). Faccion sin universo -> 'Sin universo' de la coleccion
  (services/world.py). Devuelve nombres resueltos para rpg_profile.
  Nunca rompe la escritura principal: si 012 aun no corre, loguea y sigue."""
  try:
    from services import world as _w
    has_u = payload.get("universe") is not None or payload.get("universe_id") is not None
    has_f = payload.get("faction") is not None or payload.get("faction_id") is not None
    if not (has_u or has_f):
      return {}
    res = _w.set_mini_world(
      sb, col_id, mid,
      universe=payload.get("universe") if has_u else None,
      faction=payload.get("faction") if has_f else None,
      universe_id=payload.get("universe_id") if has_u else None,
      faction_id=payload.get("faction_id") if has_f else None,
      source=source, replace=True)
    out = {}
    if res.get("faction"):
      out["faction"] = res["faction"].get("name")
    if res.get("universe"):
      out["universe"] = res["universe"].get("name")
    return out
  except Exception as e:
    print(f"[world] apply ({mid}): {e}")
    return {}


def _resolve_scope(user_id: str | None):
  """(collection_id, owner_id): del usuario logueado o la default bootstrap."""
  if user_id:
    return get_user_collection(user_id)
  return get_default_collection()

def _embed_best_effort(mid: str) -> None:
  """Hook MB-2: embedding tras guardar SIN romper nunca la escritura principal.
  Import local para evitar circulares; si la migración 010 aún no corre, se
  loguea y la mini queda guardada igual (el backfill la poblará luego)."""
  try:
    from services.embeddings import embed_mini
    embed_mini(mid)
  except Exception as e:
    print(f"[embeddings] best-effort falló (mini {mid}): {e}")

def _unique_mini_slug(sb, col_id, desired, exclude_id=None):
  """Slug libre dentro de la colección (sufijo -v2, -v3... en colisión).

  Mismo criterio que MB-4 (universos) e imports: dos piezas pueden compartir
  nombre (p. ej. cargar la misma mini dos veces a mano); el slug único las
  desambigua sin chocar con miniatures_collection_id_slug_key ni dar un 500."""
  from services import world as _w
  return _w.resolve_unique_slug(sb, "miniatures", {"collection_id": col_id},
                                desired, exclude_id=exclude_id)

def sb_create_mini(payload: dict, user_id: str | None = None, embed: bool = True) -> dict:
  def _op(sb):
    col_id, owner_id = _resolve_scope(user_id)
    assert col_id, "sin colección: entra a la web una vez para crearla"
    tags = payload.get("tags") or []
    slug = _unique_mini_slug(sb, col_id, payload.get("slug") or payload.get("name"))
    m = sb.table("miniatures").insert({
      "collection_id": col_id, "name": payload["name"], "slug": slug,
      "type": payload.get("type", "mini"), "quantity": payload.get("quantity", 1),
      "completeness_score": payload.get("completeness_score", 0),
      "size_category": payload.get("size_category"),
      "paint_status": payload.get("paint_status"),
      "aliases": payload.get("aliases") or [],
      "grid_cells": payload.get("grid_cells") or 1}).execute().data[0]
    mid = m["id"]
    sb.table("visual_metadata").upsert({
      "miniature_id": mid, "shape": payload.get("shape"), "bioform": payload.get("bioform"),
      "material": payload.get("material"), "main_color": payload.get("main_color"),
      "secondary_color": payload.get("secondary_color"), "weight_g": payload.get("weight_g"),
      "height_mm": payload.get("height_mm"), "radius_of_base_mm": payload.get("radius_of_base_mm"),
      "diameter_mm": payload.get("diameter_mm"),
      "scale": payload.get("scale", "28mm")}, on_conflict="miniature_id").execute()
    sb.table("lore").upsert({
      "miniature_id": mid, "designer": payload.get("designer"),
      "painted_by": payload.get("painted_by"), "label": payload.get("label"),
      "lore_is_canon": payload.get("lore_is_canon"),
      "character_origin": payload.get("character_origin"),
      "story": payload.get("story"), "comment": payload.get("comment"), "year": payload.get("year"),
      "code_or_reference": payload.get("code_or_reference"),
      "url": payload.get("url")}, on_conflict="miniature_id").execute()
    # MB-4: resolver mundo/faccion ANTES de rpg para escribir el string
    # de compatibilidad con el nombre real de la entidad enlazada.
    _world = _apply_world(sb, col_id, mid, payload)
    _faction_str = _world.get("faction")
    if not _faction_str and isinstance(payload.get("faction"), str):
      _faction_str = payload.get("faction")
    if payload.get("system") or _faction_str or payload.get("role"):
      sb.table("rpg_profile").upsert({
        "miniature_id": mid, "system": payload.get("system"),
        "faction": _faction_str,
        "role": payload.get("role")}, on_conflict="miniature_id").execute()
    sb.table("gameplay_usage").upsert({
      "miniature_id": mid,
      "play_count": payload.get("play_count") or 0,
      "is_favorite": bool(payload.get("is_favorite"))},
      on_conflict="miniature_id").execute()
    for tid in _ensure_tags(sb, owner_id, tags):
      try:
        sb.table("miniature_tags").insert(
          {"miniature_id": mid, "tag_id": tid}).execute()
      except Exception:
        pass
    return mid
  mid = _with_retry(_op)
  if embed:
    _embed_best_effort(mid)
  return sb_get_mini(mid, user_id)

def sb_get_mini(mid: str, user_id: str | None = None) -> dict:
  def _op(sb):
    rows = sb.table("miniatures").select("*").eq("id", mid).limit(1).execute().data
    assert rows, "no existe"
    m = rows[0]
    if user_id:
      col_id, _ = get_user_collection(user_id)
      assert m["collection_id"] == col_id, "no es tuya"
    out = dict(m)
    v = sb.table("visual_metadata").select("*").eq("miniature_id", mid).limit(1).execute().data
    if v:
      out.update({k: v[0].get(k) for k in
        ("shape", "bioform", "material", "main_color", "secondary_color",
         "weight_g", "height_mm", "radius_of_base_mm", "diameter_mm", "scale") if v[0].get(k) is not None})
    lo = sb.table("lore").select("*").eq("miniature_id", mid).limit(1).execute().data
    if lo:
      out.update({k: lo[0].get(k) for k in
        ("designer", "painted_by", "label", "lore_is_canon", "character_origin", "story", "comment", "year",
         "code_or_reference", "url") if lo[0].get(k) is not None})
    rp = sb.table("rpg_profile").select("system,faction,role").eq("miniature_id", mid).limit(1).execute().data
    if rp:
      out["system"] = rp[0].get("system")
      out["faction"] = rp[0].get("faction")
      out["role"] = rp[0].get("role")
    gu = sb.table("gameplay_usage").select("play_count,is_favorite").eq("miniature_id", mid).limit(1).execute().data
    if gu:
      out["play_count"] = gu[0].get("play_count") or 0
      out["is_favorite"] = bool(gu[0].get("is_favorite"))
    mt = sb.table("miniature_tags").select("tag_id").eq("miniature_id", mid).execute().data or []
    names = []
    for row in mt:
      t = sb.table("tags").select("name").eq("id", row["tag_id"]).limit(1).execute().data
      if t:
        names.append(t[0]["name"])
    out["tags"] = names
    # MB-4: objetos de universo/facciones. faction (string) queda como el
    # nombre de la primera faccion enlazada si no vino de rpg_profile.
    try:
      from services import world as _w
      _world = _w.get_mini_world(sb, mid, collection_id=m.get("collection_id"))
      out["universe"] = _world["universe"]
      out["universe_id"] = _world["universe_id"]
      out["factions"] = _world["factions"]
      out["faction_id"] = _world["faction_id"]
      out["faction_ids"] = _world["faction_ids"]
      if _world["factions"] and not out.get("faction"):
        out["faction"] = _world["factions"][0].get("name")
    except Exception as e:
      print(f"[world] get ({mid}): {e}")
      out.setdefault("universe", None)
      out.setdefault("factions", [])
    return out
  return _with_retry(_op)

def sb_tag_facets(user_id: str | None = None, ftype: str = "") -> list[dict]:
  """Tags con conteos para filtros. Si ftype viene, solo tags presentes en ese tipo."""
  def _op(sb):
    col_id, owner = _resolve_scope(user_id)
    if not col_id:
      return []
    mids = set()
    off = 0
    while True:
      qm = sb.table("miniatures").select("id").eq("collection_id", col_id)
      if ftype:
        qm = qm.eq("type", ftype)
      page = qm.order("id").range(off, off + 999).execute().data or []
      if not page:
        break
      off += len(page)
      mids.update(r["id"] for r in page)
    if not mids:
      return []
    counts: dict[str, int] = {}
    names: dict[str, str] = {}
    tids: set[str] = set()
    mids = list(mids)
    for i in range(0, len(mids), 200):
      mt = sb.table("miniature_tags").select("tag_id,miniature_id") \
        .in_("miniature_id", mids[i:i + 200]).execute().data or []
      for row in mt:
        tids.add(row["tag_id"])
    tids = list(tids)
    tag_minis: dict[str, set] = {}
    for i in range(0, len(mids), 200):
      mt = sb.table("miniature_tags").select("tag_id,miniature_id") \
        .in_("miniature_id", mids[i:i + 200]).execute().data or []
      for row in mt:
        tag_minis.setdefault(row["tag_id"], set()).add(row["miniature_id"])
    for i in range(0, max(1, len(tids)), 200):
      tt = sb.table("tags").select("id,name").in_("id", tids[i:i + 200] or ["00000000-0000-0000-0000-000000000000"]) \
        .execute().data or []
      for t in tt:
        names[t["id"]] = t["name"]
        counts[t["name"]] = len(tag_minis.get(t["id"], ()))
    return sorted([{"name": n, "count": c} for n, c in counts.items()],
                  key=lambda x: -x["count"])
  return _with_retry(_op)

def sb_universe_facets(user_id: str | None = None) -> list[dict]:
  """MB-4: universos de la coleccion con conteo de minis enlazadas."""
  def _op(sb):
    col_id, _ = _resolve_scope(user_id)
    if not col_id:
      return []
    from services import world as _w
    return _w.list_universes(sb, col_id)
  return _with_retry(_op)


def sb_faction_facets(user_id: str | None = None) -> list[dict]:
  """MB-4: facciones de la coleccion (via sus universos) con conteos."""
  def _op(sb):
    col_id, _ = _resolve_scope(user_id)
    if not col_id:
      return []
    from services import world as _w
    return _w.list_factions(sb, col_id)
  return _with_retry(_op)


FIELD_FACETS_VISUAL = ["main_color", "secondary_color", "bioform", "material",
                       "height_mm", "radius_of_base_mm", "diameter_mm"]
FIELD_FACETS_LORE = ["designer", "painted_by", "label", "character_origin", "year"]

def sb_field_facets(user_id: str | None = None) -> dict:
  """Valores distintos + conteos por campo para los filtros. 3 queries."""
  def _op(sb):
    col_id, _ = _resolve_scope(user_id)
    if not col_id:
      return {}
    mids: list = []
    off = 0
    while True:
      pg = sb.table("miniatures").select("id").eq("collection_id", col_id) \
        .order("id").range(off, off + 999).execute().data or []
      if not pg:
        break
      off += len(pg)
      mids += [r["id"] for r in pg]
    if not mids:
      return {}
    counts: dict[str, dict] = {}
    for i in range(0, len(mids), 500):
      chunk = mids[i:i + 500]
      vrows = sb.table("visual_metadata").select(
        "miniature_id," + ",".join(FIELD_FACETS_VISUAL)).in_("miniature_id", chunk) \
        .execute().data or []
      lrows = sb.table("lore").select(
        "miniature_id," + ",".join(FIELD_FACETS_LORE)).in_("miniature_id", chunk) \
        .execute().data or []
      # Campos IA de la tabla principal (tamaño/pintado para filtros del DM)
      mrows = sb.table("miniatures").select("id,size_category,paint_status") \
        .in_("id", chunk).execute().data or []
      for r in vrows + lrows:
        for k, v in r.items():
          if k == "miniature_id" or v in (None, ""):
            continue
          key = str(v)
          counts.setdefault(k, {}).setdefault(key, 0)
          counts[k][key] += 1
      for r in mrows:
        for k in ("size_category", "paint_status"):
          v = r.get(k)
          if v in (None, ""):
            continue
          counts.setdefault(k, {}).setdefault(str(v), 0)
          counts[k][str(v)] += 1
    out = {}
    for k, vals in counts.items():
      items = sorted([{"value": v, "count": c} for v, c in vals.items()],
                     key=lambda x: (-x["count"], x["value"]))[:200]
      out[k] = items
    return out
  return _with_retry(_op)

_MINI_NESTED = ("visual_metadata", "lore", "rpg_profile", "miniature_tags",
                "gameplay_usage", "images", "miniature_universes",
                "miniature_factions")

def _flatten_mini_row(r: dict, drop_embedding: bool = False) -> dict:
  """Aplana una fila de miniatures con joins embebidos (visual/lore/rpg/tags).

  Misma lógica que usaba sb_list_minis inline; gameplay_usage/images solo
  se aplanan si vienen en el select. Con drop_embedding=True nunca sale el
  vector (búsqueda MB-1: el cliente jamás recibe embeddings)."""
  m = {k: v for k, v in r.items() if k not in _MINI_NESTED}
  if drop_embedding:
    m.pop("embedding", None)
  v = r.get("visual_metadata")
  if isinstance(v, list):
    v = v[0] if v else None
  if v:
    m.update({k: v.get(k) for k in
      ("shape", "bioform", "material", "main_color", "secondary_color",
       "weight_g", "height_mm", "radius_of_base_mm", "diameter_mm", "scale") if v.get(k) is not None})
  lo_ = r.get("lore")
  if isinstance(lo_, list):
    lo_ = lo_[0] if lo_ else None
  if lo_:
    m.update({k: lo_.get(k) for k in
      ("designer", "painted_by", "label", "lore_is_canon", "character_origin", "story", "comment", "year",
       "code_or_reference", "url") if lo_.get(k) is not None})
  rp = r.get("rpg_profile")
  if isinstance(rp, list):
    rp = rp[0] if rp else None
  if rp:
    m["system"] = rp.get("system")
    m["faction"] = rp.get("faction")
    if rp.get("role") is not None:
      m["role"] = rp.get("role")
  gu = r.get("gameplay_usage")
  if isinstance(gu, list):
    gu = gu[0] if gu else None
  if gu:
    if gu.get("play_count") is not None:
      m["play_count"] = gu.get("play_count") or 0
    if gu.get("is_favorite") is not None:
      m["is_favorite"] = bool(gu.get("is_favorite"))
  imgs = r.get("images")
  if isinstance(imgs, list) and imgs:
    cover = next((im for im in imgs if im.get("view_type") == "frontal" and im.get("secure_url")),
                 None) or next((im for im in imgs if im.get("secure_url")), None)
    if cover:
      m["cover_url"] = cover.get("secure_url")
  m["tags"] = [t.get("tags", {}).get("name")
               for t in (r.get("miniature_tags") or [])
               if isinstance(t.get("tags"), dict) and t["tags"].get("name")]
  # MB-4: joins miniature_universes/factions -> objetos en la ficha plana.
  _mus = [t.get("universes") for t in (r.get("miniature_universes") or [])
          if isinstance(t.get("universes"), dict)]
  m["universe"] = _mus[0] if _mus else None
  m["universe_id"] = _mus[0]["id"] if _mus else None
  _mfs = [t.get("factions") for t in (r.get("miniature_factions") or [])
          if isinstance(t.get("factions"), dict)]
  m["factions"] = _mfs
  m["faction_ids"] = [f["id"] for f in _mfs if f.get("id")]
  m["faction_id"] = m["faction_ids"][0] if m["faction_ids"] else None
  if _mfs and not m.get("faction"):
    m["faction"] = _mfs[0].get("name")
  return m

def sb_list_minis(q: str = "", ftype: str = "", tags: list | None = None,
                  page: int = 1, page_size: int = 24,
                  user_id: str | None = None,
                  filters: dict | None = None,
                  direct: dict | None = None,
                  universe_id: str | None = None,
                  faction_id: str | None = None) -> dict:
  """Lista en 2-3 queries con joins embebidos + total. q busca en nombre y story.
  direct = filtros eq sobre columnas de miniatures (size_category...)."""
  wanted = list(tags or [])
  extra = {k: v for k, v in (filters or {}).items() if v not in (None, "")}

  def _op(sb):
    col_id, _ = _resolve_scope(user_id)
    if not col_id:
      return {"items": [], "total": 0}
    sel = ("*,visual_metadata(*),lore(*),rpg_profile(system,faction),"
           "miniature_tags(tags(name)),miniature_universes(universes(*)),"
           "miniature_factions(factions(*))")
    # MB-4 es opcional (migración 012 puede no estar aplicada): si la
    # relación miniatures<->miniature_universes no existe en el schema
    # cache (PGRST200/PGRST205), el join tumba TODA la lista. Se sondea una
    # vez y, si falta, se lista sin los joins MB-4 (como sb_get_mini, que
    # ya degrada) en vez de propagar el error.
    _world_ok = True
    try:
      sb.table("miniatures").select("id,miniature_universes(miniature_id)") \
        .limit(1).execute()
    except Exception as e:
      _world_ok = False
      sel = ("*,visual_metadata(*),lore(*),rpg_profile(system,faction),"
             "miniature_tags(tags(name))")
      print(f"[minis] joins MB-4 no disponibles, listando sin universo/"
            f"facción: {str(e)[:160]}")
    query = sb.table("miniatures").select(sel, count="exact") \
      .eq("collection_id", col_id).order("name")
    # MB-4: filtros por entidad via tablas enlace (MB-4 012).
    if universe_id or faction_id:
      if not _world_ok:
        print("[minis] filtro universo/facción sin tablas MB-4 (012): "
              "devuelve vacío en vez de romper el listado")
        return {"items": [], "total": 0}
      try:
        from services import world as _w
      except Exception as e:
        print(f"[minis] filtro universo/facción sin módulo world: {e}")
        return {"items": [], "total": 0}
      _uni_f, _fac_f = universe_id, faction_id
      # Acepta slug ademas de id (comodo para URLs/enlaces viejos).
      if _uni_f and not _w.get_universe(sb, col_id, _uni_f):
        _by_slug = sb.table("universes").select("id").eq("collection_id", col_id) \
          .eq("slug", _uni_f).limit(1).execute().data or []
        if _by_slug:
          _uni_f = _by_slug[0]["id"]
      if _fac_f and not _w.get_faction_in_collection(sb, col_id, _fac_f):
        _uni_ids = _w.collection_universe_ids(sb, col_id)
        _by_slug = sb.table("factions").select("id").eq("slug", _fac_f) \
          .in_("universe_id", _uni_ids or ["x"]).limit(1).execute().data or [] \
          if _uni_ids else []
        if _by_slug:
          _fac_f = _by_slug[0]["id"]
      _keep = None
      if _uni_f:
        _keep = set(_w.mini_ids_for_universe(sb, _uni_f))
      if _fac_f:
        _fids = set(_w.mini_ids_for_faction(sb, _fac_f))
        _keep = _fids if _keep is None else (_keep & _fids)
      if not _keep:
        return {"items": [], "total": 0}
      query = query.in_("id", list(_keep))
    if ftype:
      query = query.eq("type", ftype)
    for k, v in (direct or {}).items():
      if v not in (None, ""):
        query = query.eq(k, v)
    if q:
      query = query.or_(f"name.ilike.%{q}%,slug.ilike.%{q}%")
    if wanted:
      # Lógica O: minis que tengan CUALQUIERA de los tags marcados.
      from services.tags import canon_tag
      canon_wanted = []
      for t in wanted:
        c = canon_tag(t)
        if c and c not in canon_wanted:
          canon_wanted.append(c)
      tr = sb.table("tags").select("id").in_("name", canon_wanted or [""]).execute().data or []
      tids = [r["id"] for r in tr]
      if not tids:
        return {"items": [], "total": 0}
      mids: set = set()
      for i in range(0, len(tids), 200):
        off = 0
        while True:
          mt = sb.table("miniature_tags").select("miniature_id").in_("tag_id", tids[i:i + 200]) \
            .order("miniature_id").range(off, off + 999).execute().data or []
          if not mt:
            break
          off += len(mt)
          mids.update(r["miniature_id"] for r in mt)
      if not mids:
        return {"items": [], "total": 0}
      query = query.in_("id", list(mids))
    if extra:
      # Filtros por campos de tablas hijas (visual_metadata / lore).
      # 1 query liviana de mids + 1-2 queries a hijas, luego IN en la principal.
      visual_keys = ("main_color", "secondary_color", "bioform", "material",
                     "height_mm", "radius_of_base_mm", "diameter_mm")
      lore_keys = ("designer", "painted_by", "label", "character_origin", "year")
      vf = {k: extra[k] for k in visual_keys if k in extra}
      lf = {k: extra[k] for k in lore_keys if k in extra}
      col_mids: list = []
      off = 0
      while True:
        pg = sb.table("miniatures").select("id").eq("collection_id", col_id) \
          .order("id").range(off, off + 999).execute().data or []
        if not pg:
          break
        off += len(pg)
        col_mids += [r["id"] for r in pg]
      if not col_mids:
        return {"items": [], "total": 0}
      keep_sets: list = []
      if vf:
        sel = "miniature_id," + ",".join(vf.keys())
        acc: set = set()
        for i in range(0, len(col_mids), 500):
          qq = sb.table("visual_metadata").select(sel).in_("miniature_id", col_mids[i:i + 500])
          for k, v in vf.items():
            qq = qq.eq(k, float(v) if k in ("height_mm", "radius_of_base_mm", "diameter_mm") else v)
          acc.update(r["miniature_id"] for r in (qq.execute().data or []))
        keep_sets.append(acc)
      if lf:
        acc2: set = set()
        for i in range(0, len(col_mids), 500):
          qq = sb.table("lore").select("miniature_id").in_("miniature_id", col_mids[i:i + 500])
          for k, v in lf.items():
            qq = qq.eq(k, v)
          acc2.update(r["miniature_id"] for r in (qq.execute().data or []))
        keep_sets.append(acc2)
      keep_f = set.intersection(*keep_sets) if keep_sets else set()
      if not keep_f:
        return {"items": [], "total": 0}
      query = query.in_("id", list(keep_f))
    lo = (page - 1) * page_size
    res = query.range(lo, lo + page_size - 1).execute()
    total = res.count or 0
    items = [_flatten_mini_row(r) for r in (res.data or [])]
    return {"items": items, "total": total}
  return _with_retry(_op)

# ------------------------------------------------------------ búsqueda MB-1
# Búsqueda híbrida real de /api/agent/search. Todo va acotado por
# collection_id resuelto desde el JWT (get_user_collection); NUNCA se usa el
# fallback de _resolve_scope(None) aquí: sin user_id ni collection_id no se
# devuelve nada.

def _normalize_search(s) -> str:
  """Minúsculas, sin tildes, espacios colapsados (igual que routers/agent._norm)."""
  import unicodedata
  t = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
  return " ".join(t.split())

def _ilike_pattern(norm_q: str) -> str:
  """Patrón %q% seguro para PostgREST: fuera %, _ , ( ) \" ' y saltos."""
  clean = "".join(c for c in norm_q if c not in "%_,()\"'\\")
  return f"%{' '.join(clean.split())}%"

# Rangos de relevancia para candidatos de texto (menor = mejor).
_RANK_NAME, _RANK_SLUG, _RANK_ALIAS, _RANK_STORY, _RANK_ORIGIN = 0, 1, 2, 3, 4

def sb_text_candidate_ids(collection_id: str, query: str, limit: int = 100) -> list[str]:
  """Ids candidatos por texto de UNA colección, ordenados por relevancia.

  1) ilike/or_ en miniatures (name, slug) y lore (story, character_origin).
  2) Suplemento normalizado en Python (sin tildes) sobre columnas ligeras
     id/name/slug/aliases + lore: el ilike de Postgres no quita tildes
     ("dragon" no casa "Dragón") y los arrays de aliases no admiten ilike.
  Sin N+1: son queries por lotes sobre la colección, acotadas a `limit`."""
  if not collection_id:
    return []
  q = _normalize_search(query)
  if not q:
    return []
  limit = max(1, min(int(limit or 100), 500))
  pat = _ilike_pattern(q)

  def _op(sb):
    best: dict[str, int] = {}
    order: dict[str, int] = {}
    seq = 0

    def note(mid, rank):
      nonlocal seq
      if not mid:
        return
      if mid not in order:
        order[mid] = seq
        seq += 1
      if mid not in best or rank < best[mid]:
        best[mid] = rank

    # Columnas ligeras de la colección (sin embedding, paginado por lotes).
    light: list[dict] = []
    off = 0
    while True:
      pg = sb.table("miniatures").select("id,name,slug,aliases") \
        .eq("collection_id", collection_id).order("id").range(off, off + 999).execute().data or []
      if not pg:
        break
      light += pg
      off += len(pg)
      if len(pg) < 1000:
        break
    light_ids = {r["id"] for r in light}
    lore_by_id: dict[str, dict] = {}
    ids_list = [r["id"] for r in light]
    for i in range(0, len(ids_list), 500):
      for r in sb.table("lore").select("miniature_id,story,character_origin") \
          .in_("miniature_id", ids_list[i:i + 500]).execute().data or []:
        lore_by_id[r["miniature_id"]] = r

    # A) ilike/or_ DB (rápido en el caso común sin tildes).
    for r in sb.table("miniatures").select("id,name") \
        .eq("collection_id", collection_id).or_(f"name.ilike.{pat},slug.ilike.{pat}") \
        .limit(limit).execute().data or []:
      note(r["id"], _RANK_NAME if q in _normalize_search(r.get("name")) else _RANK_SLUG)
    if lore_by_id:
      lrows = sb.table("lore").select("miniature_id,story,character_origin") \
        .in_("miniature_id", ids_list[:500]).or_(f"story.ilike.{pat},character_origin.ilike.{pat}") \
        .limit(limit).execute().data or []
      for r in lrows:
        if r["miniature_id"] in light_ids:
          note(r["miniature_id"],
               _RANK_STORY if q in _normalize_search(r.get("story")) else _RANK_ORIGIN)

    # B) Suplemento normalizado: aliases + tildes + lore completo de la colección.
    for r in light:
      mid = r["id"]
      if q in _normalize_search(r.get("name")):
        note(mid, _RANK_NAME)
      elif q in _normalize_search(r.get("slug")):
        note(mid, _RANK_SLUG)
      elif any(q in _normalize_search(a) for a in (r.get("aliases") or [])):
        note(mid, _RANK_ALIAS)
      lo = lore_by_id.get(mid) or {}
      if q in _normalize_search(lo.get("story")):
        note(mid, _RANK_STORY)
      elif q in _normalize_search(lo.get("character_origin")):
        note(mid, _RANK_ORIGIN)

    return [mid for mid, _ in sorted(best.items(),
                                     key=lambda kv: (kv[1], order.get(kv[0], 0)))][:limit]
  return _with_retry(_op)

def sb_vector_candidate_ids(collection_id: str, embedding, limit: int = 100,
                            min_similarity: float = 0.25) -> list[str]:
  """RPC match_miniatures (migración 011): ids por similitud coseno, mejor primero.

  La RPC devuelve el top-N por distancia sin umbral; aquí se descartan los de
  similitud < min_similarity (ruido ~0) para no contaminar la fusión RRF."""
  if not collection_id or embedding is None:
    return []
  def _op(sb):
    rows = sb.rpc("match_miniatures", {
      "p_collection_id": collection_id,
      "p_embedding": [float(x) for x in embedding],
      "p_limit": int(limit),
    }).execute().data or []
    out = []
    for r in rows:
      sim = r.get("similarity")
      if sim is not None and float(sim) < min_similarity:
        continue
      mid = r.get("miniature_id") or r.get("id")
      if mid and str(mid) not in out:
        out.append(str(mid))
    return out
  return _with_retry(_op)

def sb_browse_ids(collection_id: str, limit: int = 100) -> list[str]:
  """Query vacía: favoritas primero, luego más recientes (created_at desc)."""
  if not collection_id:
    return []
  limit = max(1, min(int(limit or 100), 500))
  def _op(sb):
    rows: list[dict] = []
    off = 0
    while True:
      pg = sb.table("miniatures").select("id,created_at") \
        .eq("collection_id", collection_id).order("created_at", desc=True) \
        .range(off, off + 999).execute().data or []
      if not pg:
        break
      rows += pg
      off += len(pg)
      if len(pg) < 1000:
        break
    ids = [r["id"] for r in rows]
    favs: set = set()
    for i in range(0, len(ids), 500):
      for r in sb.table("gameplay_usage").select("miniature_id,is_favorite") \
          .in_("miniature_id", ids[i:i + 500]).eq("is_favorite", True).execute().data or []:
        favs.add(r["miniature_id"])
    ordered = [i for i in ids if i in favs] + [i for i in ids if i not in favs]
    return ordered[:limit]
  return _with_retry(_op)

def sb_get_minis_by_ids(ids: list, user_id: str | None = None,
                        collection_id: str | None = None) -> list[dict]:
  """Filas completas (aplanadas, SIN embedding) de `ids`, en el orden dado.

  1 query con joins embebidos (visual/lore/rpg/usage/tags/images portada).
  Aislamiento: si hay user_id se resuelve SU colección; collection_id solo
  vale si ya viene resuelto así. Sin ambos -> [] (nada de fallback default).
  Acepta además la firma sb_get_minis_by_ids(ids, user_id) posicional."""
  uniq: list[str] = []
  for i in (ids or []):
    s = str(i)
    if s and s not in uniq:
      uniq.append(s)
  if not uniq:
    return []
  def _op(sb):
    col_id = collection_id
    if user_id and not col_id:
      col_id, _ = get_user_collection(user_id)
    if not col_id:
      return []
    sel = ("id,collection_id,name,slug,type,status,quantity,completeness_score,"
           "size_category,paint_status,aliases,grid_cells,created_at,updated_at,"
           "visual_metadata(*),lore(*),rpg_profile(system,faction,role),"
           "gameplay_usage(play_count,is_favorite),images(secure_url,view_type),"
           "miniature_tags(tags(name)),miniature_universes(universes(*)),"
           "miniature_factions(factions(*))")
    rows = sb.table("miniatures").select(sel).eq("collection_id", col_id) \
      .in_("id", uniq).execute().data or []
    by_id = {str(r["id"]): _flatten_mini_row(r, drop_embedding=True) for r in rows}
    return [by_id[i] for i in uniq if i in by_id]
  return _with_retry(_op)

def sb_update_mini(mid: str, payload: dict, user_id: str | None = None, embed: bool = True) -> dict:
  def _op(sb):
    if user_id:
      col_id, _ = get_user_collection(user_id)
      own = sb.table("miniatures").select("id").eq("id", mid).eq("collection_id", col_id).limit(1).execute().data
      assert own, "no es tuya"
    else:
      col_id, owner = _resolve_scope(None)
      owner = owner
    slug = _unique_mini_slug(sb, col_id, payload.get("slug") or payload.get("name"),
                             exclude_id=mid)
    sb.table("miniatures").update({
      "name": payload["name"], "slug": slug, "type": payload.get("type", "mini"),
      "quantity": payload.get("quantity", 1),
      "completeness_score": payload.get("completeness_score", 0),
      "size_category": payload.get("size_category"),
      "paint_status": payload.get("paint_status"),
      "aliases": payload.get("aliases") or [],
      "grid_cells": payload.get("grid_cells") or 1}).eq("id", mid).execute()
    sb.table("visual_metadata").upsert({
      "miniature_id": mid, "shape": payload.get("shape"), "bioform": payload.get("bioform"),
      "material": payload.get("material"), "main_color": payload.get("main_color"),
      "secondary_color": payload.get("secondary_color"), "weight_g": payload.get("weight_g"),
      "height_mm": payload.get("height_mm"), "radius_of_base_mm": payload.get("radius_of_base_mm"),
      "diameter_mm": payload.get("diameter_mm"),
      "scale": payload.get("scale", "28mm")}, on_conflict="miniature_id").execute()
    sb.table("lore").upsert({
      "miniature_id": mid, "designer": payload.get("designer"),
      "painted_by": payload.get("painted_by"), "label": payload.get("label"),
      "lore_is_canon": payload.get("lore_is_canon"),
      "character_origin": payload.get("character_origin"),
      "story": payload.get("story"), "comment": payload.get("comment"), "year": payload.get("year"),
      "code_or_reference": payload.get("code_or_reference"),
      "url": payload.get("url")}, on_conflict="miniature_id").execute()
    # MB-4: resolver mundo/faccion ANTES de rpg para escribir el string
    # de compatibilidad con el nombre real de la entidad enlazada.
    _world = _apply_world(sb, col_id, mid, payload)
    _faction_str = _world.get("faction")
    if not _faction_str and isinstance(payload.get("faction"), str):
      _faction_str = payload.get("faction")
    if payload.get("system") or _faction_str or payload.get("role"):
      sb.table("rpg_profile").upsert({
        "miniature_id": mid, "system": payload.get("system"),
        "faction": _faction_str,
        "role": payload.get("role")}, on_conflict="miniature_id").execute()
    sb.table("gameplay_usage").upsert({
      "miniature_id": mid,
      "play_count": payload.get("play_count") or 0,
      "is_favorite": bool(payload.get("is_favorite"))},
      on_conflict="miniature_id").execute()
    if user_id:
      _, owner = get_user_collection(user_id)
    else:
      _, owner = get_default_collection()
    sb.table("miniature_tags").delete().eq("miniature_id", mid).execute()
    for tid in _ensure_tags(sb, owner, payload.get("tags") or []):
      try:
        sb.table("miniature_tags").insert(
          {"miniature_id": mid, "tag_id": tid}).execute()
      except Exception:
        pass
    return mid
  mid2 = _with_retry(_op)
  if embed:
    _embed_best_effort(mid2)
  return sb_get_mini(mid2, user_id)

def sb_delete_mini(mid: str, user_id: str | None = None):
  def _op(sb):
    if user_id:
      col_id, _ = get_user_collection(user_id)
      own = sb.table("miniatures").select("id").eq("id", mid).eq("collection_id", col_id).limit(1).execute().data
      assert own, "no es tuya"
    sb.table("miniatures").delete().eq("id", mid).execute()
  return _with_retry(_op)

def sb_stats(user_id: str | None = None) -> dict:
  """Totales por TIPOS únicos + piezas (suma de quantity), global y por tipo.
  709 tipos != 972 piezas: el conteo principal es tipos, piezas es informativo."""
  def _op(sb):
    col_id, _ = _resolve_scope(user_id)
    if not col_id:
      return {"tipos": 0, "piezas": 0, "por_tipo": {}, "mode": "supabase"}
    tipos = 0
    piezas = 0
    por_tipo: dict = {}
    off = 0
    while True:
      page = sb.table("miniatures").select("type,quantity") \
        .eq("collection_id", col_id).order("id") \
        .range(off, off + 999).execute().data or []
      if not page:
        break
      off += len(page)
      for r in page:
        t = r.get("type") or "mini"
        try:
          qtd = int(r.get("quantity") or 1)
        except (TypeError, ValueError):
          qtd = 1
        tipos += 1
        piezas += qtd
        e = por_tipo.setdefault(t, {"tipos": 0, "piezas": 0})
        e["tipos"] += 1
        e["piezas"] += qtd
    return {"tipos": tipos, "piezas": piezas,
            "por_tipo": por_tipo, "mode": "supabase"}
  return _with_retry(_op)
