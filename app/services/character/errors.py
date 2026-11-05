"""캐릭터 도메인의 업무 예외."""

from __future__ import annotations

from app.errors import Forbidden, NotFound, Unprocessable


class CharacterNotFound(NotFound):
    """캐릭터가 없거나 이 사용자에게 보이지 않는다. 404, 옛 detail 은 문장."""

    code = "CHARACTER_NOT_FOUND"
    default_message = "캐릭터를 찾을 수 없습니다."


class GirlfriendRequired(Forbidden):
    """여자친구 단계 전에는 특별행동을 열지 않는다. 403 `{code}`."""

    code = "GIRLFRIEND_REQUIRED"
    detail_form = "object"


class ActionNotFound(NotFound):
    code = "ACTION_NOT_FOUND"
    default_message = "특별행동을 찾을 수 없습니다."


class CategoryNotFound(NotFound):
    """캐릭터 분류 칩이 없다. 404 `{code}`."""

    code = "CATEGORY_NOT_FOUND"
    detail_form = "object"


class CategoryLabelsRequired(Unprocessable):
    """새 분류 칩에 이름이 없다. 422 `{code, message}`."""

    code = "LABELS_REQUIRED"
    detail_form = "object"


class CategoryCharactersNotFound(Unprocessable):
    """분류 칩에 넣으려는 캐릭터 id 가 없다. 422 `{code, character_ids}`."""

    code = "CHARACTER_NOT_FOUND"
    detail_form = "object"

    def __init__(self, character_ids: list[int]) -> None:
        super().__init__(extra={"character_ids": character_ids})
