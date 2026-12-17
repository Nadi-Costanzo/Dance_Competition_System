from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import ClubMembershipRole
from app.crud.user import get_user_by_id
from app.error_codes import ErrorCode
from app.exceptions import BusinessError
from app.models.club import Club, ClubMembership
from app.models.user import User
from app.schemas.clubs import ClubCreate


async def create_club(
    session: AsyncSession,
    data: ClubCreate,
) -> tuple[Club, User]:
    """Создаёт клуб и назначает выбранного руководителя."""
    leader = await get_user_by_id(session, data.leader_user_id)
    if leader is None:
        raise BusinessError(
            ErrorCode.NOT_FOUND,
            detail='Пользователь, выбранный руководителем, не найден.',
        )
    if not leader.is_active:
        raise BusinessError(ErrorCode.CLUB_LEADER_INACTIVE)

    existing_membership = await session.scalar(
        select(ClubMembership.id).where(ClubMembership.user_id == leader.id)
    )
    if existing_membership is not None:
        raise BusinessError(ErrorCode.CLUB_MEMBERSHIP_ALREADY_EXISTS)

    club = Club(name=data.name, city=data.city, address=data.address)
    session.add(club)

    try:
        await session.flush()
        session.add(
            ClubMembership(
                user_id=leader.id,
                club_id=club.id,
                role=ClubMembershipRole.LEADER,
            )
        )
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        # SQLite: уникальный индекс также защищает от конфликта,
        # возникшего после предварительной проверки.
        if str(error.orig) == (
            'UNIQUE constraint failed: club_memberships.user_id'
        ):
            raise BusinessError(
                ErrorCode.CLUB_MEMBERSHIP_ALREADY_EXISTS
            ) from error
        raise

    return club, leader
