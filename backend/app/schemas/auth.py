from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator

_CONTROL_CHAR_RE = ("\r", "\n", "\x00")


def _normalize_clean_name(value: str, *, field_label: str) -> str:
    if any(ch in value for ch in _CONTROL_CHAR_RE):
        raise ValueError(f"{field_label} must not contain control characters")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} must not be empty or whitespace")
    return cleaned


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    workspace_name: str = Field(min_length=1, max_length=120)

    @field_validator("workspace_name")
    @classmethod
    def validate_workspace_name(cls, value: str) -> str:
        return _normalize_clean_name(value, field_label="Workspace name")


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class CsrfTokenResponse(BaseModel):
    csrf_token: str


class UserResponse(BaseModel):
    id: UUID
    email: EmailStr
