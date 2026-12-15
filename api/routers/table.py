"""MB-3: estado de mesa persistente y por coleccion (migracion 013).

Fuente de verdad: tabla `table_state` de Supabase (1 fila por collection_id),
NO un dict global en memoria. Sin Supabase configurado hay fallback en
memoria, pero SIEMPRE keyed por collection_id (nunca estado compartido).

Rutas (registradas con prefix /api/table en main.py):
  GET    /api/table/state                    lectura (auth por defecto)
  PUT    /api/table/state                    reemplazo completo
  PATCH  /api/table/state                    actualizacion parcial
  POST   /api/table/state                    alias legacy (TTRPG-Assistant)
  POST   /api/table/reset                    vuelve a 'story', sin tokens
  POST   /api/table/tokens                   alta de token (atomica)
  PATCH  /api/table/tokens/{token_id}        edicion de token (atomica)
  DELETE /api/table/tokens/{token_id}        baja de token (atomica)

Auth:
- Escrituras: siempre Bearer valido cuando Supabase esta configurado (401).
- Lecturas: Bearer por defecto. Con TABLE_PUBLIC_READ=1 se permite leer sin
  token SOLO con collection_id explicito (sin fallback a la primera
  coleccion). Si llega collection_id junto a un token valido, debe coincidir
  con la coleccion del usuario (403 si no). Nunca get_default_collection().
- Ojo: MINIBASE_TOKEN (TTRPG-Assistant) debe ser un JWT valido de Supabase
  Auth del dueno de la coleccion; un token inventado devuelve 401.

Concurrencia optimista: cada escritura incrementa `version`. Si el cliente
manda `version` y no coincide con la guardada -> 409 con current_version.
Sin version, ultima escritura gana (compatibilidad TTRPG-Assistant).
"""
import copy
import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Literal, Union

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

router = APIRouter()

MAX_TOKENS = 200
MAX_STATE_BYTES = 256 * 1024
PHASE_ALIASES = {"narrativa": "story"}
_HEX_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")

# Sin Supabase configurado: memoria por coleccion (nunca un _STATE global).
_MEMORY: dict[str, dict] = {}
_MEMORY_LOCK = threading.Lock()


# ------------------------------------------------------------------- modelos
class TokenIn(BaseModel):
  """Token del tablero. Acepta el formato legacy {nombre, emoji, x, y}."""

  model_config = ConfigDict(extra="ignore")

  id: str | None = None
  mini_id: str | None = None
  actor_id: str | None = None
  label: str | None = Field(default=None, max_length=80)
  emoji: str | None = None
  x: Union[int, float] = 0
  y: Union[int, float] = 0
  z: Union[int, float] | None = None
  rot: Union[int, float] | None = None
  size: Union[str, int, float] | None = None
  color: str | None = None
  visible: bool = True
  conditions: list[str] = []

  @model_validator(mode="before")
  @classmethod
  def _legacy(cls, v):
    if isinstance(v, dict):
      v = dict(v)
      if not v.get("label"):
        # Legacy TTRPG-Assistant: {nombre, emoji, x, y}
        v["label"] = v.get("nombre") or v.get("name")
      if not v.get("id"):
        v["id"] = str(uuid.uuid4())
    return v

  @field_validator("conditions", mode="before")
  @classmethod
  def _none_conditions(cls, v):
    return [] if v is None else v

  @field_validator("x", "y", mode="before")
  @classmethod
  def _xy_range(cls, v):
    if v is None:
      return 0
    try:
      n = float(v)
    except (TypeError, ValueError):
      raise ValueError("x/y deben ser numeros")
    if not (0 <= n <= 200):
      raise ValueError("x/y fuera de rango 0..200")
    return v

  @field_validator("color")
  @classmethod
  def _hex_color(cls, v):
    if v is None:
      return v
    if not _HEX_COLOR.match(str(v)):
      raise ValueError("color debe ser hex #RGB/#RRGGBB/#RRGGBBAA")
    return v


class TokenPatch(BaseModel):
  """PATCH de un token: todos los campos opcionales (nombre -> label)."""

  model_config = ConfigDict(extra="ignore")

  mini_id: str | None = None
  actor_id: str | None = None
  label: str | None = Field(default=None, max_length=80)
  emoji: str | None = None
  x: Union[int, float] | None = None
  y: Union[int, float] | None = None
  z: Union[int, float] | None = None
  rot: Union[int, float] | None = None
  size: Union[str, int, float] | None = None
  color: str | None = None
  visible: bool | None = None
  conditions: list[str] | None = None

  @model_validator(mode="before")
  @classmethod
  def _legacy(cls, v):
    if isinstance(v, dict):
      v = dict(v)
      if not v.get("label"):
        v["label"] = v.get("nombre") or v.get("name")
      v.pop("nombre", None)
      v.pop("name", None)
    return v

  _xy = field_validator("x", "y", mode="before")(TokenIn._xy_range.__func__)
  _hex = field_validator("color")(TokenIn._hex_color.__func__)


class TableStateIn(BaseModel):
  """Estado completo (PUT) o parcial (PATCH, via exclude_unset)."""

  model_config = ConfigDict(extra="forbid")

  phase: Literal["story", "movement", "combat", "downtime", "ended"] = "story"
  grid_visible: bool | None = None
  tokens: list[TokenIn] = []
  scene_id: str | None = None
  lighting: dict = {}
  audio: dict = {}
  projector: dict = {}
  version: int | None = None

  @field_validator("phase", mode="before")
  @classmethod
  def _phase(cls, v):
    if isinstance(v, str):
      v = v.strip().lower()
      v = PHASE_ALIASES.get(v, v)  # 'narrativa' -> canonica 'story'
    return v

  @model_validator(mode="after")
  def _checks(self):
    if len(self.tokens) > MAX_TOKENS:
      raise ValueError(f"maximo {MAX_TOKENS} tokens")
    ids = [t.id for t in self.tokens]
    if len(set(ids)) != len(ids):
      raise ValueError("ids de token duplicados")
    size = len(json.dumps(self.model_dump(), ensure_ascii=False,
                          default=str).encode("utf-8"))
    if size > MAX_STATE_BYTES:
      raise ValueError(f"estado mayor que {MAX_STATE_BYTES} bytes (256KB)")
    return self


# --------------------------------------------------------------------- auth
def _use_sb() -> bool:
  try:
    from services import db as _db
    return _db.is_configured()
  except Exception:
    return False


def _public_read() -> bool:
  return os.getenv("TABLE_PUBLIC_READ", "") == "1"


def _resolve_collection(request: Request, collection_id: str = "",
                        write: bool = False) -> tuple[str, str | None]:
  """(collection_id, uid). Ver docstring del modulo para las reglas."""
  if not _use_sb():
    return (collection_id or "default", None)
  from services import db as _db
  auth = request.headers.get("authorization", "") or ""
  uid = None
  if auth.strip():
    if not auth.lower().startswith("bearer "):
      raise HTTPException(401, "token inválido")
    token = auth.split(" ", 1)[1].strip()
    if not token:
      raise HTTPException(401, "login requerido")
    try:
      uid = _db.user_id_from_token(token)
    except Exception:
      raise HTTPException(401, "token inválido")
  if uid is None:
    # Sin token: escritura nunca; lectura solo publica con collection_id.
    if write or not _public_read():
      raise HTTPException(401, "login requerido")
    if not collection_id:
      raise HTTPException(401, "login requerido o collection_id explícito")
    return (collection_id, None)
  col_id, _owner = _db.get_user_collection(uid)
  if collection_id and str(collection_id) != str(col_id):
    raise HTTPException(403, "collection_id no pertenece a tu usuario")
  return (col_id, uid)


# ------------------------------------------------------------------ storage
def _now() -> str:
  return datetime.now(timezone.utc).isoformat()


def _default_state(col: str) -> dict:
  return {"collection_id": col, "phase": "story", "grid_visible": False,
          "tokens": [], "scene_id": None, "lighting": {}, "audio": {},
          "projector": {}, "version": 1, "updated_by": None, "updated_at": None}


def _norm_tokens(tokens) -> list[dict]:
  out = []
  for t in (tokens or []):
    if isinstance(t, dict):
      out.append(TokenIn.model_validate(t).model_dump(exclude_none=True))
  return out


def _normalize(row, col: str) -> dict:
  st = _default_state(col)
  if row:
    for k in ("phase", "grid_visible", "scene_id", "lighting", "audio",
              "projector", "updated_by", "updated_at"):
      if row.get(k) is not None:
        st[k] = row.get(k)
    if row.get("version") is not None:
      try:
        st["version"] = int(row["version"]) or 1
      except (TypeError, ValueError):
        st["version"] = 1
    st["tokens"] = _norm_tokens(row.get("tokens"))
  phase = str(st["phase"] or "story").strip().lower()
  st["phase"] = PHASE_ALIASES.get(phase, phase)
  st["grid_visible"] = bool(st["grid_visible"])
  for k in ("lighting", "audio", "projector"):
    if not isinstance(st[k], dict):
      st[k] = {}
  return st


def _read_raw(col: str):
  if _use_sb():
    from services import db as _db
    sb = _db.client()
    rows = sb.table("table_state").select("*").eq("collection_id", col) \
      .limit(1).execute().data or []
    return rows[0] if rows else None
  with _MEMORY_LOCK:
    r = _MEMORY.get(col)
    return copy.deepcopy(r) if r else None


def _current(col: str) -> dict:
  return _normalize(_read_raw(col), col)


def _conflict(current_version: int) -> HTTPException:
  return HTTPException(status_code=409, detail={
    "detail": "conflicto de versión", "current_version": current_version})


def _save(col: str, fields: dict, uid: str | None,
          expected_version: int | None = None) -> dict:
  """Persiste `fields` (estado ya fusionado) con concurrencia optimista."""
  existing = _read_raw(col)
  current_version = 1
  if existing and existing.get("version") is not None:
    try:
      current_version = int(existing["version"]) or 1
    except (TypeError, ValueError):
      current_version = 1
  if expected_version is not None and int(expected_version) != current_version:
    raise _conflict(current_version)
  new_version = current_version + 1 if existing else 1
  payload = {
    "phase": fields.get("phase", "story"),
    "grid_visible": bool(fields.get("grid_visible", False)),
    "tokens": fields.get("tokens") or [],
    "scene_id": fields.get("scene_id"),
    "lighting": fields.get("lighting") or {},
    "audio": fields.get("audio") or {},
    "projector": fields.get("projector") or {},
    "version": new_version,
    "updated_by": uid,
    "updated_at": _now(),
  }
  if _use_sb():
    from services import db as _db
    sb = _db.client()
    if existing:
      data = sb.table("table_state").update(payload) \
        .eq("collection_id", col).eq("version", current_version) \
        .execute().data or []
      if not data:
        raise _conflict(_current(col)["version"])
      return _normalize(data[0], col)
    data = sb.table("table_state").upsert(
      {"collection_id": col, **payload}, on_conflict="collection_id") \
      .execute().data or []
    return _normalize(data[0] if data else {"collection_id": col, **payload}, col)
  with _MEMORY_LOCK:
    _MEMORY[col] = {"collection_id": col, **copy.deepcopy(payload)}
    return _normalize(_MEMORY[col], col)


def _merged_fields(current: dict, patch: dict) -> dict:
  fields = {"phase": current["phase"], "grid_visible": current["grid_visible"],
            "tokens": current["tokens"], "scene_id": current["scene_id"],
            "lighting": current["lighting"], "audio": current["audio"],
            "projector": current["projector"]}
  fields.update({k: v for k, v in patch.items() if k != "version"})
  return fields


# ------------------------------------------------------------------ state CRUD
@router.get("/state")
def get_state(request: Request, collection_id: str = ""):
  col, _uid = _resolve_collection(request, collection_id, write=False)
  return _current(col)


@router.put("/state")
def put_state(body: TableStateIn, request: Request, collection_id: str = ""):
  col, uid = _resolve_collection(request, collection_id, write=True)
  fields = {
    "phase": body.phase,
    "grid_visible": body.grid_visible if body.grid_visible is not None
                    else (body.phase == "movement"),
    "tokens": [t.model_dump(exclude_none=True) for t in body.tokens],
    "scene_id": body.scene_id,
    "lighting": body.lighting, "audio": body.audio,
    "projector": body.projector,
  }
  return _save(col, fields, uid, expected_version=body.version)


@router.patch("/state")
def patch_state(body: TableStateIn, request: Request, collection_id: str = ""):
  col, uid = _resolve_collection(request, collection_id, write=True)
  current = _current(col)
  provided = body.model_dump(exclude_unset=True)
  patch = {}
  for k, v in provided.items():
    if k == "tokens":
      v = [t.model_dump(exclude_none=True) for t in body.tokens]
    patch[k] = v
  expected = provided.get("version")
  return _save(col, _merged_fields(current, patch), uid,
               expected_version=expected)


@router.post("/state")
async def post_state_legacy(request: Request, collection_id: str = ""):
  """Alias legacy de TTRPG-Assistant: POST {phase, grid_visible, tokens,
  escena}. Tolera claves extra y tokens {nombre, emoji, x, y}; fusiona como
  PATCH (grid se deriva de phase si no viene, como el _STATE original)."""
  try:
    raw = await request.json()
  except Exception:
    raise HTTPException(400, "JSON inválido")
  if not isinstance(raw, dict):
    raise HTTPException(422, "se espera un objeto JSON")
  col_param = collection_id or str(raw.get("collection_id") or "")
  col, uid = _resolve_collection(request, col_param, write=True)
  raw.pop("collection_id", None)
  patch_raw: dict = {}
  for k in ("phase", "grid_visible", "tokens", "scene_id", "lighting",
            "audio", "projector", "version"):
    if k in raw:
      patch_raw[k] = raw[k]
  if "escena" in raw:
    escena = raw["escena"]
    if isinstance(escena, dict):
      patch_raw.setdefault(
        "scene_id", escena.get("id") or escena.get("scene_id")
        or escena.get("name"))
      proj = dict(patch_raw.get("projector") or {})
      proj.setdefault("scene", escena)
      patch_raw["projector"] = proj
    elif escena is not None:
      patch_raw.setdefault("scene_id", str(escena))
  body = TableStateIn(**patch_raw)  # normaliza phase/tokens y valida (422)
  provided = body.model_dump(exclude_unset=True)
  # Claves presentes en el payload crudo pero no seteadas por exclude_unset
  # (p. ej. escena ya convertida arriba) quedan cubiertas via patch_raw.
  keys = set(patch_raw)
  patch = {}
  for k in keys:
    if k == "tokens":
      patch[k] = [t.model_dump(exclude_none=True) for t in body.tokens]
    elif k == "version":
      patch[k] = body.version
    else:
      patch[k] = getattr(body, k)
  provided.update(patch)
  if "phase" in provided and "grid_visible" not in provided:
    provided["grid_visible"] = (provided["phase"] == "movement")
  current = _current(col)
  return _save(col, _merged_fields(current, provided), uid,
               expected_version=provided.get("version"))


@router.post("/reset")
def reset_state(request: Request, collection_id: str = ""):
  col, uid = _resolve_collection(request, collection_id, write=True)
  fields = {"phase": "story", "grid_visible": False, "tokens": [],
            "scene_id": None, "lighting": {}, "audio": {}, "projector": {}}
  return _save(col, fields, uid, expected_version=None)


# --------------------------------------------------------------------- tokens
def _apply_tokens(col: str, uid: str | None, mutate) -> dict:
  """Lee-modifica-escribe con version optimista; reintenta ante conflicto."""
  last = None
  for _ in range(3):
    current = _current(col)
    new_tokens = mutate(copy.deepcopy(current["tokens"]))
    fields = _merged_fields(current, {"tokens": new_tokens})
    try:
      return _save(col, fields, uid, expected_version=current["version"])
    except HTTPException as e:
      if e.status_code != 409:
        raise
      last = e
  raise last or _conflict(_current(col)["version"])


@router.post("/tokens")
def create_token(body: TokenIn, request: Request, collection_id: str = ""):
  col, uid = _resolve_collection(request, collection_id, write=True)
  tok = body.model_dump(exclude_none=True)

  def _add(tokens):
    if any(t.get("id") == tok.get("id") for t in tokens):
      raise HTTPException(409, "token duplicado")
    if len(tokens) >= MAX_TOKENS:
      raise HTTPException(422, f"maximo {MAX_TOKENS} tokens")
    tokens.append(tok)
    return tokens

  return _apply_tokens(col, uid, _add)


@router.patch("/tokens/{token_id}")
def patch_token(token_id: str, body: TokenPatch, request: Request,
                collection_id: str = ""):
  col, uid = _resolve_collection(request, collection_id, write=True)
  updates = body.model_dump(exclude_unset=True, exclude_none=True)

  def _edit(tokens):
    for i, t in enumerate(tokens):
      if t.get("id") == token_id:
        merged = {**t, **updates, "id": token_id}
        tokens[i] = TokenIn.model_validate(merged).model_dump(exclude_none=True)
        return tokens
    raise HTTPException(404, "token no existe")

  return _apply_tokens(col, uid, _edit)


@router.delete("/tokens/{token_id}")
def delete_token(token_id: str, request: Request, collection_id: str = ""):
  col, uid = _resolve_collection(request, collection_id, write=True)

  def _del(tokens):
    kept = [t for t in tokens if t.get("id") != token_id]
    if len(kept) == len(tokens):
      raise HTTPException(404, "token no existe")
    return kept

  return _apply_tokens(col, uid, _del)
