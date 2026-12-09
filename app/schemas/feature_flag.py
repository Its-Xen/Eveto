from pydantic import BaseModel, Field


class FlagUpdate(BaseModel):
    """Request body for POST /admin/flags/{flag_key}"""

    enabled: bool = Field(..., description="New flag state")


class FlagRead(BaseModel):
    """Response model for a single flag."""

    key: str
    description: str
    default: bool
    current: bool
    is_set: bool


class FlagListResponse(BaseModel):
    """Response mdel for GET /admin/flags"""

    flags: list[FlagRead]
