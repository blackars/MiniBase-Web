from services.embeddings import build_mini_text

MINI = {
  "name": "Zorg el Rojo", "aliases": ["el Quemado", "Zorg Cabeza de Hierro"],
  "type": "mini", "bioform": "orco-chaman-unico", "material": "resina-x",
  "main_color": "burdeos", "secondary_color": "azulado", "size_category": "large",
  "role": "jefe-de-guerra", "tags": ["Fantasy", "Warhammer"],
  "character_origin": "pantanos-del-sur", "story": "historia-unica-subre",
  "comment": "comentario-unico-zz",
}
ORDER = ["Zorg el Rojo", "el Quemado", "mini", "orco-chaman-unico", "resina-x",
         "burdeos", "azulado", "large", "jefe-de-guerra", "Fantasy",
         "pantanos-del-sur", "historia-unica-subre", "comentario-unico-zz"]


def test_text_includes_name_aliases_tags_story():
  text = build_mini_text(MINI)
  for fragment in ("Zorg el Rojo", "el Quemado", "Fantasy", "Warhammer",
                   "historia-unica-subre"):
    assert fragment in text


def test_text_stable_order():
  text = build_mini_text(MINI)
  assert build_mini_text(MINI) == text  # determinista
  positions = [text.index(fragment) for fragment in ORDER]
  assert positions == sorted(positions)


def test_text_normalizes_spaces_and_missing_fields():
  text = build_mini_text({"name": "  Zorg\n  el   Rojo ", "story": None, "tags": []})
  assert text == "Zorg el Rojo"
  assert "  " not in text
  assert build_mini_text({}) == ""


def test_text_truncates_to_about_6000():
  text = build_mini_text({"name": "X", "story": "y" * 9000})
  assert len(text) <= 6000
