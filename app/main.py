from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.api import auth, clubs, health, users
from app.config import settings
from app.constants import API_PREFIX
from app.database import AsyncSessionLocal, async_engine, initialize_database
from app.exceptions import (
    ERROR_HTTP_STATUS,
    ERROR_MESSAGES,
    INTEGRITY_ERROR_CODES,
    BusinessError,
)
from app.logging_config import get_logger, setup_logging
from app.schemas.errors import ErrorResponse
from app.services.users import ensure_first_admin

setup_logging()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    """Управляет ресурсами приложения при его запуске и остановке."""
    logger.info('Запуск приложения...')
    try:
        try:
            logger.info('Инициализация БД.')
            await initialize_database(async_engine)
            logger.info('БД успешно инициализирована.')
        except Exception:
            logger.exception(
                'Приложение не запущено: ошибка инициализации БД.'
            )
            raise
        try:
            async with AsyncSessionLocal() as session:
                await ensure_first_admin(
                    session,
                    settings.first_admin_password_file,
                )
        except Exception:
            logger.exception(
                'Приложение не запущено: '
                'ошибка создания первого администратора.'
            )
            raise
        yield
        logger.info('Завершение работы приложения.')
    finally:
        await async_engine.dispose()


app = FastAPI(
    title=settings.app_name,
    description=settings.app_description,
    version=settings.app_version,
    root_path=settings.root_path,
    lifespan=lifespan,
)

api_router = APIRouter(prefix=API_PREFIX)
api_router.include_router(health.router, tags=['Health'])
api_router.include_router(auth.router, prefix='/auth', tags=['Auth'])
api_router.include_router(users.router, prefix='/users', tags=['Users'])
api_router.include_router(clubs.router, prefix='/clubs', tags=['Clubs'])

app.include_router(api_router)


@app.exception_handler(BusinessError)
async def business_error_handler(
    _request: Request, error: BusinessError
) -> JSONResponse:
    """Собирает кастомный ответ для ошибок бизнес-логики."""
    content = ErrorResponse(code=error.code, detail=error.detail).model_dump(
        mode='json'
    )
    headers = (
        {'WWW-Authenticate': 'Bearer'}
        if error.status_code == status.HTTP_401_UNAUTHORIZED
        else None
    )
    return JSONResponse(
        content=content, status_code=error.status_code, headers=headers
    )


@app.exception_handler(IntegrityError)
async def integrity_error_handler(
    _request: Request, error: IntegrityError
) -> JSONResponse:
    """Собирает кастомный ответ для ошибки IntegrityError."""
    _, _, part = str(error.orig).partition(':')
    found = INTEGRITY_ERROR_CODES.get(part.strip())
    if found is None:
        raise error
    code = found
    content = ErrorResponse(code=code, detail=ERROR_MESSAGES[code]).model_dump(
        mode='json'
    )
    return JSONResponse(content=content, status_code=ERROR_HTTP_STATUS[code])
