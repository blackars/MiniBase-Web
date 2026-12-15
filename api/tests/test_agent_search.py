"""MB-1: GET /api/agent/search real (híbrido texto+vector) con FakeSB.

Sin red ni credenciales: se monkeypatchea services.db (is_configured, client,
user_id_from_token) y services.embeddings.embed_texts. El resto del camino
(get_user_collection, candidatos de texto/vector, sb_get_minis_by_ids) es el
código real contra el fake, que implementa eq/in_/or_/ilike, joins embebidos
y la RPC match_miniatures con similitud coseno.
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fake_sb import FakeSB
from routers import agent, minis as minis_mod
from services import db
import services.embeddings as embeddings_mod

TOKENS = {"tok-A": "user-A", "tok-B": "user-B"}
HA = {"Authorization": "Bearer tok-A"}
HB = {"Authorization": "Bearer tok-B"}


def _vec(idx):
  v = [0.0] * 512
  v[idx] = 1.0
  return v


def _fake_sb(with_embeddings=True):
  emb = (lambda i: _vec(i)) if with_embeddings else (lambda i: None)
  return FakeSB({
    "collections": [
      {"id": "col-A", "user_id": "user-A"},
      {"id": "col-B", "user_id": "user-B"},
    ],
    "miniatures": [
      {"id": "a1", "collection_id": "col-A", "name": "Dragón Rojo", "slug": "dragon-rojo",
       "type": "mini", "size_category": "large", "paint_status": "terminada",
       "grid_cells": 4, "aliases": ["El Quemado"], "completeness_score": 82,
       "embedding": emb(0), "created_at": "2026-01-03T00:00:00+00:00"},
      {"id": "a2", "collection_id": "col-A", "name": "Elfa Arquera", "slug": "elfa-arquera",
       "type": "mini", "size_category": "medium", "paint_status": "base",
       "grid_cells": 1, "aliases": ["Arquera del Bosque"], "completeness_score": 64,
       "embedding": emb(1), "created_at": "2026-01-02T00:00:00+00:00"},
      {"id": "a3", "collection_id": "col-A", "name": "Bosque Élfico", "slug": "bosque-elfico",
       "type": "scenery", "size_category": "large", "paint_status": "sin_pintar",
       "grid_cells": 6, "aliases": [], "completeness_score": 50,
       "embedding": emb(2), "created_at": "2026-01-04T00:00:00+00:00"},
      {"id": "a4", "collection_id": "col-A", "name": "Goblin del Pantano", "slug": "goblin-del-pantano",
       "type": "mini", "size_category": "small", "paint_status": "sin_pintar",
       "grid_cells": 1, "aliases": ["Snik"], "completeness_score": 40,
       "embedding": None, "created_at": "2026-01-01T00:00:00+00:00"},
      {"id": "b1", "collection_id": "col-B", "name": "Dragón Negro", "slug": "dragon-negro",
       "type": "mini", "size_category": "large", "paint_status": "terminada",
       "grid_cells": 4, "aliases": [], "completeness_score": 90,
       "embedding": emb(0), "created_at": "2026-01-05T00:00:00+00:00"},
    ],
    "lore": [
      {"miniature_id": "a1", "story": "Guardián del paso norte. Duerme sobre oro en los pantanos del sur.",
       "character_origin": "pantanos del sur"},
      {"miniature_id": "a2", "story": "Arquera del bosque élfico, defensora de los árboles.",
       "character_origin": "bosque élfico"},
      {"miniature_id": "a3", "story": "Escenografía modular de bosque élfico en tres piezas.",
       "character_origin": "mesa de juego"},
      {"miniature_id": "a4", "story": "Habita los pantanos del sur y roba herramientas.",
       "character_origin": "pantanos del sur"},
      {"miniature_id": "b1", "story": "Dragón negro de los pantanos del sur.",
       "character_origin": "pantanos del sur"},
    ],
    "visual_metadata": [
      {"miniature_id": "a1", "material": "resina", "main_color": "rojo"},
    ],
    "rpg_profile": [
      {"miniature_id": "a1", "system": "D&D", "faction": "Reinos del Norte", "role": "guardián"},
      {"miniature_id": "a2", "system": "D&D", "faction": "Elfos del Bosque", "role": "exploradora"},
      {"miniature_id": "a3", "system": "D&D", "faction": "Elfos del Bosque", "role": None},
      {"miniature_id": "a4", "system": "Warhammer", "faction": "Pieles Verdes", "role": "saqueador"},
      {"miniature_id": "b1", "system": "D&D", "faction": "Reinos del Norte", "role": "guardián"},
    ],
    "tags": [
      {"id": "t-fantasy", "name": "Fantasy"},
      {"id": "t-dd", "name": "D&D"},
      {"id": "t-esc", "name": "Escenografía"},
    ],
    "miniature_tags": [
      {"miniature_id": "a1", "tag_id": "t-fantasy"},
      {"miniature_id": "a1", "tag_id": "t-dd"},
      {"miniature_id": "a2", "tag_id": "t-fantasy"},
      {"miniature_id": "a3", "tag_id": "t-fantasy"},
      {"miniature_id": "a3", "tag_id": "t-esc"},
      {"miniature_id": "b1", "tag_id": "t-fantasy"},
    ],
    "gameplay_usage": [
      {"miniature_id": "a1", "play_count": 3, "is_favorite": False},
      {"miniature_id": "a2", "play_count": 5, "is_favorite": True},
      {"miniature_id": "a3", "play_count": 0, "is_favorite": False},
      {"miniature_id": "a4", "play_count": 1, "is_favorite": True},
      {"miniature_id": "b1", "play_count": 9, "is_favorite": True},
    ],
    "images": [
      {"miniature_id": "a1", "view_type": "frontal", "secure_url": "https://img/dragon.jpg"},
    ],
  })


def _fake_embed(texts):
  t = " ".join(texts).lower()
  if "drag" in t:
    return [_vec(0)]
  if "elfa" in t or "arquera" in t:
    return [_vec(1)]
  return [_vec(511)]


def _client(monkeypatch, with_embeddings=True, configured=True):
  fake = _fake_sb(with_embeddings=with_embeddings)
  monkeypatch.setattr(db, "is_configured", lambda: configured)
  monkeypatch.setattr(db, "client", lambda: fake)
  monkeypatch.setattr(db, "user_id_from_token", lambda tok: TOKENS[tok])
  monkeypatch.setattr(embeddings_mod, "embed_texts", _fake_embed)
  app = FastAPI()
  app.include_router(agent.router, prefix="/api/agent")
  return TestClient(app)


def _ids(resp):
  return [i["mini_id"] for i in resp.json()["items"]]


@pytest.fixture
def client(monkeypatch):
  return _client(monkeypatch)


def test_401_sin_token_con_supabase_configurado(client):
  assert client.get("/api/agent/search", params={"query": "dragón"}).status_code == 401


def test_401_token_invalido(client):
  r = client.get("/api/agent/search", params={"query": "dragón"},
                 headers={"Authorization": "Bearer basura"})
  assert r.status_code == 401


def test_aislamiento_a_nunca_devuelve_minis_de_b(client):
  r = client.get("/api/agent/search", params={"query": "dragón"}, headers=HA)
  assert r.status_code == 200
  assert _ids(r) == ["a1"]
  # collection_id del query string NO es fuente de verdad: se ignora.
  r2 = client.get("/api/agent/search",
                  params={"query": "dragón", "collection_id": "col-B"}, headers=HA)
  assert _ids(r2) == ["a1"]
  # Y al revés: B solo ve lo suyo.
  rb = client.get("/api/agent/search", params={"query": "dragón"}, headers=HB)
  assert _ids(rb) == ["b1"]


def test_busqueda_por_nombre_sin_tildes_y_contrato(client):
  r = client.get("/api/agent/search", params={"query": "dragon"}, headers=HA)
  assert r.status_code == 200
  body = r.json()
  assert body["query"] == "dragon"
  assert body["mode"] == "hybrid"
  assert body["degraded"] is False
  assert body["total"] == 1
  assert isinstance(body["took_ms"], (int, float))
  item = body["items"][0]
  assert item["mini_id"] == "a1"
  assert item["name"] == "Dragón Rojo"
  assert item["type"] == "mini"
  assert item["tags"] == ["Fantasy", "D&D"] or set(item["tags"]) == {"Fantasy", "D&D"}
  assert item["cover_url"] == "https://img/dragon.jpg"
  assert item["match"] == "hybrid"  # texto + vector
  assert item["score"] > 0
  assert item["completeness_score"] == 82
  assert "pantanos" in item["snippet"] or "Dragón" in item["snippet"]
  assert "embedding" not in item  # nunca vectores crudos al cliente


def test_busqueda_por_lore_story(client):
  r = client.get("/api/agent/search", params={"query": "Guardián del paso"}, headers=HA)
  assert r.status_code == 200
  assert "a1" in _ids(r)
  assert "Guardián" in r.json()["items"][0]["snippet"] \
      or "paso" in r.json()["items"][0]["snippet"]


def test_degradado_si_proveedor_de_embeddings_falla(monkeypatch):
  c = _client(monkeypatch)

  def boom(texts):
    raise RuntimeError("sin proveedor")
  monkeypatch.setattr(embeddings_mod, "embed_texts", boom)
  r = c.get("/api/agent/search", params={"query": "pantanos del sur"}, headers=HA)
  assert r.status_code == 200
  body = r.json()
  assert body["degraded"] is True
  assert body["mode"] == "text"
  assert set(_ids(r)) == {"a1", "a4"}  # lore.story de ambas en col-A
  assert all(i["match"] == "text" for i in body["items"])


def test_degradado_sin_embeddings_en_la_coleccion(monkeypatch):
  c = _client(monkeypatch, with_embeddings=False)
  r = c.get("/api/agent/search", params={"query": "dragón"}, headers=HA)
  assert r.status_code == 200
  body = r.json()
  assert body["degraded"] is True
  assert body["mode"] == "text"
  assert _ids(r) == ["a1"]


def test_filtros(client):
  def q(**params):
    r = client.get("/api/agent/search", params=params, headers=HA)
    assert r.status_code == 200, r.text
    return set(_ids(r))

  assert q(query="bosque", type="scenery") == {"a3"}
  assert q(query="", tags="Fantasy") == {"a1", "a2", "a3"}
  assert q(query="", size_category="large") == {"a1", "a3"}
  assert q(query="", paint_status="sin_pintar") == {"a3", "a4"}
  assert q(query="", grid_cells=1) == {"a2", "a4"}
  assert q(query="", universe_id="D&D") == {"a1", "a2", "a3"}  # -> rpg_profile.system
  assert q(query="", faction_id="Elfos del Bosque") == {"a2", "a3"}  # -> rpg_profile.faction


def test_query_vacia_favoritas_y_recientes(client):
  r = client.get("/api/agent/search", params={"query": ""}, headers=HA)
  assert r.status_code == 200
  body = r.json()
  assert body["total"] == 4
  ids = _ids(r)
  assert ids[:2] == ["a2", "a4"]  # favoritas primero (a2 más reciente que a4)
  assert set(ids) == {"a1", "a2", "a3", "a4"}
  assert "b1" not in ids


def test_limit_y_offset(client):
  r = client.get("/api/agent/search",
                 params={"query": "", "limit": 2, "offset": 2}, headers=HA)
  assert r.status_code == 200
  body = r.json()
  assert body["total"] == 4
  assert len(body["items"]) == 2
  # limit se acota a 50
  r2 = client.get("/api/agent/search",
                  params={"query": "", "limit": 500}, headers=HA)
  assert len(r2.json()["items"]) == 4


def test_modo_demo_local_sin_supabase_configurado(monkeypatch):
  c = _client(monkeypatch, configured=False)
  monkeypatch.setattr(minis_mod, "DEMO_STORE", {})
  r = c.get("/api/agent/search", params={"query": "dragón"})  # sin token: ok en demo
  assert r.status_code == 200
  body = r.json()
  assert body["mode"] == "demo-local"
  assert body["degraded"] is True
  assert body["total"] >= 1
  assert body["items"][0]["name"] == "Dragón Rojo"
  assert set(body["items"][0]) >= {"mini_id", "name", "type", "tags", "snippet",
                                   "cover_url", "score", "match", "completeness_score"}
