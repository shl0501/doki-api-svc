"""유료 채팅 사진의 크레딧 해금.

예전에는 해금 기록만 남기고 크레딧을 빼지 않았다. 응답은 뺀 것처럼 `spent_credit` 을
돌려줬다.
"""

from sqlalchemy import select

from app.models import Character, FileStore, Media, Member
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier, PhotoStatus
from app.models.credit.credit_history import CreditHistory
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.services.auth import create_access_token
from app.services.credit import get_balance
from app.services.credit.ledger import grant_credits

MEMBER_ID = 501


def _auth(key: str | None = "photo-unlock-501") -> dict[str, str]:
    headers = {"Authorization": f"Bearer {create_access_token(MEMBER_ID)}"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


async def _seed(db, *, credits: int, paid: bool = True, cost: int | None = 30) -> tuple[int, int]:
    character = Character(name="한소민", handle="somin", chat_enabled=True, is_active=True)
    db.add_all([character, Member(id=MEMBER_ID, status="active")])
    await db.flush()
    photo_id = await _add_photo(db, character.id, "after_shower", paid=paid, cost=cost)
    if credits:
        await grant_credits(db, member_id=MEMBER_ID, paid=credits, bonus=0)
    await db.commit()
    return character.id, photo_id


async def _add_photo(db, character_id: int, key: str, *, paid: bool, cost: int | None) -> int:
    media = Media(media_type="image", status="ready")
    db.add(media)
    await db.flush()
    db.add(
        FileStore(
            media_id=media.id,
            variant_type="original",
            key=f"api-svc/characters/{character_id}/photo/{key}/original.png",
            size_byte=1,
        )
    )
    photo = CharacterPhoto(
        character_id=character_id,
        media_id=media.id,
        photo_key=key,
        scenario="home",
        title="샤워하고 나옴",
        access_tier=PhotoAccessTier.PAID if paid else PhotoAccessTier.DEFAULT,
        unlock_cost=cost,
        status=PhotoStatus.LIVE,
    )
    db.add(photo)
    await db.flush()
    return photo.id


def _url(character_id: int, photo_id: int) -> str:
    return f"/api/v1/characters/{character_id}/photos/{photo_id}/unlock"


async def test_unlock_spends_credits_and_links_the_ledger_entry(client, db):
    character_id, photo_id = await _seed(db, credits=100)

    response = await client.post(
        _url(character_id, photo_id), headers=_auth(), json={"expected_credit_price": 30}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["already_unlocked"] is False
    assert body["spent_credit"] == 30
    assert body["balance"] == 70
    assert body["url"].endswith("/after_shower/original.png")
    total, _, _ = await get_balance(db, MEMBER_ID)
    assert total == 70
    unlock = await db.scalar(select(MemberPhotoUnlock))
    history = await db.get(CreditHistory, unlock.credit_history_id)
    assert unlock.spent_credit == 30
    assert history.change_amount == -30
    assert history.reference_id == unlock.id


async def test_repeated_unlock_does_not_charge_again(client, db):
    character_id, photo_id = await _seed(db, credits=100)
    url = _url(character_id, photo_id)
    await client.post(url, headers=_auth(), json={"expected_credit_price": 30})

    # 같은 키로 다시 오든 다른 키로 오든 이미 푼 사진이다.
    for key in ("photo-unlock-501", "photo-unlock-other"):
        response = await client.post(
            url, headers=_auth(key), json={"expected_credit_price": 30}
        )
        assert response.status_code == 200, response.text
        assert response.json()["already_unlocked"] is True
        assert response.json()["spent_credit"] == 0

    total, _, _ = await get_balance(db, MEMBER_ID)
    assert total == 70
    assert len((await db.scalars(select(MemberPhotoUnlock))).all()) == 1


async def test_unlock_is_refused_without_enough_credits(client, db):
    character_id, photo_id = await _seed(db, credits=10)

    response = await client.post(
        _url(character_id, photo_id), headers=_auth(), json={"expected_credit_price": 30}
    )

    assert response.status_code == 402
    assert response.json()["detail"]["code"] == "INSUFFICIENT_CREDIT"
    assert response.json()["detail"]["available"] == 10
    assert await db.scalar(select(MemberPhotoUnlock)) is None
    total, _, _ = await get_balance(db, MEMBER_ID)
    assert total == 10


async def test_stale_price_is_refused_before_spending(client, db):
    character_id, photo_id = await _seed(db, credits=100)

    response = await client.post(
        _url(character_id, photo_id), headers=_auth(), json={"expected_credit_price": 20}
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "PRICE_CHANGED"
    assert response.json()["detail"]["credit_price"] == 30
    total, _, _ = await get_balance(db, MEMBER_ID)
    assert total == 100


async def test_paid_photo_without_a_price_is_not_given_away(client, db):
    character_id, photo_id = await _seed(db, credits=100, cost=None)

    response = await client.post(
        _url(character_id, photo_id), headers=_auth(), json={"expected_credit_price": 0}
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "PHOTO_PRICE_UNAVAILABLE"
    assert await db.scalar(select(MemberPhotoUnlock)) is None


async def test_same_key_cannot_pay_for_another_photo(client, db):
    character_id, photo_id = await _seed(db, credits=100)
    other_id = await _add_photo(db, character_id, "morning", paid=True, cost=30)
    await db.commit()
    await client.post(
        _url(character_id, photo_id), headers=_auth(), json={"expected_credit_price": 30}
    )

    response = await client.post(
        _url(character_id, other_id), headers=_auth(), json={"expected_credit_price": 30}
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    total, _, _ = await get_balance(db, MEMBER_ID)
    assert total == 70


async def test_free_photo_costs_nothing_and_leaves_no_record(client, db):
    character_id, photo_id = await _seed(db, credits=100, paid=False, cost=None)

    response = await client.post(
        _url(character_id, photo_id), headers=_auth(), json={"expected_credit_price": 0}
    )

    assert response.status_code == 200, response.text
    assert response.json()["spent_credit"] == 0
    assert await db.scalar(select(MemberPhotoUnlock)) is None
    total, _, _ = await get_balance(db, MEMBER_ID)
    assert total == 100


async def test_unlock_requires_an_idempotency_key(client, db):
    character_id, photo_id = await _seed(db, credits=100)

    response = await client.post(
        _url(character_id, photo_id), headers=_auth(None), json={"expected_credit_price": 30}
    )

    assert response.status_code == 422


async def test_photo_of_another_character_is_not_found(client, db):
    character_id, photo_id = await _seed(db, credits=100)
    other = Character(name="이서연", handle="seoyeon", chat_enabled=True, is_active=True)
    db.add(other)
    await db.commit()

    response = await client.post(
        _url(other.id, photo_id), headers=_auth(), json={"expected_credit_price": 30}
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "PHOTO_NOT_FOUND"
