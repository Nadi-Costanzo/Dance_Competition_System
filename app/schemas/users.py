from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from app.constants import (
    JudgeCategory,
    SyncOrigin,
    UserRole,
)


class UserRead(BaseModel):
    """Схема данных пользователя."""

    model_config = ConfigDict(from_attributes=True)
    id: UUID
    is_active: bool = Field(
        description='Флаг активности.',
    )
    email: str = Field(
        description='Email, является логином в системе.',
        json_schema_extra={'format': 'email'},
    )
    surname: str = Field(
        description='Фамилия.',
    )
    name: str = Field(
        description='Имя.',
    )
    patronymic: str | None = Field(
        description='Отчество, при наличии.',
    )
    role: UserRole = Field(
        description='Роль пользователя.',
    )

    is_certified_judge: bool = Field(
        description='Наличие судейской категории.',
    )
    judge_category: JudgeCategory | None = Field(
        description='Квалификация судьи',
    )

    sync_origin: SyncOrigin = Field(
        description='Пометка источника пользователя.',
    )
    created_at: datetime = Field(description='Дата создания пользователя.')
    updated_at: datetime = Field(description='Дата изменения пользователя.')
