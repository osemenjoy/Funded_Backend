from enum import StrEnum


class VerificationStatus(StrEnum):
    UNKNOWN = "unknown"
    PENDING = "pending"
    VERIFIED = "verified"
    STALE = "stale"
