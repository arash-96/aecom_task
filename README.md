# Aecom Task

- **Create** a building from a JSON model (like the file given in input) (`POST /buildings`)
- **Read** a full building (`GET /buildings/{id}`)
- **Update** buildings attributes (`PATCH /buildings/{id}`)
- **Archive/unarchive** building, a soft delete that makes it read-only (`PATCH /buildings/{id}/archive`)
- **Add a door** (between two adjacent rooms or from a room to the outside) (`POST /buildings/{id}/floors/{level}/doors`)

Built with FastAPI and PostgreSQL. The input is validated using Pydantic V2 and the core rules are also enforced by database constraints. Full API docs are in the swagger at `/docs`.

## Getting started

**Requirements:**

- To run the API: Docker with Docker Compose.
- To run the tests: uv is required

From the project folder, start everything:

```bash
docker compose up --build
```

This starts PostgreSQL, applies the database migrations, and then starts the API.

Once it's running:

- API: http://localhost:8000
- Interactive docs (Swagger): http://localhost:8000/docs
- Health check: http://localhost:8000/health

Run the tests. Start Postgres first: if it isn't running, the endpoint tests are skipped and the run still passes.

```bash
# Run the tests
uv run pytest

# Run the tests with a coverage report
uv run pytest --cov --cov-report=term-missing
```

The tests create and use a separate `buildings_test` database (at localhost:5432, app/app login), so your development data is untouched.

Lint and format check:

```bash
uv run ruff check .
uv run ruff format --check .
```

## Tech stack

**App**

- Python 3.13, FastAPI
- Pydantic v2 (validation)
- Swagger / OpenAPI (API docs)

**Data**

- PostgreSQL 17
- SQLAlchemy (async)
- Alembic (versioned schema migrations)

**Tooling**

- uv (replaces pip, pip-tools and virtualenv)
- Docker
- pytest
- Ruff (linting and formatting)

## Design decisions

### SQL vs NoSQL

The data is relational (buildings have floors, floors have rooms, and rooms connect through doors), so I chose PostgreSQL. The cost of choosing a SQL over a NoSQL database is mapping the nested JSON input onto several tables. The benefit is that foreign keys and constraints enforce data integrity in the database itself.

### Database schema

The data is stored across six tables that mirror the building model:

| Table | Purpose |
|---|---|
| `buildings` | The building's name and an `archived` flag |
| `floors` | Floors of a building; one floor per level (unique `building_id, level`) |
| `rooms` | Rooms on a floor |
| `doors` | Doors on a floor, internal or external |
| `room_adjacency` | Pairs of neighbouring rooms |
| `door_rooms` | Links each door to the one or two rooms it connects |

### Data integrity

Rules are checked twice: Pydantic rejects bad input with a clear 422, and the database enforces the core rules again.

Enforced by the database:

- **One floor per level in a building**: unique `(building_id, level)`.
- **Room and door ids are unique within a floor**: unique `(floor_id, source_id)` on both tables.
- **Each adjacency is stored exactly once, and a room can't be adjacent to itself**: `room_adjacency` keeps one row per pair, with the check `room_a_id < room_b_id`. That check rules out both a reversed duplicate (B, A) and a self-pair (A, A).
- **A door can only link rooms on its own floor**: `door_rooms` has composite foreign keys `(door_id, floor_id)` → `doors` and `(room_id, floor_id)` → `rooms`, so the door and the room must share the same `floor_id`.

Enforced only in the application (Pydantic and the service layer):

- An internal door connects exactly 2 rooms and an external door connects 1.
- An internal door may only join adjacent rooms, and only one door may join a given pair.

These checks run in Python, so two simultaneous requests could both pass them. To prevent this, every write to a building first locks its row with `SELECT … FOR UPDATE`:

- Requests that change the same building wait for each other, one at a time.
- A test sends the same door request twice at once and checks that only one door is created.

### Async SQLAlchemy 2 with asyncpg

The async setup lets the server handle other requests while one waits on the database. I chose it for scalability, accepting the extra complexity that comes with it.

### Two model layers

Pydantic models define the API contract and SQLAlchemy models define the tables where the data is stored. A service layer maps between the two. This duplicates some code, but the storage can change without breaking clients.

### IDs

In the input file, each room appears with its id twice: once as the dictionary key and once as the `id` field.

```json
"13": {
  "id": 13,
  "name": "11599",
  "category": "BEDROOM",
  "adjacent_rooms": [6, 7, 17],
  "doors": ["51076"]
}
```

I treat these as the same id, and the input is rejected if they differ. Room and door ids are only unique within a floor, so they can't be the database primary key. Each row has its own internal id as the primary key, and the id from the file is stored as `source_id`. The client always sees the file id, and the database uses its own.

### Room doors

In the input file given to me each room–door link appear twice: in the room's `doors` list and in the door's `connects_rooms`. Only `connects_rooms` is stored, so there is one source of truth. The room's list is used as a check instead: the input is rejected if a room's `doors` list doesn't match the doors that connect to it.

## API behavior

### Updating a building

`PATCH /buildings/{building_id}` updates only the building's own attributes (currently just `name`). The idea is to give floors, rooms and doors their own update endpoints instead of replacing the whole object at once (the extra endpoints have not been implemented but they would be a good addition).

### Archived buildings are read-only

Archiving is a soft delete: the building stays in the database but is treated as inactive. Updating an archived building, or adding a door to one, returns `409 Conflict`. This protects archived data from accidental changes. To edit it, unarchive it first with `PATCH /buildings/{id}/archive` and `{"archived": false}`.

### Responses

One rule for every write: return the resource that was created or changed, as it is now stored.

- `POST /buildings`, `PATCH /buildings/{id}` and `PATCH /buildings/{id}/archive` return the full building, the same as `GET /buildings/{id}`. The client never needs a second request to see the result, and the response shows what was stored, not just what was sent (for example, adjacency listed on one side comes back on both).
- `POST /buildings/{id}/floors/{level}/doors` returns the new door: `{id, is_external, connects_rooms}`. The door is the resource that was created, and its id is assigned by the server, so the client needs it back.

Building the full response costs a few queries per write. That's negligible at this size. For very large buildings, clients could opt into a short response (see "If I had more time").

## Assumptions

- Each building has zero or more floors and each floor belongs to exactly one building.
- Room and door ids are unique only within a floor.
- A room cannot be adjacent to itself.
- A door connects different rooms: an internal door connects 2 rooms and an external door connects 1 room to the outside.
- A door is internal unless specified otherwise.
- A room's `doors` list must match the doors whose `connects_rooms` include it. Leaving the list out means the room has no doors.
- A room's `adjacent_rooms` list is optional too: leaving it out means the room lists no neighbours. 
- A new building is active by default. An archived building is read-only.
- Request bodies reject fields the API doesn't use with a 422, instead of silently ignoring them. For example, `archived` can't be set on `POST /buildings`, so new buildings always start active. This applies to the top level of each body; unknown fields inside a floor, room or door are still ignored.
- A building name must be at least 1 character. Names may repeat, because buildings are told apart by id.
- A door can only be added between adjacent rooms.

## If I had more time

**Finish the API**

- `GET /buildings` with pagination. At the moment you can't find a building without knowing its id.
- Endpoints for floors, rooms and doors (update, delete, add a room), so the model can be edited piece by piece instead of only at creation.
- Room `category` as an enum instead of free text (e.g. 'BEDROOM', 'LIVING_ROOM', 'KITCHEN').
- An idempotency key on `POST /buildings`, so a retried upload doesn't create a duplicate building.

**Production readiness**

- A readiness check that queries the database. `/health` currently returns `ok` even when Postgres is down.
- Configuration and secrets from the environment, not credentials hard-coded in `compose.yaml`.

**Performance**

- Batch inserts on create. Rows are currently inserted one at a time (5 rooms means 5 inserts), which is easy to read and fine at this size, but slow for large buildings.
- Let clients ask for a short response on writes (the standard `Prefer: return=minimal` header, or `201` with a `Location` header), so very large buildings aren't sent back on every change.

## Use of AI

I used AI (Claude Code) as a pair programmer for scaffolding, tests and code review. I read every change, ran the tests, and kept it only if I agreed with it.

**What I decided myself**
- The data model: buildings → floors → rooms and doors, stored in PostgreSQL because the data is relational.
- Storing each room–door link once (from the door's `connects_rooms`) and using the room's `doors` list only as a consistency check, so there is one source of truth.
- Keeping the file's ids as `source_id` next to the database primary key, because room and door ids only need to be unique within a floor.
- Archiving as a soft delete that makes a building read-only, and limiting `PATCH` to the building's own attributes.

**Where AI helped, and what I changed**
- **Scaffolding.** AI generated the Dockerfile, the endpoints and the SQLAlchemy tables from my model. I rejected parts of it:
  - It modelled archiving as an `archived_at` timestamp that defaulted to archived. I replaced it with an `archived` boolean that defaults to `false`, because a building should be active from the moment it is created.
  - It added `created_at` and `updated_at` columns the task didn't need, so I removed them.
  - It used `BigInteger` everywhere. I switched to `Integer`, because 2 billion ids is far more than this service needs, and it's easy to change back.
- **Tests.** AI helped write the first test suite. I later went through it and removed tests that only checked Pydantic or FastAPI behaviour or repeated another test (79 → 66 runs, same coverage).