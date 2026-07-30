from fastapi import APIRouter

from app.api.routes import admin, auth, conversations, credits, follows, gallery, health, members, shorts
from app.api.routes.characters import router as characters_router
from app.api.routes.explore import router as explore_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(admin.router)
api_router.include_router(admin.page_router)
api_router.include_router(characters_router)
api_router.include_router(explore_router)
api_router.include_router(members.router)
api_router.include_router(follows.router)
api_router.include_router(shorts.router)
api_router.include_router(gallery.router)
api_router.include_router(conversations.router)
api_router.include_router(credits.router)
