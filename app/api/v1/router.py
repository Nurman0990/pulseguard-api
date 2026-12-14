from fastapi import APIRouter

from app.api.v1.analytics import router as analytics_router
from app.api.v1.auth import router as auth_router
from app.api.v1.devices import router as devices_router
from app.api.v1.payments import router as payments_router
from app.api.v1.security import router as security_router
from app.api.v1.wallet import router as wallet_router
from app.api.v1.ws import router as ws_router

api_v1_router = APIRouter(prefix="/api/v1")
api_v1_router.include_router(auth_router)
api_v1_router.include_router(devices_router)
api_v1_router.include_router(wallet_router)
api_v1_router.include_router(payments_router)
api_v1_router.include_router(security_router)
api_v1_router.include_router(analytics_router)
api_v1_router.include_router(ws_router)
