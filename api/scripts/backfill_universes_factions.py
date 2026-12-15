"""MB-4: backfill tags -> universo/faccion SOLO con mapping humano.

Ningun tag se convierte por heuristica: el humano declara en un CSV que
tag es universo, que tag es faccion (y de que universo cuelga) y el resto
sigue siendo tag. Los tags y miniature_tags NO se borran: el backfill crea
universes/factions y los enlaces miniature_*; quitar el tag despues es una
decision manual aparte.

CSV de mapping (columnas: tag,kind,parent):
  tag,kind,parent
  Warhammer 40k,universe,
  Elfos del Bosque,faction,Señor de los Anillos
  Fantasy,tag,            <- se omite explicitamente (queda tag)
kind: universe | faction | tag (o ignore). parent: nombre del universo
para facciones (vacio = universo reserva "Sin universo" de MB-4).

Uso:
  python scripts/backfill_universes_factions.py --mapping mapping.csv --dry-run
  python scripts/backfill_universes_factions.py --mapping mapping.csv
Requiere api/.env (SUPABASE_URL + SUPABASE_SECRET_KEY) y migracion 012.
--user-id opcional: por defecto la primera coleccion (bootstrap local).
"""
import argparse
import csv
import io
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

KINDS = {"universe", "faction", "tag", "ignore"}


def parse_mapping(text: str) -> list[dict]:
  """CSV tag,kind,parent -> filas validadas (kind en minuscula)."""
  rows = []
  for raw in csv.DictReader(io.StringIO(text)):
    tag = str(raw.get("tag") or "").strip()
    kind = str(raw.get("kind") or "").strip().lower()
    parent = str(raw.get("parent") or "").strip()
    if not tag and not kind:
      continue
    if kind not in KINDS:
      rows.append({"tag": tag, "kind": kind, "parent": parent,
                   "error": f"kind invalido '{kind}' (usa universe/faction/tag)"})
      continue
    rows.append({"tag": tag, "kind": kind, "parent": parent})
  return rows


def load_mapping(path: str) -> list[dict]:
  return parse_mapping(pathlib.Path(path).read_text(encoding="utf-8-sig"))


def run_mapping(sb, collection_id: str, mapping: list[dict],
                dry_run: bool = False, owner_id: str | None = None) -> dict:
  """Informe + (si no dry_run) creacion de entidades/enlaces. No toca tags.

  Devuelve {dry_run, rows: [{tag,kind,parent,minis,universe,faction,status}...],
  totals:{...}, errors:[...]}. Idempotente: reejecutar no duplica enlaces."""
  from services import world as _w
  report_rows, errors = [], []
  totals = {"universes": 0, "factions": 0, "links": 0, "minis": 0, "skipped": 0}

  def _tag_minis(name: str) -> tuple[str | None, list[str]]:
    from services.tags import canon_tag
    canon = canon_tag(name) or name
    def _by_name(n):
      q = sb.table("tags").select("id,name").eq("name", n)
      if owner_id:
        q = q.eq("user_id", owner_id)
      return q.limit(1).execute().data or []
    tags = _by_name(canon)
    if not tags:
      # El backup guarda nombres canonicos mayusculizados; prueba el crudo.
      tags = _by_name(name)
    if not tags:
      return None, []
    links = sb.table("miniature_tags").select("miniature_id") \
      .eq("tag_id", tags[0]["id"]).execute().data or []
    # Acotar a minis de ESTA coleccion (los tags son por usuario).
    mids = [r["miniature_id"] for r in links]
    keep = []
    for i in range(0, len(mids), 200):
      chunk = mids[i:i + 200]
      if not chunk:
        break
      keep += [r["id"] for r in sb.table("miniatures").select("id") \
               .eq("collection_id", collection_id).in_("id", chunk).execute().data or []]
    return tags[0].get("name"), keep

  for row in mapping:
    entry = {"tag": row.get("tag"), "kind": row.get("kind"),
             "parent": row.get("parent"), "minis": 0,
             "universe": None, "faction": None, "status": "skip"}
    if row.get("error"):
      entry["status"] = "error"
      entry["error"] = row["error"]
      errors.append(f"{row.get('tag')}: {row['error']}")
      report_rows.append(entry)
      continue
    if row["kind"] in ("tag", "ignore"):
      entry["status"] = "tag (se omite)"
      totals["skipped"] += 1
      report_rows.append(entry)
      continue
    tag_name, mids = _tag_minis(row["tag"])
    entry["minis"] = len(mids)
    if tag_name is None:
      entry["status"] = "tag no encontrado"
      entry["error"] = "tag no encontrado en la coleccion"
      errors.append(f"{row['tag']}: tag no encontrado")
      report_rows.append(entry)
      continue
    entry["tag"] = tag_name
    if dry_run:
      entry["status"] = "procesaria"
      entry["universe"] = row["tag"] if row["kind"] == "universe" \
        else (row.get("parent") or _w.SIN_UNIVERSO_NAME)
      entry["faction"] = row["tag"] if row["kind"] == "faction" else None
      totals["minis"] += len(mids)
      if row["kind"] == "universe":
        totals["universes"] += 1
      else:
        totals["factions"] += 1
      totals["links"] += len(mids)
      report_rows.append(entry)
      continue
    try:
      if row["kind"] == "universe":
        uni = _w.ensure_universe(sb, collection_id, name=tag_name)
        entry["universe"] = uni.get("name") if uni else None
        for mid in mids:
          _w.link_mini_universe(sb, mid, uni, source="backfill_mapping")
        totals["universes"] += 1
      else:
        uni = _w.ensure_universe(sb, collection_id, name=row.get("parent")) \
          if row.get("parent") else _w.ensure_sin_universo(sb, collection_id)
        fac = _w.ensure_faction(sb, collection_id, name=tag_name,
                                universe_id=(uni or {}).get("id"))
        entry["universe"] = uni.get("name") if uni else None
        entry["faction"] = fac.get("name") if fac else None
        for mid in mids:
          if fac:
            _w.link_mini_faction(sb, mid, fac, source="backfill_mapping")
          if uni:
            _w.link_mini_universe(sb, mid, uni, source="backfill_mapping")
        totals["factions"] += 1
      entry["status"] = "ok (tag conservado)"
      totals["links"] += len(mids)
      totals["minis"] += len(mids)
    except Exception as e:  # noqa: BLE001 - el informe debe continuar
      entry["status"] = "error"
      entry["error"] = str(e)
      errors.append(f"{tag_name}: {e}")
    report_rows.append(entry)
  return {"dry_run": dry_run, "rows": report_rows, "totals": totals,
          "errors": errors}


def print_report(report: dict) -> None:
  mode = "DRY-RUN (sin escrituras)" if report["dry_run"] else "APLICADO"
  print(f"[backfill universos/facciones] {mode}")
  for r in report["rows"]:
    extra = ""
    if r.get("universe"):
      extra += f" universo={r['universe']!r}"
    if r.get("faction"):
      extra += f" faccion={r['faction']!r}"
    if r.get("error"):
      extra += f" error={r['error']}"
    print(f" - tag={r['tag']!r} kind={r['kind']} minis={r['minis']} "
          f"estado={r['status']}{extra}")
  t = report["totals"]
  print(f" totales: universes={t['universes']} factions={t['factions']} "
        f"links={t['links']} minis={t['minis']} omitidos={t['skipped']} "
        f"errores={len(report['errors'])}")
  print(" nota: los tags y miniature_tags NO se modifican.")


def main() -> int:
  ap = argparse.ArgumentParser(description="Backfill tags->universo/faccion con mapping humano (MB-4)")
  ap.add_argument("--mapping", required=True, help="CSV tag,kind,parent")
  ap.add_argument("--dry-run", action="store_true", help="solo informe, sin escrituras")
  ap.add_argument("--user-id", default=None, help="uid; por defecto la coleccion bootstrap")
  a = ap.parse_args()
  assert pathlib.Path(a.mapping).exists(), f"no existe {a.mapping}"
  from services import db as _db
  assert _db.is_configured(), "Supabase no configurado (api/.env)"
  if a.user_id:
    col_id, owner_id = _db.get_user_collection(a.user_id)
  else:
    col_id, owner_id = _db.get_default_collection()
    assert col_id, "sin colecciones: entra a la web una vez para crearla"
  report = run_mapping(_db.client(), col_id, load_mapping(a.mapping),
                       dry_run=a.dry_run, owner_id=owner_id)
  print_report(report)
  return 1 if report["errors"] else 0


if __name__ == "__main__":
  raise SystemExit(main())
