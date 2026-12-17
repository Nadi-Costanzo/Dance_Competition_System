from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants import ClubMembershipRole
from app.models.club import Club, ClubMembership
from app.models.user import User


async def get_clubs(
    session: AsyncSession,
    is_active: bool | None = None,
) -> list[tuple[Club, User | None, int]]:
    """Возвращает клубы, руководителей и количество участников."""
    members_count = (
        select(func.count(ClubMembership.id))
        .where(ClubMembership.club_id == Club.id)
        .correlate(Club)
        .scalar_subquery()
    )

    query = (
        select(Club, User, members_count)
        .outerjoin(
            ClubMembership,
            and_(
                ClubMembership.club_id == Club.id,
                ClubMembership.role == ClubMembershipRole.LEADER,
            ),
        )
        .outerjoin(User, User.id == ClubMembership.user_id)
    )

    if is_active is not None:
        query = query.where(Club.is_active == is_active)

    result = await session.execute(query)
    clubs: list[tuple[Club, User | None, int]] = [
        (club, leader, count) for club, leader, count in result
    ]
    return sorted(clubs, key=lambda item: (item[0].name.lower(), item[0].id))
