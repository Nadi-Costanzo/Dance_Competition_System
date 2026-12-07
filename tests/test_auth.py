import json
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import anyio
import httpx
import pytest
from fastapi import status

from app.auth.jwt import decode_token
from app.constants import API_PREFIX, TOKEN_TYPE
from app.error_codes import ErrorCode
from app.main import app
from app.models.user import User
from tests.constants import TEST_PASSWORD, USER_EMAIL
from tests.helpers import assert_business_error, login_body


@pytest.mark.asyncio
async def test_login_correct_credentials_returns_token(
    async_client: httpx.AsyncClient,
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """Верные учётные данные: ответ 200 и разбираемый токен."""
    user = await create_user()

    response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    data = response.json()

    assert response.status_code == status.HTTP_200_OK
    assert data['token_type'] == TOKEN_TYPE
    payload = decode_token(data['access_token'])
    assert payload['sub'] == str(user.id)
    assert payload['token_version'] == user.token_version


@pytest.mark.asyncio
async def test_login_unknown_email(
    async_client: httpx.AsyncClient,
) -> None:
    """Неизвестный email: -> 401, INVALID_CREDENTIALS.

    Заголовок WWW-Authenticate: Bearer.
    """
    response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    assert_business_error(response, ErrorCode.INVALID_CREDENTIALS)
    assert response.headers['www-authenticate'] == 'Bearer'


@pytest.mark.asyncio
async def test_login_wrong_password_returns_invalid_credentials(
    async_client: httpx.AsyncClient,
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """Неверный пароль: -> 401, INVALID_CREDENTIALS.

    Заголовок WWW-Authenticate: Bearer.
    """
    await create_user(password='another_password')

    response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    assert_business_error(response, ErrorCode.INVALID_CREDENTIALS)
    assert response.headers['www-authenticate'] == 'Bearer'


@pytest.mark.asyncio
async def test_login_disabled_user_returns_account_disabled(
    async_client: httpx.AsyncClient,
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """Отключённый пользователь, верный пароль: -> 403 ACCOUNT_DISABLED.

    Заголовка WWW-Authenticate нет: повторное предъявление
    учётных данных не поможет.
    """
    await create_user(is_active=False)

    response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    assert_business_error(response, ErrorCode.ACCOUNT_DISABLED)
    assert response.headers.get('www-authenticate') is None


@pytest.mark.asyncio
async def test_login_disabled_user_wrong_password(
    async_client: httpx.AsyncClient,
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """Отключённый пользователь, неверный пароль: -> 401 INVALID_CREDENTIALS.

    Сведения о деактивации не сообщаются тому, кто не подтвердил
    владение записью: проверка is_active идёт после пароля.
    """
    await create_user(password='another_password', is_active=False)

    response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    assert_business_error(response, ErrorCode.INVALID_CREDENTIALS)
    assert response.headers['www-authenticate'] == 'Bearer'


@pytest.mark.asyncio
async def test_login_user_without_password_returns_account_not_activated(
    async_client: httpx.AsyncClient,
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """Запись без хеша пароля: -> 401, ACCOUNT_NOT_ACTIVATED.

    Сравнение паролей не выполняется: password_hash равен None.
    """
    await create_user(password=None)

    response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    assert_business_error(response, ErrorCode.ACCOUNT_NOT_ACTIVATED)
    assert response.headers['www-authenticate'] == 'Bearer'


@pytest.mark.asyncio
async def test_invalid_credentials_detail_is_same_for_both_causes(
    async_client: httpx.AsyncClient,
    create_user: Callable[..., Awaitable[User]],
) -> None:
    """Нет записи и неверный пароль: одинаковый ответ.

    Разные тексты позволили бы перебором установить, какие адреса
    зарегистрированы.
    """
    unknown_email_response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )
    await create_user(password='another_password')
    wrong_password_response = await async_client.post(
        f'{API_PREFIX}/auth/login', json=login_body(USER_EMAIL)
    )

    first, second = (
        unknown_email_response.json(),
        wrong_password_response.json(),
    )
    assert first['code'] == second['code'] == ErrorCode.INVALID_CREDENTIALS
    assert first['detail'] == second['detail']


@pytest.mark.asyncio
async def test_change_password_wrong_current_password(
    async_client: httpx.AsyncClient,
    user_header: dict[str, str],
    isolate_auth_password_journal: Path,
) -> None:
    """Введён неверный текущий пароль: -> 401 INVALID_CREDENTIALS."""
    password_request_data = {
        'current_password': 'Wrong_pass',
        'new_password': 'футбол1234',
    }
    response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        json=password_request_data,
        headers=user_header,
    )
    assert_business_error(response, ErrorCode.INVALID_CREDENTIALS)
    assert not await anyio.Path(isolate_auth_password_journal).exists()


@pytest.mark.asyncio
async def test_change_password_same_as_current(
    async_client: httpx.AsyncClient,
    user_header: dict[str, str],
    isolate_auth_password_journal: Path,
) -> None:
    """Новый пароль совпадает с текущим: -> 422 PASSWORD_POLICY_VIOLATION."""
    password_request_data = {
        'current_password': TEST_PASSWORD,
        'new_password': TEST_PASSWORD,
    }
    response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        json=password_request_data,
        headers=user_header,
    )
    assert_business_error(
        response,
        ErrorCode.PASSWORD_POLICY_VIOLATION,
        'Новый пароль не должен совпадать с текущим.',
    )
    assert not await anyio.Path(isolate_auth_password_journal).exists()


@pytest.mark.asyncio
async def test_change_password_rotates_token(
    async_client: httpx.AsyncClient,
    user_token: str,
    user_header: dict[str, str],
) -> None:
    """Смена пароля выдаёт новый токен и инвалидирует старый.

    - Ответ 200 содержит новый access_token.

    - Старый токен отклоняется с кодом TOKEN_VERSION_EXPIRED.

    - Новый токен даёт доступ к защищённому эндпоинту.
    """
    first_password_request_data = {
        'current_password': TEST_PASSWORD,
        'new_password': 'футбол1234',
    }
    first_response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        json=first_password_request_data,
        headers=user_header,
    )
    assert first_response.status_code == status.HTTP_200_OK

    new_token = first_response.json()['access_token']
    second_password_request_data = {
        'current_password': 'футбол1234',
        'new_password': 'Турнир-2026',
    }
    response_with_old_token = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        json=second_password_request_data,
        headers={'Authorization': f'Bearer {user_token}'},
    )
    assert_business_error(
        response_with_old_token, ErrorCode.TOKEN_VERSION_EXPIRED
    )
    response_with_new_token = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        json=second_password_request_data,
        headers={'Authorization': f'Bearer {new_token}'},
    )
    assert response_with_new_token.status_code == status.HTTP_200_OK


@pytest.mark.asyncio
async def test_change_password_writes_journal(
    async_client: httpx.AsyncClient,
    user: User,
    user_header: dict[str, str],
    isolate_auth_password_journal: Path,
) -> None:
    """При смене пароля в тестовый журнал добавляется запись changed."""
    new_password = 'футбол1234'
    response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        headers=user_header,
        json={
            'current_password': TEST_PASSWORD,
            'new_password': new_password,
        },
    )

    assert response.status_code == status.HTTP_200_OK
    assert 'access_token' in response.json()
    text = await anyio.Path(isolate_auth_password_journal).read_text(
        encoding='utf-8',
    )
    lines = text.splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record['action'] == 'changed'
    assert record['user_id'] == str(user.id)
    assert record['email'] == user.email
    assert record['role'] == user.role
    assert record['password'] == new_password


@pytest.mark.asyncio
async def test_change_password_file_failure_after_commit(
    async_client: httpx.AsyncClient,
    user: User,
    user_header: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ошибка файла возникает после смены пароля и отзыва токена."""
    import app.services.users as users_service

    def fail_write(*args: object, **kwargs: object) -> None:
        raise OSError('Тестовая ошибка записи')

    monkeypatch.setattr(
        users_service,
        '_append_user_password',
        fail_write,
    )
    new_password = 'футбол1234'
    response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        headers=user_header,
        json={
            'current_password': TEST_PASSWORD,
            'new_password': new_password,
        },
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
    assert 'access_token' not in data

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


@pytest.mark.asyncio
async def test_changed_password_is_available_to_admin(
    async_client: httpx.AsyncClient,
    admin_header: dict[str, str],
    user: User,
    user_header: dict[str, str],
    isolate_auth_password_journal: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Администратор получает пароль после самостоятельной смены."""
    import app.services.users as users_service

    original_find = users_service._find_latest_user_password

    def find_in_test_journal(
        user_id: uuid.UUID,
        password_file: Path,
    ) -> str | None:
        return original_find(user_id, isolate_auth_password_journal)

    monkeypatch.setattr(
        users_service,
        '_find_latest_user_password',
        find_in_test_journal,
    )
    new_password = 'футбол1234'
    change_response = await async_client.post(
        f'{API_PREFIX}/auth/change-password',
        headers=user_header,
        json={
            'current_password': TEST_PASSWORD,
            'new_password': new_password,
        },
    )
    assert change_response.status_code == status.HTTP_200_OK

    response = await async_client.get(
        f'{API_PREFIX}/users/{user.id}/password',
        headers=admin_header,
    )
    assert response.status_code == status.HTTP_200_OK
    assert response.headers['cache-control'] == 'no-store'
    assert response.json()['password'] == new_password


def test_change_password_openapi_documents_file_error() -> None:
    """OpenAPI описывает ошибку файла при смене пароля."""
    responses = app.openapi()['paths'][f'{API_PREFIX}/auth/change-password'][
        'post'
    ]['responses']

    assert '500' in responses
