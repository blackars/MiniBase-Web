"""pHash perceptual por imagen (MiniBase MB-2): Pillow + imagehash.phash.

Seguridad SSRF: solo se descargan URLs de hosts permitidos — res.cloudinary.com
(derivado de CLOUDINARY_CLOUD_NAME) y los de CLOUDINARY_ALLOWED_HOSTS (lista
separada por comas; admite sufijos tipo ".cloudinary.com"). Esquema http/https,
sin credenciales embebidas, sin IPs privadas/localhost, y cada redirect se
revalida contra la misma lista. Sin hosts configurados no se descarga nada.

Los errores suben a quien llama (backfill los cuenta por imagen; el hook de
POST /api/images/complete los captura con try/except vía BackgroundTasks).
"""
import collections
import io
import ipaddress
import os
import pathlib
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

PHASH_ALGORITHM = "phash"
_MAX_BYTES = 20 * 1024 * 1024
_DOWNLOAD_TIMEOUT_S = 15
_errors: collections.deque = collections.deque(maxlen=50)


def _load_api_env() -> None:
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
  _errors.append({"at": datetime.now(timezone.utc).isoformat(),
                  "where": where, "error": str(exc)[:300]})


def last_errors(limit: int = 20) -> list[dict]:
  return list(_errors)[-limit:][::-1]


# ---------------------------------------------------------------- pHash puro
def compute_phash(image_bytes: bytes) -> str:
  """pHash hex (64 bits) de una imagen en memoria."""
  try:
    import imagehash
    from PIL import Image, ImageOps
  except ImportError as e:
    raise RuntimeError("imagehash/Pillow no instalados: pip install imagehash Pillow") from e
  with Image.open(io.BytesIO(image_bytes)) as img:
    img = ImageOps.exif_transpose(img)
    return str(imagehash.phash(img))


def hamming_distance(hex_a: str, hex_b: str) -> int:
  a, b = str(hex_a).strip().lower(), str(hex_b).strip().lower()
  if not a or len(a) != len(b):
    raise ValueError(f"pHash de distinta longitud: {len(a)} vs {len(b)}")
  x = int(a, 16) ^ int(b, 16)
  return x.bit_count() if hasattr(x, "bit_count") else bin(x).count("1")


hamming = hamming_distance


# ---------------------------------------------------------------- descarga segura
def _allowed_hosts() -> list[str]:
  _load_api_env()
  hosts = [h.strip().lower() for h in os.getenv("CLOUDINARY_ALLOWED_HOSTS", "").split(",") if h.strip()]
  if os.getenv("CLOUDINARY_CLOUD_NAME"):
    hosts.append("res.cloudinary.com")
  return list(dict.fromkeys(hosts))


def _validate_url(url: str) -> str:
  parsed = urllib.parse.urlparse(url or "")
  if parsed.scheme not in ("http", "https"):
    raise ValueError(f"URL no permitida (esquema): {parsed.scheme or 'vacío'}")
  if parsed.username or parsed.password:
    raise ValueError("URL con credenciales embebidas rechazada")
  host = (parsed.hostname or "").lower()
  if not host or host == "localhost" or host.endswith(".local"):
    raise ValueError("host no permitido: vacío/local")
  try:
    ip = ipaddress.ip_address(host)
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
      raise ValueError(f"host IP no público rechazado: {host}")
  except ValueError as e:
    if "no público" in str(e):
      raise
  allowed = _allowed_hosts()
  if not allowed:
    raise ValueError("sin hosts permitidos: configura CLOUDINARY_CLOUD_NAME "
                     "o CLOUDINARY_ALLOWED_HOSTS")
  for entry in allowed:
    if entry.startswith("."):
      if host.endswith(entry) or host == entry[1:]:
        return url
    elif host == entry:
      return url
  raise ValueError(f"host no permitido (SSRF): {host}")


class _CheckedRedirect(urllib.request.HTTPRedirectHandler):
  def redirect_request(self, req, fp, code, msg, headers, newurl):
    _validate_url(newurl)  # cada salto debe seguir en la lista permitida
    return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str) -> bytes:
  _validate_url(url)
  opener = urllib.request.build_opener(_CheckedRedirect)
  req = urllib.request.Request(url, headers={"User-Agent": "MiniBase-phash/1.0"})
  with opener.open(req, timeout=_DOWNLOAD_TIMEOUT_S) as resp:
    data = resp.read(_MAX_BYTES + 1)
  if len(data) > _MAX_BYTES:
    raise ValueError("imagen supera el máximo de 20 MB")
  if not data:
    raise ValueError("respuesta vacía al descargar la imagen")
  return data


# ---------------------------------------------------------------- acceso a datos
def _get_client(client=None):
  if client is not None:
    return client, True
  from services import db as _db
  sb = _db.client()
  if sb is None:
    raise RuntimeError("Supabase no configurado (SUPABASE_URL/SUPABASE_SECRET_KEY)")
  return sb, False


_IMG_COLS = "id,miniature_id,view_type,secure_url,mime_type,phash,phash_updated_at,phash_algorithm"


def _list_images(sb, collection_id: str | None) -> list[dict]:
  mini_ids: set | None = None
  if collection_id:
    mini_ids = set()
    off = 0
    while True:
      page = sb.table("miniatures").select("id").eq("collection_id", collection_id) \
        .order("id").range(off, off + 999).execute().data or []
      if not page:
        break
      mini_ids.update(r["id"] for r in page)
      off += len(page)
      if len(page) < 1000:
        break
  rows: list[dict] = []
  off = 0
  while True:
    page = sb.table("images").select(_IMG_COLS).order("id") \
      .range(off, off + 999).execute().data or []
    if not page:
      break
    for r in page:
      if mini_ids is None or r.get("miniature_id") in mini_ids:
        rows.append(r)
    off += len(page)
    if len(page) < 1000:
      break
  return rows


def _is_video(row: dict) -> bool:
  mime = (row.get("mime_type") or "").lower()
  url = (row.get("secure_url") or "").lower().split("?")[0]
  return (mime.startswith("video/")
          or row.get("view_type") in ("video_gif", "model_3d")
          or url.endswith((".mp4", ".webm", ".mov", ".m4v")))


def _update_phash(sb, image_id: str, phash: str) -> None:
  sb.table("images").update({
    "phash": phash,
    "phash_updated_at": datetime.now(timezone.utc).isoformat(),
    "phash_algorithm": PHASH_ALGORITHM,
  }).eq("id", image_id).execute()


def _hash_row(sb, row: dict) -> str:
  data = _download(row.get("secure_url") or "")
  phash = compute_phash(data)
  _update_phash(sb, row["id"], phash)
  return phash


# ---------------------------------------------------------------- API pública
def phash_image(image_id: str, client=None, force: bool = False) -> dict:
  """Calcula y guarda el pHash de una imagen. Lanza si la URL/red falla
  (SSRF incluido); el hook de subida lo captura best-effort."""
  sb, _ = _get_client(client)
  rows = sb.table("images").select(_IMG_COLS).eq("id", image_id).limit(1).execute().data or []
  if not rows:
    raise LookupError(f"imagen no existe: {image_id}")
  row = rows[0]
  if row.get("phash") and not force:
    return {"image_id": image_id, "status": "skipped", "reason": "unchanged",
            "phash": row["phash"]}
  if _is_video(row):
    return {"image_id": image_id, "status": "skipped", "reason": "unsupported_video"}
  try:
    phash = _hash_row(sb, row)
  except Exception as e:
    _record_error("phash_image", e)
    raise
  return {"image_id": image_id, "status": "hashed", "phash": phash,
          "algorithm": PHASH_ALGORITHM}


def backfill(collection_id: str | None = None, only_missing: bool = True,
             force: bool = False, limit: int | None = None, dry_run: bool = False,
             client=None, sleep: float = 0.0) -> dict:
  """Backfill idempotente de pHash. En dry_run no descarga ni escribe nada."""
  sb, _ = _get_client(client)
  rows = _list_images(sb, collection_id)
  result = {"processed": 0, "skipped": 0, "failed": 0, "would_process": 0,
            "total": 0, "dry_run": bool(dry_run), "errors": []}
  for row in rows:
    if limit is not None and result["total"] >= int(limit):
      break
    result["total"] += 1
    if row.get("phash") and not force and only_missing:
      result["skipped"] += 1
      continue
    if _is_video(row):
      result["skipped"] += 1
      continue
    if dry_run:
      result["would_process"] += 1
      continue
    try:
      if row.get("phash") and not force:
        result["skipped"] += 1
        continue
      _hash_row(sb, row)
      result["processed"] += 1
    except Exception as e:
      _record_error("backfill_phash", e)
      result["failed"] += 1
      if len(result["errors"]) < 20:
        result["errors"].append({"image_id": row["id"], "error": str(e)[:200]})
    if sleep:
      time.sleep(float(sleep))
  if dry_run:
    result["would_process"] = result["would_process"]
  else:
    result["would_process"] = result["processed"] + result["failed"]
  return result


def find_duplicates(max_distance: int = 8, limit: int = 50, client=None,
                    collection_id: str | None = None) -> list[dict]:
  """Pares con distancia de Hamming <= max_distance (Python: volumen actual ok)."""
  sb, _ = _get_client(client)
  rows = [r for r in _list_images(sb, collection_id) if r.get("phash")]
  pairs: list[dict] = []
  for i in range(len(rows)):
    for j in range(i + 1, len(rows)):
      try:
        d = hamming_distance(rows[i]["phash"], rows[j]["phash"])
      except ValueError:
        continue
      if d <= max_distance:
        pairs.append({
          "image_id_1": rows[i]["id"], "image_id_2": rows[j]["id"],
          "miniature_id_1": rows[i].get("miniature_id"),
          "miniature_id_2": rows[j].get("miniature_id"),
          "view_type_1": rows[i].get("view_type"),
          "view_type_2": rows[j].get("view_type"),
          "distance": d, "max_distance": max_distance,
          "phash_1": rows[i]["phash"], "phash_2": rows[j]["phash"],
        })
  pairs.sort(key=lambda p: (p["distance"], p["image_id_1"], p["image_id_2"]))
  return pairs[:max(0, int(limit))]
