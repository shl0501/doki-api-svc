"""오퍼월(무료 충전소) 포스트백 지급(2026-11-06, 마이그레이션 183). 안내는 `docs/offerwall.md`.

회원이 오퍼월(핀크럭스·TNK·애드팝콘 같은 외부 광고 네트워크)에서 미션을 마치면 네트워크가 우리
서버에 포스트백을 보내고, 거래 하나에 한 번 무상 크레딧을 준다. 네트워크 사양은 아직 받지 않았다
— 그래서 코드는 특정 네트워크에 묶지 않고, 공급자마다 파라미터 이름·서명 방식을
`app_config.offerwall.providers`(JSON, 비공개)로 정한다. 기본은 `{}` 이고 모두 꺼져 있다.

**시크릿은 DB 에 두지 않는다.** `OFFERWALL_SECRET_<키 대문자>` 환경 설정에서 읽는다.

**서명(잠정).** `sign_fields` 에 적은 파라미터의 받은 값을 그 순서대로 이어 붙여

- `md5`·`sha256`: hash(값1 + 값2 + … + 시크릿)
- `hmac-sha256`: HMAC(시크릿, 값1 + 값2 + …)

의 16진 문자열을 `sign_param` 값과 대소문자 없이 상수 시간으로 비교한다. 네트워크마다 실제
공식(구분자·시크릿 위치·인코딩)이 다르므로 **가입해 사양을 받으면 `_signature` 를 그 사양에 맞춰
고친다.** 지금 공식은 자리만 잡은 것이다.

**회원 식별자는 회원 번호다.** 회원 모델에 추측할 수 없는 공개 식별자가 없다. 남이 회원 번호를
바꿔 넣어도 서명이 없으면 지급되지 않지만, 오퍼월 화면 주소에 번호가 실려 네트워크에 넘어간다.

**지급.** 출석·피드백 보상처럼 무상 크레딧(`transaction_type` `보너스`)이고 만료가 없다
(`bonus_expire_days=0`). 원장 `reference_type` `offerwall`, `reference_id` 는 `offerwall_reward.id`,
키는 `offerwall:{공급자}:{거래}`. 같은 거래의 두 번째 포스트백은 지급하지 않고 성공 본문을 돌려준다.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qsl, quote

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.errors import BadRequest, Forbidden, NotFound, Unavailable
from app.models.credit.offerwall_reward import OfferwallReward
from app.models.member.member import Member
from app.services.credit.ledger import _locked_user_credit, grant_credits
from app.services.payment.unprocessed_callback import is_permanent, record_unprocessed

logger = logging.getLogger(__name__)

TX_BONUS = "보너스"
REFERENCE_TYPE = "offerwall"
#: `unprocessed_callback.source`.
CALLBACK_SOURCE = "offerwall"
SIGN_ALGOS = frozenset({"md5", "sha256", "hmac-sha256"})
#: 공급자 키. 환경변수 이름(`OFFERWALL_SECRET_<대문자>`)과 경로에 그대로 쓰므로 좁게 받는다.
PROVIDER_KEY = re.compile(r"^[a-z0-9_]{1,32}$")
#: 원장 멱등 키 칸(100자)에 들어가야 한다.
TRANSACTION_ID_MAX = 64
#: 포스트백 본문 상한. 파라미터 몇 개다.
BODY_MAX_BYTES = 16 * 1024
#: 띄우는 주소에서 회원 식별자로 바꿔 넣을 자리.
USER_KEY_PLACEHOLDER = "{user_key}"

_FIELDS = frozenset(
    {
        "enabled",
        "title",
        "launch_url",
        "user_param",
        "txn_param",
        "reward_param",
        "sign_param",
        "sign_fields",
        "sign_algo",
        "allowed_ips",
        "max_reward",
        "ok_body",
        "dup_body",
        "test_member_ids",
        "secret_position",
        "test_user_prefix",
    }
)


class OfferwallProviderNotFound(NotFound):
    """모르는 공급자이거나 꺼져 있다. 404 `{code}`."""

    code = "OFFERWALL_PROVIDER_NOT_FOUND"
    detail_form = "object"


class OfferwallNotConfigured(Unavailable):
    """켜졌는데 서명 시크릿이 없다. 503 — 시크릿을 넣으면 재전송이 지급된다."""

    code = "OFFERWALL_NOT_CONFIGURED"
    detail_form = "object"


class OfferwallIpNotAllowed(Forbidden):
    """허용 IP 목록 밖에서 왔다. 403 `{code}`."""

    code = "OFFERWALL_IP_NOT_ALLOWED"
    detail_form = "object"


class OfferwallSignatureInvalid(Forbidden):
    """서명이 없거나 맞지 않는다. 403 `{code}`."""

    code = "OFFERWALL_SIGNATURE_INVALID"
    detail_form = "object"


class OfferwallBadPostback(BadRequest):
    """거래 식별자·보상 값이 없거나 형식이 틀리다. 400 `{code}`."""

    code = "OFFERWALL_BAD_POSTBACK"
    detail_form = "object"


class OfferwallUserUnknown(BadRequest):
    """회원 식별자에 맞는 회원이 없거나 게스트다. 400 `{code}`."""

    code = "OFFERWALL_USER_UNKNOWN"
    detail_form = "object"


class OfferwallRewardOutOfRange(BadRequest):
    """보상이 1 미만이거나 `max_reward` 를 넘는다. 400 `{code}`."""

    code = "OFFERWALL_REWARD_OUT_OF_RANGE"
    detail_form = "object"


@dataclass(frozen=True)
class OfferwallProvider:
    key: str
    enabled: bool
    title: str | None
    launch_url: str | None
    user_param: str
    txn_param: str
    reward_param: str
    sign_param: str
    sign_fields: tuple[str, ...]
    sign_algo: str
    allowed_ips: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]
    max_reward: int
    ok_body: str
    dup_body: str
    #: 비어 있지 않으면 이 회원들에게만 열린다(충전소 목록·지급 모두). dev 가 실서버라
    #: 공급자를 켜고 처음 확인하는 동안 실사용자에게 보이지 않게 하는 자리다. 비우면 전원에게 열린다.
    test_member_ids: frozenset[int] = frozenset()
    #: md5·sha256 에서 시크릿을 값들 앞(`prefix`)에 붙일지 뒤(`suffix`, 기본)에 붙일지.
    #: TNK 는 `md_chk = MD5(app_key + md_user_nm + seq_id)` 라 prefix 다.
    secret_position: str = "suffix"
    #: 네트워크 콘솔의 "지급 테스트"가 보내는 가짜 사용자 값의 앞부분(TNK 는 `TNK_TEST…`). 서명이 맞으면
    #: 성공 본문으로 답하고 아무에게도 지급하지 않는다 — 게시 전 리워드 테스트를 통과해야 해서다.
    test_user_prefix: str | None = None

    def opens_for(self, member_id: int) -> bool:
        return not self.test_member_ids or member_id in self.test_member_ids


@dataclass(frozen=True)
class PostbackResult:
    granted: int
    duplicate: bool
    body: str


def _text(item: dict, field: str, default: str | None = None) -> str | None:
    value = item.get(field, default)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    return value.strip()


def _provider(key: str, item: Any) -> OfferwallProvider:
    if not PROVIDER_KEY.match(key):
        raise ValueError(f"provider key must match [a-z0-9_]{{1,32}}: {key!r}")
    if not isinstance(item, dict):
        raise ValueError(f"{key} must be a JSON object")
    unknown = set(item) - _FIELDS
    if unknown:
        # 오타(`enable`)가 조용히 꺼짐·기본값이 되면 안 된다.
        raise ValueError(f"{key}: unknown fields {sorted(unknown)}")
    enabled = item.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError(f"{key}.enabled must be true or false")

    user_param = _text(item, "user_param", "user_id")
    txn_param = _text(item, "txn_param", "transaction_id")
    reward_param = _text(item, "reward_param", "reward")
    sign_param = _text(item, "sign_param", "sign")
    raw_fields = item.get("sign_fields", [user_param, txn_param, reward_param])
    if (
        not isinstance(raw_fields, list)
        or not raw_fields
        or not all(isinstance(f, str) and f.strip() for f in raw_fields)
    ):
        raise ValueError(f"{key}.sign_fields must be a non-empty array of parameter names")
    sign_algo = item.get("sign_algo")
    if sign_algo not in SIGN_ALGOS:
        # 서명 방식은 기본값을 두지 않는다 — 틀린 방식으로 조용히 받으면 안 된다.
        raise ValueError(f"{key}.sign_algo must be one of {sorted(SIGN_ALGOS)}")

    raw_ips = item.get("allowed_ips", [])
    if not isinstance(raw_ips, list):
        raise ValueError(f"{key}.allowed_ips must be an array")
    try:
        allowed_ips = tuple(ipaddress.ip_network(str(ip).strip(), strict=False) for ip in raw_ips)
    except ValueError as exc:
        raise ValueError(f"{key}.allowed_ips: {exc}") from exc

    max_reward = item.get("max_reward")
    if isinstance(max_reward, bool) or not isinstance(max_reward, int) or max_reward < 1:
        # 상한은 정책 값이라 코드 기본값을 두지 않는다(ADR-0026).
        raise ValueError(f"{key}.max_reward must be a positive integer")

    launch_url = _text(item, "launch_url")
    if launch_url is not None and not launch_url.startswith("https://"):
        raise ValueError(f"{key}.launch_url must start with https://")
    ok_body = item.get("ok_body", "OK")
    dup_body = item.get("dup_body", ok_body)
    if not isinstance(ok_body, str) or not isinstance(dup_body, str):
        raise ValueError(f"{key}.ok_body/dup_body must be strings")
    test_user_prefix = _text(item, "test_user_prefix")
    secret_position = item.get("secret_position", "suffix")
    if secret_position not in ("prefix", "suffix"):
        raise ValueError(f"{key}.secret_position must be prefix or suffix")
    raw_testers = item.get("test_member_ids", [])
    if not isinstance(raw_testers, list) or not all(
        isinstance(m, int) and not isinstance(m, bool) and m > 0 for m in raw_testers
    ):
        raise ValueError(f"{key}.test_member_ids must be an array of member ids")

    return OfferwallProvider(
        key=key,
        enabled=enabled,
        title=_text(item, "title"),
        launch_url=launch_url,
        user_param=user_param,
        txn_param=txn_param,
        reward_param=reward_param,
        sign_param=sign_param,
        sign_fields=tuple(f.strip() for f in raw_fields),
        sign_algo=sign_algo,
        allowed_ips=allowed_ips,
        max_reward=max_reward,
        ok_body=ok_body,
        dup_body=dup_body,
        test_member_ids=frozenset(raw_testers),
        secret_position=secret_position,
        test_user_prefix=test_user_prefix,
    )


def parse_providers(raw: str) -> dict[str, OfferwallProvider]:
    """`offerwall.providers` 값. `{}` 이면 공급자 없음(기본)."""
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("must be a JSON object")
    return {str(key): _provider(str(key), item) for key, item in value.items()}


def enabled_provider(
    providers: dict[str, OfferwallProvider], key: str
) -> OfferwallProvider:
    provider = providers.get(key)
    if provider is None or not provider.enabled:
        raise OfferwallProviderNotFound()
    return provider


def provider_secret(settings: Settings, key: str) -> str:
    """`OFFERWALL_SECRET_<키 대문자>`. Settings 에 선언한 셋 밖의 공급자는 환경변수를 직접 읽는다."""
    declared = getattr(settings, f"offerwall_secret_{key}", None)
    if isinstance(declared, str) and declared.strip():
        return declared.strip()
    return os.environ.get(f"OFFERWALL_SECRET_{key.upper()}", "").strip()


def check_ip(provider: OfferwallProvider, client_ip: str | None) -> None:
    """목록이 비면 IP 를 보지 않는다. 클라이언트 주소는 uvicorn 이 프록시 헤더에서 정한 값이다
    (`SERVER_FORWARDED_ALLOW_IPS` 가 믿는 프록시의 `X-Forwarded-For` 만 반영된다)."""
    if not provider.allowed_ips:
        return
    try:
        address = ipaddress.ip_address(client_ip or "")
    except ValueError:
        raise OfferwallIpNotAllowed() from None
    if not any(address in network for network in provider.allowed_ips):
        raise OfferwallIpNotAllowed()


def _signature(provider: OfferwallProvider, params: dict[str, str], secret: str) -> str:
    """잠정 공식 — 모듈 설명. 네트워크 사양을 받으면 여기를 그 사양으로 고친다."""
    message = "".join(params.get(field, "") for field in provider.sign_fields)
    if provider.sign_algo == "hmac-sha256":
        return hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    salted = secret + message if provider.secret_position == "prefix" else message + secret
    return hashlib.new(provider.sign_algo, salted.encode()).hexdigest()


def check_signature(provider: OfferwallProvider, params: dict[str, str], secret: str) -> None:
    received = params.get(provider.sign_param, "").strip().lower()
    if not received or any(field not in params for field in provider.sign_fields):
        raise OfferwallSignatureInvalid()
    expected = _signature(provider, params, secret)
    if not hmac.compare_digest(received.encode(), expected.encode()):
        raise OfferwallSignatureInvalid()


def _scalar(value: object) -> str:
    """JSON 본문의 값을 서명에 쓸 문자열로. 숫자는 `str`, 객체·배열은 JSON 그대로."""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def body_params(content_type: str, body: bytes) -> dict[str, str]:
    """POST 본문의 파라미터. 폼·JSON 만 읽고 그 밖의 형식은 빈 사전이다."""
    if not body:
        return {}
    if len(body) > BODY_MAX_BYTES:
        raise OfferwallBadPostback()
    kind = content_type.split(";")[0].strip().lower()
    if kind == "application/json":
        try:
            data = json.loads(body)
        except ValueError:
            raise OfferwallBadPostback() from None
        if not isinstance(data, dict):
            raise OfferwallBadPostback()
        return {str(k): _scalar(v) for k, v in data.items() if v is not None}
    if kind == "application/x-www-form-urlencoded":
        return dict(parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True))
    return {}


def launch_url_for(provider: OfferwallProvider, member_id: int) -> str | None:
    """오퍼월 화면 주소. 포스트백이 돌려줄 회원 식별자(회원 번호)를 넣는다."""
    if provider.launch_url is None or provider.title is None or not provider.opens_for(member_id):
        return None
    return provider.launch_url.replace(USER_KEY_PLACEHOLDER, quote(str(member_id), safe=""))


def _positive_int(raw: str | None) -> int | None:
    """"100"·"100.0" 은 100. 소수·글자·빈 값은 None."""
    try:
        value = Decimal((raw or "").strip())
    except InvalidOperation:
        return None
    if not value.is_finite() or value != value.to_integral_value():
        return None
    return int(value)


def _reward_credits(raw: str | None) -> int | None:
    """보상 포인트를 크레딧(정수)으로. 소수는 내리되 0 보다 크면 최소 1. 글자·빈 값·0 이하는 None.

    TNK 는 전환비율(3.5 처럼 소수 가능)을 곱한 포인트를 보낸다. 소수를 거절하면 TNK 가 24시간
    다시 보내다 포기하고 유저는 아무것도 못 받는다.
    """
    try:
        value = Decimal((raw or "").strip())
    except InvalidOperation:
        return None
    if not value.is_finite() or value <= 0:
        return None
    return max(1, int(value))


async def _duplicate(db: AsyncSession, provider: str, txn: str) -> OfferwallReward | None:
    return await db.scalar(
        select(OfferwallReward).where(
            OfferwallReward.provider == provider, OfferwallReward.transaction_id == txn
        )
    )


def transaction_of(provider: OfferwallProvider, params: dict[str, str]) -> str:
    txn = params.get(provider.txn_param, "").strip()
    if not txn or len(txn) > TRANSACTION_ID_MAX:
        raise OfferwallBadPostback()
    return txn


async def grant_postback(
    db: AsyncSession, provider: OfferwallProvider, params: dict[str, str]
) -> PostbackResult:
    """서명을 통과한 포스트백을 지급한다. 커밋은 부른 쪽이 한다.

    같은 거래가 이미 있으면 회원·보상이 달라도 지급하지 않고 `dup_body` 다.
    """
    txn = transaction_of(provider, params)
    user = params.get(provider.user_param, "")
    if provider.test_user_prefix and user.startswith(provider.test_user_prefix):
        # 콘솔의 지급 테스트(서명은 이미 확인됨). 기록도 지급도 하지 않는다.
        return PostbackResult(0, False, provider.ok_body)
    existing = await _duplicate(db, provider.key, txn)
    if existing is not None:
        return PostbackResult(0, True, provider.dup_body)

    member_id = _positive_int(params.get(provider.user_param))
    if member_id is None or member_id < 1:
        raise OfferwallUserUnknown()
    status = await db.scalar(select(Member.status).where(Member.id == member_id))
    if status is None or status == "guest" or not provider.opens_for(member_id):
        raise OfferwallUserUnknown()
    reward = _reward_credits(params.get(provider.reward_param))
    if reward is None or reward < 1 or reward > provider.max_reward:
        raise OfferwallRewardOutOfRange()

    # 같은 회원의 지급을 지갑 행 잠금으로 줄 세운다(출석과 같다).
    await _locked_user_credit(db, member_id)
    try:
        async with db.begin_nested():
            row = OfferwallReward(
                provider=provider.key,
                transaction_id=txn,
                member_id=member_id,
                credits=reward,
                payload=dict(params),
            )
            db.add(row)
            await db.flush()
            await grant_credits(
                db,
                member_id=member_id,
                paid=0,
                bonus=reward,
                transaction_type=TX_BONUS,
                # 만료 없음 — 출석·피드백 보상과 같다.
                bonus_expire_days=0,
                reason=f"무료 충전소 보상({provider.key})",
                reference_type=REFERENCE_TYPE,
                reference_id=row.id,
                idempotency_key=f"offerwall:{provider.key}:{txn}",
            )
    except IntegrityError:
        # 동시에 들어온 같은 거래가 먼저 지급됐다.
        if await _duplicate(db, provider.key, txn) is None:  # pragma: no cover
            raise
        return PostbackResult(0, True, provider.dup_body)
    logger.info(
        "offerwall reward granted provider=%s txn=%s member=%s credits=%s",
        provider.key,
        txn,
        member_id,
        reward,
    )
    return PostbackResult(reward, False, provider.ok_body)


async def accept_postback(
    db: AsyncSession, provider: OfferwallProvider, params: dict[str, str]
) -> PostbackResult:
    """지급하고 확정한다. 서명은 라우트 의존성이 이미 확인했다.

    다시 받아도 결과가 같은 실패(모르는 회원·보상 범위 밖·형식 오류)는 「처리 못 한 알림」 행으로
    남기고 **4xx 그대로** 돌려보낸다. ADR-0035 X10 의 다른 콜백(행 + 2xx)과 다르다 — 오퍼월은
    성공 응답을 「지급했다」로 읽어 회원에게 완료를 보여 주므로, 지급하지 않은 거래에 성공을
    돌려주면 안 된다. 그 밖의 실패(DB 오류 등)는 그대로 올려 5xx 로 재전송을 받는다.
    """
    try:
        result = await grant_postback(db, provider, params)
        await db.commit()
        return result
    except Exception as exc:
        if not is_permanent(exc):
            raise
        await db.rollback()
        txn = params.get(provider.txn_param, "").strip() or "unknown"
        logger.warning(
            "offerwall postback not processed provider=%s txn=%s code=%s",
            provider.key,
            txn,
            exc.code,
        )
        await record_unprocessed(
            db,
            source=CALLBACK_SOURCE,
            external_id=f"{provider.key}:{txn}",
            event_type=provider.key,
            error=exc,
            payload=json.dumps(params, ensure_ascii=False),
        )
        raise
