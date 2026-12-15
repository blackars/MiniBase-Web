"""MB-5: GET /api/agent/missing?mini_id= filtra la cola a una sola mini.

Sin red ni credenciales: se monkeypatchea services.db (is_configured,
client, user_id_from_token) con el FakeSB compartido. mini_id ajeno o
inexistente debe dar cola vacía, nunca minis de otro usuario.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_sb import FakeSB
from routers import agent
from services import db

TOKENS = {"tok-A": "user-A", "tok-B": "user-B"}
HA = {"Authorization": "Bearer tok-A"}
HB = {"Authorization": "Bearer tok-B"}


@pytest.fixture
def client(monkeypatch):
  fake = FakeSB({
    "collections": [
      {"id": "col-A", "user_id": "user-A"},
      {"id": "col-B", "user_id": "user-B"},
    ],
    "miniatures": [
      {"id": "a1", "collection_id": "col-A", "name": "Dragón Rojo", "slug": "dragon-rojo"},
      {"id": "a2", "collection_id": "col-A", "name": "Elfa Arquera", "slug": "elfa-arquera"},
      {"id": "b1", "collection_id": "col-B", "name": "Dragón Negro", "slug": "dragon-negro"},
    ],
    "missing_fields": [
      {"id": "m1", "miniature_id": "a1", "field_name": "material",
       "suggested_question": "¿De qué material es?", "status": "open"},
      {"id": "m2", "miniature_id": "a1", "field_name": "height_mm",
       "suggested_question": "¿Cuánto mide?", "status": "open"},
      {"id": "m3", "miniature_id": "a2", "field_name": "material",
       "suggested_question": "¿De qué material es?", "status": "open"},
      {"id": "m4", "miniature_id": "a1", "field_name": "story",
       "suggested_question": "¿Cuál es su historia?", "status": "done"},
      {"id": "m5", "miniature_id": "b1", "field_name": "material",
       "suggested_question": "¿De qué material es?", "status": "open"},
    ],
  })
  monkeypatch.setattr(db, "is_configured", lambda: True)
  monkeypatch.setattr(db, "client", lambda: fake)
  monkeypatch.setattr(db, "user_id_from_token", lambda tok: TOKENS[tok])
  app = FastAPI()
  app.include_router(agent.router, prefix="/api/agent")
  return TestClient(app)


def test_sin_mini_id_devuelve_toda_la_cola_propia(client):
  r = client.get("/api/agent/missing", headers=HA)
  assert r.status_code == 200
  body = r.json()
  assert body["total"] == 3  # m1, m2, m3 (m4 done y m5 de B fuera)
  assert {i["id"] for i in body["items"]} == {"m1", "m2", "m3"}


def test_mini_id_filtra_a_una_sola_mini(client):
  r = client.get("/api/agent/missing", params={"mini_id": "a1"}, headers=HA)
  assert r.status_code == 200
  body = r.json()
  assert body["total"] == 2
  assert {i["id"] for i in body["items"]} == {"m1", "m2"}
  assert all(i["miniature_id"] == "a1" for i in body["items"])
  assert all(i["miniature_name"] == "Dragón Rojo" for i in body["items"])


def test_mini_id_combinado_con_field(client):
  r = client.get("/api/agent/missing",
                 params={"mini_id": "a1", "field": "material"}, headers=HA)
  assert r.status_code == 200
  assert [i["id"] for i in r.json()["items"]] == ["m1"]


def test_mini_id_de_otro_usuario_sale_vacio(client):
  r = client.get("/api/agent/missing", params={"mini_id": "b1"}, headers=HA)
  assert r.status_code == 200
  assert r.json()["total"] == 0
  assert r.json()["items"] == []
  # Y al revés: B con mini_id de A tampoco ve nada.
  rb = client.get("/api/agent/missing", params={"mini_id": "a1"}, headers=HB)
  assert rb.json()["total"] == 0


def test_mini_id_inexistente_sale_vacio(client):
  r = client.get("/api/agent/missing", params={"mini_id": "nope"}, headers=HA)
  assert r.status_code == 200
  assert r.json()["items"] == []


def test_mini_id_sin_token_da_401(client):
  assert client.get("/api/agent/missing",
                    params={"mini_id": "a1"}).status_code == 401
