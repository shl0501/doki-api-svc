from fastapi import APIRouter

from app.api.routes import auth, follows, health, members
from app.api.routes.characters import router as characters_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(characters_router)
api_router.include_router(members.router)
api_router.include_router(follows.router)
