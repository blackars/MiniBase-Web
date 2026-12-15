"""MB-4: CRUD /api/universes|factions, facetas, filtros y dataset.

Sin red: FakeSB + routers reales (world + minis) con db monkeypatcheado.
Cubre: auth 401, aislamiento entre usuarios, slug -v2 en colision,
filtros universe_id/faction_id de /api/minis y objetos en el dataset.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_sb import FakeSB
from routers import minis as minis_mod
from routers import world as world_mod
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
    "images": [], "agent_tasks": [], "missing_fields": [],
  })


@pytest.fixture()
def env(monkeypatch):
  fake = _fake()
  monkeypatch.setattr(db, "is_configured", lambda: True)
  monkeypatch.setattr(db, "client", lambda: fake)
  monkeypatch.setattr(db, "user_id_from_token", lambda tok: TOKENS[tok])
  monkeypatch.setattr(db, "_embed_best_effort", lambda mid: None)
  app = FastAPI()
  app.include_router(world_mod.router, prefix="/api")
  app.include_router(minis_mod.router, prefix="/api/minis")
  return TestClient(app), fake


def _mini_payload(**kw):
  base = {"collection_id": "default", "name": "Guerrero Uno"}
  base.update(kw)
  return base


def test_crud_universes_y_slug_v2(env):
  client, fake = env
  r = client.post("/api/universes", headers=HA,
                  json={"name": "Reinos Olvidados", "genre": "fantasia"})
  assert r.status_code == 200, r.text
  u1 = r.json()
  assert u1["slug"] == "reinos-olvidados" and u1["collection_id"] == "col-A"

  # Colision de slug en POST -> -v2.
  r2 = client.post("/api/universes", headers=HA, json={"name": "Reinos Olvidados"})
  assert r2.status_code == 200 and r2.json()["slug"] == "reinos-olvidados-v2"

  # Otro usuario: mismo nombre, SU coleccion, sin sufijo (aislamiento).
  r3 = client.post("/api/universes", headers=HB, json={"name": "Reinos Olvidados"})
  assert r3.status_code == 200 and r3.json()["slug"] == "reinos-olvidados"
  assert r3.json()["collection_id"] == "col-B"

  # GET detalle/lista del dueno; ajeno -> 404.
  assert client.get(f"/api/universes/{u1['id']}", headers=HA).status_code == 200
  assert client.get(f"/api/universes/{u1['id']}", headers=HB).status_code == 404
  assert len(client.get("/api/universes", headers=HA).json()["items"]) == 2
  assert len(client.get("/api/universes", headers=HB).json()["items"]) == 1

  # PATCH renombrar conserva slug (estable); slug explicito colisionado -> -v2.
  rp = client.patch(f"/api/universes/{u1['id']}", headers=HA,
                    json={"name": "Reinos Nuevos"})
  assert rp.status_code == 200, rp.text
  assert rp.json()["name"] == "Reinos Nuevos"
  assert rp.json()["slug"] == "reinos-olvidados"
  rp2 = client.patch(f"/api/universes/{u1['id']}", headers=HA,
                     json={"slug": "reinos-olvidados-v2"})
  assert rp2.json()["slug"] == "reinos-olvidados-v2-v2"

  # DELETE en cascada de facciones/enlaces; ajeno no puede.
  assert client.delete(f"/api/universes/{u1['id']}", headers=HB).status_code == 404
  assert client.delete(f"/api/universes/{u1['id']}", headers=HA).status_code == 200
  assert client.get(f"/api/universes/{u1['id']}", headers=HA).status_code == 404


def test_crud_factions(env):
  client, fake = env
  uni = client.post("/api/universes", headers=HA,
                    json={"name": "Reinos Olvidados"}).json()
  f1 = client.post("/api/factions", headers=HA,
                   json={"name": "Elfos del Bosque", "universe_id": uni["id"],
                         "color": "#00aa00"})
  assert f1.status_code == 200, f1.text
  fac = f1.json()
  assert fac["slug"] == "elfos-del-bosque" and fac["universe_id"] == uni["id"]

  # Sin universo -> reserva "Sin universo" de SU coleccion.
  f2 = client.post("/api/factions", headers=HA, json={"name": "Pieles Verdes"})
  assert f2.status_code == 200, f2.text
  sinon = next(u for u in fake.tables["universes"] if u["slug"] == "sin-universo")
  assert f2.json()["universe_id"] == sinon["id"]
  assert sinon["collection_id"] == "col-A"

  # Universo ajeno -> 404. Faccion ajena -> 404 (GET/PATCH/DELETE).
  uni_b = client.post("/api/universes", headers=HB, json={"name": "Otro"}).json()
  assert client.post("/api/factions", headers=HA,
                     json={"name": "Intrusa", "universe_id": uni_b["id"]}).status_code == 404
  assert client.get(f"/api/factions/{fac['id']}", headers=HB).status_code == 404
  assert client.patch(f"/api/factions/{fac['id']}", headers=HB,
                      json={"color": "#000"}).status_code == 404
  assert client.delete(f"/api/factions/{fac['id']}", headers=HB).status_code == 404

  # Filtro por universe_id y PATCH color.
  items = client.get("/api/factions", headers=HA,
                     params={"universe_id": uni["id"]}).json()["items"]
  assert [f["name"] for f in items] == ["Elfos del Bosque"]
  rp = client.patch(f"/api/factions/{fac['id']}", headers=HA,
                    json={"color": "#ff0000"})
  assert rp.json()["color"] == "#ff0000"
  assert client.delete(f"/api/factions/{fac['id']}", headers=HA).status_code == 200
  assert client.get(f"/api/factions/{fac['id']}", headers=HA).status_code == 404


def test_auth_requerida_con_supabase(env):
  client, _fake = env
  assert client.get("/api/universes").status_code == 401
  assert client.post("/api/universes", json={"name": "X"}).status_code == 401
  assert client.get("/api/factions").status_code == 401
  assert client.get("/api/facets/universes").status_code == 401
  assert client.get("/api/facets/factions", headers={"Authorization": "Bearer x"}).status_code == 401
  # minis sigue aceptando lectura sin token no rompe: create exige login.
  assert client.post("/api/minis", json=_mini_payload()).status_code == 401


def test_facets_y_filtros_minis_y_dataset(env):
  client, fake = env
  uni = client.post("/api/universes", headers=HA,
                    json={"name": "Reinos Olvidados"}).json()
  fac = client.post("/api/factions", headers=HA,
                    json={"name": "Elfos del Bosque",
                          "universe_id": uni["id"]}).json()
  otro = client.post("/api/universes", headers=HA, json={"name": "Galaxia Lejana"}).json()

  # Mini por strings (compat): crea entidades + string en rpg_profile.
  m1 = client.post("/api/minis", headers=HA, json=_mini_payload(
    name="Mini Uno", universe="Reinos Olvidados", faction="Elfos del Bosque",
    tags=["Fantasy"]))
  assert m1.status_code == 200, m1.text
  m1 = m1.json()
  assert m1["universe"]["name"] == "Reinos Olvidados"
  assert m1["universe_id"] == uni["id"]
  assert m1["factions"][0]["name"] == "Elfos del Bosque"
  assert m1["faction"] == "Elfos del Bosque"
  # No se crearon tags con esos nombres.
  assert {t["name"] for t in fake.tables["tags"]} == {"Fantasy"}

  # Mini por ids explicitos (manda el id).
  m2 = client.post("/api/minis", headers=HA, json=_mini_payload(
    name="Mini Dos", universe_id=otro["id"]))
  assert m2.status_code == 200, m2.text
  assert m2.json()["universe"]["name"] == "Galaxia Lejana"

  # Mini de B con el mismo universo nominal: no debe aparecer en filtros de A.
  client.post("/api/minis", headers=HB, json=_mini_payload(
    name="Mini B", universe="Reinos Olvidados", faction="Elfos del Bosque"))

  # Facets canonicas + alias bajo /minis.
  fu = client.get("/api/facets/universes", headers=HA).json()
  assert {u["name"]: u["mini_count"] for u in fu["universes"]} == \
    {"Reinos Olvidados": 1, "Galaxia Lejana": 1}
  ff = client.get("/api/facets/factions", headers=HA).json()
  assert ff["factions"][0]["name"] == "Elfos del Bosque"
  assert ff["factions"][0]["mini_count"] == 1
  assert client.get("/api/minis/facets/universes", headers=HA).status_code == 200

  # Filtros /api/minis?universe_id=&faction_id=
  def ids(**params):
    r = client.get("/api/minis", headers=HA, params=params)
    assert r.status_code == 200, r.text
    return {i["name"] for i in r.json()["items"]}

  assert ids(universe_id=uni["id"]) == {"Mini Uno"}
  assert ids(faction_id=fac["id"]) == {"Mini Uno"}
  assert ids(universe_id=otro["id"]) == {"Mini Dos"}
  assert ids() == {"Mini Uno", "Mini Dos"}

  # Dataset: objetos, no solo strings.
  ds = client.get(f"/api/minis/{m1['id']}/dataset", headers=HA)
  assert ds.status_code == 200, ds.text
  body = ds.json()
  assert body["universe"]["name"] == "Reinos Olvidados"
  assert body["factions"][0]["name"] == "Elfos del Bosque"
  assert body["ia"]["faction"] == "Elfos del Bosque"
  assert body["ia"]["universe_id"] == uni["id"]

  # Editar la mini cambiando universo/faccion por string reemplaza enlaces.
  upd = client.put(f"/api/minis/{m1['id']}", headers=HA, json=_mini_payload(
    name="Mini Uno", universe="Galaxia Lejana", faction="Pieles Verdes"))
  assert upd.status_code == 200, upd.text
  assert upd.json()["universe"]["name"] == "Galaxia Lejana"
  assert upd.json()["factions"][0]["universe_id"] == otro["id"]
  assert ids(universe_id=uni["id"]) == set()
  assert ids(universe_id=otro["id"]) == {"Mini Uno", "Mini Dos"}
