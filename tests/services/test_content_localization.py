import importlib.util
import json
import re
from pathlib import Path

from app.services.content_localization import localized_caption


def test_every_shipped_caption_has_copy_in_each_supported_foreign_locale():
    seed = json.loads((Path(__file__).resolve().parents[2] / "data/seed/content.json").read_text())
    captions = set()
    for table in ("shorts", "gallery"):
        data = seed["tables"][table]
        index = data["columns"].index("caption")
        captions.update(row[index] for row in data["rows"] if row[index])
    captions.add("계획에 없던 산책")  # load_content_media.py deploy job

    for caption in captions:
        for locale in ("en", "ja", "hi", "es"):
            translated = localized_caption(caption, locale)
            assert translated and not re.search(r"[가-힣]", translated), (caption, locale)


def test_migrated_captions_have_copy_in_each_foreign_locale():
    path = Path(__file__).resolve().parents[2] / "alembic/versions/166_shorts_post_captions.py"
    spec = importlib.util.spec_from_file_location("captions_166", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert len(module.CAPTIONS) == 30
    for _character_id, _media_id, _old, caption in module.CAPTIONS:
        for locale in ("en", "ja", "hi", "es"):
            translated = localized_caption(caption, locale)
            assert translated and not re.search(r"[가-힣]", translated), (caption, locale)


def test_untranslated_caption_is_hidden_outside_korean():
    assert localized_caption("새로 작성된 한국어", "ko") == "새로 작성된 한국어"
    assert localized_caption("새로 작성된 한국어", "hi") is None
