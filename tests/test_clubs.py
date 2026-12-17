import uuid

import httpx
import pytest
from sqlalchemy import false, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
)

import app.services.clubs as clubs_service
from app.constants import API_PREFIX, ClubMembershipRole
from app.error_codes import ErrorCode
from app.main import app
from app.models.club import Club, ClubMembership
from app.models.user import User


@pytest.mark.asyncio
async def test_get_clubs_requires_authentication(
    async_client: httpx.AsyncClient,
) -> None:
    """Список клубов недоступен без токена."""
    response = await async_client.get(f'{API_PREFIX}/clubs')

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_get_clubs_visibility_and_details(
    async_client: httpx.AsyncClient,
    test_session_factory: async_sessionmaker[AsyncSession],
    admin: User,
    user: User,
    admin_header: dict[str, str],
    user_header: dict[str, str],
) -> None:
    """Проверяет фильтр, порядок, руководителя и число участников."""
    async with test_session_factory() as session:
        club_with_leader = Club(name='Берёзка', city='Москва')
        club_without_leader = Club(name='альфа', city='Тула')
        inactive_club = Club(
            name='Старый клуб',
            city='Пермь',
            is_active=False,
        )
        session.add_all([club_with_leader, club_without_leader, inactive_club])
        await session.flush()

        session.add_all(
            [
                ClubMembership(
                    user_id=admin.id,
                    club_id=club_with_leader.id,
                    role=ClubMembershipRole.LEADER,
                ),
                ClubMembership(
                    user_id=user.id,
                    club_id=club_with_leader.id,
                    role=ClubMembershipRole.COACH,
                ),
            ]
        )
        await session.commit()

    url = f'{API_PREFIX}/clubs'

    # Администратор без фильтра видит все клубы в нужном порядке.
    response = await async_client.get(url, headers=admin_header)
    assert response.status_code == 200
    clubs = response.json()
    assert isinstance(clubs, list)
    assert [club['name'] for club in clubs] == [
        'альфа',
        'Берёзка',
        'Старый клуб',
    ]

    assert clubs[0]['leader'] is None
    assert clubs[0]['members_count'] == 0

    leader = clubs[1]['leader']
    assert leader == {
        'id': str(admin.id),
        'surname': admin.surname,
        'name': admin.name,
        'patronymic': admin.patronymic,
    }
    assert clubs[1]['members_count'] == 2
    assert clubs[1]['created_at'].endswith(('Z', '+00:00'))
    assert clubs[1]['updated_at'].endswith(('Z', '+00:00'))

    # Повторный запрос возвращает клубы в том же порядке.
    repeated = await async_client.get(url, headers=admin_header)
    assert [club['id'] for club in repeated.json()] == [
        club['id'] for club in clubs
    ]

    # Администратор может выбрать только неактивные клубы.
    inactive = await async_client.get(
        url, headers=admin_header, params={'is_active': 'false'}
    )
    assert [club['name'] for club in inactive.json()] == ['Старый клуб']

    # Обычный пользователь видит только активные клубы.
    visible = await async_client.get(url, headers=user_header)
    assert visible.status_code == 200
    assert [club['name'] for club in visible.json()] == [
        'альфа',
        'Берёзка',
    ]

    requested_inactive = await async_client.get(
        url, headers=user_header, params={'is_active': 'false'}
    )
    assert requested_inactive.status_code == 200
    assert requested_inactive.json() == []


@pytest.mark.asyncio
async def test_admin_creates_club_with_selected_leader(
    async_client: httpx.AsyncClient,
    test_session_factory: async_sessionmaker[AsyncSession],
    admin_header: dict[str, str],
    user: User,
) -> None:
    """Администратор создаёт клуб с выбранным руководителем."""
    response = await async_client.post(
        f'{API_PREFIX}/clubs',
        headers=admin_header,
        json={
            'name': 'Берёзка',
            'city': 'Москва',
            'address': 'Тестовая улица',
            'leader_user_id': str(user.id),
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert body['name'] == 'Берёзка'
    assert body['city'] == 'Москва'
    assert body['address'] == 'Тестовая улица'
    assert body['leader']['id'] == str(user.id)
    assert body['members_count'] == 1

    async with test_session_factory() as session:
        club = await session.get(Club, uuid.UUID(body['id']))
        assert club is not None
        membership = await session.scalar(
            select(ClubMembership).where(ClubMembership.club_id == club.id)
        )
        assert membership is not None
        assert membership.user_id == user.id
        assert membership.role == ClubMembershipRole.LEADER


@pytest.mark.asyncio
async def test_create_club_rejects_invalid_leaders(
    async_client: httpx.AsyncClient,
    test_session_factory: async_sessionmaker[AsyncSession],
    admin_header: dict[str, str],
    user_header: dict[str, str],
    user: User,
) -> None:
    """Ошибки выбора руководителя не создают клуб."""
    url = f'{API_PREFIX}/clubs'
    payload = {
        'name': 'Новый клуб',
        'city': 'Москва',
        'leader_user_id': str(user.id),
    }

    # Обычный пользователь не может создавать клуб.
    forbidden = await async_client.post(url, headers=user_header, json=payload)
    assert forbidden.status_code == 403

    # Несуществующий руководитель.
    missing = await async_client.post(
        url,
        headers=admin_header,
        json={**payload, 'leader_user_id': str(uuid.uuid4())},
    )
    assert missing.status_code == 404
    assert missing.json()['code'] == ErrorCode.NOT_FOUND

    # Неактивный руководитель.
    async with test_session_factory() as session:
        stored_user = await session.get(User, user.id)
        assert stored_user is not None
        stored_user.is_active = False
        await session.commit()

    inactive = await async_client.post(url, headers=admin_header, json=payload)
    assert inactive.status_code == 422
    assert inactive.json()['code'] == ErrorCode.CLUB_LEADER_INACTIVE

    # Пользователь уже состоит в другом клубе.
    async with test_session_factory() as session:
        stored_user = await session.get(User, user.id)
        assert stored_user is not None
        stored_user.is_active = True

        existing_club = Club(name='Существующий клуб', city='Тула')
        session.add(existing_club)
        await session.flush()
        session.add(
            ClubMembership(
                user_id=user.id,
                club_id=existing_club.id,
                role=ClubMembershipRole.MEMBER,
            )
        )
        await session.commit()

    occupied = await async_client.post(url, headers=admin_header, json=payload)
    assert occupied.status_code == 409
    assert occupied.json()['code'] == ErrorCode.CLUB_MEMBERSHIP_ALREADY_EXISTS

    async with test_session_factory() as session:
        club_count = await session.scalar(
            select(func.count()).select_from(Club)
        )
        # Существует только клуб, созданный для подготовки теста.
        assert club_count == 1


@pytest.mark.asyncio
async def test_create_club_rolls_back_if_membership_insert_fails(
    async_client: httpx.AsyncClient,
    test_engine: AsyncEngine,
    test_session_factory: async_sessionmaker[AsyncSession],
    admin_header: dict[str, str],
    user: User,
) -> None:
    """Ошибка вставки членства откатывает создание клуба."""
    async with test_engine.begin() as connection:
        await connection.exec_driver_sql(
            """
            CREATE TRIGGER reject_test_membership
            BEFORE INSERT ON club_memberships
            BEGIN
                SELECT RAISE(ABORT, 'test membership failure');
            END
            """
        )

    with pytest.raises(IntegrityError, match='test membership failure'):
        await async_client.post(
            f'{API_PREFIX}/clubs',
            headers=admin_header,
            json={
                'name': 'Клуб после ошибки',
                'city': 'Москва',
                'leader_user_id': str(user.id),
            },
        )

    async with test_session_factory() as session:
        club_count = await session.scalar(
            select(func.count()).select_from(Club)
        )
        membership_count = await session.scalar(
            select(func.count()).select_from(ClubMembership)
        )
        assert club_count == 0
        assert membership_count == 0


@pytest.mark.asyncio
async def test_admin_can_create_two_clubs_with_different_leaders(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    admin: User,
    user: User,
) -> None:
    """Один администратор создаёт клубы с разными руководителями."""
    url = f'{API_PREFIX}/clubs'

    first = await async_client.post(
        url,
        headers=admin_header,
        json={
            'name': 'Первый клуб',
            'city': 'Москва',
            'leader_user_id': str(user.id),
        },
    )
    second = await async_client.post(
        url,
        headers=admin_header,
        json={
            'name': 'Второй клуб',
            'city': 'Тула',
            'leader_user_id': str(admin.id),
        },
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()['leader']['id'] == str(user.id)
    assert second.json()['leader']['id'] == str(admin.id)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'payload',
    [
        {'name': 'Клуб', 'city': 'Москва'},
        {
            'name': 'Клуб',
            'city': 'Москва',
            'leader_user_id': 'не-uuid',
        },
        {
            'name': 'Клуб',
            'city': 'Москва',
            'leader_user_id': '00000000-0000-0000-0000-000000000001',
            'unknown_field': 'лишнее поле',
        },
    ],
)
async def test_create_club_rejects_invalid_body(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    payload: dict[str, str],
) -> None:
    """Некорректное тело запроса отклоняется валидацией."""
    response = await async_client.post(
        f'{API_PREFIX}/clubs',
        headers=admin_header,
        json=payload,
    )

    assert response.status_code == 422
    assert isinstance(response.json()['detail'], list)


def test_clubs_routes_are_in_openapi() -> None:
    """Схема OpenAPI содержит оба маршрута и их ответы."""
    paths = app.openapi()['paths']
    clubs = paths[f'{API_PREFIX}/clubs']

    assert 'get' in clubs
    assert 'post' in clubs
    assert '201' in clubs['post']['responses']
    assert '404' in clubs['post']['responses']
    assert '409' in clubs['post']['responses']
    assert '422' in clubs['post']['responses']


@pytest.mark.asyncio
async def test_create_club_rolls_back_on_membership_conflict(
    async_client: httpx.AsyncClient,
    test_session_factory: async_sessionmaker[AsyncSession],
    admin_header: dict[str, str],
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Конфликт уникального индекса даёт 409 и откатывает клуб."""
    async with test_session_factory() as session:
        existing_club = Club(name='Существующий клуб', city='Тула')
        session.add(existing_club)
        await session.flush()
        session.add(
            ClubMembership(
                user_id=user.id,
                club_id=existing_club.id,
                role=ClubMembershipRole.MEMBER,
            )
        )
        await session.commit()

    # Имитируем устаревший результат предварительной проверки:
    # в БД членство есть, но сервис его не видит до вставки.
    monkeypatch.setattr(
        clubs_service,
        'select',
        lambda entity: select(entity).where(false()),
    )

    response = await async_client.post(
        f'{API_PREFIX}/clubs',
        headers=admin_header,
        json={
            'name': 'Новый клуб',
            'city': 'Москва',
            'leader_user_id': str(user.id),
        },
    )

    assert response.status_code == 409
    assert response.json()['code'] == ErrorCode.CLUB_MEMBERSHIP_ALREADY_EXISTS

    async with test_session_factory() as session:
        club_count = await session.scalar(
            select(func.count()).select_from(Club)
        )
        assert club_count == 1
