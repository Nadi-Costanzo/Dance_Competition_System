import asyncio
import json
import os
import stat
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

import anyio
import httpx
import pytest
from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.attributes import set_committed_value

import app.crud.user as user_crud
import app.services.users as users_service
from app.constants import API_PREFIX, UserRole
from app.error_codes import ErrorCode
from app.exceptions import ERROR_HTTP_STATUS
from app.main import app
from app.models.user import User
from app.schemas.users import UserRead
from app.services.users import _append_user_password
from app.utils.normalize import normalize_for_display, normalize_for_matching
from tests.constants import TEST_PASSWORD, USER_EMAIL
from tests.helpers import assert_business_error, login_body

OTHER_PASSWORD = 'футбол1234'


@pytest.fixture
def password_journal(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """Подменяет путь чтения журнала паролей на временный файл."""
    journal = tmp_path / 'users_password.txt'
    original_find = users_service._find_latest_user_password

    def find_in_test_journal(
        user_id: uuid.UUID,
        password_file: Path,
    ) -> str | None:
        return original_find(user_id, journal)

    monkeypatch.setattr(
        users_service,
        '_find_latest_user_password',
        find_in_test_journal,
    )
    return journal


@pytest.fixture
def writable_password_journal(
    password_journal: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """Подменяет путь записи журнала паролей на временный файл."""
    original_append = users_service._append_user_password

    def append_to_test_journal(
        user_id: uuid.UUID,
        email: str,
        role: UserRole,
        password: str,
        action: str,
        password_file: Path,
    ) -> None:
        original_append(
            user_id=user_id,
            email=email,
            role=role,
            password=password,
            action=action,
            password_file=password_journal,
        )

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        append_to_test_journal,
    )
    return password_journal


@pytest.mark.asyncio
async def test_force_logout_returns_204_and_invalidates_token(
    async_client: httpx.AsyncClient,
    user: User,
    user_header: dict[str, str],
    admin_header: dict[str, str],
) -> None:
    """Инкремент token_version пользователя от имени администратора.

    Ответ: 204, старый токен дает 401 TOKEN_VERSION_EXPIRED.
    """
    force_logout_response = await async_client.post(
        f'{API_PREFIX}/users/{user.id}/force-logout',
        headers=admin_header,
    )
    change_password_response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        json={
            'current_password': TEST_PASSWORD,
            'new_password': OTHER_PASSWORD,
        },
        headers=user_header,
    )
    assert force_logout_response.status_code == status.HTTP_204_NO_CONTENT
    assert not force_logout_response.content
    assert_business_error(
        change_password_response,
        ErrorCode.TOKEN_VERSION_EXPIRED,
    )


@pytest.mark.asyncio
async def test_user_can_login_with_same_password_after_force_logout(
    async_client: httpx.AsyncClient,
    user: User,
    admin_header: dict[str, str],
) -> None:
    """Пользователь успешно логинится после force-logout старым паролем."""
    await async_client.post(
        f'{API_PREFIX}/users/{user.id}/force-logout',
        headers=admin_header,
    )
    response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    assert response.status_code == status.HTTP_200_OK


@pytest.mark.asyncio
async def test_force_logout_denies_regular_user(
    async_client: httpx.AsyncClient,
    user: User,
    user_header: dict[str, str],
) -> None:
    """Инкремент token_version пользователя от имени простого пользователя.

    Отказ:
    - 403 ACCESS_DENIED.
    """
    response = await async_client.post(
        f'{API_PREFIX}/users/{user.id}/force-logout',
        headers=user_header,
    )

    assert_business_error(
        response, ErrorCode.ACCESS_DENIED, 'Требуются права администратора'
    )


@pytest.mark.asyncio
async def test_force_logout_unknown_user_returns_not_found(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
) -> None:
    """Инкремент token_version несуществующего пользователя.

    Отказ:
    - 404 NOT_FOUND.
    """
    some_user_id = uuid.uuid4()
    response = await async_client.post(
        f'{API_PREFIX}/users/{some_user_id}/force-logout',
        headers=admin_header,
    )
    assert_business_error(response, ErrorCode.NOT_FOUND)


@pytest.mark.asyncio
async def test_admin_can_force_logout_self(
    async_client: httpx.AsyncClient,
    admin: User,
    admin_header: dict[str, str],
) -> None:
    """Инкремент token_version администратора от себя.

    Ответ: 204, старый токен дает 401 TOKEN_VERSION_EXPIRED.
    """
    force_logout_response = await async_client.post(
        f'{API_PREFIX}/users/{admin.id}/force-logout',
        headers=admin_header,
    )
    change_password_response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        json={
            'current_password': TEST_PASSWORD,
            'new_password': OTHER_PASSWORD,
        },
        headers=admin_header,
    )
    assert force_logout_response.status_code == status.HTTP_204_NO_CONTENT
    assert not force_logout_response.content
    assert_business_error(
        change_password_response,
        ErrorCode.TOKEN_VERSION_EXPIRED,
    )


@pytest.mark.asyncio
async def test_force_logout_deactivated_user(
    async_client: httpx.AsyncClient,
    create_user: Callable[..., Awaitable[User]],
    admin_header: dict[str, str],
) -> None:
    """Инкремент token_version деактивированного пользователя.

    Ответ: 204.
    """
    deactivated_user = await create_user(is_active=False)
    force_logout_response = await async_client.post(
        f'{API_PREFIX}/users/{deactivated_user.id}/force-logout',
        headers=admin_header,
    )
    assert force_logout_response.status_code == status.HTTP_204_NO_CONTENT
    assert not force_logout_response.content


@pytest.mark.asyncio
async def test_force_logout_route_documents_error_responses() -> None:
    """Спецификация закрытого маршрута документирует отказы зависимости."""
    operation = app.openapi()['paths'][
        f'{API_PREFIX}/users/{{user_id}}/force-logout'
    ]['post']
    responses = operation['responses']
    no_content_key = str(status.HTTP_204_NO_CONTENT)
    assert no_content_key in responses
    assert 'content' not in responses[no_content_key]

    for code in (
        ErrorCode.ACCESS_DENIED,
        ErrorCode.NOT_FOUND,
        ErrorCode.TOKEN_VERSION_EXPIRED,
    ):
        status_key = str(ERROR_HTTP_STATUS[code])
        assert status_key in responses, (
            f'Статус {status_key} не найден в спецификации.'
        )
        schema = responses[status_key]['content']['application/json']
        assert schema['schema']['$ref'].endswith('ErrorResponse'), (
            f'Статус {status_key} не ссылается на ErrorResponse.'
        )


@pytest.mark.asyncio
async def test_get_current_user_profile_return_correct_profile(
    async_client: httpx.AsyncClient,
    user_header: dict[str, str],
    user: User,
) -> None:
    """Ответ успешен и содержит данные текущего профиля."""
    response = await async_client.get(
        f'{API_PREFIX}/users/me',
        headers=user_header,
    )
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data['id'] == str(user.id)
    assert set(data) == set(UserRead.model_fields)
    assert 'password_hash' not in data
    assert 'token_version' not in data


# Текстовые значения,подлежащие нормализации.
_NORMALIZE_FIO = [
    pytest.param(' смирнова ', 'смирнова', id='strips_surrounding_spaces'),
    pytest.param('о   брайен', 'о брайен', id='collapses_inner_spaces'),
    pytest.param('СМИрнова', 'смирнова', id='lowercases_uppercase'),
    pytest.param('Ёшкин', 'ешкин', id='replaces_yo_with_ye'),
    pytest.param('о’брайен', "о'брайен", id='apostrophe_u2019'),
    pytest.param('о‘брайен', "о'брайен", id='apostrophe_u2018'),
    pytest.param('оʼбрайен', "о'брайен", id='apostrophe_u02bc'),
    pytest.param('оʹбрайен', "о'брайен", id='apostrophe_u02b9'),
    pytest.param('с—минова', 'с-минова', id='dash_em'),
    pytest.param('с–минова', 'с-минова', id='dash_en'),
    pytest.param('с‐минова', 'с-минова', id='dash_hyphen'),
    pytest.param('с−минова', 'с-минова', id='dash_minus'),
    pytest.param('с‑минова', 'с-минова', id='dash_non_breaking'),
    pytest.param('сми.рнова', 'смирнова', id='removes_dots'),
    pytest.param('смирн,ова', 'смирнова', id='removes_commas'),
]


@pytest.mark.parametrize(('value', 'normalized_value'), _NORMALIZE_FIO)
def test_normalize_for_matching(value: str, normalized_value: str) -> None:
    """Проверяет случаи нормализации строковыйх значений."""
    assert normalize_for_matching(value) == normalized_value


@pytest.mark.asyncio
async def test_get_users_list_without_is_active_filter(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    admin: User,
) -> None:
    """Запрос списка пользователей без is_active возвращает все записи."""
    deactivated_user = await create_user(
        is_active=False, email='deactivated@user.ru'
    )
    response = await async_client.get(
        f'{API_PREFIX}/users',
        headers=admin_header,
    )
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert len(data) == 2
    ids = {item['id'] for item in data}
    assert ids == {str(admin.id), str(deactivated_user.id)}


@pytest.mark.asyncio
async def test_get_users_list_with_is_active_filter_is_false(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    admin: User,
) -> None:
    """Запрос списка пользователей c is_active=False."""
    deactivated_user = await create_user(
        is_active=False, email='deactivated@user.ru'
    )
    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'is_active': 'false'},
        headers=admin_header,
    )
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert len(data) == 1
    ids = {item['id'] for item in data}
    assert str(deactivated_user.id) in ids
    assert str(admin.id) not in ids


@pytest.mark.asyncio
async def test_get_users_list_with_is_active_and_role_filter(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    admin: User,
    user: User,
) -> None:
    """Запрос списка пользователей c is_active=False."""
    deactivated_user = await create_user(
        is_active=False, email='deactivated@user.ru'
    )
    deactivated_admin = await create_user(
        is_active=False, role=UserRole.ADMIN, email='deactivated@admin.ru'
    )
    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'is_active': 'false', 'role': UserRole.USER},
        headers=admin_header,
    )
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert len(data) == 1
    ids = {item['id'] for item in data}
    assert str(deactivated_user.id) in ids
    assert str(user.id) not in ids
    assert str(admin.id) not in ids
    assert str(deactivated_admin.id) not in ids


@pytest.mark.asyncio
async def test_get_users_is_denied_for_user(
    async_client: httpx.AsyncClient,
    user_header: dict[str, str],
) -> None:
    """Запрос без прав администратора -> 403 ACCESS_DENIED."""
    response = await async_client.get(
        f'{API_PREFIX}/users',
        headers=user_header,
    )
    assert_business_error(
        response, ErrorCode.ACCESS_DENIED, 'Требуются права администратора'
    )


@pytest.mark.asyncio
async def test_get_users_list_ordering_uses_normalize_fio(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    user: User,
) -> None:
    """Список сортируется с учётом регистра и замены ё на е."""
    await create_user(email='second@user.ru', surname='Ешкин')
    await create_user(email='third@user.ru', surname='тестовый')
    await create_user(email='fourth@user.ru', surname='Ёшкин')
    await create_user(email='elizar@user.ru', surname='Елизар')
    await create_user(email='uvarov@user.ru', surname='Уваров')

    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'role': UserRole.USER},
        headers=admin_header,
    )
    assert response.status_code == status.HTTP_200_OK
    data = response.json()

    assert len(data) == 6
    assert data[0]['surname'] == 'Елизар'
    assert {data[1]['surname'], data[2]['surname']} == {'Ешкин', 'Ёшкин'}
    assert {data[3]['surname'], data[4]['surname']} == {'Тестовый', 'тестовый'}
    assert data[5]['surname'] == 'Уваров'
    assert str(user.id) in {item['id'] for item in data[3:5]}


@pytest.mark.asyncio
async def test_get_users__order_is_deterministic(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    user: User,
) -> None:
    """Два последовательных запроса дают одинаковый порядок."""
    await create_user(email='second@user.ru', surname='Ешкин')
    await create_user(email='third@user.ru', surname='тестовый')
    await create_user(email='fourth@user.ru', surname='Ёшкин')
    await create_user(email='elizar@user.ru', surname='Елизар')
    await create_user(email='uvarov@user.ru', surname='Уваров')

    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'role': UserRole.USER},
        headers=admin_header,
    )
    assert response.status_code == status.HTTP_200_OK
    second_response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'role': UserRole.USER},
        headers=admin_header,
    )
    assert second_response.status_code == status.HTTP_200_OK
    assert response.json() == second_response.json()


@pytest.mark.asyncio
@pytest.mark.parametrize('is_certified_judge', [True, False])
async def test_get_users_filters_by_certification(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    admin: User,
    user: User,
    is_certified_judge: bool,
) -> None:
    """Фильтр возвращает пользователей с выбранным признаком сертификации."""
    judge = await create_user(
        email='judge@user.ru',
        is_certified_judge=True,
    )

    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'is_certified_judge': str(is_certified_judge).lower()},
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()

    expected_ids = (
        {str(judge.id)}
        if is_certified_judge
        else {str(admin.id), str(user.id)}
    )
    assert len(data) == len(expected_ids)
    assert {item['id'] for item in data} == expected_ids


@pytest.mark.asyncio
async def test_get_users_returns_bare_array_without_secrets(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
) -> None:
    """Возвращает массив элементов ReadUser.

    В элементах отсутствуют поля password_hash и token_version
    """
    response = await async_client.get(
        f'{API_PREFIX}/users', headers=admin_header
    )
    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert isinstance(data, list)
    assert set(data[0]) == set(UserRead.model_fields)
    assert 'password_hash' not in data[0]
    assert 'token_version' not in data[0]


@pytest.mark.asyncio
async def test_get_users_orders_null_patronymic_first_without_role_filter(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """При одинаковых фамилии и имени отсутствие отчества идёт первым."""
    with_patronymic = await create_user(
        email='with-patronymic@user.ru',
        patronymic='Петрович',
    )
    without_patronymic = await create_user(
        email='without-patronymic@user.ru',
        patronymic=None,
    )

    response = await async_client.get(
        f'{API_PREFIX}/users',
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_200_OK
    assert without_patronymic.patronymic is None
    data = response.json()
    ids = [item['id'] for item in data]

    assert ids.index(str(without_patronymic.id)) < ids.index(
        str(with_patronymic.id)
    )


@pytest.mark.asyncio
async def test_get_users_list_with_is_active_filter_is_true(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    admin: User,
) -> None:
    """Фильтр is_active=true возвращает только активные записи."""
    deactivated_user = await create_user(
        is_active=False,
        email='deactivated@user.ru',
    )

    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'is_active': 'true'},
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert len(data) == 1
    assert data[0]['id'] == str(admin.id)
    assert data[0]['id'] != str(deactivated_user.id)


@pytest.mark.asyncio
async def test_get_users_combines_all_three_filters(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """Три переданных фильтра объединяются через AND."""
    expected_user = await create_user(
        email='matching@user.ru',
        role=UserRole.USER,
        is_active=False,
        is_certified_judge=True,
    )
    await create_user(
        email='wrong-role@user.ru',
        role=UserRole.ADMIN,
        is_active=False,
        is_certified_judge=True,
    )
    await create_user(
        email='wrong-active@user.ru',
        role=UserRole.USER,
        is_active=True,
        is_certified_judge=True,
    )
    await create_user(
        email='wrong-certification@user.ru',
        role=UserRole.USER,
        is_active=False,
        is_certified_judge=False,
    )

    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={
            'role': UserRole.USER,
            'is_active': 'false',
            'is_certified_judge': 'true',
        },
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert len(data) == 1
    assert data[0]['id'] == str(expected_user.id)


@pytest.mark.asyncio
async def test_get_users_rejects_unknown_role(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
) -> None:
    """Неизвестная роль отклоняется стандартной валидацией."""
    response = await async_client.get(
        f'{API_PREFIX}/users',
        params={'role': 'superuser'},
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    data = response.json()
    assert isinstance(data['detail'], list)


@pytest.mark.parametrize(
    ('value', 'expected'),
    [
        pytest.param('СМИрнова', 'СМИрнова', id='preserves_case'),
        pytest.param('Ёшкин', 'Ёшкин', id='preserves_yo'),
        pytest.param('Иванов.', 'Иванов', id='removes_dot'),
        pytest.param('  О’Брайен  ', "О'Брайен", id='normalizes_apostrophe'),
        pytest.param('Иван  Иванович', 'Иван Иванович', id='collapses_spaces'),
    ],
)
def test_normalize_for_display(value: str, expected: str) -> None:
    """Нормализация отображаемого ФИО сохраняет регистр и ё."""
    assert normalize_for_display(value) == expected


def test_append_user_password(tmp_path: Path) -> None:
    """Записи добавляются в файл и сохраняют специальные символы."""
    password_file = tmp_path / 'passwords.txt'

    _append_user_password(
        user_id=uuid.uuid4(),
        email='first@example.com',
        role=UserRole.USER,
        password='first|pass\nword',
        action='created',
        password_file=password_file,
    )
    _append_user_password(
        user_id=uuid.uuid4(),
        email='second@example.com',
        role=UserRole.ADMIN,
        password='second-password',
        action='created',
        password_file=password_file,
    )

    lines = password_file.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 2

    first, second = (json.loads(line) for line in lines)
    assert first['email'] == 'first@example.com'
    assert first['password'] == 'first|pass\nword'
    assert first['role'] == UserRole.USER.value
    assert first['action'] == 'created'
    assert second['email'] == 'second@example.com'
    assert second['password'] == 'second-password'


@pytest.mark.asyncio
async def test_create_user(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Администратор создаёт пользователя; пароль записывается в файл."""
    test_password_file = tmp_path / 'users_password.txt'

    def append_to_test_file(
        user_id: uuid.UUID,
        email: str,
        role: UserRole,
        password: str,
        action: str,
        password_file: Path,
    ) -> None:
        password_file = test_password_file
        _append_user_password(
            user_id=user_id,
            email=email,
            role=role,
            password=password,
            action=action,
            password_file=password_file,
        )

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        append_to_test_file,
    )

    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json={
            'email': '  NEW.USER@example.com  ',
            'surname': '  Ёжова.  ',
            'name': '  Анна  ',
            'patronymic': '   ',
        },
    )

    assert response.status_code == status.HTTP_201_CREATED
    data = response.json()
    user = UserRead.model_validate(data)
    assert user.email == 'new.user@example.com'
    assert user.surname == 'Ёжова'
    assert user.name == 'Анна'
    assert user.patronymic is None
    assert user.role == UserRole.USER
    assert 'password_hash' not in data
    assert 'token_version' not in data
    assert 'generated_password' not in data

    lines = test_password_file.read_text(encoding='utf-8').splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])

    assert record['user_id'] == str(user.id)
    assert record['email'] == user.email
    assert record['role'] == UserRole.USER.value
    assert record['action'] == 'created'

    login_response = await async_client.post(
        f'{API_PREFIX}/auth/login',
        json=login_body(user.email, record['password']),
    )
    assert login_response.status_code == status.HTTP_200_OK


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('field', 'value'),
    [
        pytest.param('surname', '   ', id='empty-surname'),
        pytest.param('name', '...', id='empty-name-after-normalization'),
        pytest.param('surname', 'Ivanov', id='latin-surname'),
        pytest.param('name', 'Анна1', id='digit-in-name'),
        pytest.param('surname', 'А' * 31, id='surname-too-long'),
        pytest.param('patronymic', 123, id='non-string-patronymic'),
        pytest.param('email', 'not-an-email', id='invalid-email'),
        pytest.param('password', 'secret', id='extra-field'),
    ],
)
async def test_create_user_rejects_invalid_input(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: object,
) -> None:
    """Некорректный запрос отклоняется до записи пароля."""

    def unexpected_write(*args: object, **kwargs: object) -> None:
        pytest.fail('Некорректный запрос дошёл до записи файла')

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        unexpected_write,
    )

    body: dict[str, object] = {
        'email': 'new.user@example.com',
        'surname': 'Иванова',
        'name': 'Анна',
    }
    body[field] = value

    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json=body,
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    assert isinstance(response.json()['detail'], list)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('authenticated', 'error_code', 'detail'),
    [
        pytest.param(
            False,
            ErrorCode.INVALID_TOKEN,
            None,
            id='no-token',
        ),
        pytest.param(
            True,
            ErrorCode.ACCESS_DENIED,
            'Требуются права администратора',
            id='regular-user',
        ),
    ],
)
async def test_create_user_requires_admin(
    async_client: httpx.AsyncClient,
    user_header: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    authenticated: bool,
    error_code: ErrorCode,
    detail: str | None,
) -> None:
    """Создание пользователя доступно только администратору."""

    def unexpected_write(*args: object, **kwargs: object) -> None:
        pytest.fail('Запрос без прав дошёл до записи файла')

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        unexpected_write,
    )

    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=user_header if authenticated else {},
        json={
            'email': 'new.user@example.com',
            'surname': 'Иванова',
            'name': 'Анна',
        },
    )

    assert_business_error(response, error_code, detail)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('case', 'error_code'),
    [
        pytest.param(
            'duplicate_email',
            ErrorCode.EMAIL_ALREADY_EXISTS,
            id='duplicate-email',
        ),
        pytest.param(
            'category_without_certification',
            ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION,
            id='category-without-certification',
        ),
    ],
)
async def test_create_user_rejects_business_errors(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    error_code: ErrorCode,
) -> None:
    """Бизнес-ошибки отклоняют создание до записи файла."""

    def unexpected_write(*args: object, **kwargs: object) -> None:
        pytest.fail('Отклонённый запрос дошёл до записи файла')

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        unexpected_write,
    )

    body: dict[str, object] = {
        'email': 'new.user@example.com',
        'surname': 'Иванова',
        'name': 'Анна',
    }

    if case == 'duplicate_email':
        body['email'] = f'  {user.email.upper()}  '
    else:
        body['is_certified_judge'] = False
        body['judge_category'] = 'first'

    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json=body,
    )

    assert_business_error(response, error_code)


@pytest.mark.asyncio
async def test_create_user_when_password_file_write_fails(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    test_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ошибка файла после коммита не отменяет создание пользователя."""

    def fail_write(*args: object, **kwargs: object) -> None:
        raise OSError('Тестовая ошибка записи')

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        fail_write,
    )

    body = {
        'email': 'new.user@example.com',
        'surname': 'Иванова',
        'name': 'Анна',
    }
    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json=body,
    )

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    data = response.json()
    assert data['code'] == ErrorCode.PASSWORD_FILE_WRITE_FAILED

    async with test_session_factory() as session:
        user = await session.scalar(
            select(User).where(User.email == body['email'])
        )

    assert user is not None
    assert data['detail'] == (
        'Пользователь создан в базе. Запись пароля в журнал '
        'не подтверждена — она могла быть выполнена. Проверьте '
        'журнал users_password.txt; если записи нет или журнал '
        'повреждён, восстановите его и при необходимости выполните '
        f'сброс. ID пользователя: {user.id}.'
    )
    assert str(user.id) in data['detail']
    assert 'Пользователь создан' in data['detail']

    retry = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json=body,
    )
    assert_business_error(retry, ErrorCode.EMAIL_ALREADY_EXISTS)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('certified', 'category', 'expected_category'),
    [
        pytest.param(True, 'first', 'first', id='certified-with-category'),
        pytest.param(False, '   ', None, id='empty-category'),
    ],
)
async def test_create_user_accepts_judge_category(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    certified: bool,
    category: str,
    expected_category: str | None,
) -> None:
    """Допустимые сочетания сертификации и категории сохраняются."""

    def skip_file_write(*args: object, **kwargs: object) -> None:
        pass

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        skip_file_write,
    )

    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json={
            'email': 'new.user@example.com',
            'surname': 'Иванова',
            'name': 'Анна',
            'is_certified_judge': certified,
            'judge_category': category,
        },
    )

    assert response.status_code == status.HTTP_201_CREATED
    data = response.json()
    assert data['is_certified_judge'] is certified
    assert data['judge_category'] == expected_category


@pytest.mark.asyncio
async def test_create_user_email_conflict_at_database(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Уникальный индекс защищает email, если проверка пропустила дубль."""

    async def pretend_email_is_available(
        session: AsyncSession,
        email: str,
    ) -> User | None:
        return None

    def unexpected_write(*args: object, **kwargs: object) -> None:
        pytest.fail('Конфликт email дошёл до записи файла')

    monkeypatch.setattr(
        users_service,
        'get_user_by_email',
        pretend_email_is_available,
    )
    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        unexpected_write,
    )

    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json={
            'email': user.email,
            'surname': 'Иванова',
            'name': 'Анна',
        },
    )

    assert_business_error(response, ErrorCode.EMAIL_ALREADY_EXISTS)


def test_create_user_openapi_responses() -> None:
    """OpenAPI описывает успешный ответ и отказы создания пользователя."""
    schema = app.openapi()
    responses = schema['paths'][f'{API_PREFIX}/users']['post']['responses']

    for status_code in ('201', '401', '403', '409', '422', '500'):
        assert status_code in responses

    description_422 = responses['422']['description']
    assert 'HTTPValidationError' in description_422
    assert 'JUDGE_CATEGORY_REQUIRES_CERTIFICATION' in description_422


@pytest.mark.asyncio
async def test_update_user_changes_only_submitted_fields(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """PATCH изменяет переданное поле и сохраняет остальные."""
    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={'name': '  Анна  '},
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    updated = UserRead.model_validate(data)

    assert updated.id == user.id
    assert updated.name == 'Анна'
    assert updated.surname == user.surname
    assert updated.email == user.email
    assert 'password_hash' not in data
    assert 'token_version' not in data

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.name == 'Анна'
    assert saved.surname == user.surname
    assert saved.email == user.email
    assert saved.token_version == user.token_version


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('clear_fields', 'expected_patronymic', 'expected_category'),
    [
        pytest.param(False, 'Ивановна', 'first', id='fields-omitted'),
        pytest.param(True, None, None, id='fields-cleared'),
    ],
)
async def test_update_user_omitted_and_null_fields(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    clear_fields: bool,
    expected_patronymic: str | None,
    expected_category: str | None,
) -> None:
    """Пропущенные поля сохраняются, явно переданный null очищает их."""
    async with test_session_factory() as session:
        saved = await session.get(User, user.id)
        assert saved is not None
        saved.patronymic = 'Ивановна'
        saved.is_certified_judge = True
        saved.judge_category = 'first'
        await session.commit()

    body: dict[str, object] = {'name': 'Анна'}
    if clear_fields:
        body['patronymic'] = None
        body['judge_category'] = None

    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json=body,
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data['patronymic'] == expected_patronymic
    assert data['judge_category'] == expected_category
    assert data['is_certified_judge'] is True

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.patronymic == expected_patronymic
    assert saved.judge_category == expected_category


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'clear_category',
    [
        pytest.param(False, id='category-remains'),
        pytest.param(True, id='category-cleared'),
    ],
)
async def test_update_user_removing_certification(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    clear_category: bool,
) -> None:
    """Сертификацию нельзя снять, пока остаётся категория."""
    async with test_session_factory() as session:
        saved = await session.get(User, user.id)
        assert saved is not None
        saved.is_certified_judge = True
        saved.judge_category = 'first'
        await session.commit()

    body: dict[str, object] = {
        'is_certified_judge': False,
        'name': 'Анна',
    }
    if clear_category:
        body['judge_category'] = None

    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json=body,
    )

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    if clear_category:
        assert response.status_code == status.HTTP_200_OK
        assert saved.is_certified_judge is False
        assert saved.judge_category is None
        assert saved.name == 'Анна'
    else:
        assert_business_error(
            response,
            ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION,
        )
        assert saved.is_certified_judge is True
        assert saved.judge_category == 'first'
        assert saved.name == user.name


@pytest.mark.asyncio
async def test_update_user_deactivation_invalidates_old_token(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Деактивация отзывает старый токен даже после повторной активации."""
    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={'is_active': False},
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.json()['is_active'] is False

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.token_version == user.token_version + 1

    old_token_response = await async_client.get(
        f'{API_PREFIX}/users/me',
        headers=user_header,
    )
    assert_business_error(old_token_response, ErrorCode.TOKEN_VERSION_EXPIRED)

    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={'is_active': True},
    )
    assert response.status_code == status.HTTP_200_OK
    assert response.json()['is_active'] is True

    old_token_response = await async_client.get(
        f'{API_PREFIX}/users/me',
        headers=user_header,
    )
    assert_business_error(old_token_response, ErrorCode.TOKEN_VERSION_EXPIRED)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('field', 'value'),
    [
        pytest.param('is_active', None, id='null-is-active'),
        pytest.param('email', None, id='null-email'),
        pytest.param('surname', None, id='null-surname'),
        pytest.param('name', None, id='null-name'),
        pytest.param('role', None, id='null-role'),
        pytest.param('is_certified_judge', None, id='null-certification'),
        pytest.param('password', 'secret', id='extra-password'),
        pytest.param('reset_password', True, id='extra-reset-password'),
    ],
)
async def test_update_user_rejects_invalid_fields(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    field: str,
    value: object,
) -> None:
    """Недопустимый null и лишние поля отклоняются схемой."""
    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={field: value},
    )

    assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    errors = response.json()['detail']
    assert isinstance(errors, list)
    assert any(error['loc'][-1] == field for error in errors)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'case',
    [
        pytest.param('new', id='new-email'),
        pytest.param('same', id='same-email'),
        pytest.param('duplicate', id='another-users-email'),
    ],
)
async def test_update_user_email(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    admin: User,
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    case: str,
) -> None:
    """Email нормализуется; адрес другого пользователя не принимается."""
    if case == 'new':
        submitted_email = '  NEW.USER@example.com  '
        expected_email = 'new.user@example.com'
    elif case == 'same':
        submitted_email = f'  {user.email.upper()}  '
        expected_email = user.email
    else:
        submitted_email = admin.email
        expected_email = user.email

    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={'email': submitted_email},
    )

    if case == 'duplicate':
        assert_business_error(response, ErrorCode.EMAIL_ALREADY_EXISTS)
    else:
        assert response.status_code == status.HTTP_200_OK
        assert response.json()['email'] == expected_email

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.email == expected_email


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('case', 'error_code'),
    [
        pytest.param('no_token', ErrorCode.INVALID_TOKEN, id='no-token'),
        pytest.param(
            'regular_user', ErrorCode.ACCESS_DENIED, id='regular-user'
        ),
        pytest.param('unknown_user', ErrorCode.NOT_FOUND, id='unknown-user'),
    ],
)
async def test_update_user_access_and_not_found(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user_header: dict[str, str],
    user: User,
    case: str,
    error_code: ErrorCode,
) -> None:
    """PATCH доступен администратору и требует существующий ID."""
    user_id = uuid.uuid4() if case == 'unknown_user' else user.id

    if case == 'no_token':
        headers: dict[str, str] = {}
        detail = None
    elif case == 'regular_user':
        headers = user_header
        detail = 'Требуются права администратора'
    else:
        headers = admin_header
        detail = f'Пользователь {user_id} не найден.'

    response = await async_client.patch(
        f'{API_PREFIX}/users/{user_id}',
        headers=headers,
        json={'name': 'Анна'},
    )

    assert_business_error(response, error_code, detail)


@pytest.mark.asyncio
async def test_update_user_email_conflict_at_database(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    admin: User,
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """База отклоняет занятый email, пропущенный проверкой сервиса."""

    async def pretend_email_is_available(
        session: AsyncSession,
        email: str,
    ) -> User | None:
        return None

    monkeypatch.setattr(
        users_service,
        'get_user_by_email',
        pretend_email_is_available,
    )

    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={'email': admin.email},
    )

    assert_business_error(response, ErrorCode.EMAIL_ALREADY_EXISTS)

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.email == user.email


def test_update_user_openapi_responses() -> None:
    """OpenAPI описывает успешный ответ и отказы изменения пользователя."""
    schema = app.openapi()
    path = f'{API_PREFIX}/users/{{user_id}}'
    responses = schema['paths'][path]['patch']['responses']

    for status_code in ('200', '401', '403', '404', '409', '422'):
        assert status_code in responses

    description_422 = responses['422']['description']
    assert 'HTTPValidationError' in description_422
    assert 'JUDGE_CATEGORY_REQUIRES_CERTIFICATION' in description_422
    assert 'LAST_ADMIN_PROTECTED' in description_422


def test_update_user_openapi_non_nullable_fields() -> None:
    """Неочищаемые поля необязательны, но не допускают null."""
    schema = app.openapi()
    update_schema = schema['components']['schemas']['UserUpdate']
    properties = update_schema['properties']

    fields = (
        'is_active',
        'email',
        'surname',
        'name',
        'role',
        'is_certified_judge',
    )

    for field in fields:
        field_schema = properties[field]

        assert field not in update_schema.get('required', [])
        assert field_schema.get('type') != 'null'
        assert not any(
            option.get('type') == 'null'
            for option in field_schema.get('anyOf', [])
        )
        assert field_schema.get('default', 'not-set') is not None


@pytest.mark.asyncio
async def test_update_user_rechecks_category_in_database(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """UPDATE не добавляет категорию без текущей сертификации в БД."""
    original_get_user = user_crud.get_user_by_id

    async def get_user_with_stale_certification(
        session: AsyncSession,
        user_id: uuid.UUID,
        *,
        refresh: bool = False,
    ) -> User | None:
        found = await original_get_user(session, user_id, refresh=refresh)
        if found is not None and not refresh:
            # Имитируем устаревшее состояние в памяти:
            # в базе сертификация по-прежнему отсутствует.
            set_committed_value(found, 'is_certified_judge', True)
        return found

    monkeypatch.setattr(
        users_service,
        'get_user_by_id',
        get_user_with_stale_certification,
    )

    response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={'judge_category': 'first'},
    )

    assert_business_error(
        response,
        ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION,
    )

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.is_certified_judge is False
    assert saved.judge_category is None


@pytest.mark.asyncio
async def test_get_user_password(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    password_journal: Path,
) -> None:
    """Администратор получает последнюю действующую запись."""
    for password in ('old-password', TEST_PASSWORD):
        _append_user_password(
            user_id=user.id,
            email=user.email,
            role=UserRole(user.role),
            password=password,
            action='created',
            password_file=password_journal,
        )

    response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_200_OK
    assert response.headers['cache-control'] == 'no-store'
    data = response.json()
    assert data['email'] == user.email
    assert data['role'] == user.role
    assert data['password'] == TEST_PASSWORD


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'write_stale_record',
    [
        pytest.param(False, id='no-record'),
        pytest.param(True, id='password-does-not-match-hash'),
    ],
)
async def test_get_user_password_rejects_stale_record(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    password_journal: Path,
    write_stale_record: bool,
) -> None:
    """Отсутствующий или недействующий пароль не выдаётся."""
    if write_stale_record:
        _append_user_password(
            user_id=user.id,
            email=user.email,
            role=UserRole(user.role),
            password='wrong-password',
            action='created',
            password_file=password_journal,
        )

    response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )

    assert_business_error(response, ErrorCode.PASSWORD_RECORD_STALE)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('case', 'error_code'),
    [
        pytest.param('no_token', ErrorCode.INVALID_TOKEN, id='no-token'),
        pytest.param(
            'regular_user', ErrorCode.ACCESS_DENIED, id='regular-user'
        ),
        pytest.param('unknown_user', ErrorCode.NOT_FOUND, id='unknown-user'),
    ],
)
async def test_get_user_password_access(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user_header: dict[str, str],
    user: User,
    password_journal: Path,
    case: str,
    error_code: ErrorCode,
) -> None:
    """Пароль доступен только администратору для существующего пользователя."""
    user_id = uuid.uuid4() if case == 'unknown_user' else user.id

    if case == 'no_token':
        headers: dict[str, str] = {}
        detail = None
    elif case == 'regular_user':
        headers = user_header
        detail = 'Требуются права администратора'
    else:
        headers = admin_header
        detail = f'Пользователь {user_id} не найден.'

    response = await async_client.get(
        f'{API_PREFIX}/users/{user_id}/password',
        headers=headers,
    )

    assert_business_error(response, error_code, detail)


@pytest.mark.asyncio
async def test_get_user_password_after_profile_change(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    password_journal: Path,
) -> None:
    """Смена email и роли не теряет связь с записью пароля."""
    _append_user_password(
        user_id=user.id,
        email=user.email,
        role=UserRole(user.role),
        password=TEST_PASSWORD,
        action='created',
        password_file=password_journal,
    )

    update_response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={
            'email': 'changed@example.com',
            'role': 'admin',
        },
    )
    assert update_response.status_code == status.HTTP_200_OK

    response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data['email'] == 'changed@example.com'
    assert data['role'] == 'admin'
    assert data['password'] == TEST_PASSWORD


@pytest.mark.asyncio
async def test_reset_user_password(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    writable_password_journal: Path,
) -> None:
    """Сброс записывает новый пароль и отзывает старый токен."""
    response = await async_client.post(
        f'{API_PREFIX}/users/{user.id}/reset-password',
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert 'password' not in data
    assert 'password_hash' not in data
    assert 'token_version' not in data

    journal_text = await anyio.Path(writable_password_journal).read_text(
        encoding='utf-8',
    )
    lines = journal_text.splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record['user_id'] == str(user.id)
    assert record['action'] == 'reset'
    new_password = record['password']

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.token_version == user.token_version + 1

    old_token_response = await async_client.get(
        f'{API_PREFIX}/users/me',
        headers=user_header,
    )
    assert_business_error(old_token_response, ErrorCode.TOKEN_VERSION_EXPIRED)

    old_login = await async_client.post(
        f'{API_PREFIX}/auth/login',
        json=login_body(user.email, TEST_PASSWORD),
    )
    assert_business_error(old_login, ErrorCode.INVALID_CREDENTIALS)

    new_login = await async_client.post(
        f'{API_PREFIX}/auth/login',
        json=login_body(user.email, new_password),
    )
    assert new_login.status_code == status.HTTP_200_OK

    password_response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )
    assert password_response.status_code == status.HTTP_200_OK
    assert password_response.json()['password'] == new_password


@pytest.mark.asyncio
async def test_reset_user_password_when_file_write_fails(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ошибка файла не отменяет уже зафиксированный сброс."""

    def fail_write(*args: object, **kwargs: object) -> None:
        raise OSError('Тестовая ошибка записи')

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        fail_write,
    )

    response = await async_client.post(
        f'{API_PREFIX}/users/{user.id}/reset-password',
        headers=admin_header,
    )

    assert response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR
    data = response.json()
    assert data['code'] == ErrorCode.PASSWORD_FILE_WRITE_FAILED
    assert str(user.id) in data['detail']
    assert data['detail'] == (
        'Пароль изменён в базе. Запись в журнал не подтверждена — '
        'она могла быть выполнена. Проверьте журнал '
        'users_password.txt; если записи нет или журнал повреждён, '
        'восстановите его и при необходимости выполните сброс. '
        f'ID пользователя: {user.id}.'
    )
    async with test_session_factory() as session:
        saved = await session.get(User, user.id)
    assert saved is not None
    assert saved.password_hash != user.password_hash
    assert saved.token_version == user.token_version + 1

    old_token_response = await async_client.get(
        f'{API_PREFIX}/users/me',
        headers=user_header,
    )
    assert_business_error(old_token_response, ErrorCode.TOKEN_VERSION_EXPIRED)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ('case', 'error_code'),
    [
        pytest.param('no_token', ErrorCode.INVALID_TOKEN, id='no-token'),
        pytest.param(
            'regular_user', ErrorCode.ACCESS_DENIED, id='regular-user'
        ),
        pytest.param('unknown_user', ErrorCode.NOT_FOUND, id='unknown-user'),
    ],
)
async def test_reset_user_password_access(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user_header: dict[str, str],
    user: User,
    test_session_factory: async_sessionmaker[AsyncSession],
    writable_password_journal: Path,
    case: str,
    error_code: ErrorCode,
) -> None:
    """Сброс доступен только администратору для существующего пользователя."""
    user_id = uuid.uuid4() if case == 'unknown_user' else user.id

    if case == 'no_token':
        headers: dict[str, str] = {}
        detail = None
    elif case == 'regular_user':
        headers = user_header
        detail = 'Требуются права администратора'
    else:
        headers = admin_header
        detail = f'Пользователь {user_id} не найден.'

    response = await async_client.post(
        f'{API_PREFIX}/users/{user_id}/reset-password',
        headers=headers,
    )

    assert_business_error(response, error_code, detail)

    async with test_session_factory() as session:
        saved = await session.get(User, user.id)

    assert saved is not None
    assert saved.password_hash == user.password_hash
    assert saved.token_version == user.token_version
    assert not await anyio.Path(writable_password_journal).exists()


@pytest.mark.asyncio
async def test_get_user_password_with_corrupted_journal(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    password_journal: Path,
) -> None:
    """Повреждённая строка журнала не приводит к выдаче пароля."""
    await anyio.Path(password_journal).write_text(
        '{"user_id": "incomplete',
        encoding='utf-8',
    )

    response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )

    assert_business_error(response, ErrorCode.PASSWORD_RECORD_STALE)


@pytest.mark.asyncio
async def test_get_user_password_when_file_cannot_be_read(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ошибка доступа к файлу возвращает отдельную ошибку сервера."""

    def fail_read(*args: object, **kwargs: object) -> None:
        raise PermissionError('Тестовая ошибка доступа')

    monkeypatch.setattr(
        users_service,
        '_find_latest_user_password',
        fail_read,
    )

    response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )

    assert_business_error(response, ErrorCode.PASSWORD_FILE_READ_FAILED)


@pytest.mark.asyncio
async def test_get_user_password_with_invalid_encoding(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    password_journal: Path,
) -> None:
    """Файл не в UTF-8 возвращает ошибку чтения."""
    await anyio.Path(password_journal).write_bytes(b'\xff')

    response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )

    assert_business_error(response, ErrorCode.PASSWORD_FILE_READ_FAILED)


def test_password_routes_openapi_responses() -> None:
    """OpenAPI описывает ответы выдачи и сброса пароля."""
    paths = app.openapi()['paths']
    password_path = f'{API_PREFIX}/users/{{user_id}}/password'
    reset_path = f'{API_PREFIX}/users/{{user_id}}/reset-password'

    password_responses = paths[password_path]['get']['responses']
    reset_responses = paths[reset_path]['post']['responses']

    for status_code in ('200', '401', '403', '404', '409', '500'):
        assert status_code in password_responses

    for status_code in ('200', '401', '403', '404', '500'):
        assert status_code in reset_responses


def test_append_user_password_flushes_and_syncs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Запись передаётся в файл до вызова fsync."""
    journal = tmp_path / 'users_password.txt'
    user_id = uuid.uuid4()
    real_fsync = os.fsync
    synced_records: list[dict[str, object]] = []

    def check_fsync(file_descriptor: int) -> None:
        text = journal.read_text(encoding='utf-8')
        record = json.loads(text)
        synced_records.append(record)
        real_fsync(file_descriptor)

    monkeypatch.setattr(os, 'fsync', check_fsync)

    _append_user_password(
        user_id=user_id,
        email='user@example.com',
        role=UserRole.USER,
        password='test-password',
        action='created',
        password_file=journal,
    )

    assert len(synced_records) == 1
    assert synced_records[0]['user_id'] == str(user_id)
    assert synced_records[0]['password'] == 'test-password'


@pytest.mark.asyncio
async def test_user_responses_include_utc_timestamps(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
) -> None:
    """Список и PATCH возвращают временные метки с UTC-смещением."""
    list_response = await async_client.get(
        f'{API_PREFIX}/users',
        headers=admin_header,
    )
    assert list_response.status_code == status.HTTP_200_OK
    user_data = next(
        item for item in list_response.json() if item['id'] == str(user.id)
    )
    patch_response = await async_client.patch(
        f'{API_PREFIX}/users/{user.id}',
        headers=admin_header,
        json={'name': 'Анна'},
    )
    assert patch_response.status_code == status.HTTP_200_OK
    for data in (user_data, patch_response.json()):
        for field in ('created_at', 'updated_at'):
            value = data[field]
            assert value.endswith(('Z', '+00:00'))
            assert datetime.fromisoformat(value).utcoffset() == UTC.utcoffset(
                None
            )
    source_time = datetime.fromisoformat('2026-01-15T12:00:00+03:00')
    schema = UserRead.model_validate(user).model_copy(
        update={'created_at': source_time},
    )
    serialized = schema.model_dump(mode='json')
    assert serialized['created_at'].endswith(('Z', '+00:00'))
    assert datetime.fromisoformat(serialized['created_at']) == (
        datetime.fromisoformat('2026-01-15T09:00:00+00:00')
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'changes',
    [
        pytest.param({'is_active': False}, id='deactivate'),
        pytest.param({'role': 'user'}, id='remove-admin-role'),
    ],
)
async def test_update_rejects_removing_last_active_admin(
    async_client: httpx.AsyncClient,
    admin: User,
    admin_header: dict[str, str],
    test_session_factory: async_sessionmaker[AsyncSession],
    changes: dict[str, object],
) -> None:
    """Последнего активного администратора нельзя отключить или разжаловать."""
    response = await async_client.patch(
        f'{API_PREFIX}/users/{admin.id}',
        headers=admin_header,
        json=changes,
    )

    assert_business_error(response, ErrorCode.LAST_ADMIN_PROTECTED)

    async with test_session_factory() as session:
        saved = await session.get(User, admin.id)

    assert saved is not None
    assert saved.role == UserRole.ADMIN
    assert saved.is_active is True
    assert saved.token_version == admin.token_version


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'changes',
    [
        pytest.param({'is_active': False}, id='deactivate'),
        pytest.param({'role': 'user'}, id='remove-admin-role'),
    ],
)
async def test_update_allows_removing_admin_when_another_exists(
    async_client: httpx.AsyncClient,
    admin: User,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    test_session_factory: async_sessionmaker[AsyncSession],
    changes: dict[str, object],
) -> None:
    """Администратора можно изменить, если остаётся другой активный."""
    other_admin = await create_user(
        email='another-admin@example.com',
        role=UserRole.ADMIN,
    )

    response = await async_client.patch(
        f'{API_PREFIX}/users/{admin.id}',
        headers=admin_header,
        json=changes,
    )

    assert response.status_code == status.HTTP_200_OK

    async with test_session_factory() as session:
        saved = await session.get(User, admin.id)
        remaining = await session.get(User, other_admin.id)

    assert saved is not None
    assert remaining is not None
    assert remaining.role == UserRole.ADMIN
    assert remaining.is_active is True

    if 'is_active' in changes:
        assert saved.is_active is False
        assert saved.token_version == admin.token_version + 1
    else:
        assert saved.role == UserRole.USER


@pytest.mark.asyncio
async def test_inactive_admin_does_not_allow_removing_last_active_admin(
    async_client: httpx.AsyncClient,
    admin: User,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    test_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Отключённый администратор не заменяет последнего активного."""
    await create_user(
        email='inactive-admin@example.com',
        role=UserRole.ADMIN,
        is_active=False,
    )

    response = await async_client.patch(
        f'{API_PREFIX}/users/{admin.id}',
        headers=admin_header,
        json={'is_active': False},
    )

    assert_business_error(response, ErrorCode.LAST_ADMIN_PROTECTED)

    async with test_session_factory() as session:
        saved = await session.get(User, admin.id)

    assert saved is not None
    assert saved.is_active is True
    assert saved.token_version == admin.token_version


@pytest.mark.asyncio
async def test_concurrent_updates_preserve_one_active_admin(
    async_client: httpx.AsyncClient,
    admin: User,
    admin_header: dict[str, str],
    create_user: Callable[..., Awaitable[User]],
    test_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Два параллельных PATCH не отключают обоих администраторов."""
    other_admin = await create_user(
        email='second-admin@example.com',
        role=UserRole.ADMIN,
    )

    original_update = user_crud.update_user_fields
    both_ready = asyncio.Event()
    arrivals = 0

    async def synchronized_update(
        session: AsyncSession,
        user_id: uuid.UUID,
        data: dict[str, object],
    ) -> User | None:
        nonlocal arrivals
        arrivals += 1
        if arrivals == 2:
            both_ready.set()

        await asyncio.wait_for(both_ready.wait(), timeout=5)
        return await original_update(session, user_id, data)

    monkeypatch.setattr(
        users_service,
        'update_user_fields',
        synchronized_update,
    )

    first, second = await asyncio.gather(
        async_client.patch(
            f'{API_PREFIX}/users/{admin.id}',
            headers=admin_header,
            json={'is_active': False},
        ),
        async_client.patch(
            f'{API_PREFIX}/users/{other_admin.id}',
            headers=admin_header,
            json={'is_active': False},
        ),
    )

    assert sorted([first.status_code, second.status_code]) == [200, 422]
    rejected = first if first.status_code == 422 else second
    assert_business_error(rejected, ErrorCode.LAST_ADMIN_PROTECTED)

    async with test_session_factory() as session:
        first_saved = await session.get(User, admin.id)
        second_saved = await session.get(User, other_admin.id)

    assert first_saved is not None
    assert second_saved is not None
    assert sum((first_saved.is_active, second_saved.is_active)) == 1


@pytest.mark.skipif(
    os.name != 'posix',
    reason='Права 0o600 проверяются только на POSIX',
)
@pytest.mark.parametrize(
    'file_kind',
    [
        pytest.param('first_admin', id='first-admin'),
        pytest.param('journal', id='journal'),
    ],
)
@pytest.mark.parametrize(
    'already_exists',
    [
        pytest.param(False, id='new-file'),
        pytest.param(True, id='existing-file'),
    ],
)
def test_password_file_has_owner_only_permissions(
    tmp_path: Path,
    file_kind: str,
    already_exists: bool,
) -> None:
    """Новые и существующие файлы паролей получают права 0o600."""
    password_file = tmp_path / 'password.txt'

    if already_exists:
        password_file.write_text('old', encoding='utf-8')
        password_file.chmod(0o644)

    if file_kind == 'first_admin':
        users_service._save_temporary_password(
            'test-password',
            password_file,
        )
    else:
        _append_user_password(
            user_id=uuid.uuid4(),
            email='user@example.com',
            role=UserRole.USER,
            password='test-password',
            action='created',
            password_file=password_file,
        )

    assert stat.S_IMODE(password_file.stat().st_mode) == 0o600


@pytest.mark.asyncio
async def test_password_journal_uses_configured_path(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    isolate_auth_password_journal: Path,
) -> None:
    """Создание и выдача пароля используют настроенный путь журнала."""
    response = await async_client.post(
        f'{API_PREFIX}/users',
        headers=admin_header,
        json={
            'email': 'configured-path@example.com',
            'surname': 'Иванова',
            'name': 'Анна',
        },
    )

    assert response.status_code == status.HTTP_201_CREATED
    user_id = response.json()['id']
    assert await anyio.Path(isolate_auth_password_journal).exists()

    password_response = await async_client.get(
        f'{API_PREFIX}/users/{user_id}/password',
        headers=admin_header,
    )

    assert password_response.status_code == status.HTTP_200_OK
    assert password_response.json()['password']
