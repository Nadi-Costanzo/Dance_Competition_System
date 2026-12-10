from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.config import Settings


def test_jwt_secret_accepts_32_ascii_bytes() -> None:
    """ASCII-ключ длиной 32 байта проходит проверку."""
    settings = Settings(
        jwt_secret_key=SecretStr('a' * 32),
    )

    assert settings.jwt_secret_key.get_secret_value() == 'a' * 32


@pytest.mark.parametrize(
    'secret',
    [
        pytest.param('a' * 31, id='too-short'),
        pytest.param('a' * 32 + 'я', id='non-ascii'),
    ],
)
def test_jwt_secret_rejects_invalid_format(secret: str) -> None:
    """Короткий или не-ASCII ключ не проходит проверку."""
    with pytest.raises(ValidationError):
        Settings(
            jwt_secret_key=SecretStr(secret),
        )


def test_invalid_jwt_secret_is_not_shown_in_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Текст ошибки настройки не раскрывает введённый ключ."""
    test_secret = 'short-test-secret'
    monkeypatch.setenv('DCS_JWT_SECRET_KEY', test_secret)

    with pytest.raises(ValidationError) as error:
        Settings()  # Ключ берётся из тестового окружения.

    assert test_secret not in str(error.value)


def test_password_file_paths_default_to_current_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Без настроек используются прежние относительные пути."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv('DCS_USERS_PASSWORD_FILE', raising=False)
    monkeypatch.delenv('DCS_FIRST_ADMIN_PASSWORD_FILE', raising=False)

    settings = Settings(jwt_secret_key=SecretStr('a' * 32))

    assert settings.users_password_file == Path('users_password.txt')
    assert settings.first_admin_password_file == Path('admin_password.txt')


def test_password_file_paths_can_be_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Пути файлов паролей задаются переменными окружения."""
    monkeypatch.setenv(
        'DCS_USERS_PASSWORD_FILE',
        '/app/data/users_password.txt',
    )
    monkeypatch.setenv(
        'DCS_FIRST_ADMIN_PASSWORD_FILE',
        '/app/data/admin_password.txt',
    )

    settings = Settings(jwt_secret_key=SecretStr('a' * 32))

    assert settings.users_password_file == Path(
        '/app/data/users_password.txt',
    )
    assert settings.first_admin_password_file == Path(
        '/app/data/admin_password.txt',
    )
