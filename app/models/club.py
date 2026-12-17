import uuid
from typing import ClassVar

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.constants import (
    ADDRESS_MAX_LENGTH,
    CITY_MAX_LENGTH,
    CLUB_NAME_MAX_LENGTH,
    ROLE_MAX_LENGTH,
    ClubMembershipRole,
)
from app.models.base import ActivatableBase, Base, sql_values_list


class Club(ActivatableBase):
    """Модель для танцевального клуба."""

    __tablename__ = 'clubs'
    __repr_field__: ClassVar[str] = 'name'

    name: Mapped[str] = mapped_column(
        String(CLUB_NAME_MAX_LENGTH),
        nullable=False,
    )
    city: Mapped[str] = mapped_column(
        String(CITY_MAX_LENGTH),
        nullable=False,
    )
    address: Mapped[str | None] = mapped_column(
        String(ADDRESS_MAX_LENGTH),
        nullable=True,
    )


class ClubMembership(Base):
    """Членство пользователя в клубе."""

    __tablename__ = 'club_memberships'
    __table_args__ = (
        UniqueConstraint('user_id', 'club_id'),
        CheckConstraint(
            f'role IN ({sql_values_list(ClubMembershipRole)})',
            name='valid_role',
        ),
        Index(
            'uq_club_memberships_one_club_per_user',
            'user_id',
            unique=True,
        ),
        Index(
            'uq_club_memberships_one_leader_per_club',
            'club_id',
            unique=True,
            sqlite_where=text("role = 'leader'"),
            postgresql_where=text("role = 'leader'"),
        ),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey('users.id'),
        nullable=False,
    )
    club_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey('clubs.id'),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(
        String(ROLE_MAX_LENGTH),
        nullable=False,
    )
