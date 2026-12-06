import asyncio
import os

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from aecom_task.schemas import DoorCreate


def door_url(building_id: int, level: int = 0) -> str:
    return f"/buildings/{building_id}/floors/{level}/doors"


def expected_floor(floor: dict) -> dict:
    """What GET should return for a floor from the input file."""
    return {
        "floor_name": floor["floor_name"],
        "level": floor["level"],
        "rooms": {
            key: {
                "id": room["id"],
                "name": room["name"],
                "category": room["category"],
                "adjacent_rooms": sorted(room["adjacent_rooms"]),
                # The file lists door ids as strings; the API returns ints.
                "doors": sorted(int(d) for d in room.get("doors", [])),
            }
            for key, room in floor["rooms"].items()
        },
        "doors": {
            key: {**door, "connects_rooms": sorted(door["connects_rooms"])}
            for key, door in floor["doors"].items()
        },
    }


@pytest.fixture
def second_floor() -> dict:
    """A floor at level 1 with two adjacent rooms and no doors."""
    return {
        "floor_name": "V2-A-06",
        "level": 1,
        "rooms": {
            "100": {"id": 100, "name": "A", "category": "OFFICE", "adjacent_rooms": [101]},
            "101": {"id": 101, "name": "B", "category": "OFFICE", "adjacent_rooms": [100]},
        },
        "doors": {},
    }


# --- Health ------------------------------------------------------------------------


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


# --- Create and read ------------------------------------------------------------------


def test_create_returns_the_full_building(client, building_json):
    """Round trip: POST returns the stored building, exactly as a later GET would,
    and the client only ever sees ids from the file, never database ids."""
    response = client.post("/buildings", json=building_json)
    assert response.status_code == 201
    body = response.json()

    assert body["name"] == building_json["name"]
    assert body["archived"] is False
    assert body["floors"] == [expected_floor(f) for f in building_json["floors"]]
    assert body == client.get(f"/buildings/{body['id']}").json()


def test_create_returns_what_was_stored_not_what_was_sent(client, building_json):
    # Room 19 no longer lists 17; the response already shows it stored both ways.
    building_json["floors"][0]["rooms"]["19"]["adjacent_rooms"] = [6]
    rooms = client.post("/buildings", json=building_json).json()["floors"][0]["rooms"]
    assert rooms["19"]["adjacent_rooms"] == [6, 17]
    assert 19 in rooms["17"]["adjacent_rooms"]


def test_floors_are_returned_by_level(client, building_json, second_floor):
    building_json["floors"].insert(0, second_floor)  # level 1 listed first
    building_id = client.post("/buildings", json=building_json).json()["id"]

    floors = client.get(f"/buildings/{building_id}").json()["floors"]
    assert [f["level"] for f in floors] == [0, 1]


def test_empty_building(client):
    building_id = client.post("/buildings", json={"name": "Empty", "floors": []}).json()["id"]
    assert client.get(f"/buildings/{building_id}").json()["floors"] == []


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("get", "/buildings/999", None),
        ("patch", "/buildings/999", {"name": "x"}),
        ("patch", "/buildings/999/archive", {"archived": True}),
        ("post", door_url(999), {"connects_rooms": [7, 13]}),
    ],
    ids=["get", "update", "archive", "add-door"],
)
def test_unknown_building_is_404(client, method, url, body):
    response = client.request(method, url, json=body)
    assert response.status_code == 404
    assert response.json() == {"detail": "Building not found"}


# --- Update -------------------------------------------------------------------------


def test_rename_building(client, building_id):
    response = client.patch(f"/buildings/{building_id}", json={"name": "New name"})
    assert response.status_code == 200
    assert response.json()["name"] == "New name"
    assert client.get(f"/buildings/{building_id}").json()["name"] == "New name"


def test_update_with_empty_body_changes_nothing(client, building_json, building_id):
    response = client.patch(f"/buildings/{building_id}", json={})
    assert response.status_code == 200
    assert response.json()["name"] == building_json["name"]


def test_update_rejects_unknown_fields(client, building_id):
    response = client.patch(f"/buildings/{building_id}", json={"archived": True})
    assert response.status_code == 422
    assert client.get(f"/buildings/{building_id}").json()["archived"] is False


def test_update_archived_building_is_409(client, building_id):
    client.patch(f"/buildings/{building_id}/archive", json={"archived": True})
    response = client.patch(f"/buildings/{building_id}", json={"name": "x"})
    assert response.status_code == 409
    assert response.json() == {"detail": "Building is archived"}


# --- Archive ------------------------------------------------------------------------


def test_archive_building(client, building_id):
    response = client.patch(f"/buildings/{building_id}/archive", json={"archived": True})
    assert response.status_code == 200
    assert response.json()["archived"] is True
    assert client.get(f"/buildings/{building_id}").json()["archived"] is True


def test_unarchive_makes_building_editable_again(client, building_id):
    client.patch(f"/buildings/{building_id}/archive", json={"archived": True})
    response = client.patch(f"/buildings/{building_id}/archive", json={"archived": False})
    assert response.json()["archived"] is False
    assert client.patch(f"/buildings/{building_id}", json={"name": "x"}).status_code == 200


# --- Add a door -----------------------------------------------------------------------


def test_add_internal_door(client, building_id):
    response = client.post(door_url(building_id), json={"connects_rooms": [13, 7]})

    assert response.status_code == 201
    # The server picks the id: highest door id on the floor + 1.
    assert response.json() == {"id": 127034, "is_external": False, "connects_rooms": [7, 13]}

    floor = client.get(f"/buildings/{building_id}").json()["floors"][0]
    assert floor["doors"]["127034"] == {
        "id": 127034,
        "is_external": False,
        "connects_rooms": [7, 13],
    }
    # Both rooms now list the new door.
    assert 127034 in floor["rooms"]["7"]["doors"]
    assert 127034 in floor["rooms"]["13"]["doors"]
    assert 127034 not in floor["rooms"]["17"]["doors"]


def test_door_ids_keep_increasing(client, building_id):
    first = client.post(door_url(building_id), json={"connects_rooms": [7, 13]})
    second = client.post(door_url(building_id), json={"connects_rooms": [19], "is_external": True})
    assert (first.json()["id"], second.json()["id"]) == (127034, 127035)


def test_add_external_door(client, building_id):
    response = client.post(
        door_url(building_id), json={"connects_rooms": [19], "is_external": True}
    )
    assert response.status_code == 201
    assert response.json() == {"id": 127034, "is_external": True, "connects_rooms": [19]}


def test_first_door_on_a_floor_gets_id_1(client, building_json, second_floor):
    building_json["floors"].append(second_floor)
    building_id = client.post("/buildings", json=building_json).json()["id"]

    response = client.post(door_url(building_id, level=1), json={"connects_rooms": [100, 101]})
    assert response.status_code == 201
    assert response.json()["id"] == 1


def test_door_between_rooms_that_are_not_adjacent_is_422(client, building_id):
    response = client.post(door_url(building_id), json={"connects_rooms": [7, 19]})
    assert response.status_code == 422
    assert response.json() == {"detail": "The rooms are not adjacent"}


@pytest.mark.parametrize("rooms", [[13, 17], [17, 13]])
def test_duplicate_door_is_409(client, building_id, rooms):
    # Door 51076 already joins 13 and 17, whichever order is sent.
    response = client.post(door_url(building_id), json={"connects_rooms": rooms})
    assert response.status_code == 409
    assert response.json() == {"detail": "A door between these rooms already exists"}


def test_add_door_to_archived_building_is_409(client, building_id):
    client.patch(f"/buildings/{building_id}/archive", json={"archived": True})
    response = client.post(door_url(building_id), json={"connects_rooms": [7, 13]})
    assert response.status_code == 409


def test_add_door_to_unknown_floor_is_404(client, building_id):
    response = client.post(door_url(building_id, level=5), json={"connects_rooms": [7, 13]})
    assert response.status_code == 404
    assert response.json() == {"detail": "Floor not found"}


def test_add_door_to_unknown_room_is_404(client, building_id):
    response = client.post(door_url(building_id), json={"connects_rooms": [7, 999]})
    assert response.status_code == 404
    assert "999" in response.json()["detail"]


def test_add_door_to_room_on_another_floor_is_404(client, building_json, second_floor):
    building_json["floors"].append(second_floor)
    building_id = client.post("/buildings", json=building_json).json()["id"]

    response = client.post(door_url(building_id, level=0), json={"connects_rooms": [7, 100]})
    assert response.status_code == 404
    assert "100" in response.json()["detail"]


@pytest.mark.parametrize(
    "payload",
    [
        {"connects_rooms": [7]},  # internal door, one room
        {"connects_rooms": [6, 7], "is_external": True},  # external door, two rooms
        {"connects_rooms": [7, 7]},  # same room twice
    ],
)
def test_add_door_with_invalid_body_is_422(client, building_id, payload):
    assert client.post(door_url(building_id), json=payload).status_code == 422


# --- Import validation ---------------------------------------------------------------
# The full rule set is unit-tested in test_schemas.py; these check the API wiring
# (422 instead of a 500 from the service or the database).


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(
            lambda f: f["rooms"]["7"]["adjacent_rooms"].append(999), id="unknown-adjacent-room"
        ),
        pytest.param(
            lambda f: f["doors"]["51076"].update(connects_rooms=[13, 999]),
            id="door-to-unknown-room",
        ),
        pytest.param(
            lambda f: f["doors"]["51076"].update(connects_rooms=[13]), id="internal-door-one-room"
        ),
        pytest.param(
            lambda f: f["doors"]["51076"].update(connects_rooms=[7, 19]),
            id="door-between-non-adjacent-rooms",
        ),
        pytest.param(
            lambda f: f["doors"]["85912"].update(connects_rooms=[13, 17]), id="duplicate-door"
        ),
        pytest.param(
            lambda f: f["rooms"]["7"]["doors"].append("51076"), id="room-door-list-mismatch"
        ),
    ],
)
def test_create_inconsistent_floor_is_422(client, building_json, mutate):
    mutate(building_json["floors"][0])
    assert client.post("/buildings", json=building_json).status_code == 422


def test_room_without_adjacency_or_doors(client):
    # A floor with a single room: both lists can be left out.
    floor = {
        "floor_name": "Annex",
        "level": 0,
        "rooms": {"1": {"id": 1, "name": "Store", "category": "STORAGE"}},
        "doors": {},
    }
    response = client.post("/buildings", json={"name": "Shed", "floors": [floor]})
    assert response.status_code == 201
    room = response.json()["floors"][0]["rooms"]["1"]
    assert room["adjacent_rooms"] == [] and room["doors"] == []


def test_concurrent_identical_doors_create_only_one(client, building_id):
    # TestClient sends requests one at a time, so call the service directly
    # with two sessions running at the same time.
    async def race():
        engine = create_async_engine(os.environ["DATABASE_URL"])
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def attempt():
            # Imported here: the module creates its engine from DATABASE_URL on import,
            # which the client fixture sets.
            from aecom_task.services import buildings as building_service

            async with sessions() as session:
                payload = DoorCreate(connects_rooms=[7, 13])
                return await building_service.add_door(session, building_id, 0, payload)

        try:
            return await asyncio.gather(attempt(), attempt(), return_exceptions=True)
        finally:
            await engine.dispose()

    results = asyncio.run(race())

    errors = [type(r).__name__ for r in results if isinstance(r, Exception)]
    assert errors == ["ConflictError"], results
    floor = client.get(f"/buildings/{building_id}").json()["floors"][0]
    new_doors = [d for d in floor["doors"].values() if d["connects_rooms"] == [7, 13]]
    assert len(new_doors) == 1
