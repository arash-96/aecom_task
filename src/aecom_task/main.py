from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from aecom_task.routers import buildings
from aecom_task.services.buildings import ConflictError, InvalidDoorError, NotFoundError

app = FastAPI(title="Aecom Task")
app.include_router(buildings.router)

STATUS_CODES: dict[type[Exception], int] = {
    NotFoundError: 404,
    ConflictError: 409,
    InvalidDoorError: 422,
}


async def service_error_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=STATUS_CODES[type(exc)], content={"detail": str(exc)})


for error in STATUS_CODES:
    app.add_exception_handler(error, service_error_handler)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
