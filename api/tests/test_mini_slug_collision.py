"""Bug: crear a mano una mini con nombre ya existente devolvía 500.

23505 duplicate key value violates unique constraint
"miniatures_collection_id_slug_key" (y _with_retry lo repetía 3 veces).
Ahora el slug se desambigua con -v2/-v3 por colección (mismo criterio que
MB-4 en universos), el 23505 residual es un 409 claro, y _with_retry no
reintenta errores deterministas.

Sin red: FakeSB + router real de minis con db monkeypatcheado.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_sb import FakeSB
from routers import minis as minis_mod
from services import db

TOKENS = {"tok-A": "user-A", "tok-B": "user-B"}
HA = {"Authorization": "Bearer tok-A"}
HB = {"Authorization": "Bearer tok-B"}


@pytest.fixture()
def env(monkeypatch):
  fake = FakeSB({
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
  monkeypatch.setattr(db, "is_configured", lambda: True)
  monkeypatch.setattr(db, "client", lambda: fake)
  monkeypatch.setattr(db, "user_id_from_token", lambda tok: TOKENS[tok])
  monkeypatch.setattr(db, "_embed_best_effort", lambda mid: None)
  app = FastAPI()
  app.include_router(minis_mod.router, prefix="/api/minis")
  return TestClient(app), fake


def _create(client, name, headers=HA):
  return client.post("/api/minis", headers=headers,
                     json={"collection_id": "default", "name": name})


def test_crear_con_nombre_repetido_genera_v2_y_v3(env):
  client, fake = env
  r1 = _create(client, "testalienficti")
  assert r1.status_code == 200, r1.text
  assert r1.json()["slug"] == "testalienficti"

  # Antes: 500 por 23505 en miniatures_collection_id_slug_key.
  r2 = _create(client, "testalienficti")
  assert r2.status_code == 200, r2.text
  assert r2.json()["slug"] == "testalienficti-v2"
  assert r2.json()["id"] != r1.json()["id"]

  r3 = _create(client, "testalienficti")
  assert r3.status_code == 200, r3.text
  assert r3.json()["slug"] == "testalienficti-v3"


def test_mismo_nombre_en_otra_coleccion_no_lleva_sufijo(env):
  client, fake = env
  assert _create(client, "testalienficti").json()["slug"] == "testalienficti"
  rb = _create(client, "testalienficti", headers=HB)
  assert rb.status_code == 200, rb.text
  assert rb.json()["slug"] == "testalienficti"  # scope = su colección


def test_editar_sin_cambiar_nombre_conserva_slug(env):
  client, fake = env
  m = _create(client, "Alpha").json()
  r = client.put(f"/api/minis/{m['id']}", headers=HA,
                 json={"collection_id": "default", "name": "Alpha", "story": "nueva"})
  assert r.status_code == 200, r.text
  assert r.json()["slug"] == "alpha"  # exclude_id: no se autodesambigua


def test_renombrar_a_nombre_existente_no_da_500(env):
  client, fake = env
  a = _create(client, "Alpha").json()
  b = _create(client, "Beta").json()
  r = client.put(f"/api/minis/{b['id']}", headers=HA,
                 json={"collection_id": "default", "name": "Alpha"})
  assert r.status_code == 200, r.text
  assert r.json()["slug"] == "alpha-v2"
  # La otra mini conserva su slug.
  assert client.get(f"/api/minis/{a['id']}", headers=HA).json()["slug"] == "alpha"


def test_with_retry_no_reintenta_un_duplicado(monkeypatch):
  monkeypatch.setattr(db, "client", lambda: None)
  calls = {"n": 0}

  def boom(_sb):
    calls["n"] += 1
    raise Exception("{'message': 'duplicate key value violates unique "
                    "constraint \"miniatures_collection_id_slug_key\"', "
                    "'code': '23505'}")

  with pytest.raises(Exception):
    db._with_retry(boom)
  assert calls["n"] == 1  # determinista: sin reintentos


def test_with_retry_sigue_reintentando_errores_transitorios(monkeypatch):
  monkeypatch.setattr(db, "client", lambda: None)
  calls = {"n": 0}

  def boom(_sb):
    calls["n"] += 1
    raise RuntimeError("Server disconnected")

  with pytest.raises(RuntimeError):
    db._with_retry(boom)
  assert calls["n"] == 3
