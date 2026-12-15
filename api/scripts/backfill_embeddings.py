"""Backfill de embeddings 512d (MB-2). Idempotente por embedding_source_hash.

Uso (desde la raíz del repo, con api/.env configurado y migración 010 aplicada):
  python api/scripts/backfill_embeddings.py [--collection UUID] [--only-missing]
      [--force] [--limit N] [--dry-run] [--sleep S]

- --only-missing (default): salta las minis que ya tienen embedding del modelo
  actual (un vector "hash-dev" sí se recalcula al llegar un proveedor real).
- --force: recalcula aunque el texto no haya cambiado.
- --dry-run: cuenta candidatos sin llamar al proveedor ni escribir.
- Sin --collection y sin --dry-run: primero procesa las tareas pendientes
  agent_tasks(task_type="embedding_backfill") encoladas por las importaciones
  masivas y deja el resultado en output; luego corre el global si no hubo.
Requiere reintentos/rate-limit vía env EMBEDDING_* (ver services/embeddings.py).
Sale con código 1 si hubo fallos.
"""
import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))


def _process_pending_tasks(args) -> bool:
  """Procesa tareas encoladas. Devuelve True si había alguna (y ya corrió)."""
  from services import db as _db
  from services import embeddings as _emb
  sb = _db.client()
  if sb is None:
    print("[backfill_embeddings] Supabase no configurado", flush=True)
    return False
  try:
    tasks = sb.table("agent_tasks").select("id,collection_id,input") \
      .eq("task_type", "embedding_backfill").eq("status", "pending") \
      .order("created_at").limit(20).execute().data or []
  except Exception as e:
    print(f"[backfill_embeddings] sin cola legible: {e}", flush=True)
    return False
  if not tasks:
    return False
  for t in tasks:
    inp = t.get("input") or {}
    col = inp.get("collection_id") or t.get("collection_id")
    print(f"[backfill_embeddings] tarea {t['id']} colección={col}", flush=True)
    res = _emb.backfill(collection_id=col,
                        only_missing=bool(inp.get("only_missing", True)),
                        force=args.force, limit=args.limit, sleep=args.sleep)
    print(f"[backfill_embeddings] tarea: procesados={res['processed']} "
          f"saltados={res['skipped']} fallidos={res['failed']}", flush=True)
    from datetime import datetime, timezone
    try:
      sb.table("agent_tasks").update({
        "status": "done" if not res["failed"] else "failed",
        "output": res, "finished_at": datetime.now(timezone.utc).isoformat(),
      }).eq("id", t["id"]).execute()
    except Exception as e:
      print(f"[backfill_embeddings] no pude cerrar la tarea: {e}", flush=True)
  return True


def main() -> int:
  ap = argparse.ArgumentParser(description="Backfill de embeddings 512d (idempotente)")
  ap.add_argument("--collection", default=None, help="UUID de colección (default: todas)")
  ap.add_argument("--only-missing", action=argparse.BooleanOptionalAction, default=True,
                  help="saltar minis con embedding vigente (default: sí; --no-only-missing)")
  ap.add_argument("--force", action="store_true", help="recalcular aunque nada cambió")
  ap.add_argument("--limit", type=int, default=None, help="máx. de minis a examinar")
  ap.add_argument("--dry-run", action="store_true", help="contar sin llamar al proveedor ni escribir")
  ap.add_argument("--sleep", type=float, default=0.0, help="segundos entre lotes")
  args = ap.parse_args()

  from services import embeddings as _emb
  try:
    had_tasks = False
    if not args.collection and not args.dry_run:
      had_tasks = _process_pending_tasks(args)
    if had_tasks:
      return 0
    res = _emb.backfill(collection_id=args.collection, only_missing=args.only_missing,
                        force=args.force, limit=args.limit,
                        dry_run=args.dry_run, sleep=args.sleep)
  except Exception as e:
    print(f"[backfill_embeddings] FAIL: {e}", flush=True)
    return 1
  print(f"[backfill_embeddings] procesados={res['processed']} "
        f"a_procesar={res['would_process']} saltados={res['skipped']} "
        f"fallidos={res['failed']} total_examinado={res['total']} "
        f"dry_run={res['dry_run']} modelo={res.get('model')}", flush=True)
  for err in res.get("errors") or []:
    print(f"[backfill_embeddings] error: {err}", flush=True)
  return 1 if res["failed"] else 0


if __name__ == "__main__":
  raise SystemExit(main())
