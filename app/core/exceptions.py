class EmailAlreadyRegisteredError(Exception):
    """Raised when an account already exists for the supplied email."""


class InvalidEmailTokenError(Exception):
    """Raised when a verification token is missing, already used, or expired."""


class InvalidCredentialsError(Exception):
    """Raised when an email/password combination is not valid."""


class AccountInactiveError(Exception):
    """Raised when a valid account has been deactivated."""


class EmailNotVerifiedError(Exception):
    """Raised when an account has not verified its email address yet."""


class InvalidRefreshTokenError(Exception):
    """Raised when a refresh token is missing, revoked, or expired."""


class InvalidPasswordResetTokenError(Exception):
    """Raised when a password reset token is missing, used, or expired."""


class InvalidAccessTokenError(Exception):
    """Raised when an access token is malformed, expired, or of the wrong type."""
