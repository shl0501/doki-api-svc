from fastapi import APIRouter

from app.api.routes import auth, health
from app.api.routes.characters import router as characters_router
from app.api.routes.posts import router as posts_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(posts_router)
api_router.include_router(characters_router)
