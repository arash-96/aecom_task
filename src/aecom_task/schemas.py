from collections import defaultdict
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


def _has_duplicates(items: list[int]) -> bool:
    return len(set(items)) != len(items)


def validate_door_connections(connects_rooms: list[int], is_external: bool) -> None:
    if _has_duplicates(connects_rooms):
        raise ValueError("A door cannot connect a room to itself")
    expected = 1 if is_external else 2
    if len(connects_rooms) != expected:
        kind = "external" if is_external else "internal"
        raise ValueError(f"An {kind} door must connect exactly {expected} room(s)")


class InputModel(BaseModel):
    """Base for request bodies: unknown fields are rejected."""

    model_config = ConfigDict(extra="forbid")


class Door(BaseModel):
    id: int
    is_external: bool
    connects_rooms: list[int]


class DoorCreate(InputModel):
    connects_rooms: list[int] = Field(min_length=1, max_length=2)  # room ids from the file
    is_external: bool = False

    @model_validator(mode="after")
    def check_rooms(self) -> Self:
        validate_door_connections(self.connects_rooms, self.is_external)
        return self


class Room(BaseModel):
    id: int
    name: str
    category: str
    adjacent_rooms: list[int] = []
    doors: list[int] = []


class Floor(BaseModel):
    floor_name: str
    level: int
    rooms: dict[int, Room]
    doors: dict[int, Door]


class FloorCreate(Floor):
    @model_validator(mode="after")
    def check_references(self) -> Self:
        self._check_rooms()
        self._check_doors()
        self._check_room_door_lists()
        return self

    def _check_rooms(self) -> None:
        """Each room's id has to matche its key and its neighbours are other known rooms."""
        for key, room in self.rooms.items():
            if key != room.id:
                raise ValueError(f"Room key {key} does not match its id {room.id}")
            if room.id in room.adjacent_rooms:
                raise ValueError(f"Room {room.id} cannot be adjacent to itself")
            if _has_duplicates(room.adjacent_rooms):
                raise ValueError(f"Room {room.id} lists the same adjacent room more than once")
            unknown = set(room.adjacent_rooms) - set(self.rooms)
            if unknown:
                raise ValueError(f"Room {room.id} is adjacent to unknown room(s) {sorted(unknown)}")

    def _check_doors(self) -> None:
        """Each door joins known rooms; an internal door joins two adjacent rooms"""
        adjacent_pairs = set()

        for room in self.rooms.values():
            for other in room.adjacent_rooms:
                pair = frozenset((room.id, other))
                adjacent_pairs.add(pair)
        door_pairs: dict[frozenset[int], int] = {}

        for key, door in self.doors.items():
            if key != door.id:
                raise ValueError(f"Door key {key} does not match its id {door.id}")
            unknown = set(door.connects_rooms) - set(self.rooms)
            if unknown:
                raise ValueError(f"Door {door.id} connects unknown room(s) {sorted(unknown)}")
            validate_door_connections(door.connects_rooms, door.is_external)

            if door.is_external:
                continue
            a, b = door.connects_rooms
            pair = frozenset((a, b))
            if pair not in adjacent_pairs:
                raise ValueError(
                    f"Door {door.id} connects rooms {a} and {b}, which are not adjacent"
                )
            if pair in door_pairs:
                raise ValueError(
                    f"Doors {door_pairs[pair]} and {door.id} both connect rooms {a} and {b}"
                )
            door_pairs[pair] = door.id

    def _check_room_door_lists(self) -> None:
        """Each room's `doors` list must match the doors whose connects_rooms include it.

        The file states every room-door link twice; only connects_rooms is stored,
        so the room's own list is used as a consistency check.
        """
        connected: defaultdict[int, set[int]] = defaultdict(set)
        for door in self.doors.values():
            for room_id in door.connects_rooms:
                connected[room_id].add(door.id)

        for room in self.rooms.values():
            if _has_duplicates(room.doors):
                raise ValueError(f"Room {room.id} lists the same door more than once")
            listed = set(room.doors)
            if listed != connected[room.id]:
                raise ValueError(
                    f"Room {room.id} lists doors {sorted(listed)}, "
                    f"but the doors connected to it are {sorted(connected[room.id])}"
                )


class BuildingCreate(InputModel):
    name: str = Field(min_length=1)
    floors: list[FloorCreate]

    @model_validator(mode="after")
    def check_unique_levels(self) -> Self:
        if _has_duplicates([floor.level for floor in self.floors]):
            raise ValueError("Floor levels must be unique within a building")
        return self


class Building(BaseModel):
    id: int
    name: str
    archived: bool = False
    floors: list[Floor]


class BuildingUpdate(InputModel):
    name: str | None = Field(default=None, min_length=1)


class ArchiveUpdate(InputModel):
    archived: bool
