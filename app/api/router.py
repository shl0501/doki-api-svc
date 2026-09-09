from app.config import get_settings
from fastapi import APIRouter

from app.api.routes import (
    auth,
    conversations,
    consent,
    conversation_stream,
    credits,
    dev_chat,
    follows,
    gallery,
    health,
    internal_chat_stream,
    likes,
    members,
    moderation,
    clip_usage,
    devlog,
    push,
    terms,
    trace,
    shorts,
    speech,
    system,
)
from app.api.routes.characters import router as characters_router
from app.api.routes.explore import router as explore_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(characters_router)
api_router.include_router(explore_router)
api_router.include_router(members.router)
api_router.include_router(consent.router)
api_router.include_router(terms.router)
api_router.include_router(speech.router)
api_router.include_router(system.router)
api_router.include_router(push.router)
# 개발용 판단 로그 페이지. 운영에서 열면 대사가 노출된다.
if get_settings().debug:
    api_router.include_router(devlog.router)
    api_router.include_router(clip_usage.router)
api_router.include_router(trace.router)
api_router.include_router(follows.router)
api_router.include_router(shorts.router)
api_router.include_router(gallery.router)
api_router.include_router(conversations.router)
api_router.include_router(conversation_stream.router)
# chat-svc outbox 워커가 터미널 이벤트를 밀어 넣는 내부 경로. 토큰으로만 잠근다.
api_router.include_router(internal_chat_stream.router)
# 운영 SSE 중계의 저수준 진단용. 라우터 안에서 DEBUG 를 다시 확인한다.
api_router.include_router(dev_chat.router)
api_router.include_router(credits.router)
api_router.include_router(likes.router)
api_router.include_router(moderation.router)
