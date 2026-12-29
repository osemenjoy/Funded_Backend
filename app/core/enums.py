from enum import StrEnum


class VerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    NEEDS_RECHECK = "needs_recheck"
    REJECTED = "rejected"
    STALE = "stale"
