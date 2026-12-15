"""Bug: sin la migración 012 (tablas MB-4), el listado devolvía 0 piezas.

sb_list_minis pedía joins miniature_universes/miniature_factions; PostgREST
respondía PGRST200 y el router caía en silencio al DEMO_STORE vacío
(mode=demo-local, total=0): ni listaba, ni buscaba, ni filtraba.

Ahora: el listado sondea la relación y degrada sin los joins MB-4;
con Supabase configurado un fallo real ya no se disfraza de colección
vacía (500 explícito en el router).

Sin red: FakeSB + wrapper que simula el PGRST200 de PostgREST.
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_sb import FakeSB
from routers import minis as minis_mod
from services import db

TOKENS = {"tok-A": "user-A"}
HA = {"Authorization": "Bearer tok-A"}


class _NoMb4SB(FakeSB):
  """Como FakeSB, pero cualquier select con join MB-4 falla como PostgREST
  cuando la migración 012 no está aplicada (PGRST200/PGRST205)."""

  def table(self, name):
    q = super().table(name)
    _exec = q.execute

    def execute():
      if "miniature_universes(" in getattr(q, "_select", "") or \
          "miniature_factions(" in getattr(q, "_select", ""):
        raise Exception("{'message': \"Could not find a relationship between "
                        "'miniatures' and 'miniature_universes' in the schema "
                        "cache\", 'code': 'PGRST200'}")
      return _exec()

    q.execute = execute
    return q


@pytest.fixture()
def env(monkeypatch):
  fake = _NoMb4SB({
    "collections": [{"id": "col-A", "user_id": "user-A"}],
    "miniatures": [
      {"id": "a1", "collection_id": "col-A", "name": "Dragón Rojo",
       "slug": "dragon-rojo", "type": "mini"},
      {"id": "a2", "collection_id": "col-A", "name": "Bosque Élfico",
       "slug": "bosque-elfico", "type": "scenery"},
    ],
    "visual_metadata": [], "lore": [], "rpg_profile": [], "gameplay_usage": [],
    "tags": [], "miniature_tags": [],
    # Sin universes/factions/miniature_universes/miniature_factions: 012 ausente.
  })
  monkeypatch.setattr(db, "is_configured", lambda: True)
  monkeypatch.setattr(db, "client", lambda: fake)
  monkeypatch.setattr(db, "user_id_from_token", lambda tok: TOKENS[tok])
  monkeypatch.setattr(db, "_embed_best_effort", lambda mid: None, raising=False)
  app = FastAPI()
  app.include_router(minis_mod.router, prefix="/api/minis")
  return TestClient(app)


def test_lista_sin_mb4_devuelve_piezas(env):
  r = env.get("/api/minis", headers=HA)
  assert r.status_code == 200, r.text
  body = r.json()
  assert body["mode"] == "supabase"  # no cae al demo vacío
  assert body["total"] == 2
  assert {i["name"] for i in body["items"]} == {"Dragón Rojo", "Bosque Élfico"}
  # Sin joins MB-4, los campos degradan a vacío, no rompen la fila.
  assert all(i.get("universe") is None and i.get("factions") == []
             for i in body["items"])


def test_busqueda_y_filtro_sin_mb4(env):
  r = env.get("/api/minis", headers=HA, params={"q": "drag"})
  # ilike de Postgres casa por substring sin tilde-normalizar en el fake;
  # al menos la ruta no debe dar 500 ni vacío silencioso por el fallback.
  assert r.status_code == 200, r.text
  r2 = env.get("/api/minis", headers=HA, params={"type": "scenery"})
  assert r2.status_code == 200, r2.text
  assert [i["name"] for i in r2.json()["items"]] == ["Bosque Élfico"]


def test_filtro_universo_sin_mb4_no_rompe(env):
  r = env.get("/api/minis", headers=HA, params={"universe_id": "cualquiera"})
  assert r.status_code == 200, r.text
  assert r.json()["items"] == []
