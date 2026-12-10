from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _resolve_app_version() -> str:
    """Возвращает значение version из метаданных приложения.

    При отсутствии установленного пакета (окружение не синхронизировано)
    возвращает '0.0.0+unknown', чтобы импорт конфига не падал.
    """
    try:
        return version('dcs')
    except PackageNotFoundError:  # окружение не синхронизировано
        return '0.0.0+unknown'


class Settings(BaseSettings):
    """Настройки приложения."""

    model_config = SettingsConfigDict(
        env_file='.env',
        env_prefix='DCS_',
        hide_input_in_errors=True,
    )

    app_name: str = 'Dance Competition System'
    app_description: str = 'Dance Competition System API'
    app_version: str = _resolve_app_version()
    database_url: str = 'sqlite+aiosqlite:///./dcs.db'
    log_level: str = 'INFO'
    log_dir: Path = Path('logs')
    root_path: str = ''
    jwt_secret_key: SecretStr
    users_password_file: Path = Path('users_password.txt')
    first_admin_password_file: Path = Path('admin_password.txt')

    @field_validator('jwt_secret_key')
    @classmethod
    def validate_jwt_secret_key(cls, value: SecretStr) -> SecretStr:
        """Проверяет формат и минимальную длину ключа JWT."""
        secret = value.get_secret_value()

        if not secret.isascii() or len(secret.encode('utf-8')) < 32:
            raise ValueError(
                'JWT-ключ должен содержать только ASCII '
                'и быть не короче 32 байт.'
            )

        return value


settings = Settings()
