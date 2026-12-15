import io

import pytest
from PIL import Image, ImageDraw

from fake_sb import FakeSB
from services.image_hash import compute_phash, find_duplicates, hamming_distance, phash_image


def _png(img: Image.Image) -> bytes:
  buf = io.BytesIO()
  img.save(buf, format="PNG")
  return buf.getvalue()


def _solid() -> bytes:
  return _png(Image.new("RGB", (64, 64), (200, 30, 30)))


def _pattern() -> bytes:
  img = Image.new("RGB", (64, 64), (255, 255, 255))
  d = ImageDraw.Draw(img)
  for x in range(0, 64, 16):
    for y in range(0, 64, 16):
      if (x + y) % 32 == 0:
        d.rectangle([x, y, x + 15, y + 15], fill=(0, 0, 0))
  d.ellipse([20, 20, 44, 44], fill=(0, 0, 255))
  return _png(img)


def test_phash_stable():
  a = compute_phash(_solid())
  assert a == compute_phash(_solid())
  assert len(a) == 16 and all(c in "0123456789abcdef" for c in a)
  assert hamming_distance(a, a) == 0


def test_phash_different_image_distance_positive():
  d = hamming_distance(compute_phash(_solid()), compute_phash(_pattern()))
  assert d > 0


def test_phash_image_rejects_unlisted_host(monkeypatch):
  monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "testcloud")
  monkeypatch.setenv("CLOUDINARY_ALLOWED_HOSTS", "")
  sb = FakeSB({"images": [{
    "id": "img-1", "miniature_id": "m-1", "view_type": "frontal",
    "secure_url": "https://evil.example.com/foto.png",
    "mime_type": "image/png", "phash": None}]})
  with pytest.raises(ValueError, match="no permitido"):
    phash_image("img-1", client=sb)
  assert sb.tables["images"][0]["phash"] is None  # nada escrito


def test_find_duplicates_pairs_close_hashes():
  a, b = compute_phash(_solid()), compute_phash(_pattern())
  sb = FakeSB({"images": [
    {"id": "i1", "miniature_id": "m1", "view_type": "frontal", "phash": a},
    {"id": "i2", "miniature_id": "m2", "view_type": "frontal", "phash": a},
    {"id": "i3", "miniature_id": "m3", "view_type": "frontal", "phash": b},
    {"id": "i4", "miniature_id": "m4", "view_type": "frontal", "phash": None},
  ]})
  pairs = find_duplicates(max_distance=8, limit=50, client=sb)
  assert len(pairs) == 1
  assert {pairs[0]["image_id_1"], pairs[0]["image_id_2"]} == {"i1", "i2"}
  assert pairs[0]["distance"] == 0
