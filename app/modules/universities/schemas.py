import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

CANADIAN_PROVINCE_CODES = frozenset(
    {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
)


class UniversityCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255)
    country: str = Field(min_length=1, max_length=100)
    province: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    website_url: str | None = None
    logo_url: str | None = None
    description: str | None = None
    institution_type: str | None = Field(default=None, max_length=50)


class UniversityUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    slug: str | None = Field(default=None, min_length=1, max_length=255)
    country: str | None = Field(default=None, min_length=1, max_length=100)
    province: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    website_url: str | None = None
    logo_url: str | None = None
    description: str | None = None
    institution_type: str | None = Field(default=None, max_length=50)


class UniversityRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    country: str
    province: str | None
    city: str | None
    website_url: str | None
    logo_url: str | None
    description: str | None
    institution_type: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime | None
