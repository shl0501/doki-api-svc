from app.config import get_settings
from fastapi import APIRouter

from app.api.routes import (
    admin_content,
    auth_review,
    admin_payments,
    admin_voices,
    auth,
    conversations,
    consent,
    conversation_stream,
    conversation_voice,
    conversation_suggestions,
    credits,
    preregistrations,
    dev_chat,
    follows,
    gallery,
    health,
    home,
    internal_chat_stream,
    likes,
    members,
    moderation,
    checkout,
    identity,
    identity_app,
    payments,
    products,
    clip_usage,
    devlog,
    push,
    morning_call,
    terms,
    trace,
    shorts,
    system,
)
from app.api.routes.characters import router as characters_router
from app.api.routes.explore import router as explore_router
from app.api.routes.payments_iap import router as payments_iap_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(characters_router)
api_router.include_router(explore_router)
api_router.include_router(members.router)
api_router.include_router(consent.router)
api_router.include_router(terms.router)
api_router.include_router(system.router)
api_router.include_router(push.router)
api_router.include_router(morning_call.router)
api_router.include_router(home.router)
api_router.include_router(identity.router)
api_router.include_router(identity_app.router)
# PG 심사용 결제 페이지. 라우터는 늘 달아 두고, 꺼져 있으면 핸들러가 404 를 낸다.
# 여닫는 스위치(PORTONE_CHECKOUT_DEMO_ENABLED)는 프로세스가 뜰 때 한 번 읽히므로
# 바꾸려면 재기동해야 한다.
api_router.include_router(checkout.router)
# 개발용 판단 로그 페이지. 운영에서 열면 대사가 노출된다.
if get_settings().debug:
    api_router.include_router(devlog.router)
    api_router.include_router(clip_usage.router)
if get_settings().trace_endpoint_enabled:
    api_router.include_router(trace.router)
api_router.include_router(follows.router)
api_router.include_router(shorts.router)
api_router.include_router(gallery.router)
api_router.include_router(conversations.router)
api_router.include_router(conversation_stream.router)
# 커밋된 턴의 저장된 음성 재생. 스트림 라우트와 같은 소유권 검사를 쓴다.
api_router.include_router(conversation_voice.router)
api_router.include_router(conversation_suggestions.router)
# chat-svc outbox 워커가 터미널 이벤트를 밀어 넣는 내부 경로. 토큰으로만 잠근다.
api_router.include_router(internal_chat_stream.router)
# 운영 SSE 중계의 저수준 진단용. 라우터 안에서 DEBUG 를 다시 확인한다.
api_router.include_router(dev_chat.router)
api_router.include_router(credits.router)
api_router.include_router(preregistrations.router)
api_router.include_router(payments.router)
api_router.include_router(products.router)
api_router.include_router(admin_content.router)
api_router.include_router(auth_review.router)
api_router.include_router(admin_payments.router)
api_router.include_router(admin_voices.router)
api_router.include_router(likes.router)
api_router.include_router(moderation.router)
# 앱 인앱결제(애플·구글). 포트원 `/payments/{order_id}` 와 경로가 겹치지 않는다(ADR-0031).
api_router.include_router(payments_iap_router)
from app.api.routes.subscriptions import router as subscriptions_router
api_router.include_router(subscriptions_router)
