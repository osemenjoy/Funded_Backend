from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.exceptions import (
    AccountInactiveError,
    EmailAlreadyRegisteredError,
    EmailNotVerifiedError,
    InvalidCredentialsError,
    InvalidEmailTokenError,
    InvalidPasswordResetTokenError,
    InvalidRefreshTokenError,
)
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.email import (
    send_password_reset_email,
    send_verification_email,
)
from app.modules.auth.models import User
from app.modules.auth.schemas import (
    ForgotPasswordRequest,
    LoginRequest,
    LogoutRequest,
    MeResponse,
    MessageResponse,
    RefreshRequest,
    RegisterRequest,
    RegisterResponse,
    ResendVerificationRequest,
    ResetPasswordRequest,
    TokenResponse,
    VerifyEmailResponse,
)
from app.modules.auth.service import (
    IssuedTokens,
    create_password_reset_token,
    login_user,
    register_user,
    revoke_refresh_token,
    rotate_refresh_token,
    verify_email_token,
)
from app.modules.auth.service import (
    resend_verification as resend_verification_token,
)
from app.modules.auth.service import (
    reset_password as reset_password_with_token,
)

router = APIRouter(prefix="/auth")


def _token_response(tokens: IssuedTokens) -> TokenResponse:
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
        refresh_expires_in=tokens.refresh_expires_in,
    )


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(
    payload: RegisterRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> RegisterResponse:
    try:
        user, raw_token = register_user(
            db,
            full_name=payload.full_name,
            email=payload.email,
            password=payload.password,
        )
    except EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered",
        ) from None

    background_tasks.add_task(send_verification_email, user.email, user.full_name, raw_token)

    return RegisterResponse.model_validate(user)


@router.get("/me", response_model=MeResponse)
def me(current_user: User = Depends(get_current_user)) -> User:
    return current_user


@router.get("/verify-email", response_model=VerifyEmailResponse)
def verify_email(
    token: str = Query(..., min_length=1),
    db: Session = Depends(get_db),
) -> VerifyEmailResponse:
    try:
        user = verify_email_token(db, token)
    except InvalidEmailTokenError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token",
        ) from None

    return VerifyEmailResponse(message="Email verified successfully", email=user.email)


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    try:
        tokens = login_user(db, payload.email, payload.password)
    except InvalidCredentialsError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None
    except EmailNotVerifiedError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email address is not verified",
        ) from None
    except AccountInactiveError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive",
        ) from None

    return _token_response(tokens)


@router.post("/refresh", response_model=TokenResponse)
def refresh(
    payload: RefreshRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    try:
        tokens = rotate_refresh_token(db, payload.refresh_token)
    except InvalidRefreshTokenError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired refresh token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    return _token_response(tokens)


@router.post("/logout", response_model=MessageResponse)
def logout(
    payload: LogoutRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    revoke_refresh_token(db, payload.refresh_token)
    return MessageResponse(message="Logged out successfully")


@router.post("/resend-verification", response_model=MessageResponse)
def resend_verification(
    payload: ResendVerificationRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> MessageResponse:
    result = resend_verification_token(db, payload.email)
    if result is not None:
        user, raw_token = result
        background_tasks.add_task(send_verification_email, user.email, user.full_name, raw_token)

    return MessageResponse(
        message=("If the account exists and is not verified, a verification email has been sent.")
    )


@router.post("/forgot-password", response_model=MessageResponse)
def forgot_password(
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> MessageResponse:
    result = create_password_reset_token(db, payload.email)
    if result is not None:
        user, raw_token = result
        background_tasks.add_task(send_password_reset_email, user.email, user.full_name, raw_token)

    return MessageResponse(message="If the account exists, a password reset email has been sent.")


@router.post("/reset-password", response_model=MessageResponse)
def reset_password(
    payload: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> MessageResponse:
    try:
        reset_password_with_token(db, payload.token, payload.new_password)
    except InvalidPasswordResetTokenError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired password reset token",
        ) from None

    return MessageResponse(message="Password reset successfully")
