import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn, TextIO, cast

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.password import generate_password, hash_password, verify_password
from app.config import settings
from app.constants import FIRST_ADMIN_EMAIL, UserRole
from app.crud.user import (
    add_first_admin,
    add_user,
    get_user_by_email,
    get_user_by_id,
    has_users,
    set_password_and_increment_version,
    update_user_fields,
)
from app.error_codes import ErrorCode
from app.exceptions import BusinessError
from app.logging_config import get_logger
from app.models.user import User
from app.schemas.users import UserPasswordRead, UserUpdate

logger = get_logger(__name__)


def _save_temporary_password(password: str, password_file: Path) -> None:
    """Пишет пароль в файл до фиксации транзакции.

    Порядок важен: если запись не удалась, администратор не фиксируется
    и следующий запуск создаст его заново.
    """
    with _open_password_file(password_file, append=False) as file:
        file.write(password)
        file.flush()
        os.fsync(file.fileno())


def _announce_first_admin(password: str, password_file: Path) -> None:
    """Сообщает пароль в консоль и записывает событие в журнал.

    Пароль идёт мимо журнала: тот пишет и в logs/app.log,
    а пароль не должен сохраняться в открытом виде.
    """
    print(
        f'Временный пароль администратора {FIRST_ADMIN_EMAIL}: {password}\n'
        f'Пароль сохранён в файл {password_file} и показан один раз.',
        flush=True,
    )
    logger.info(
        'Создан первый администратор: адрес %s, пароль в файле %s.',
        FIRST_ADMIN_EMAIL,
        password_file,
    )


async def ensure_first_admin(
    session: AsyncSession, password_file: Path
) -> str | None:
    """Создаёт первого администратора, если база пуста.

    Возвращает временный пароль или None, если администратор уже есть.
    """
    if await has_users(session):
        return None
    password = generate_password()
    await add_first_admin(session, await hash_password(password))

    _save_temporary_password(password, password_file)
    await session.commit()
    _announce_first_admin(password, password_file)
    return password


def _append_user_password(
    user_id: uuid.UUID,
    email: str,
    role: UserRole,
    password: str,
    action: str,
    password_file: Path,
) -> None:
    """Добавляет событие с паролем в файл."""
    record = {
        'timestamp': datetime.now(UTC).isoformat(timespec='milliseconds'),
        'action': action,
        'user_id': str(user_id),
        'email': email,
        'role': role.value,
        'password': password,
    }
    with _open_password_file(password_file, append=True) as file:
        file.write(json.dumps(record, ensure_ascii=False) + '\n')
        file.flush()
        os.fsync(file.fileno())


def _find_latest_user_password(
    user_id: uuid.UUID,
    password_file: Path,
) -> str | None:
    """Возвращает последний записанный пароль пользователя или None."""
    latest_password: str | None = None

    try:
        with password_file.open('r', encoding='utf-8') as file:
            for line in file:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    return None

                if not isinstance(record, dict):
                    return None

                record_user_id = record.get('user_id')
                password = record.get('password')

                if not isinstance(record_user_id, str):
                    return None
                if not isinstance(password, str):
                    return None

                if record_user_id == str(user_id):
                    latest_password = password

    except FileNotFoundError:
        return None

    return latest_password


async def get_user_password(
    session: AsyncSession,
    user_id: uuid.UUID,
    password_file: Path | None = None,
) -> UserPasswordRead:
    """Возвращает пароль, если он соответствует хешу пользователя."""
    if password_file is None:
        password_file = settings.users_password_file
    user = await get_user_by_id(session, user_id)
    if user is None:
        raise BusinessError(
            ErrorCode.NOT_FOUND,
            detail=f'Пользователь {user_id} не найден.',
        )

    try:
        password = await run_in_threadpool(
            _find_latest_user_password,
            user_id,
            password_file,
        )
    except (OSError, UnicodeDecodeError) as error:
        logger.error(
            'Не удалось прочитать файл паролей для пользователя %s.',
            user_id,
        )
        raise BusinessError(ErrorCode.PASSWORD_FILE_READ_FAILED) from error
    password_hash = user.password_hash

    if password is None or password_hash is None:
        raise BusinessError(ErrorCode.PASSWORD_RECORD_STALE)

    if not await verify_password(password, password_hash):
        raise BusinessError(ErrorCode.PASSWORD_RECORD_STALE)

    return UserPasswordRead(
        email=user.email,
        role=UserRole(user.role),
        password=password,
    )


async def reset_user_password(
    session: AsyncSession,
    user_id: uuid.UUID,
    password_file: Path | None = None,
) -> User:
    """Сбрасывает пароль пользователя и отзывает старые токены."""
    if password_file is None:
        password_file = settings.users_password_file
    user = await get_user_by_id(session, user_id)
    if user is None:
        raise BusinessError(
            ErrorCode.NOT_FOUND,
            detail=f'Пользователь {user_id} не найден.',
        )

    password = generate_password()
    password_hash = await hash_password(password)

    new_version = await set_password_and_increment_version(
        session,
        user_id,
        password_hash,
    )
    if new_version is None:
        raise BusinessError(
            ErrorCode.NOT_FOUND,
            detail=f'Пользователь {user_id} не найден.',
        )

    await session.refresh(user)
    await session.commit()

    try:
        await run_in_threadpool(
            _append_user_password,
            user_id=user.id,
            email=user.email,
            role=UserRole(user.role),
            password=password,
            action='reset',
            password_file=password_file,
        )
    except OSError as error:
        logger.error(
            'Не удалось подтвердить запись пароля пользователя %s в файл.',
            user.id,
        )
        raise BusinessError(
            ErrorCode.PASSWORD_FILE_WRITE_FAILED,
            detail=(
                'Пароль изменён в базе. Запись в журнал не подтверждена — '
                'она могла быть выполнена. Проверьте журнал '
                'users_password.txt; если записи нет или журнал повреждён, '
                'восстановите его и при необходимости выполните сброс. '
                f'ID пользователя: {user.id}.'
            ),
        ) from error

    logger.info('Пароль пользователя %s сброшен.', user.id)
    return user


async def create_user(
    session: AsyncSession,
    email: str,
    surname: str,
    name: str,
    password_file: Path | None = None,
    patronymic: str | None = None,
    role: UserRole = UserRole.USER,
    is_certified_judge: bool = False,
    judge_category: str | None = None,
) -> User:
    """Создаёт и возвращает пользователя, пароль записывает в файл."""
    if password_file is None:
        password_file = settings.users_password_file
    if await get_user_by_email(session, email) is not None:
        raise BusinessError(ErrorCode.EMAIL_ALREADY_EXISTS)
    if judge_category is not None and not is_certified_judge:
        raise BusinessError(
            ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION,
        )
    logger.info(
        'Начало создания пользователя %s с ролью %s.', email, role.value
    )
    password = generate_password()
    user = await add_user(
        session=session,
        email=email,
        password_hash=await hash_password(password),
        surname=surname,
        name=name,
        patronymic=patronymic,
        role=role,
        is_certified_judge=is_certified_judge,
        judge_category=judge_category,
    )
    await session.commit()
    logger.info('Пользователь %s создан в базе.', user.id)
    try:
        await run_in_threadpool(
            _append_user_password,
            user_id=user.id,
            email=email,
            role=role,
            password=password,
            action='created',
            password_file=password_file,
        )
    except OSError as error:
        logger.error(
            'Не удалось подтвердить запись пароля пользователя %s в файл.',
            user.id,
        )
        raise BusinessError(
            ErrorCode.PASSWORD_FILE_WRITE_FAILED,
            detail=(
                'Пользователь создан в базе. Запись пароля в журнал '
                'не подтверждена — она могла быть выполнена. Проверьте '
                'журнал users_password.txt; если записи нет или журнал '
                'повреждён, восстановите его и при необходимости выполните '
                f'сброс. ID пользователя: {user.id}.'
            ),
        ) from error
    logger.info('Пароль пользователя %s записан в файл.', user.id)
    return user


async def _raise_update_rejection(
    session: AsyncSession,
    user_id: uuid.UUID,
    changes: dict[str, object],
) -> NoReturn:
    """Определяет причину отказа условного обновления пользователя."""
    current_user = await get_user_by_id(session, user_id, refresh=True)
    if current_user is None:
        raise BusinessError(
            ErrorCode.NOT_FOUND,
            detail=f'Пользователь {user_id} не найден.',
        )

    final_certification = changes.get(
        'is_certified_judge', current_user.is_certified_judge
    )
    final_category = changes.get('judge_category', current_user.judge_category)
    if final_category is not None and not final_certification:
        raise BusinessError(ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION)

    final_role = changes.get('role', current_user.role)
    final_active = changes.get('is_active', current_user.is_active)

    removes_active_admin = (
        current_user.role == UserRole.ADMIN
        and current_user.is_active
        and (final_role != UserRole.ADMIN or final_active is False)
    )
    if removes_active_admin:
        other_admin_id = await session.scalar(
            select(User.id)
            .where(
                User.id != user_id,
                User.role == UserRole.ADMIN,
                User.is_active.is_(True),
            )
            .limit(1)
        )
        if other_admin_id is None:
            raise BusinessError(ErrorCode.LAST_ADMIN_PROTECTED)

    raise RuntimeError(
        'Не удалось определить причину отказа обновления пользователя.'
    )


async def update_user(
    session: AsyncSession,
    user_id: uuid.UUID,
    updated_data: UserUpdate,
) -> User:
    """Обновляет данные пользователя в базе."""
    user = await get_user_by_id(session, user_id)
    if user is None:
        logger.info('Не удалось найти пользователя с id %s.', user_id)
        raise BusinessError(
            ErrorCode.NOT_FOUND, detail=f'Пользователь {user_id} не найден.'
        )
    changes = updated_data.model_dump(exclude_unset=True)
    if not changes:
        logger.info('Нет данных для обновления пользователя %s.', user_id)
        return user
    new_email = changes.get('email')
    if new_email is not None and new_email != user.email:
        if await get_user_by_email(session, new_email) is not None:
            raise BusinessError(ErrorCode.EMAIL_ALREADY_EXISTS)
    is_certified_judge = changes.get(
        'is_certified_judge', user.is_certified_judge
    )
    judge_category = changes.get('judge_category', user.judge_category)

    if judge_category is not None and not is_certified_judge:
        raise BusinessError(ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION)
    updated_user = await update_user_fields(session, user_id, changes)
    if updated_user is None:
        await _raise_update_rejection(session, user_id, changes)
    await session.commit()
    user = updated_user
    if changes.get('is_active') is False:
        logger.info('Деактивация пользователя %s.', user.id)
    logger.info('Успешно обновлены данные пользователя %s.', user.id)
    return user


def _open_password_file(password_file: Path, *, append: bool) -> TextIO:
    """Открывает файл паролей; на POSIX устанавливает права 0o600."""
    flags = os.O_WRONLY | os.O_CREAT
    if append:
        flags |= os.O_APPEND

    file_descriptor = os.open(password_file, flags, 0o600)
    try:
        if os.name == 'posix':
            fchmod = getattr(os, 'fchmod', None)
            if fchmod is None:
                raise OSError('Не удалось установить права файла паролей.')
            fchmod(file_descriptor, 0o600)

        if not append:
            os.ftruncate(file_descriptor, 0)

        mode = 'a' if append else 'w'
        return cast(
            TextIO,
            os.fdopen(file_descriptor, mode, encoding='utf-8'),
        )
    except BaseException:
        os.close(file_descriptor)
        raise
