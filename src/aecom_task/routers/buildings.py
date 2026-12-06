from fastapi import APIRouter

from aecom_task.db.session import SessionDep
from aecom_task.schemas import (
    ArchiveUpdate,
    Building,
    BuildingCreate,
    BuildingUpdate,
    Door,
    DoorCreate,
)
from aecom_task.services import buildings as building_service

# Service errors (NotFoundError, ConflictError, InvalidDoorError) are turned
# into HTTP responses by the exception handlers registered in main.py.
router = APIRouter(prefix="/buildings", tags=["buildings"])


@router.post("", status_code=201)
async def create_building(payload: BuildingCreate, session: SessionDep) -> Building:
    return await building_service.create_building(session, payload)


@router.get("/{building_id}")
async def get_building(building_id: int, session: SessionDep) -> Building:
    return await building_service.get_building(session, building_id)


@router.patch("/{building_id}")
async def update_building(
    building_id: int, payload: BuildingUpdate, session: SessionDep
) -> Building:
    return await building_service.update_building(session, building_id, payload)


@router.patch("/{building_id}/archive")
async def archive_building(
    building_id: int, payload: ArchiveUpdate, session: SessionDep
) -> Building:
    return await building_service.set_archived(session, building_id, payload.archived)


@router.post("/{building_id}/floors/{level}/doors", status_code=201)
async def add_door(building_id: int, level: int, payload: DoorCreate, session: SessionDep) -> Door:
    return await building_service.add_door(session, building_id, level, payload)
