import uuid

from fastapi import APIRouter, Depends, Response, status

from app.api.responses import (
    ADMIN_ONLY_RESPONSES,
    FORCE_LOGOUT_RESPONSES,
    GET_USER_PASSWORD_RESPONSES,
    POST_USERS_RESPONSES,
    PROTECTED_RESPONSES,
    RESET_USER_PASSWORD_RESPONSES,
    UPDATE_USERS_RESPONSES,
)
from app.auth.dependencies import AdminUser, CurrentUserDep, require_admin
from app.constants import UserRole
from app.crud.user import get_users
from app.database import SessionDep
from app.logging_config import get_logger
from app.models.user import User
from app.schemas.users import (
    UserCreate,
    UserPasswordRead,
    UserRead,
    UserUpdate,
)
from app.services.auth import force_logout
from app.services.users import create_user as create_user_service
from app.services.users import get_user_password as get_user_password_service
from app.services.users import (
    reset_user_password as reset_user_password_service,
)
from app.services.users import update_user as update_user_service

router = APIRouter()

logger = get_logger(__name__)


@router.post(
    '/{user_id}/force-logout',
    status_code=status.HTTP_204_NO_CONTENT,
    responses=FORCE_LOGOUT_RESPONSES,
)
async def force_logout_user(
    user_id: uuid.UUID, session: SessionDep, admin: AdminUser
) -> None:
    """Завершает сессии пользователя: поднимает `token_version`.

    - Возвращает статус 204 — сессии пользователя завершены.

    - Возвращает статус 401 — токен не принят или устарел.

    - Возвращает статус 403 — нет прав или учётная запись отключена.

    - Возвращает статус 404 — пользователя с указанным id нет.
    """
    await force_logout(session, user_id)
    logger.info(
        'Администратор %s завершил сессии пользователя %s',
        admin.id,
        user_id,
    )


@router.get(
    '/me',
    response_model=UserRead,
    responses=PROTECTED_RESPONSES,
)
async def get_current_user_profile(user: CurrentUserDep) -> UserRead:
    """Возвращает профиль текущего пользователя."""
    return UserRead.model_validate(user)


@router.get(
    '',
    response_model=list[UserRead],
    responses=ADMIN_ONLY_RESPONSES,
    dependencies=[Depends(require_admin)],
)
async def get_users_list(
    session: SessionDep,
    role: UserRole | None = None,
    is_active: bool | None = None,
    is_certified_judge: bool | None = None,
) -> list[User]:
    """Возвращает список пользователей.

    Аргументы:
        `role` - роль пользователя
        `is_active` - флаг активности
        `is_certified_judge` - флаг квалифицированного судьи
    """
    return await get_users(
        session=session,
        role=role,
        is_active=is_active,
        is_certified_judge=is_certified_judge,
    )


@router.post(
    '',
    status_code=status.HTTP_201_CREATED,
    response_model=UserRead,
    responses=POST_USERS_RESPONSES,
    dependencies=[Depends(require_admin)],
)
async def create_user(
    user_data: UserCreate,
    session: SessionDep,
) -> User:
    """Создаёт нового пользователя."""
    return await create_user_service(
        session=session,
        email=user_data.email,
        surname=user_data.surname,
        name=user_data.name,
        patronymic=user_data.patronymic,
        role=user_data.role,
        is_certified_judge=user_data.is_certified_judge,
        judge_category=user_data.judge_category,
    )


@router.patch(
    '/{user_id}',
    status_code=status.HTTP_200_OK,
    response_model=UserRead,
    responses=UPDATE_USERS_RESPONSES,
    dependencies=[Depends(require_admin)],
)
async def update_user(
    session: SessionDep,
    user_id: uuid.UUID,
    updated_data: UserUpdate,
) -> User:
    """Обновляет данные пользователя."""
    return await update_user_service(
        session=session,
        user_id=user_id,
        updated_data=updated_data,
    )


@router.get(
    '/{user_id}/password',
    response_model=UserPasswordRead,
    responses=GET_USER_PASSWORD_RESPONSES,
)
async def get_user_password(
    user_id: uuid.UUID,
    session: SessionDep,
    response: Response,
    admin: AdminUser,
) -> UserPasswordRead:
    """Возвращает администратору действующий пароль пользователя."""
    result = await get_user_password_service(session, user_id)
    response.headers['Cache-Control'] = 'no-store'

    logger.info(
        'Подготовлена выдача пароля пользователя %s администратору %s.',
        user_id,
        admin.id,
    )
    return result


@router.post(
    '/{user_id}/reset-password',
    response_model=UserRead,
    responses=RESET_USER_PASSWORD_RESPONSES,
)
async def reset_user_password(
    user_id: uuid.UUID,
    session: SessionDep,
    admin: AdminUser,
) -> User:
    """Сбрасывает пароль пользователя по запросу администратора."""
    user = await reset_user_password_service(session, user_id)

    logger.info(
        'Администратор %s сбросил пароль пользователя %s.',
        admin.id,
        user_id,
    )
    return user
