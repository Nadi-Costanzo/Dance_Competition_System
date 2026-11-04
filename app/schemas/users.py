from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    ValidationInfo,
    field_validator,
)

from app.constants import (
    FIO_MAX_LENGTH,
    STRING_MIN_LENGTH,
    USER_FIO_PATTERN,
    JudgeCategory,
    SyncOrigin,
    UserRole,
)
from app.utils.normalize import normalize_for_display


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


class UserCreate(BaseModel):
    """Схема данных для создания пользователя."""

    model_config = ConfigDict(extra='forbid')
    email: EmailStr = Field(
        description='Email, является логином в системе.',
    )
    surname: str = Field(
        min_length=STRING_MIN_LENGTH,
        max_length=FIO_MAX_LENGTH,
        pattern=USER_FIO_PATTERN,
        description='Фамилия.',
    )
    name: str = Field(
        min_length=STRING_MIN_LENGTH,
        max_length=FIO_MAX_LENGTH,
        pattern=USER_FIO_PATTERN,
        description='Имя.',
    )
    patronymic: str | None = Field(
        default=None,
        min_length=STRING_MIN_LENGTH,
        max_length=FIO_MAX_LENGTH,
        pattern=USER_FIO_PATTERN,
        description='Отчество, при наличии.',
    )
    role: UserRole = Field(
        default=UserRole.USER,
        description='Роль пользователя.',
    )

    is_certified_judge: bool = Field(
        default=False,
        description='Наличие судейской категории.',
    )
    judge_category: JudgeCategory | None = Field(
        default=None,
        description='Квалификация судьи',
    )

    @field_validator('email', mode='after')
    @classmethod
    def normalize_email(cls, email: str) -> str:
        """Приводит проверенный email к нижнему регистру."""
        return email.lower()

    # Сначала выполняем нормализацию, затем тип и длину,
    # чтобы исключить ошибку при пустом отчестве.
    @field_validator('surname', 'name', 'patronymic', mode='before')
    @classmethod
    def normalize_fio_fields(
        cls,
        value: object,
        info: ValidationInfo,
    ) -> object:
        """Нормализует поля ФИО; пустое отчество заменяет на None."""
        if not isinstance(value, str):
            return value
        normalized = normalize_for_display(value)
        if info.field_name == 'patronymic' and not normalized:
            return None
        return normalized

    @field_validator('judge_category', mode='before')
    @classmethod
    def normalize_empty_judge_category(cls, value: object) -> object:
        """Преобразует пустую категорию в None до Pydantic проверки."""
        if isinstance(value, str) and not value.strip():
            return None
        return value
