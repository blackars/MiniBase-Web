"""MB-4: universos y facciones como entidades (migracion 012).

Fuente de verdad: miniature_universes / miniature_factions.
rpg_profile.faction sigue escribiendose como string por compatibilidad
(lo hacen db.sb_create_mini / sb_update_mini y los importadores), pero ya
nadie lee de ahi la faccion "oficial".

Decision: una faccion sin universo explicito cuelga del universo reserva
"Sin universo" (slug `sin-universo`) por coleccion. Postgres nunca hace
colisionar NULL en unique(universe_id, slug), y dos usuarios comparten el
mismo slug sin pisarse si el scope no es por coleccion.

Todo va acotado por collection_id resuelto desde el JWT del usuario: las
consultas filtran por la coleccion o, en facciones, por los universos de
esa coleccion. Ninguna funcion aca usa una coleccion "default" implicita
salvo que el llamante pase user_id=None (mismo criterio que services/db).
"""
import re
import unicodedata

try:
  from slugify import slugify as _slugify_lib
except ImportError:
  _slugify_lib = None


def slugify(s: str) -> str:
  if _slugify_lib is not None:
    return _slugify_lib(str(s or ""))
  s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
  return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


SIN_UNIVERSO_NAME = "Sin universo"
SIN_UNIVERSO_SLUG = "sin-universo"

# ----------------------------------------------------------------- nombres
def world_name(value) -> str | None:
  """Nombre legible desde str|dict (un sb_get_mini trae objetos MB-4)."""
  if value is None:
    return None
  if isinstance(value, dict):
    n = value.get("name")
    return str(n).strip() or None if n else None
  s = str(value).strip()
  return s or None


def world_id(value) -> str | None:
  """Id desde str|dict."""
  if isinstance(value, dict):
    i = value.get("id")
    return str(i) if i else None
  return None


# ------------------------------------------------------------------- slugs
def resolve_unique_slug(sb, table: str, scope: dict, desired: str,
                          exclude_id: str | None = None) -> str:
  """Slug libre en el scope; en colision sufijo -v2, -v3... (MB-4)."""
  base = (desired or "sin-nombre").strip("-") or "sin-nombre"
  slug, n = base, 2
  while True:
    q = sb.table(table).select("id").eq("slug", slug)
    for k, v in scope.items():
      q = q.eq(k, v)
    rows = q.limit(1).execute().data or []
    if not rows or (exclude_id and str(rows[0].get("id")) == str(exclude_id)):
      return slug
    slug = f"{base}-v{n}"
    n += 1


# -------------------------------------------------------------- universos
def _find_universe_by_slug(sb, collection_id, slug):
  rows = sb.table("universes").select("*").eq("collection_id", collection_id) \
    .eq("slug", slug).limit(1).execute().data or []
  return rows[0] if rows else None


def ensure_universe(sb, collection_id, name=None, universe_id=None,
                    description=None, genre=None) -> dict | None:
  """Upsert por (collection_id, slug): mismo nombre -> misma fila siempre."""
  if universe_id:
    rows = sb.table("universes").select("*").eq("id", universe_id) \
      .eq("collection_id", collection_id).limit(1).execute().data or []
    if rows:
      return rows[0]
  clean = world_name(name)
  if not clean:
    return None
  slug = slugify(clean) or SIN_UNIVERSO_SLUG
  found = _find_universe_by_slug(sb, collection_id, slug)
  if found:
    return found
  payload = {"collection_id": collection_id, "name": clean, "slug": slug}
  if description:
    payload["description"] = description
  if genre:
    payload["genre"] = genre
  ins = sb.table("universes").insert(payload).execute().data or []
  if ins:
    return ins[0]
  return _find_universe_by_slug(sb, collection_id, slug)


def ensure_sin_universo(sb, collection_id) -> dict:
  return ensure_universe(sb, collection_id, name=SIN_UNIVERSO_NAME)


def get_universe(sb, collection_id, universe_id) -> dict | None:
  rows = sb.table("universes").select("*").eq("id", universe_id) \
    .eq("collection_id", collection_id).limit(1).execute().data or []
  return rows[0] if rows else None


# --------------------------------------------------------------- facciones
def _find_faction_by_slug(sb, universe_id, slug):
  q = sb.table("factions").select("*").eq("slug", slug)
  if universe_id is None:
    rows = q.is_("universe_id", "null").limit(1).execute().data or []
  else:
    q = q.eq("universe_id", universe_id)
    rows = q.limit(1).execute().data or []
  return rows[0] if rows else None


def collection_universe_ids(sb, collection_id) -> list[str]:
  rows, off = [], 0
  while True:
    page = sb.table("universes").select("id").eq("collection_id", collection_id) \
      .order("id").range(off, off + 999).execute().data or []
    if not page:
      break
    rows += [r["id"] for r in page]
    off += len(page)
    if len(page) < 1000:
      break
  return rows


def get_faction_in_collection(sb, collection_id, faction_id) -> dict | None:
  rows = sb.table("factions").select("*").eq("id", faction_id).limit(1).execute().data or []
  if not rows:
    return None
  fac = rows[0]
  if fac.get("universe_id") is None:
    return fac
  uni = get_universe(sb, collection_id, fac["universe_id"])
  return fac if uni else None


def ensure_faction(sb, collection_id, name=None, universe_id=None,
                     faction_id=None, description=None, color=None,
                     parent_faction_id=None) -> dict | None:
  """Faccion por (universe_id, slug). Sin universo -> 'Sin universo' de la
  coleccion (decision MB-4, ver docstring del modulo)."""
  if faction_id:
    found = get_faction_in_collection(sb, collection_id, faction_id)
    if found:
      return found
  clean = world_name(name)
  if not clean:
    return None
  uni = None
  if universe_id:
    uni = get_universe(sb, collection_id, universe_id)
  if uni is None:
    uni = ensure_sin_universo(sb, collection_id)
  slug = slugify(clean) or "sin-faccion"
  found = _find_faction_by_slug(sb, uni["id"], slug)
  if found:
    return found
  payload = {"universe_id": uni["id"], "name": clean, "slug": slug}
  if description:
    payload["description"] = description
  if color:
    payload["color"] = color
  if parent_faction_id:
    payload["parent_faction_id"] = parent_faction_id
  ins = sb.table("factions").insert(payload).execute().data or []
  if ins:
    return ins[0]
  return _find_faction_by_slug(sb, uni["id"], slug)


# ------------------------------------------------------------------- links
def _link_exists(sb, table, mini_id, other_col, other_id) -> bool:
  rows = sb.table(table).select(other_col).eq("miniature_id", mini_id) \
    .eq(other_col, other_id).limit(1).execute().data or []
  return bool(rows)


def link_mini_universe(sb, mini_id, universe_row, source="manual",
                       confidence=None) -> None:
  if not universe_row or _link_exists(sb, "miniature_universes", mini_id,
                                       "universe_id", universe_row["id"]):
    return
  payload = {"miniature_id": mini_id, "universe_id": universe_row["id"],
             "source": source}
  if confidence is not None:
    payload["confidence"] = confidence
  sb.table("miniature_universes").insert(payload).execute()


def link_mini_faction(sb, mini_id, faction_row, source="manual",
                      role=None, confidence=None) -> None:
  if not faction_row or _link_exists(sb, "miniature_factions", mini_id,
                                      "faction_id", faction_row["id"]):
    return
  payload = {"miniature_id": mini_id, "faction_id": faction_row["id"],
             "source": source}
  if role:
    payload["role"] = role
  if confidence is not None:
    payload["confidence"] = confidence
  sb.table("miniature_factions").insert(payload).execute()


def resolve_world(sb, collection_id, universe=None, faction=None,
                  universe_id=None, faction_id=None, source="manual",
                  create=True) -> dict:
  """Resuelve (sin linkear) universo/faccion desde nombres y/o ids.

  Acepta dicts (objetos de sb_get_mini) o strings. Id explicito manda y se
  valida contra la coleccion. Devuelve {universe, faction, universe_id,
  faction_id}; universe/faction son filas o None. Con create=False no crea
  nada (solo busca por slug)."""
  uid = universe_id or world_id(universe)
  universe_row = get_universe(sb, collection_id, uid) if uid else None
  if universe_row is None and world_name(universe):
    universe_row = ensure_universe(sb, collection_id, name=world_name(universe)) \
      if create else _find_by_name_universe(sb, collection_id, universe)
  fid = faction_id or world_id(faction)
  faction_row = get_faction_in_collection(sb, collection_id, fid) if fid else None
  fname = world_name(faction)
  if faction_row is None and fname:
    if create:
      faction_row = ensure_faction(sb, collection_id, name=fname,
                                   universe_id=(universe_row or {}).get("id"))
    else:
      faction_row = _find_faction_by_name(sb, collection_id, fname,
                                          (universe_row or {}).get("id"))
  # La faccion trae su propio universo si el explicitado no vino.
  if universe_row is None and faction_row is not None and faction_row.get("universe_id"):
    universe_row = get_universe(sb, collection_id, faction_row["universe_id"])
  return {"universe": universe_row, "faction": faction_row,
          "universe_id": (universe_row or {}).get("id"),
          "faction_id": (faction_row or {}).get("id")}


def _find_by_name_universe(sb, collection_id, universe):
  name = world_name(universe)
  if not name:
    return None
  return _find_universe_by_slug(sb, collection_id, slugify(name))


def _find_faction_by_name(sb, collection_id, name, universe_id):
  slug = slugify(name)
  if universe_id:
    return _find_faction_by_slug(sb, universe_id, slug)
  sinon = _find_universe_by_slug(sb, collection_id, SIN_UNIVERSO_SLUG)
  if sinon:
    found = _find_faction_by_slug(sb, sinon["id"], slug)
    if found:
      return found
  # Cualquier universo de la coleccion (busqueda acotada a sus slugs).
  for uid in collection_universe_ids(sb, collection_id):
    found = _find_faction_by_slug(sb, uid, slug)
    if found:
      return found
  return None


def set_mini_world(sb, collection_id, mini_id, universe=None, faction=None,
                   universe_id=None, faction_id=None, source="manual",
                   replace=True) -> dict:
  """Deja los links de la mini segun lo pedido (resolviendo por nombre/id).

  replace=True (edicion/import con merge): borra links previos del tipo
  indicado y crea los nuevos. Si solo viene faccion, el universo queda el
  de la faccion (o 'Sin universo'); si solo viene universo, las facciones
  previas se conservan salvo que replace y venga faction explicito vacio
  no: replace solo actua sobre los campos presentes (no None)."""
  res = resolve_world(sb, collection_id, universe=universe, faction=faction,
                      universe_id=universe_id, faction_id=faction_id,
                      source=source)
  has_universe = universe is not None or universe_id is not None
  has_faction = faction is not None or faction_id is not None
  if has_universe and replace:
    sb.table("miniature_universes").delete().eq("miniature_id", mini_id).execute()
  if has_faction and replace:
    sb.table("miniature_factions").delete().eq("miniature_id", mini_id).execute()
  if res["universe"]:
    link_mini_universe(sb, mini_id, res["universe"], source=source)
  if res["faction"]:
    link_mini_faction(sb, mini_id, res["faction"], source=source)
    # Faccion sin universo explicito: linkear tambien su universo para que
    # el filtro por universe_id y el dataset sean coherentes.
    if res["faction"].get("universe_id") and not has_universe:
      uni = get_universe(sb, collection_id, res["faction"]["universe_id"])
      if uni:
        link_mini_universe(sb, mini_id, uni, source=source)
  return res


def get_mini_world(sb, mini_id, collection_id=None) -> dict:
  """{universe|None, factions[], universe_id, faction_id, faction_ids}.
  Tolera tablas aun no migradas: devuelve vacio sin romper (MB-4 pre-012)."""
  out = {"universe": None, "factions": [], "universe_id": None,
         "faction_id": None, "faction_ids": []}
  try:
    links = sb.table("miniature_universes").select("universe_id") \
      .eq("miniature_id", mini_id).execute().data or []
    for lk in links:
      rows = sb.table("universes").select("*").eq("id", lk["universe_id"]) \
        .limit(1).execute().data or []
      if rows:
        if collection_id and str(rows[0].get("collection_id")) != str(collection_id):
          continue
        out["universe"] = rows[0]
        out["universe_id"] = rows[0]["id"]
        break
    flinks = sb.table("miniature_factions").select("faction_id") \
      .eq("miniature_id", mini_id).execute().data or []
    uni_ids = set(collection_universe_ids(sb, collection_id)) if collection_id else None
    for lk in flinks:
      rows = sb.table("factions").select("*").eq("id", lk["faction_id"]) \
        .limit(1).execute().data or []
      if not rows:
        continue
      fac = rows[0]
      if uni_ids is not None and fac.get("universe_id") is not None \
          and fac["universe_id"] not in uni_ids:
        continue
      out["factions"].append(fac)
      out["faction_ids"].append(fac["id"])
    out["faction_id"] = out["faction_ids"][0] if out["faction_ids"] else None
  except Exception as e:
    print(f"[world] get_mini_world ({mini_id}): {e}")
    return {"universe": None, "factions": [], "universe_id": None,
            "faction_id": None, "faction_ids": []}
  return out


def mini_ids_for_universe(sb, universe_id, collection_id=None) -> list[str]:
  if not universe_id:
    return []
  rows, off = [], 0
  while True:
    page = sb.table("miniature_universes").select("miniature_id") \
      .eq("universe_id", universe_id).order("miniature_id") \
      .range(off, off + 999).execute().data or []
    if not page:
      break
    rows += [r["miniature_id"] for r in page]
    off += len(page)
    if len(page) < 1000:
      break
  return rows


def mini_ids_for_faction(sb, faction_id) -> list[str]:
  if not faction_id:
    return []
  rows, off = [], 0
  while True:
    page = sb.table("miniature_factions").select("miniature_id") \
      .eq("faction_id", faction_id).order("miniature_id") \
      .range(off, off + 999).execute().data or []
    if not page:
      break
    rows += [r["miniature_id"] for r in page]
    off += len(page)
    if len(page) < 1000:
      break
  return rows


# ------------------------------------------------------------ listados/facetas
def _counts_by_link(sb, table, other_col, other_ids) -> dict:
  counts: dict[str, int] = {}
  if not other_ids:
    return counts
  for i in range(0, len(other_ids), 200):
    chunk = other_ids[i:i + 200]
    off = 0
    while True:
      page = sb.table(table).select(other_col).in_(other_col, chunk) \
        .range(off, off + 999).execute().data or []
      if not page:
        break
      for r in page:
        counts[r[other_col]] = counts.get(r[other_col], 0) + 1
      off += len(page)
      if len(page) < 1000:
        break
  return counts


def list_universes(sb, collection_id) -> list[dict]:
  rows, off = [], 0
  while True:
    page = sb.table("universes").select("*").eq("collection_id", collection_id) \
      .order("name").range(off, off + 999).execute().data or []
    if not page:
      break
    rows += page
    off += len(page)
    if len(page) < 1000:
      break
  counts = _counts_by_link(sb, "miniature_universes", "universe_id",
                           [r["id"] for r in rows])
  for r in rows:
    r["mini_count"] = counts.get(r["id"], 0)
  return rows


def list_factions(sb, collection_id, universe_id=None) -> list[dict]:
  uni_ids = collection_universe_ids(sb, collection_id)
  rows: list[dict] = []
  if universe_id:
    if universe_id not in uni_ids:
      return []
    rows = sb.table("factions").select("*").eq("universe_id", universe_id) \
      .order("name").execute().data or []
  else:
    for i in range(0, len(uni_ids), 200):
      rows += sb.table("factions").select("*").in_("universe_id", uni_ids[i:i + 200]) \
        .order("name").execute().data or []
  counts = _counts_by_link(sb, "miniature_factions", "faction_id",
                           [r["id"] for r in rows])
  names = {r["id"]: r.get("name") for r in
           sb.table("universes").select("id,name").in_("id", uni_ids or ["x"]).execute().data or []} \
    if uni_ids else {}
  for r in rows:
    r["mini_count"] = counts.get(r["id"], 0)
    r["universe_name"] = names.get(r.get("universe_id"))
  return rows
