from typing import Any

from fastapi import status

from app.schemas.errors import ErrorResponse
from app.schemas.health import (
    HEALTH_DEGRADED_EXAMPLE,
    HEALTH_OK_EXAMPLE,
    HealthResponse,
)

ResponsesDict = dict[int | str, dict[str, Any]]

AUTH_LOGIN_RESPONSES: ResponsesDict = {
    status.HTTP_401_UNAUTHORIZED: {
        'model': ErrorResponse,
        'description': (
            'Неверный адрес или пароль; учётная запись не активирована'
        ),
    },
    status.HTTP_403_FORBIDDEN: {
        'model': ErrorResponse,
        'description': 'Учётная запись отключена',
    },
}

PROTECTED_RESPONSES: ResponsesDict = {
    status.HTTP_401_UNAUTHORIZED: {
        'model': ErrorResponse,
        'description': (
            'Токен отсутствует, не принят'
            ' или выпущен для прежней версии пользователя'
        ),
    },
    status.HTTP_403_FORBIDDEN: {
        'model': ErrorResponse,
        'description': 'Учётная запись отключена',
    },
}

HEALTH_CHECK_RESPONSES: ResponsesDict = {
    status.HTTP_200_OK: {
        'model': HealthResponse,
        'description': 'БД подключена, приложение работает',
        'content': {'application/json': {'example': HEALTH_OK_EXAMPLE}},
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        'model': HealthResponse,
        'description': 'Отсутствует подключение к БД, приложение работает',
        'content': {'application/json': {'example': HEALTH_DEGRADED_EXAMPLE}},
    },
}

CHANGE_PASSWORD_RESPONSES: ResponsesDict = {
    status.HTTP_401_UNAUTHORIZED: {
        'model': ErrorResponse,
        'description': (
            'Токен отсутствует, не принят или выпущен для прежней версии'
            ' пользователя; переданный текущий пароль не совпадает'
        ),
    },
    status.HTTP_403_FORBIDDEN: {
        'model': ErrorResponse,
        'description': 'Учётная запись отключена',
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        'model': ErrorResponse,
        'description': (
            'Новый пароль не соответствует политике — ErrorResponse'
            ' с code PASSWORD_POLICY_VIOLATION. Тело запроса, не прошедшее'
            ' валидацию схемы, даёт HTTPValidationError'
        ),
    },
    status.HTTP_500_INTERNAL_SERVER_ERROR: {
        'model': ErrorResponse,
        'description': (
            'Пароль изменён в БД, но запись в файл не подтверждена'
        ),
    },
}

ADMIN_ONLY_RESPONSES: ResponsesDict = {
    **PROTECTED_RESPONSES,
    status.HTTP_403_FORBIDDEN: {
        'model': ErrorResponse,
        'description': (
            'Учётная запись отключена или у пользователя нет'
            ' прав администратора'
        ),
    },
}

FORCE_LOGOUT_RESPONSES: ResponsesDict = {
    status.HTTP_204_NO_CONTENT: {
        'description': 'Сессии пользователя завершены',
    },
    **ADMIN_ONLY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        'model': ErrorResponse,
        'description': 'Пользователь с указанным id не найден',
    },
}

POST_USERS_RESPONSES: ResponsesDict = {
    **ADMIN_ONLY_RESPONSES,
    status.HTTP_409_CONFLICT: {
        'model': ErrorResponse,
        'description': 'Пользователь с указанным email уже существует',
    },
    status.HTTP_500_INTERNAL_SERVER_ERROR: {
        'model': ErrorResponse,
        'description': 'Ошибка записи пароля в файл',
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        'description': (
            'Запрос, не прошедший валидацию схемы, даёт HTTPValidationError;'
            ' JUDGE_CATEGORY_REQUIRES_CERTIFICATION — категория судейства '
            'указывается только для сертифицированных судей'
        ),
    },
}
UPDATE_USERS_RESPONSES: ResponsesDict = {
    **ADMIN_ONLY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        'model': ErrorResponse,
        'description': 'Пользователь с указанным id не найден',
    },
    status.HTTP_409_CONFLICT: {
        'model': ErrorResponse,
        'description': 'Пользователь с указанным email уже существует',
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        'description': (
            'Запрос, не прошедший валидацию схемы, даёт HTTPValidationError; '
            'JUDGE_CATEGORY_REQUIRES_CERTIFICATION — категория судейства '
            'указывается только для сертифицированных судей; '
            'LAST_ADMIN_PROTECTED — нельзя удалить статус последнего '
            'активного администратора'
        ),
    },
}
GET_USER_PASSWORD_RESPONSES: ResponsesDict = {
    **ADMIN_ONLY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        'model': ErrorResponse,
        'description': 'Пользователь с указанным id не найден',
    },
    status.HTTP_409_CONFLICT: {
        'model': ErrorResponse,
        'description': 'Действующий пароль не найден в файле',
    },
    status.HTTP_500_INTERNAL_SERVER_ERROR: {
        'model': ErrorResponse,
        'description': 'Не удалось прочитать файл паролей',
    },
}
RESET_USER_PASSWORD_RESPONSES: ResponsesDict = {
    **ADMIN_ONLY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        'model': ErrorResponse,
        'description': 'Пользователь с указанным id не найден',
    },
    status.HTTP_500_INTERNAL_SERVER_ERROR: {
        'model': ErrorResponse,
        'description': 'Ошибка записи пароля в файл после сброса',
    },
}
POST_CLUBS_RESPONSES: ResponsesDict = {
    **ADMIN_ONLY_RESPONSES,
    status.HTTP_404_NOT_FOUND: {
        'model': ErrorResponse,
        'description': 'Выбранный руководитель не найден',
    },
    status.HTTP_409_CONFLICT: {
        'model': ErrorResponse,
        'description': 'Выбранный пользователь уже состоит в клубе',
    },
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        'description': (
            'Неактивного пользователя нельзя назначить руководителем '
            '(CLUB_LEADER_INACTIVE); ошибка валидации тела запроса '
            'возвращается в стандартном формате FastAPI'
        ),
    },
}
