from app.error_codes import ErrorCode

ERROR_HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.ACCOUNT_NOT_ACTIVATED: 401,
    ErrorCode.ACCOUNT_DISABLED: 403,
    ErrorCode.INVALID_TOKEN: 401,
    ErrorCode.ACCESS_DENIED: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.EMAIL_ALREADY_EXISTS: 409,
    ErrorCode.TOKEN_VERSION_EXPIRED: 401,
    ErrorCode.PASSWORD_POLICY_VIOLATION: 422,
    ErrorCode.PASSWORD_FILE_WRITE_FAILED: 500,
    ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION: 422,
    ErrorCode.PASSWORD_RECORD_STALE: 409,
    ErrorCode.PASSWORD_FILE_READ_FAILED: 500,
    ErrorCode.LAST_ADMIN_PROTECTED: 422,
    ErrorCode.CLUB_MEMBERSHIP_ALREADY_EXISTS: 409,
    ErrorCode.CLUB_LEADER_INACTIVE: 422,
}

ERROR_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.INVALID_CREDENTIALS: 'Неверный адрес или пароль.',
    ErrorCode.ACCOUNT_NOT_ACTIVATED: (
        'Учётная запись не активирована. Обратитесь к администратору.'
    ),
    ErrorCode.ACCOUNT_DISABLED: (
        'Учётная запись отключена. Обратитесь к администратору.'
    ),
    ErrorCode.INVALID_TOKEN: 'Недействительный токен.',
    ErrorCode.ACCESS_DENIED: 'Доступ запрещён.',
    ErrorCode.NOT_FOUND: 'Объект не найден.',
    ErrorCode.EMAIL_ALREADY_EXISTS: 'Адрес уже занят.',
    ErrorCode.TOKEN_VERSION_EXPIRED: 'Сессия устарела, войдите заново.',
    ErrorCode.PASSWORD_POLICY_VIOLATION: (
        'Пароль не соответствует требованиям безопасности.'
    ),
    ErrorCode.PASSWORD_FILE_WRITE_FAILED: (
        'Запись пароля в журнал не подтверждена.'
    ),
    ErrorCode.JUDGE_CATEGORY_REQUIRES_CERTIFICATION: (
        'Категория судейства указывается только для сертифицированных судей. '
        'Отметьте «Сертифицированный судья» или уберите категорию.'
    ),
    ErrorCode.PASSWORD_RECORD_STALE: (
        'Действующий пароль не найден в журнале или журнал повреждён.'
        ' Проверьте журнал; при необходимости сбросьте пароль.'
    ),
    ErrorCode.PASSWORD_FILE_READ_FAILED: (
        'Не удалось прочитать журнал паролей. '
        'Проверьте доступность файла, права доступа и кодировку UTF-8; '
        'при необходимости обратитесь к системному администратору.'
    ),
    ErrorCode.LAST_ADMIN_PROTECTED: (
        'Нельзя деактивировать последнего активного администратора '
        'или изменить его роль.'
    ),
    ErrorCode.CLUB_MEMBERSHIP_ALREADY_EXISTS: (
        'Выбранный пользователь уже состоит в клубе.'
    ),
    ErrorCode.CLUB_LEADER_INACTIVE: (
        'Неактивного пользователя нельзя назначить руководителем.'
    ),
}


INTEGRITY_ERROR_CODES: dict[str, ErrorCode] = {
    'users.email': ErrorCode.EMAIL_ALREADY_EXISTS,
}


class BusinessError(Exception):
    """Нарушение бизнес-правила. Транслируется в ErrorResponse."""

    def __init__(self, code: ErrorCode, detail: str | None = None) -> None:
        """Сохраняет код и пояснение, определяет HTTP-статус по коду."""
        self.code = code
        self.detail = detail or ERROR_MESSAGES[code]
        self.status_code = ERROR_HTTP_STATUS[code]
        super().__init__(self.detail)


class TokenValidationError(Exception):
    """Универсальное исключение для ошибок валидации токена."""
