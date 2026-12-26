from app.core.db_settings import DatabaseSettings


class Settings(DatabaseSettings):
    ENVIRONMENT: str = "local"
    SENTRY_DSN: str | None = None

    APP_BASE_URL: str = "http://localhost:8000"
    FRONTEND_BASE_URL: str = "http://localhost:3000"

    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "funded-api"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30
    PASSWORD_RESET_TOKEN_TTL_MINUTES: int = 60
    TOKEN_CLEANUP_RETENTION_DAYS: int = 7

    BREVO_API_KEY: str | None = None
    BREVO_SENDER_EMAIL: str
    BREVO_SENDER_NAME: str = "Funded"
    BREVO_SMTP_EMAIL_URL: str = "https://api.brevo.com/v3/smtp/email"

    EMAIL_VERIFICATION_TOKEN_TTL_HOURS: int = 24


settings = Settings()  # type: ignore[call-arg]
