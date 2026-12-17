import os
import sqlite3
import subprocess
from pathlib import Path
from typing import cast

import pytest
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
            'dance_classes',
            'users',
        }

        dance_class_columns = {
            column['name']: column
            for column in inspector.get_columns('dance_classes')
        }
        assert set(dance_class_columns) == {
            'id',
            'code',
            'order',
            'note',
            'is_active',
            'created_at',
            'updated_at',
        }
        assert not dance_class_columns['code']['nullable']
        assert not dance_class_columns['order']['nullable']
        assert dance_class_columns['note']['nullable']
        assert not dance_class_columns['is_active']['nullable']

        dance_class_uniques = {
            constraint['name']: constraint['column_names']
            for constraint in inspector.get_unique_constraints('dance_classes')
        }
        assert dance_class_uniques == {
            'uq_dance_classes_code': ['code'],
            'uq_dance_classes_order': ['order'],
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

        membership_indexes = {
            index['name']: index
            for index in inspector.get_indexes('club_memberships')
        }
        assert set(membership_indexes) == {
            'uq_club_memberships_one_club_per_user',
            'uq_club_memberships_one_leader_per_club',
        }

        user_index = membership_indexes[
            'uq_club_memberships_one_club_per_user'
        ]
        assert user_index['unique']
        assert user_index['column_names'] == ['user_id']

        leader_index = membership_indexes[
            'uq_club_memberships_one_leader_per_club'
        ]
        assert leader_index['unique']
        assert leader_index['column_names'] == ['club_id']

        membership_uniques = {
            constraint['name']: constraint['column_names']
            for constraint in inspector.get_unique_constraints(
                'club_memberships'
            )
        }
        assert membership_uniques == {
            'uq_club_memberships_user_id_club_id': ['user_id', 'club_id'],
        }

        membership_checks = {
            constraint['name']
            for constraint in inspector.get_check_constraints(
                'club_memberships'
            )
        }
        assert membership_checks == {'ck_club_memberships_valid_role'}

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


def test_membership_constraints(test_db_path: Path) -> None:
    """Проверяет ограничения членства в мигрированной SQLite-базе."""
    result = run_alembic(test_db_path, 'upgrade', 'head')
    assert result.returncode == 0, result.stderr

    with sqlite3.connect(test_db_path) as connection:
        connection.execute('PRAGMA foreign_keys=ON')

        user_ids = [f'{number:032x}' for number in range(1, 5)]
        club_ids = [f'{number:032x}' for number in range(101, 103)]

        for number, user_id in enumerate(user_ids, start=1):
            connection.execute(
                'INSERT INTO users (id, email, surname, name) '
                'VALUES (?, ?, ?, ?)',
                (user_id, f'user{number}@example.com', 'Иванов', 'Иван'),
            )

        for club_id in club_ids:
            connection.execute(
                'INSERT INTO clubs (id, name, city) VALUES (?, ?, ?)',
                (club_id, 'Клуб', 'Москва'),
            )

        def add_membership(
            membership_id: int,
            user_id: str,
            club_id: str,
            role: str,
        ) -> None:
            """Добавляет членство напрямую через SQL."""
            connection.execute(
                'INSERT INTO club_memberships (id, user_id, club_id, role) '
                'VALUES (?, ?, ?, ?)',
                (f'{membership_id:032x}', user_id, club_id, role),
            )

        # Руководитель и тренер могут состоять в одном клубе.
        add_membership(201, user_ids[0], club_ids[0], 'leader')
        add_membership(202, user_ids[1], club_ids[0], 'coach')

        # Второй руководитель в том же клубе запрещён.
        with pytest.raises(sqlite3.IntegrityError):
            add_membership(203, user_ids[2], club_ids[0], 'leader')

        # Пользователь не может состоять во втором клубе.
        with pytest.raises(sqlite3.IntegrityError):
            add_membership(204, user_ids[0], club_ids[1], 'member')

        # Неизвестная роль запрещена CHECK-ограничением.
        with pytest.raises(sqlite3.IntegrityError, match='CHECK constraint'):
            add_membership(205, user_ids[3], club_ids[1], 'manager')

        # Допустимая роль member также сохраняется.
        add_membership(206, user_ids[3], club_ids[1], 'member')


def test_dance_class_constraints(test_db_path: Path) -> None:
    """Проверяет уникальность и значения полей класса мастерства."""
    result = run_alembic(test_db_path, 'upgrade', 'head')
    assert result.returncode == 0, result.stderr

    with sqlite3.connect(test_db_path) as connection:
        connection.execute(
            'INSERT INTO dance_classes (id, code, "order") VALUES (?, ?, ?)',
            ('00000000000000000000000000000001', 'E', 7),
        )

        row = connection.execute(
            'SELECT code, "order", note, is_active '
            'FROM dance_classes WHERE code = ?',
            ('E',),
        ).fetchone()
        assert row == ('E', 7, None, 1)

        # Код должен быть уникальным.
        with pytest.raises(
            sqlite3.IntegrityError,
            match=r'UNIQUE constraint failed: dance_classes\.code',
        ):
            connection.execute(
                'INSERT INTO dance_classes (id, code, "order") '
                'VALUES (?, ?, ?)',
                ('00000000000000000000000000000002', 'E', 8),
            )

        # Порядок должен быть уникальным независимо от кода.
        with pytest.raises(
            sqlite3.IntegrityError,
            match=r'UNIQUE constraint failed: dance_classes\.order',
        ):
            connection.execute(
                'INSERT INTO dance_classes (id, code, "order") '
                'VALUES (?, ?, ?)',
                ('00000000000000000000000000000003', 'D', 7),
            )

        # Другая пара code и order допустима.
        connection.execute(
            'INSERT INTO dance_classes (id, code, "order", note) '
            'VALUES (?, ?, ?, ?)',
            ('00000000000000000000000000000004', 'D', 8, 'Примечание'),
        )
        count = connection.execute(
            'SELECT COUNT(*) FROM dance_classes'
        ).fetchone()
        assert count == (2,)
