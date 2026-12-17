import os
import sqlite3
import subprocess
from pathlib import Path
from typing import cast

from sqlalchemy import (
    CheckConstraint,
    Table,
    UniqueConstraint,
    create_engine,
    inspect,
)

from app.models.user import User

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def run_alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    """Запускает `uv run alembic <args>` на временной БД.

    Возвращает CompletedProcess. Вызывающий сам проверяет returncode
    и состояние БД.
    """
    env = os.environ.copy()
    env['DCS_DATABASE_URL'] = f'sqlite+aiosqlite:///{db_path.as_posix()}'

    return subprocess.run(
        ['uv', 'run', 'alembic', *args],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def get_head_revision() -> str:
    """Возвращает ревизию HEAD из alembic."""
    # Используем фиктивный путь, т.к. мы не создаем БД
    result = run_alembic(Path('unused.db'), 'heads')
    assert result.returncode == 0, result.stderr
    for line in result.stdout.splitlines():
        if '(head)' in line:
            return line.split()[0]
    raise AssertionError(
        f'Не удалось получить ревизию HEAD, вывод alembic: {result.stdout}'
    )


def read_current_revision(db_path: Path) -> str | None:
    """Читает текущую revision из alembic_version.

    Если в таблице пусто возвращает None
    """
    with sqlite3.connect(db_path) as connection:
        row = connection.execute(
            'SELECT version_num FROM alembic_version LIMIT 1'
        ).fetchone()
    return row[0] if row else None


def test_fresh_database_reaches_head(test_db_path: Path) -> None:
    """Проверяет, что свежая база данных может быть обновлена до HEAD."""
    result = run_alembic(test_db_path, 'upgrade', 'head')
    assert result.returncode == 0, (
        f'Ошибка при обновлении БД до HEAD: {result.stderr}'
    )

    expected_revision = get_head_revision()
    current_revision = read_current_revision(test_db_path)
    assert current_revision == expected_revision, (
        f'Ожидалась ревизия {expected_revision}, получена {current_revision}'
    )


def test_roundtrip_upgrade_downgrade_upgrade(test_db_path: Path) -> None:
    """Upgrade -> downgrade -> upgrade возвращает БД к головной revision."""
    expected_revision = get_head_revision()

    # upgrade
    result = run_alembic(test_db_path, 'upgrade', 'head')
    assert result.returncode == 0, result.stderr
    assert read_current_revision(test_db_path) == expected_revision

    # downgrade до базы
    result = run_alembic(test_db_path, 'downgrade', 'base')
    assert result.returncode == 0, result.stderr
    assert read_current_revision(test_db_path) is None

    # повторный upgrade
    result = run_alembic(test_db_path, 'upgrade', 'head')
    assert result.returncode == 0, result.stderr
    assert read_current_revision(test_db_path) == expected_revision
    engine = create_engine(f'sqlite:///{test_db_path.as_posix()}')
    try:
        inspector = inspect(engine)

        assert set(inspector.get_table_names()) == {
            'alembic_version',
            'club_memberships',
            'clubs',
            'users',
        }
        club_columns = {
            column['name']: column for column in inspector.get_columns('clubs')
        }
        assert set(club_columns) == {
            'id',
            'name',
            'city',
            'address',
            'is_active',
            'created_at',
            'updated_at',
        }
        assert not club_columns['name']['nullable']
        assert not club_columns['city']['nullable']
        assert club_columns['address']['nullable']

        membership_columns = {
            column['name']: column
            for column in inspector.get_columns('club_memberships')
        }
        assert set(membership_columns) == {
            'id',
            'user_id',
            'club_id',
            'role',
            'created_at',
        }
        assert not membership_columns['user_id']['nullable']
        assert not membership_columns['club_id']['nullable']
        assert not membership_columns['role']['nullable']

        foreign_keys = {
            (
                tuple(key['constrained_columns']),
                key['referred_table'],
                tuple(key['referred_columns']),
            )
            for key in inspector.get_foreign_keys('club_memberships')
        }
        assert foreign_keys == {
            (('user_id',), 'users', ('id',)),
            (('club_id',), 'clubs', ('id',)),
        }
        indexes = {item['name'] for item in inspector.get_indexes('users')}
        assert indexes == {'ix_users_name', 'ix_users_surname'}

        unique_constraints = {
            item['name'] for item in inspector.get_unique_constraints('users')
        }
        assert unique_constraints == {'uq_users_email'}
        user_table = cast(Table, User.__table__)
        check_constraints = {
            item['name'] for item in inspector.get_check_constraints('users')
        }
        model_indexes = {index.name for index in user_table.indexes}
        assert indexes == model_indexes

        model_unique_constraints = {
            constraint.name
            for constraint in user_table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert unique_constraints == model_unique_constraints

        model_check_constraints = {
            constraint.name
            for constraint in user_table.constraints
            if isinstance(constraint, CheckConstraint)
        }
        database_checks = {
            item['name']: ' '.join(item['sqltext'].split())
            for item in inspector.get_check_constraints('users')
        }
        model_checks = {
            constraint.name: ' '.join(str(constraint.sqltext).split())
            for constraint in user_table.constraints
            if isinstance(constraint, CheckConstraint)
        }
        assert database_checks == model_checks
        database_unique_columns = {
            item['name']: item['column_names']
            for item in inspector.get_unique_constraints('users')
        }
        model_unique_columns = {
            constraint.name: [column.name for column in constraint.columns]
            for constraint in user_table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        assert database_unique_columns == model_unique_columns

        database_index_columns = {
            item['name']: item['column_names']
            for item in inspector.get_indexes('users')
        }
        model_index_columns = {
            index.name: [column.name for column in index.columns]
            for index in user_table.indexes
        }
        assert database_index_columns == model_index_columns
        assert check_constraints == model_check_constraints
        assert check_constraints == {
            'ck_users_valid_role',
            'ck_users_valid_judge_category',
            'ck_users_valid_sync_origin',
        }
    finally:
        engine.dispose()
