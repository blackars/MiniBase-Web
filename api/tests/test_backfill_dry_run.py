import pytest

from fake_sb import FakeSB
from services import embeddings as emb


def _fake() -> FakeSB:
  return FakeSB({
    "miniatures": [
      {"id": "m1", "collection_id": "c1", "name": "Ya embebida", "type": "mini",
       "aliases": [], "size_category": None,
       "embedding": [0.01] * 512, "embedding_model": "text-embedding-3-small",
       "embedding_source_hash": "abc", "embedding_updated_at": "2026-01-01T00:00:00+00:00"},
      {"id": "m2", "collection_id": "c1", "name": "Goblin", "type": "mini",
       "aliases": ["Gob"], "size_category": "small",
       "embedding": None, "embedding_model": None, "embedding_source_hash": None},
      {"id": "m3", "collection_id": "c1", "name": "Elfa", "type": "mini",
       "aliases": [], "size_category": "medium",
       "embedding": None, "embedding_model": None, "embedding_source_hash": None},
    ],
    "visual_metadata": [
      {"miniature_id": "m2", "bioform": "goblin", "material": "resina",
       "main_color": "verde"},
      {"miniature_id": "m3", "bioform": "elfo", "material": "metal",
       "main_color": "plata"},
    ],
    "lore": [
      {"miniature_id": "m2", "story": "Goblin de los pantanos", "character_origin": "sur"},
      {"miniature_id": "m3", "story": "Elfa arquera del bosque", "character_origin": "norte"},
    ],
    "rpg_profile": [],
    "miniature_tags": [{"miniature_id": "m2", "tag_id": "t1"}],
    "tags": [{"id": "t1", "name": "Fantasy"}],
    "agent_tasks": [],
  })


def test_backfill_dry_run_counts_without_writing(monkeypatch):
  # Provider "openai" sin clave: el dry-run ni siquiera debe llamarlo.
  monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
  monkeypatch.delenv("OPENAI_API_KEY", raising=False)
  monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
  sb = _fake()
  res = emb.backfill(dry_run=True, client=sb)
  assert res["processed"] == 0
  assert res["would_process"] == 2
  assert res["skipped"] == 1
  assert res["failed"] == 0
  rows = {r["id"]: r for r in sb.tables["miniatures"]}
  assert rows["m2"]["embedding"] is None and rows["m3"]["embedding"] is None


def test_backfill_hash_dev_then_rerun_skips_everything(monkeypatch):
  monkeypatch.setenv("EMBEDDING_PROVIDER", "hash-dev")
  monkeypatch.setenv("ENV", "development")
  monkeypatch.setenv("APP_ENV", "development")
  monkeypatch.setenv("ENVIRONMENT", "development")
  sb = _fake()
  res = emb.backfill(client=sb)
  assert (res["processed"], res["skipped"], res["failed"]) == (2, 1, 0)
  rows = {r["id"]: r for r in sb.tables["miniatures"]}
  assert len(rows["m2"]["embedding"]) == 512
  assert rows["m2"]["embedding_model"] == "hash-dev"
  assert rows["m2"]["embedding_source_hash"]
  # Segunda pasada sin cambios: 0 procesados (idempotente).
  res2 = emb.backfill(client=sb)
  assert (res2["processed"], res2["skipped"], res2["failed"]) == (0, 3, 0)
  status = emb.get_status(collection_id="c1", client=sb)
  assert status["with_embedding"] == 3 and status["without_embedding"] == 0
  assert status["models"] == {"text-embedding-3-small": 1, "hash-dev": 2}


def test_hash_dev_rows_reprocessed_when_real_provider_arrives(monkeypatch):
  monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
  monkeypatch.delenv("OPENAI_API_KEY", raising=False)
  monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
  sb = _fake()
  for r in sb.tables["miniatures"]:
    if r["id"] == "m2":
      r["embedding"] = [0.01] * 512
      r["embedding_model"] = "hash-dev"
      r["embedding_source_hash"] = "cualquiera"
  res = emb.backfill(dry_run=True, client=sb)  # only_missing=True por defecto
  assert res["would_process"] == 2  # m2 (hash-dev obsoleto) + m3 (sin emb); m1 vigente se salta
