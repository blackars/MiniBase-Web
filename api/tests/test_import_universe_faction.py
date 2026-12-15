"""MB-4: importar con columnas Universo/Faccion crea entidades, no tags.

Sin red: FakeSB + el endpoint real de confirm (routers/imports.py) con
db monkeypatcheado como en test_agent_search.py. Tambien cubre el script
de backfill con mapping humano (--dry-run no escribe; aplicar conserva tags).
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_sb import FakeSB
from routers import imports as imports_mod
from scripts.backfill_universes_factions import parse_mapping, run_mapping
from services import db

TOKENS = {"tok-A": "user-A", "tok-B": "user-B"}
HA = {"Authorization": "Bearer tok-A"}
HB = {"Authorization": "Bearer tok-B"}


def _fake():
  return FakeSB({
    "collections": [
      {"id": "col-A", "user_id": "user-A"},
      {"id": "col-B", "user_id": "user-B"},
    ],
    "miniatures": [], "visual_metadata": [], "lore": [], "rpg_profile": [],
    "gameplay_usage": [], "tags": [], "miniature_tags": [],
    "universes": [], "factions": [],
    "miniature_universes": [], "miniature_factions": [],
    "agent_tasks": [], "missing_fields": [], "imports": [],
  })


def _client(monkeypatch):
  fake = _fake()
  monkeypatch.setattr(db, "is_configured", lambda: True)
  monkeypatch.setattr(db, "client", lambda: fake)
  monkeypatch.setattr(db, "user_id_from_token", lambda tok: TOKENS[tok])
  app = FastAPI()
  app.include_router(imports_mod.router, prefix="/api/imports")
  return TestClient(app), fake


def _import(client, rows, headers=HA, token="t1"):
  return client.post("/api/imports/excel/confirm", headers=headers, json={
    "sheet_rows": rows,
    "mapping": {"Nombre": "name", "Universo": "universe",
                "Faccion": "faction", "Tags": "tags"},
    "filename": "test.csv", "job_token": token,
    "chunk": {"index": 0, "total": 1},
  })


def test_aliases_mundo_no_tags():
  assert imports_mod.ALIASES["universo"] == "universe"
  assert imports_mod.ALIASES["universe"] == "universe"
  assert imports_mod.ALIASES["faccion"] == "faction"
  assert imports_mod.ALIASES["faction"] == "faction"
  sug = imports_mod.suggest_mapping(["Universo", "Facción", "Otro"])
  assert sug["Universo"]["canon"] == "universe"
  assert sug["Universo"]["group"] == "mundo"
  assert sug["Facción"]["canon"] == "faction"
  assert "universe" in imports_mod.CANON and "faction" in imports_mod.CANON


def test_csv_crea_universo_faccion_y_links_sin_tags(monkeypatch):
  client, fake = _client(monkeypatch)
  r = _import(client, [
    {"Nombre": "Guerrero Uno", "Universo": "Reinos Olvidados",
     "Faccion": "Elfos del Bosque", "Tags": "Fantasy, Heroe"},
    {"Nombre": "Guerrero Dos", "Universo": "Reinos Olvidados",
     "Faccion": "Enanos del Clan", "Tags": "Fantasy"},
  ])
  assert r.status_code == 200, r.text
  universes = fake.tables["universes"]
  factions = fake.tables["factions"]
  assert [u["name"] for u in universes] == ["Reinos Olvidados"]
  assert universes[0]["collection_id"] == "col-A"
  assert universes[0]["slug"] == "reinos-olvidados"
  assert {f["name"] for f in factions} == {"Elfos del Bosque", "Enanos del Clan"}
  assert all(f["universe_id"] == universes[0]["id"] for f in factions)
  assert len(fake.tables["miniature_universes"]) == 2
  assert len(fake.tables["miniature_factions"]) == 2
  # Tags: SOLO los de la columna Tags. Nada de Universo/Faccion como tag.
  tag_names = {t["name"] for t in fake.tables["tags"]}
  assert tag_names == {"Fantasy", "Heroe"}
  # Compat: rpg_profile.faction guarda el string.
  assert {row.get("faction") for row in fake.tables["rpg_profile"]} == \
    {"Elfos del Bosque", "Enanos del Clan"}
  # Y al reves: ninguna fila trae mundo en tags enlazados.
  linked_tags = {next(t["name"] for t in fake.tables["tags"]
                      if t["id"] == lk["tag_id"])
                 for lk in fake.tables["miniature_tags"]}
  assert linked_tags <= {"Fantasy", "Heroe"}


def test_reimportar_es_idempotente(monkeypatch):
  client, fake = _client(monkeypatch)
  rows = [{"Nombre": "Guerrero Uno", "Universo": "Reinos Olvidados",
           "Faccion": "Elfos del Bosque", "Tags": "Fantasy"}]
  assert _import(client, rows, token="job-1").status_code == 200
  counts = {k: len(fake.tables[k]) for k in
            ("universes", "factions", "miniature_universes",
             "miniature_factions", "miniatures", "tags")}
  r2 = _import(client, rows, token="job-2")
  assert r2.status_code == 200, r2.text
  counts2 = {k: len(fake.tables[k]) for k in counts}
  assert counts2 == counts


def test_dos_usuarios_no_comparten_universos(monkeypatch):
  client, fake = _client(monkeypatch)
  rows = [{"Nombre": "Mini A", "Universo": "Reinos Olvidados",
           "Faccion": "Elfos", "Tags": ""}]
  assert _import(client, rows, headers=HA, token="a1").status_code == 200
  assert _import(client, [{"Nombre": "Mini B", "Universo": "Reinos Olvidados",
                           "Faccion": "Elfos", "Tags": ""}],
                 headers=HB, token="b1").status_code == 200
  by_col = {u["collection_id"] for u in fake.tables["universes"]}
  assert by_col == {"col-A", "col-B"}
  assert len(fake.tables["universes"]) == 2
  assert len(fake.tables["factions"]) == 2
  assert len(fake.tables["miniature_universes"]) == 2


def test_faccion_sin_universo_usa_sin_universo(monkeypatch):
  client, fake = _client(monkeypatch)
  r = _import(client, [{"Nombre": "Huerfana", "Universo": "",
                        "Faccion": "Pieles Verdes", "Tags": ""}])
  assert r.status_code == 200, r.text
  uni = fake.tables["universes"]
  assert len(uni) == 1 and uni[0]["slug"] == "sin-universo"
  assert uni[0]["name"] == "Sin universo"
  fac = fake.tables["factions"]
  assert fac[0]["universe_id"] == uni[0]["id"]
  assert len(fake.tables["miniature_factions"]) == 1
  assert len(fake.tables["miniature_universes"]) == 1


def test_missing_fields_incluye_universe_y_faction(monkeypatch):
  client, fake = _client(monkeypatch)
  r = _import(client, [{"Nombre": "Sin Mundo", "Universo": "",
                        "Faccion": "", "Tags": "Fantasy"}])
  assert r.status_code == 200, r.text
  fields = {m["field_name"] for m in fake.tables["missing_fields"]}
  assert "universe" in fields and "faction" in fields
  assert fake.tables["universes"] == []
  assert fake.tables["factions"] == []


# ------------------------------------------------------------ backfill script
def _fake_backfill():
  return FakeSB({
    "collections": [{"id": "col-A", "user_id": "user-A"}],
    "miniatures": [
      {"id": "m1", "collection_id": "col-A", "name": "Mini Uno"},
      {"id": "m2", "collection_id": "col-A", "name": "Mini Dos"},
      {"id": "m3", "collection_id": "col-B", "name": "Ajena"},
    ],
    "tags": [
      {"id": "t1", "name": "Warhammer", "user_id": "user-A"},
      {"id": "t2", "name": "Elfos", "user_id": "user-A"},
      {"id": "t3", "name": "Fantasy", "user_id": "user-A"},
    ],
    "miniature_tags": [
      {"miniature_id": "m1", "tag_id": "t1"},
      {"miniature_id": "m1", "tag_id": "t2"},
      {"miniature_id": "m2", "tag_id": "t2"},
      {"miniature_id": "m2", "tag_id": "t3"},
      {"miniature_id": "m3", "tag_id": "t2"},
    ],
    "universes": [], "factions": [],
    "miniature_universes": [], "miniature_factions": [],
    "visual_metadata": [], "lore": [], "rpg_profile": [],
  })


MAPPING = """tag,kind,parent
Warhammer,universe,
Elfos,faction,Warhammer
Fantasy,tag,
Inexistente,faction,Warhammer
"""


def test_backfill_dry_run_no_escribe_y_aplicar_conserva_tags():
  sb = _fake_backfill()
  mapping = parse_mapping(MAPPING)
  dry = run_mapping(sb, "col-A", mapping, dry_run=True, owner_id="user-A")
  assert dry["dry_run"] is True
  by_tag = {r["tag"]: r for r in dry["rows"]}
  assert by_tag["Warhammer"]["minis"] == 1  # m1
  assert by_tag["Elfos"]["minis"] == 2       # m1 y m2 (m3 es de otra coleccion)
  assert by_tag["Fantasy"]["status"] == "tag (se omite)"
  assert by_tag["Inexistente"]["status"] == "tag no encontrado"
  assert sb.tables["universes"] == [] and sb.tables["factions"] == []

  rep = run_mapping(sb, "col-A", mapping, dry_run=False, owner_id="user-A")
  assert rep["totals"]["universes"] == 1 and rep["totals"]["factions"] == 1
  assert len(sb.tables["miniature_universes"]) == 2  # m1 (tag Warhammer) + m2 (via faccion Elfos); m1 no se duplica
  assert len(sb.tables["miniature_factions"]) == 2
  # Los tags y sus enlaces quedan intactos.
  assert len(sb.tables["tags"]) == 3
  assert len(sb.tables["miniature_tags"]) == 5
  fac = sb.tables["factions"][0]
  uni = sb.tables["universes"][0]
  assert fac["universe_id"] == uni["id"] and uni["name"] == "Warhammer"
  # Idempotente.
  run_mapping(sb, "col-A", mapping, dry_run=False, owner_id="user-A")
  assert len(sb.tables["miniature_universes"]) == 2
  assert len(sb.tables["miniature_factions"]) == 2
  assert len(sb.tables["universes"]) == 1 and len(sb.tables["factions"]) == 1
