import math

import pytest

from services.embeddings import EMBEDDING_DIM, embed_texts


@pytest.fixture(autouse=True)
def hash_dev_env(monkeypatch):
  monkeypatch.setenv("EMBEDDING_PROVIDER", "hash-dev")
  monkeypatch.setenv("ENV", "development")
  monkeypatch.setenv("APP_ENV", "development")
  monkeypatch.setenv("ENVIRONMENT", "development")
  monkeypatch.delenv("OPENAI_API_KEY", raising=False)
  monkeypatch.delenv("EMBEDDING_MODEL", raising=False)


def test_hash_dev_512_deterministic_normalized():
  a = embed_texts(["goblin verde de los pantanos"])[0]
  b = embed_texts(["goblin verde de los pantanos"])[0]
  assert len(a) == EMBEDDING_DIM == 512
  assert a == b
  assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, abs_tol=1e-9)


def test_hash_dev_distinct_texts_distinct_vectors():
  a = embed_texts(["goblin verde"])[0]
  b = embed_texts(["dragón rojo ancestral"])[0]
  assert a != b


def test_hash_dev_rejected_in_production(monkeypatch):
  monkeypatch.setenv("ENV", "production")
  with pytest.raises(RuntimeError, match="hash-dev"):
    embed_texts(["lo que sea"])


def test_embed_texts_empty_list():
  assert embed_texts([]) == []
