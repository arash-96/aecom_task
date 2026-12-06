from collections import defaultdict

from sqlalchemy import Select, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aecom_task import schemas
from aecom_task.db import tables


class NotFoundError(Exception):
    """A building, floor or room does not exist."""


class ConflictError(Exception):
    """The request conflicts with the current state (e.g. archived)."""


class InvalidDoorError(Exception):
    """The door breaks a modelling rule (e.g. rooms are not adjacent)."""


async def _all(session: AsyncSession, stmt: Select) -> list:
    """Run a SELECT and return every row as a list of model objects."""
    return list(await session.scalars(stmt))


async def _get_building_row(
    session: AsyncSession, building_id: int, *, for_update: bool = False
) -> tables.Building:
    building = await session.get(tables.Building, building_id, with_for_update=for_update)
    if building is None:
        raise NotFoundError("Building not found")
    return building


async def _get_editable_building(session: AsyncSession, building_id: int) -> tables.Building:
    """Load a building that is about to change, and lock its row until commit."""
    building = await _get_building_row(session, building_id, for_update=True)
    if building.archived:
        raise ConflictError("Building is archived")
    return building


async def _are_adjacent(session: AsyncSession, a: int, b: int) -> bool:
    """a and b are database room ids. Each pair is stored once, smaller id first."""
    row = await session.scalar(
        select(tables.RoomAdjacency).where(
            tables.RoomAdjacency.room_a_id == min(a, b),
            tables.RoomAdjacency.room_b_id == max(a, b),
        )
    )
    return row is not None


async def _door_exists_between(session: AsyncSession, floor_id: int, a: int, b: int) -> bool:
    """A door that links both rooms appears twice in door_rooms (once per room)."""
    door_id = await session.scalar(
        select(tables.DoorRoom.door_id)
        .where(tables.DoorRoom.floor_id == floor_id, tables.DoorRoom.room_id.in_([a, b]))
        .group_by(tables.DoorRoom.door_id)
        .having(func.count() == 2)
        .limit(1)
    )
    return door_id is not None


async def create_building(
    session: AsyncSession, payload: schemas.BuildingCreate
) -> schemas.Building:
    building = tables.Building(name=payload.name)
    session.add(building)
    await session.flush()  # To assign building ID

    for floor in payload.floors:
        db_floor = tables.Floor(
            building_id=building.id, floor_name=floor.floor_name, level=floor.level
        )
        session.add(db_floor)
        await session.flush()

        room_db_id: dict[int, int] = {}
        for room in floor.rooms.values():
            db_room = tables.Room(
                floor_id=db_floor.id,
                source_id=room.id,
                name=room.name,
                category=room.category,
            )
            session.add(db_room)
            await session.flush()
            room_db_id[room.id] = db_room.id

        # one adjacency pair per row (smaller id first)
        pairs: set[tuple[int, int]] = set()
        for room in floor.rooms.values():
            for other in room.adjacent_rooms:
                x, y = room_db_id[room.id], room_db_id[other]
                pairs.add((min(x, y), max(x, y)))
        session.add_all(tables.RoomAdjacency(room_a_id=a, room_b_id=b) for a, b in pairs)

        # doors and their links to rooms
        for door in floor.doors.values():
            db_door = tables.Door(
                floor_id=db_floor.id, source_id=door.id, is_external=door.is_external
            )
            session.add(db_door)
            await session.flush()
            session.add_all(
                tables.DoorRoom(door_id=db_door.id, room_id=room_db_id[r], floor_id=db_floor.id)
                for r in door.connects_rooms
            )

    await session.commit()
    # Return the whole object to the client
    return await get_building(session, building.id)


async def get_building(session: AsyncSession, building_id: int) -> schemas.Building:
    building = await _get_building_row(session, building_id)

    # 1) Load every row that belongs to the building.
    floors = await _all(
        session,
        select(tables.Floor)
        .where(tables.Floor.building_id == building_id)
        .order_by(tables.Floor.level),
    )
    floor_ids = [f.id for f in floors]
    rooms = await _all(session, select(tables.Room).where(tables.Room.floor_id.in_(floor_ids)))
    doors = await _all(session, select(tables.Door).where(tables.Door.floor_id.in_(floor_ids)))
    # Filtering on room_a_id is enough: both rooms of a pair are in the same building.
    adjacency = await _all(
        session,
        select(tables.RoomAdjacency).where(
            tables.RoomAdjacency.room_a_id.in_([r.id for r in rooms])
        ),
    )
    door_links = await _all(
        session, select(tables.DoorRoom).where(tables.DoorRoom.floor_id.in_(floor_ids))
    )

    # 2) Turn the link tables into lists of file ids, keyed by database id.
    room_file_id = {r.id: r.source_id for r in rooms}
    door_file_id = {d.id: d.source_id for d in doors}

    neighbours = defaultdict(list)  # room db id -> file ids of adjacent rooms
    for pair in adjacency:
        neighbours[pair.room_a_id].append(room_file_id[pair.room_b_id])
        neighbours[pair.room_b_id].append(room_file_id[pair.room_a_id])

    door_rooms = defaultdict(list)  # door db id -> file ids of the rooms it connects
    room_doors = defaultdict(list)  # room db id -> file ids of the doors that touch it
    for link in door_links:
        door_rooms[link.door_id].append(room_file_id[link.room_id])
        room_doors[link.room_id].append(door_file_id[link.door_id])

    # 3) Build the response, grouping rooms and doors by the floor they are on.
    rooms_by_floor: defaultdict[int, dict[int, schemas.Room]] = defaultdict(dict)
    for r in rooms:
        rooms_by_floor[r.floor_id][r.source_id] = schemas.Room(
            id=r.source_id,
            name=r.name,
            category=r.category,
            adjacent_rooms=sorted(neighbours[r.id]),
            doors=sorted(room_doors[r.id]),
        )

    doors_by_floor: defaultdict[int, dict[int, schemas.Door]] = defaultdict(dict)
    for d in doors:
        doors_by_floor[d.floor_id][d.source_id] = schemas.Door(
            id=d.source_id,
            is_external=d.is_external,
            connects_rooms=sorted(door_rooms[d.id]),
        )

    return schemas.Building(
        id=building.id,
        name=building.name,
        archived=building.archived,
        floors=[
            schemas.Floor(
                floor_name=f.floor_name,
                level=f.level,
                rooms=rooms_by_floor[f.id],
                doors=doors_by_floor[f.id],
            )
            for f in floors
        ],
    )


async def set_archived(session: AsyncSession, building_id: int, archived: bool) -> schemas.Building:
    building = await _get_building_row(session, building_id)
    building.archived = archived
    await session.commit()
    return await get_building(session, building_id)


async def update_building(
    session: AsyncSession, building_id: int, payload: schemas.BuildingUpdate
) -> schemas.Building:
    building = await _get_editable_building(session, building_id)
    if payload.name is not None:
        building.name = payload.name
    await session.commit()
    return await get_building(session, building_id)


async def add_door(
    session: AsyncSession, building_id: int, level: int, payload: schemas.DoorCreate
) -> schemas.Door:
    await _get_editable_building(session, building_id)

    floor = await session.scalar(
        select(tables.Floor).where(
            tables.Floor.building_id == building_id, tables.Floor.level == level
        )
    )
    if floor is None:
        raise NotFoundError("Floor not found")

    rooms = await _all(
        session,
        select(tables.Room).where(
            tables.Room.floor_id == floor.id, tables.Room.source_id.in_(payload.connects_rooms)
        ),
    )
    room_db_id = {r.source_id: r.id for r in rooms}
    missing = [r for r in payload.connects_rooms if r not in room_db_id]
    if missing:
        raise NotFoundError(f"Room(s) not found on this floor: {missing}")

    # Rules that only apply to a door between two rooms
    if not payload.is_external:
        a, b = room_db_id.values()
        if not await _are_adjacent(session, a, b):
            raise InvalidDoorError("The rooms are not adjacent")
        if await _door_exists_between(session, floor.id, a, b):
            raise ConflictError("A door between these rooms already exists")

    # The client doesn't choose the id: use the next free one on this floor
    highest = await session.scalar(
        select(func.max(tables.Door.source_id)).where(tables.Door.floor_id == floor.id)
    )
    source_id = (highest or 0) + 1

    door = tables.Door(floor_id=floor.id, source_id=source_id, is_external=payload.is_external)
    session.add(door)
    try:
        await session.flush()  # a clash on the new door id is reported here
        session.add_all(
            tables.DoorRoom(door_id=door.id, room_id=room_db_id[r], floor_id=floor.id)
            for r in payload.connects_rooms
        )
        await session.commit()
    except IntegrityError as e:
        # the row lock prevent two users from getting the same door id
        await session.rollback()
        raise ConflictError("Could not create the door, please retry") from e

    return schemas.Door(
        id=source_id, is_external=payload.is_external, connects_rooms=sorted(payload.connects_rooms)
    )
