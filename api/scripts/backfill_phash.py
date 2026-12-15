"""Backfill de pHash por imagen (MB-2). Idempotente: salta las que ya tienen phash.

Uso (desde la raíz del repo, con api/.env configurado y migración 010 aplicada):
  python api/scripts/backfill_phash.py [--collection UUID] [--only-missing]
      [--force] [--limit N] [--dry-run] [--sleep S]
Solo descarga hosts permitidos (Cloudinary / CLOUDINARY_ALLOWED_HOSTS); ver
services/image_hash.py. Sale con código 1 si hubo fallos.
"""
import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


def main() -> int:
  ap = argparse.ArgumentParser(description="Backfill de pHash (idempotente)")
  ap.add_argument("--collection", default=None, help="UUID de colección (default: todas)")
  ap.add_argument("--only-missing", action=argparse.BooleanOptionalAction, default=True,
                  help="saltar imágenes con phash (default: sí; --no-only-missing)")
  ap.add_argument("--force", action="store_true", help="recalcular aunque ya exista phash")
  ap.add_argument("--limit", type=int, default=None, help="máx. de imágenes a examinar")
  ap.add_argument("--dry-run", action="store_true", help="contar sin descargar ni escribir")
  ap.add_argument("--sleep", type=float, default=0.0, help="segundos entre imágenes")
  args = ap.parse_args()

  from services import image_hash as _ih
  try:
    res = _ih.backfill(collection_id=args.collection, only_missing=args.only_missing,
                       force=args.force, limit=args.limit,
                       dry_run=args.dry_run, sleep=args.sleep)
  except Exception as e:
    print(f"[backfill_phash] FAIL: {e}", flush=True)
    return 1
  print(f"[backfill_phash] procesados={res['processed']} "
        f"a_procesar={res['would_process']} saltados={res['skipped']} "
        f"fallidos={res['failed']} total_examinado={res['total']} "
        f"dry_run={res['dry_run']}", flush=True)
  for err in res.get("errors") or []:
    print(f"[backfill_phash] error: {err}", flush=True)
  return 1 if res["failed"] else 0


if __name__ == "__main__":
  raise SystemExit(main())
