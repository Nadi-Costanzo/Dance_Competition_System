import uuid

from sqlalchemy import and_, exists, literal, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.constants import FIRST_ADMIN_EMAIL, UserRole
from app.logging_config import get_logger
from app.models.user import User
from app.utils.normalize import normalize_for_matching

logger = get_logger(__name__)


async def get_user_by_email(session: AsyncSession, email: str) -> User | None:
    """Возвращает пользователя с указанным адресом или None."""
    result = await session.scalars(select(User).where(User.email == email))
    return result.first()


async def get_user_by_id(
    session: AsyncSession,
    user_id: uuid.UUID,
    *,
    refresh: bool = False,
) -> User | None:
    """Возвращает пользователя с указанным id или None.

    При refresh=True повторно читает данные из базы.
    """
    return await session.get(
        User,
        user_id,
        populate_existing=refresh,
    )


async def get_users(
    session: AsyncSession,
    role: UserRole | None = None,
    is_active: bool | None = None,
    is_certified_judge: bool | None = None,
) -> list[User]:
    """Возвращает список пользователей."""
    query = select(User)
    if role is not None:
        query = query.where(User.role == role)
    if is_active is not None:
        query = query.where(User.is_active == is_active)
    if is_certified_judge is not None:
        query = query.where(User.is_certified_judge == is_certified_judge)
    result = await session.scalars(query)
    return sorted(
        result,
        key=lambda user: (
            normalize_for_matching(user.surname),
            normalize_for_matching(user.name),
            normalize_for_matching(user.patronymic or ''),
            user.id,
        ),
    )


async def increment_token_version(
    session: AsyncSession, user_id: uuid.UUID
) -> int | None:
    """Атомарно увеличивает `token_version` пользователя.

    Результат:
        - Новое значение `token_version`;
        - None — пользователя с указанным id нет.
    Транзакцию завершает вызывающий слой.
    """
    stmt = (
        update(User)
        .where(User.id == user_id)
        # Значение — выражение, а не число: инкремент выполняет база,
        # поэтому параллельные вызовы не теряют приращение.
        .values(token_version=User.token_version + 1)
        # Пустой результат означает «записи нет»: отдельный SELECT
        # перед обновлением не нужен.
        .returning(User.token_version)
    )
    new_version: int | None = await session.scalar(stmt)
    return new_version


async def set_password_and_increment_version(
    session: AsyncSession, user_id: uuid.UUID, new_hash: str
) -> int | None:
    """Атомарно записывает `password_hash` и увеличивает `token_version`.

    Результат:
        - Новое значение `token_version`;
        - None — пользователя с указанным id нет.
    Транзакцию завершает вызывающий слой.
    """
    stmt = (
        update(User)
        .where(User.id == user_id)
        .values(
            password_hash=new_hash,
            token_version=User.token_version + 1,
        )
        .returning(User.token_version)
    )
    new_version: int | None = await session.scalar(stmt)
    return new_version


async def has_users(session: AsyncSession) -> bool:
    """Возвращает True, если в БД есть хотя бы один пользователь."""
    return await session.scalar(select(User.id).limit(1)) is not None


async def add_first_admin(session: AsyncSession, password_hash: str) -> User:
    """Добавляет запись первого администратора.

    Адрес, ФИО и роль фиксированы, варьируется только хеш пароля.
    Проверку пустой базы и фиксацию транзакции выполняет вызывающий слой.
    """
    admin = User(
        email=FIRST_ADMIN_EMAIL,
        password_hash=password_hash,
        surname='Admin',
        name='Admin',
        role=UserRole.ADMIN,
    )
    session.add(admin)
    await session.flush()
    return admin


async def add_user(
    session: AsyncSession,
    email: str,
    password_hash: str,
    surname: str,
    name: str,
    patronymic: str | None = None,
    role: UserRole = UserRole.USER,
    is_certified_judge: bool = False,
    judge_category: str | None = None,
) -> User:
    """Добавляет запись пользователя и делает flush.

    Проверки и фиксацию транзакции выполняет вызывающий слой.
    """
    user = User(
        email=email,
        password_hash=password_hash,
        surname=surname,
        name=name,
        patronymic=patronymic,
        role=role,
        is_certified_judge=is_certified_judge,
        judge_category=judge_category,
    )
    session.add(user)
    await session.flush()
    return user


async def update_user_fields(
    session: AsyncSession,
    user_id: uuid.UUID,
    data: dict[str, object],
) -> User | None:
    """Обновляет поля с проверкой категории и последнего администратора.

    При is_active=False атомарно увеличивает token_version.
    Дополнительные проверки и фиксацию транзакции выполняет вызывающий слой.
    """
    final_certification = (
        literal(data['is_certified_judge'])
        if 'is_certified_judge' in data
        else User.is_certified_judge
    )
    final_category = (
        literal(data['judge_category'])
        if 'judge_category' in data
        else User.judge_category
    )
    final_role = literal(data['role']) if 'role' in data else User.role
    final_active = (
        literal(data['is_active']) if 'is_active' in data else User.is_active
    )
    other_user = aliased(User)
    another_active_admin = exists(
        select(1).where(
            other_user.id != User.id,
            other_user.role == UserRole.ADMIN,
            other_user.is_active.is_(True),
        )
    ).correlate(User)
    preserves_active_admin = or_(
        User.role != UserRole.ADMIN,
        User.is_active.is_(False),
        and_(
            final_role == UserRole.ADMIN,
            final_active.is_(True),
        ),
        another_active_admin,
    )
    values = dict(data)
    if data.get('is_active') is False:
        values['token_version'] = User.token_version + 1

    stmt = (
        update(User)
        .where(
            User.id == user_id,
            or_(
                final_category.is_(None),
                final_certification.is_(True),
            ),
            preserves_active_admin,
        )
        .values(**values)
        .returning(User)
    ).execution_options(populate_existing=True)

    result = await session.execute(stmt)
    return result.scalar_one_or_none()
