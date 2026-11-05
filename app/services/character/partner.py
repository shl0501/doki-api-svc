"""캐릭터가 회원에게 어떤 연인이 되는지(`partner`).

앱은 이 값 하나로 "여자친구 만들기"/"남자친구 만들기" 같은 관계 문구를 고른다.
`gender` 는 사람이 적은 자유 문자열("여성"·"남성"·"male" …)이라 앱마다 해석이 갈리면
안 되므로 서버가 한 번 정규화해 안정된 enum 으로 준다.
"""

from typing import Literal

Partner = Literal["girlfriend", "boyfriend"]

#: 남자로 읽는 `gender` 값. 대소문자·앞뒤 공백은 무시한다.
_MALE_GENDERS = frozenset({"남성", "남자", "male", "m", "man"})


def partner_for_gender(gender: str | None) -> Partner:
    """남자 캐릭터면 `boyfriend`, 그 밖(여자·미기재·모르는 값)은 `girlfriend`.

    기본값이 `girlfriend` 인 까닭: 지금까지의 캐릭터는 전부 여자 캐릭터로 다뤄졌다.
    값이 비거나 낯설어도 기존 화면이 그대로 보이게 한다.
    """
    if gender is None:
        return "girlfriend"
    return "boyfriend" if gender.strip().casefold() in _MALE_GENDERS else "girlfriend"
