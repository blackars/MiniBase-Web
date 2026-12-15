"""MB-3: estado de mesa persistente y por coleccion (migracion 013).

Sin red: FakeSB + el router real con db monkeypatcheado. Cubre auth 401,
aislamiento A/B (403 con collection_id ajeno), concurrencia optimista 409,
validacion 422, payload legacy de TTRPG-Assistant, GET tras PUT y
persistencia ante "reinicio" (nuevo cliente contra el mismo fake store).
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_sb import FakeSB
from routers import table as table_mod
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
    "table_state": [],
  })


def _app(fake):
  app = FastAPI()
  app.include_router(table_mod.router, prefix="/api/table")
  return TestClient(app)


@pytest.fixture()
def env(monkeypatch):
  fake = _fake()
  monkeypatch.setattr(db, "is_configured", lambda: True)
  monkeypatch.setattr(db, "client", lambda: fake)
  monkeypatch.setattr(db, "user_id_from_token", lambda tok: TOKENS[tok])
  monkeypatch.delenv("TABLE_PUBLIC_READ", raising=False)
  return _app(fake), fake


def _state(**kw):
  base = {"phase": "movement", "grid_visible": True,
          "tokens": [{"id": "t1", "label": "Heroe", "x": 3, "y": 4}]}
  base.update(kw)
  return base


def test_escritura_sin_token_401_y_token_invalido_401(env):
  client, fake = env
  assert client.put("/api/table/state", json=_state()).status_code == 401
  assert client.patch("/api/table/state", json={"phase": "combat"}).status_code == 401
  assert client.post("/api/table/state", json={"phase": "narrativa"}).status_code == 401
  assert client.post("/api/table/reset").status_code == 401
  assert client.post("/api/table/tokens", json={"label": "X"}).status_code == 401
  assert client.delete(
    "/api/table/tokens/t1", headers={"Authorization": "Bearer no-existe"}
  ).status_code == 401
  # La lectura tambien exige token por defecto (sin TABLE_PUBLIC_READ).
  assert client.get("/api/table/state").status_code == 401
  assert fake.tables["table_state"] == []


def test_get_despues_de_put_devuelve_lo_persistido(env):
  client, fake = env
  r = client.put("/api/table/state", headers=HA, json=_state(
    scene_id="scn-1", lighting={"ambient": 0.5}))
  assert r.status_code == 200, r.text
  body = r.json()
  assert body["collection_id"] == "col-A"
  assert body["phase"] == "movement" and body["grid_visible"] is True
  assert body["tokens"][0]["label"] == "Heroe"
  assert body["scene_id"] == "scn-1" and body["lighting"] == {"ambient": 0.5}
  assert body["version"] == 1 and body["updated_by"] == "user-A"
  # Persistido de verdad en la (fake) tabla, 1 fila por coleccion.
  assert len(fake.tables["table_state"]) == 1
  assert fake.tables["table_state"][0]["collection_id"] == "col-A"

  got = client.get("/api/table/state", headers=HA)
  assert got.status_code == 200 and got.json() == body

  # PATCH parcial: solo cambia phase; tokens/grid se conservan.
  rp = client.patch("/api/table/state", headers=HA, json={"phase": "combat"})
  assert rp.status_code == 200, rp.text
  assert rp.json()["phase"] == "combat"
  assert rp.json()["tokens"] == body["tokens"]
  assert rp.json()["version"] == 2


def test_dos_colecciones_no_comparten_estado(env):
  client, _fake = env
  assert client.put("/api/table/state", headers=HA,
                    json=_state(phase="combat")).status_code == 200
  # B no ve el estado de A: arranca en el default de SU coleccion.
  b = client.get("/api/table/state", headers=HB)
  assert b.status_code == 200
  assert b.json()["collection_id"] == "col-B"
  assert b.json()["phase"] == "story" and b.json()["tokens"] == []
  # collection_id explicito que no coincide con el token -> 403 (lectura y escritura).
  assert client.get("/api/table/state", headers=HA,
                    params={"collection_id": "col-B"}).status_code == 403
  assert client.put("/api/table/state", headers=HA,
                    params={"collection_id": "col-B"},
                    json=_state()).status_code == 403
  # Con el propio si se acepta.
  assert client.get("/api/table/state", headers=HA,
                    params={"collection_id": "col-A"}).status_code == 200


def test_version_conflict_409(env):
  client, _fake = env
  r1 = client.put("/api/table/state", headers=HA, json=_state(version=1))
  assert r1.status_code == 200 and r1.json()["version"] == 1
  # La version guardada tras el insert es 1: reenviarla coincide y sube a 2...
  r2 = client.put("/api/table/state", headers=HA, json=_state(version=1))
  assert r2.status_code == 200 and r2.json()["version"] == 2
  # ...pero repetirla ya no coincide -> 409 con current_version.
  r2b = client.put("/api/table/state", headers=HA, json=_state(version=1))
  assert r2b.status_code == 409, r2b.text
  assert r2b.json()["detail"]["current_version"] == 2
  # Sin version: ultima escritura gana e incrementa.
  r3 = client.put("/api/table/state", headers=HA, json=_state(phase="ended"))
  assert r3.status_code == 200 and r3.json()["version"] == 3
  # PATCH con version correcta OK; con version vieja 409.
  assert client.patch("/api/table/state", headers=HA,
                      json={"phase": "story", "version": 3}).status_code == 200
  r5 = client.patch("/api/table/state", headers=HA,
                    json={"phase": "combat", "version": 3})
  assert r5.status_code == 409
  assert r5.json()["detail"]["current_version"] == 4


def test_token_invalido_422(env):
  client, _fake = env
  casos = [
    _state(tokens=[{"id": "t1", "label": "X", "x": 999, "y": 0}]),          # x fuera de rango
    _state(tokens=[{"id": "t1", "label": "X", "x": 0, "y": -1}]),           # y fuera de rango
    _state(tokens=[{"id": "t1", "label": "X" * 81, "x": 0, "y": 0}]),       # label > 80
    _state(tokens=[{"id": "t1", "label": "X", "color": "rojo"}]),           # color no hex
    _state(tokens=[{"id": "t1", "label": "A"}, {"id": "t1", "label": "B"}]),  # ids duplicados
    _state(tokens=[{"id": f"t{i}", "label": "X"} for i in range(201)]),     # > 200 tokens
    _state(phase="inventada"),                                              # phase invalida
  ]
  for payload in casos:
    assert client.put("/api/table/state", headers=HA,
                      json=payload).status_code == 422, payload
  # extra="forbid" en el modelo nuevo.
  assert client.put("/api/table/state", headers=HA,
                    json={**_state(), "sorpresa": 1}).status_code == 422
  # Y el endpoint de tokens sueltos tambien valida.
  assert client.post("/api/table/tokens", headers=HA,
                     json={"label": "X", "color": "azul"}).status_code == 422
  assert client.post("/api/table/tokens", headers=HA,
                     json={"label": "X", "x": 500}).status_code == 422


def test_payload_legacy_ttrpg_se_normaliza(env):
  client, fake = env
  r = client.post("/api/table/state", headers=HA, json={
    "phase": "narrativa",
    "grid_visible": False,
    "tokens": [
      {"nombre": "Dragon", "emoji": "D", "x": 5, "y": 7},
      {"id": "fixed-1", "nombre": "Heroina", "emoji": "*", "x": 1, "y": 2},
    ],
    "escena": "Bosque Encantado",
  })
  assert r.status_code == 200, r.text
  body = r.json()
  assert body["phase"] == "story"  # canonica, nunca 'narrativa'
  assert body["scene_id"] == "Bosque Encantado"
  t0, t1 = body["tokens"]
  assert t0["label"] == "Dragon" and t0["emoji"] == "D"  # nombre -> label
  assert t0["id"]  # id generado si faltaba
  assert t1["id"] == "fixed-1" and t1["label"] == "Heroina"
  # Persistido normalizado en la tabla.
  row = fake.tables["table_state"][0]
  assert row["phase"] == "story"
  assert row["tokens"][0]["label"] == "Dragon"
  # Sin grid_visible, el legacy deriva de phase (comportamiento original).
  r2 = client.post("/api/table/state", headers=HA, json={"phase": "movement"})
  assert r2.json()["grid_visible"] is True
  assert len(r2.json()["tokens"]) == 2  # PATCH-like: conserva tokens


def test_operaciones_tokens_y_reset(env):
  client, _fake = env
  assert client.put("/api/table/state", headers=HA, json=_state()).status_code == 200
  r = client.post("/api/table/tokens", headers=HA,
                  json={"nombre": "Goblin", "emoji": "G", "x": 8, "y": 9})
  assert r.status_code == 200, r.text
  tok = r.json()["tokens"][-1]
  assert tok["label"] == "Goblin" and tok["id"]
  # Duplicado explicito -> 409.
  assert client.post("/api/table/tokens", headers=HA,
                     json={"id": tok["id"], "label": "Otro"}).status_code == 409
  # PATCH legacy (nombre) + validacion.
  rp = client.patch(f"/api/table/tokens/{tok['id']}", headers=HA,
                    json={"nombre": "Goblin Jefe", "x": 10})
  assert rp.json()["tokens"][-1]["label"] == "Goblin Jefe"
  assert rp.json()["tokens"][-1]["x"] == 10
  assert client.patch("/api/table/tokens/nope", headers=HA,
                      json={"x": 1}).status_code == 404
  assert client.patch(f"/api/table/tokens/{tok['id']}", headers=HA,
                      json={"x": 999}).status_code == 422
  # DELETE y reset.
  rd = client.delete(f"/api/table/tokens/{tok['id']}", headers=HA)
  assert rd.status_code == 200 and len(rd.json()["tokens"]) == 1
  assert client.delete(f"/api/table/tokens/{tok['id']}",
                       headers=HA).status_code == 404
  rr = client.post("/api/table/reset", headers=HA)
  assert rr.json()["phase"] == "story" and rr.json()["tokens"] == []
  assert rr.json()["grid_visible"] is False


def test_persistencia_tras_reinicio_simulado(env):
  client, fake = env
  assert client.put("/api/table/state", headers=HA, json=_state(
    scene_id="scn-9", lighting={"torch": True})).status_code == 200
  # "Reinicio": app y cliente nuevos contra EL MISMO store fake.
  client2 = _app(fake)
  got = client2.get("/api/table/state", headers=HA)
  assert got.status_code == 200, got.text
  assert got.json()["scene_id"] == "scn-9"
  assert got.json()["lighting"] == {"torch": True}
  assert got.json()["tokens"][0]["label"] == "Heroe"
  assert got.json()["version"] == 1


def test_lectura_publica_solo_con_collection_id(env, monkeypatch):
  client, _fake = env
  assert client.put("/api/table/state", headers=HA, json=_state()).status_code == 200
  monkeypatch.setenv("TABLE_PUBLIC_READ", "1")
  # Sin token y sin collection_id: 401 (nunca fallback a la primera coleccion).
  assert client.get("/api/table/state").status_code == 401
  # Sin token + collection_id explicito: lectura publica OK.
  r = client.get("/api/table/state", params={"collection_id": "col-A"})
  assert r.status_code == 200 and r.json()["phase"] == "movement"
  # Escritura sin token sigue 401 aun con lectura publica.
  assert client.put("/api/table/state", params={"collection_id": "col-A"},
                    json=_state()).status_code == 401
  # Token de otro usuario pidiendo col-A explicito: 403 (manda el token).
  assert client.get("/api/table/state", headers=HB,
                    params={"collection_id": "col-A"}).status_code == 403


def test_fallback_memoria_keyed_por_coleccion(monkeypatch):
  table_mod._MEMORY.clear()
  monkeypatch.setattr(db, "is_configured", lambda: False)
  app = FastAPI()
  app.include_router(table_mod.router, prefix="/api/table")
  client = TestClient(app)
  r = client.put("/api/table/state", params={"collection_id": "mem-A"},
                 json=_state(phase="combat"))
  assert r.status_code == 200, r.text
  assert client.get("/api/table/state",
                    params={"collection_id": "mem-A"}).json()["phase"] == "combat"
  # Otra clave, otro estado: nada de _STATE global compartido.
  assert client.get("/api/table/state",
                    params={"collection_id": "mem-B"}).json()["phase"] == "story"
  table_mod._MEMORY.clear()
