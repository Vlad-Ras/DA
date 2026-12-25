from fastapi import Request
from fastapi.responses import JSONResponse


class ApiFailure(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


def error(request: Request, status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"code": code, "message": message, "requestId": request.state.request_id},
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
    )


def unavailable() -> ApiFailure:
    return ApiFailure(503, "DB_UNAVAILABLE", "База данных недоступна")


def forbidden() -> ApiFailure:
    return ApiFailure(403, "FORBIDDEN", "Недостаточно прав")
