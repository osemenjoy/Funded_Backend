from fastapi import APIRouter

from app.api.v1.routes import health
from app.modules.auth.router import router as auth_router

router = APIRouter(prefix="/api/v1")
router.include_router(health.router, tags=["health"])
router.include_router(auth_router, tags=["auth"])
