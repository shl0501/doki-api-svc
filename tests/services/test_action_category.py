from app.services.character.action_category import resolve_action_category


def test_db_value_and_aliases_win():
    assert resolve_action_category("touch", "hair_flip") == "touch"
    assert resolve_action_category("Sexy") == "allure"
    assert resolve_action_category("mature") == "private"


def test_new_category_ids_pass_through():
    # 운영자가 새 탭을 만들면 그대로 보낸다 — 탭 정의는 app_config 의 action.categories.
    assert resolve_action_category("season") == "season"


def test_empty_falls_back_to_clip_key_then_default():
    assert resolve_action_category(None, "cheek_poke") == "touch"
    assert resolve_action_category("", "hair_flip") == "allure"
    assert resolve_action_category(None, "wave_hello") == "aegyo"
