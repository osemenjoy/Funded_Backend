import sentry_sdk
from fastapi import FastAPI

from app.api.v1.router import router as v1_router
from app.core.config import settings

if settings.SENTRY_DSN:
    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.ENVIRONMENT,
        traces_sample_rate=0.1,
    )

app = FastAPI(title="Funded API", version="0.1.0")
app.include_router(v1_router)
