from datetime import UTC, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from app.constants import (
    ADDRESS_MAX_LENGTH,
    CITY_MAX_LENGTH,
    CLUB_NAME_MAX_LENGTH,
)


class ClubCreate(BaseModel):
    """Данные для создания клуба и назначения руководителя."""

    model_config = ConfigDict(extra='forbid')

    name: str = Field(min_length=1, max_length=CLUB_NAME_MAX_LENGTH)
    city: str = Field(min_length=1, max_length=CITY_MAX_LENGTH)
    address: str | None = Field(default=None, max_length=ADDRESS_MAX_LENGTH)
    leader_user_id: UUID


class ClubLeaderRead(BaseModel):
    """Данные руководителя клуба."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    surname: str
    name: str
    patronymic: str | None


class ClubRead(BaseModel):
    """Данные клуба с руководителем и количеством участников."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    city: str
    address: str | None
    is_active: bool
    created_at: datetime
    updated_at: datetime
    leader: ClubLeaderRead | None
    members_count: int = Field(ge=0)

    @field_serializer('created_at', 'updated_at', when_used='json')
    def serialize_timestamp_as_utc(self, value: datetime) -> datetime:
        """Сериализует временную метку с UTC-смещением."""
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
