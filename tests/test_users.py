import uuid
from collections.abc import Awaitable, Callable

import httpx
import pytest
from fastapi import status

from app.constants import API_PREFIX, UserRole
from app.error_codes import ErrorCode
from app.exceptions import ERROR_HTTP_STATUS
from app.main import app
from app.models.user import User
from app.schemas.users import UserRead
from app.utils.normalize import normalize_for_display, normalize_for_matching
from tests.constants import TEST_PASSWORD, USER_EMAIL
from tests.helpers import assert_business_error, login_body

OTHER_PASSWORD = 'футбол1234'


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
