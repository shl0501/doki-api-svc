from __future__ import annotations


class ContentAccessTier:
    """게시물이 그냥 보이는 것인지, 값을 치러야 보이는 것인지.

    - free: 지금까지처럼 그대로 보인다.
    - paid: 유료다. 목록·그리드에서 자물쇠(또는 값)를 달아 보여 준다.

    ``character_photo`` 의 :class:`PhotoAccessTier` 와 값이 같다("free"/"paid").
    같은 어휘를 쓰는 것은 의도한 것이다 — 나중에 쇼츠·갤러리에도 해금을 붙일 때
    사진 쪽 흐름(``member_photo_unlock``)을 그대로 본뜰 수 있어야 한다. 그렇다고
    사진 쪽 상수를 여기서 재사용하지는 않는다. 그쪽은 결제가 걸린 길이라, 이름을
    옮기는 것만으로도 건드릴 이유가 없는 코드를 건드리게 된다.
    """

    FREE = "free"
    PAID = "paid"

    ALL = frozenset({FREE, PAID})
    DEFAULT = FREE
