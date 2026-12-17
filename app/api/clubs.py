from fastapi import APIRouter, status

from app.api.responses import POST_CLUBS_RESPONSES, PROTECTED_RESPONSES
from app.auth.dependencies import AdminUser, CurrentUserDep
from app.constants import UserRole
from app.crud.clubs import get_clubs
from app.database import SessionDep
from app.schemas.clubs import ClubCreate, ClubLeaderRead, ClubRead
from app.services.clubs import create_club as create_club_service

router = APIRouter()


@router.get(
    '',
    response_model=list[ClubRead],
    responses=PROTECTED_RESPONSES,
)
async def get_clubs_list(
    session: SessionDep,
    user: CurrentUserDep,
    is_active: bool | None = None,
) -> list[ClubRead]:
    """Возвращает список клубов, доступных пользователю."""
    if user.role != UserRole.ADMIN:
        if is_active is False:
            return []
        is_active = True

    clubs = await get_clubs(session, is_active=is_active)
    return [
        ClubRead(
            id=club.id,
            name=club.name,
            city=club.city,
            address=club.address,
            is_active=club.is_active,
            created_at=club.created_at,
            updated_at=club.updated_at,
            leader=(
                ClubLeaderRead.model_validate(leader)
                if leader is not None
                else None
            ),
            members_count=members_count,
        )
        for club, leader, members_count in clubs
    ]


@router.post(
    '',
    status_code=status.HTTP_201_CREATED,
    response_model=ClubRead,
    responses=POST_CLUBS_RESPONSES,
)
async def create_club(
    data: ClubCreate,
    session: SessionDep,
    admin: AdminUser,
) -> ClubRead:
    """Создаёт клуб и назначает выбранного руководителя."""
    club, leader = await create_club_service(session, data)
    return ClubRead(
        id=club.id,
        name=club.name,
        city=club.city,
        address=club.address,
        is_active=club.is_active,
        created_at=club.created_at,
        updated_at=club.updated_at,
        leader=ClubLeaderRead.model_validate(leader),
        members_count=1,
    )
