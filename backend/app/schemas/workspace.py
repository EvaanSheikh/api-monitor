from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.auth import _normalize_clean_name


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    notification_email: EmailStr | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        return _normalize_clean_name(value, field_label="Workspace name")


class WorkspaceNotificationUpdate(BaseModel):
    notification_email: EmailStr | None = None


class WorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    notification_email: str | None = None
