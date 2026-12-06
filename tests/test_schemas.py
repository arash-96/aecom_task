"""Unit tests for request validation (no database needed)."""

import pytest
from pydantic import ValidationError

from aecom_task.schemas import ArchiveUpdate, BuildingCreate, BuildingUpdate, DoorCreate


def test_valid_doors():
    # A door is internal unless specified otherwise.
    assert DoorCreate(connects_rooms=[7, 13]).is_external is False
    assert DoorCreate(connects_rooms=[6], is_external=True).is_external is True


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"connects_rooms": [7, 7]}, "cannot connect a room to itself"),
        ({"connects_rooms": [7]}, "internal door must connect exactly 2"),
        ({"connects_rooms": [6, 7], "is_external": True}, "external door must connect exactly 1"),
    ],
)
def test_door_rules(payload, message):
    with pytest.raises(ValidationError, match=message):
        DoorCreate(**payload)


def test_sample_file_is_valid(building_json):
    building = BuildingCreate.model_validate(building_json)

    floor = building.floors[0]
    assert building.name == "AECOM AI Headquarters"
    # JSON object keys are strings; the schema turns them into ints.
    assert set(floor.rooms) == {6, 7, 13, 17, 19}
    assert set(floor.doors) == {51076, 85912, 86128, 90138, 127033}
    assert sorted(floor.rooms[17].doors) == [51076, 85912, 86128, 90138]


def _rooms(data: dict) -> dict:
    return data["floors"][0]["rooms"]


def _doors(data: dict) -> dict:
    return data["floors"][0]["doors"]


def _second_floor_same_level(data: dict) -> None:
    data["floors"].append({**data["floors"][0], "floor_name": "Copy"})


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        pytest.param(
            lambda d: _rooms(d)["7"]["adjacent_rooms"].append(999),
            r"Room 7 is adjacent to unknown room\(s\) \[999\]",
            id="unknown-adjacent-room",
        ),
        pytest.param(
            lambda d: _doors(d)["51076"].update(connects_rooms=[13, 999]),
            r"Door 51076 connects unknown room\(s\) \[999\]",
            id="door-to-unknown-room",
        ),
        pytest.param(
            lambda d: _rooms(d)["7"].update(id=8),
            "Room key 7 does not match its id 8",
            id="room-key-mismatch",
        ),
        pytest.param(
            lambda d: _doors(d)["51076"].update(id=1),
            "Door key 51076 does not match its id 1",
            id="door-key-mismatch",
        ),
        pytest.param(
            lambda d: _rooms(d)["7"]["adjacent_rooms"].append(7),
            "Room 7 cannot be adjacent to itself",
            id="self-adjacent",
        ),
        pytest.param(
            lambda d: _rooms(d)["7"]["adjacent_rooms"].append(13),
            "Room 7 lists the same adjacent room more than once",
            id="duplicate-adjacent",
        ),
        pytest.param(
            lambda d: _doors(d)["51076"].update(connects_rooms=[13]),
            "internal door must connect exactly 2",
            id="internal-door-one-room",
        ),
        pytest.param(
            lambda d: _doors(d)["51076"].update(connects_rooms=[13, 13]),
            "cannot connect a room to itself",
            id="door-same-room-twice",
        ),
        pytest.param(
            lambda d: _doors(d)["127033"].update(connects_rooms=[6, 7]),
            "external door must connect exactly 1",
            id="external-door-two-rooms",
        ),
        pytest.param(
            lambda d: _doors(d)["51076"].update(connects_rooms=[7, 19]),
            "Door 51076 connects rooms 7 and 19, which are not adjacent",
            id="door-between-non-adjacent-rooms",
        ),
        # 51076 already joins 13 and 17; listed in the other order on purpose.
        pytest.param(
            lambda d: _doors(d)["85912"].update(connects_rooms=[17, 13]),
            "Doors 51076 and 85912 both connect rooms 17 and 13",
            id="duplicate-door",
        ),
        pytest.param(
            lambda d: _rooms(d)["7"]["doors"].append("51076"),
            r"Room 7 lists doors \[51076, 85912\], "
            r"but the doors connected to it are \[85912\]",
            id="room-lists-door-it-is-not-on",
        ),
        pytest.param(
            lambda d: _rooms(d)["17"]["doors"].remove("51076"),
            r"Room 17 lists doors \[85912, 86128, 90138\], "
            r"but the doors connected to it are \[51076, 85912, 86128, 90138\]",
            id="room-misses-a-door",
        ),
        pytest.param(
            lambda d: _rooms(d)["7"]["doors"].append("85912"),
            "Room 7 lists the same door more than once",
            id="room-lists-door-twice",
        ),
        pytest.param(
            lambda d: _rooms(d)["7"]["doors"].append("99999"),
            r"Room 7 lists doors \[85912, 99999\]",
            id="room-lists-unknown-door",
        ),
        pytest.param(
            _second_floor_same_level,
            "Floor levels must be unique within a building",
            id="duplicate-level",
        ),
        pytest.param(lambda d: d.update(name=""), "at least 1 character", id="empty-name"),
    ],
)
def test_inconsistent_building_is_rejected(building_json, mutate, message):
    mutate(building_json)
    with pytest.raises(ValidationError, match=message):
        BuildingCreate.model_validate(building_json)


def test_one_sided_adjacency_is_accepted(building_json):
    # Passes if no ValidationError is raised.
    _rooms(building_json)["19"]["adjacent_rooms"].remove(6)
    BuildingCreate.model_validate(building_json)


def test_missing_doors_field_is_checked_as_no_doors(building_json):
    # The field is optional: leaving it out says "no doors touch this room".
    del _rooms(building_json)["7"]["doors"]
    with pytest.raises(ValidationError, match=r"Room 7 lists doors \[\], "):
        BuildingCreate.model_validate(building_json)


def test_room_without_adjacent_rooms_field_means_none_listed(building_json):
    del _rooms(building_json)["19"]["adjacent_rooms"]
    floor = BuildingCreate.model_validate(building_json).floors[0]
    assert floor.rooms[19].adjacent_rooms == []


@pytest.mark.parametrize(
    ("model", "body"),
    [
        (BuildingCreate, {"name": "HQ", "floors": [], "archived": True}),
        (BuildingUpdate, {"archived": True}),
        (DoorCreate, {"connects_rooms": [6, 13], "colour": "red"}),
        (ArchiveUpdate, {"archived": True, "reason": "sold"}),
    ],
    ids=["building-create", "building-update", "door-create", "archive-update"],
)
def test_request_bodies_reject_unknown_fields(model, body):
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        model.model_validate(body)
