from typing import ClassVar

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import ActivatableBase


class DanceClass(ActivatableBase):
    """Класс мастерства спортсмена."""

    __tablename__ = 'dance_classes'
    __repr_field__: ClassVar[str] = 'code'

    code: Mapped[str] = mapped_column(
        String,
        nullable=False,
        unique=True,
    )
    order: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        unique=True,
    )
    note: Mapped[str | None] = mapped_column(
        String,
        nullable=True,
    )
