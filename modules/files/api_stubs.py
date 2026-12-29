from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/v1", tags=["B"])


def _error_response(request: Request, code: str, message: str, status: int) -> JSONResponse:
    request_id = getattr(request.state, "request_id", None)
    return JSONResponse(
        status_code=status,
        content={
            "code": code,
            "message": message,
            "requestId": request_id,
        },
    )


def _not_implemented(request: Request) -> JSONResponse:
    return _error_response(
        request, "NOT_IMPLEMENTED", "Endpoint is not implemented yet", 501
    )

@router.get("/intake")
async def list_intake(request: Request):
    return _not_implemented(request)


@router.get("/intake/{id}")
async def get_intake(id: str, request: Request):
    return _not_implemented(request)


@router.put("/intake/{id}/assignment")
async def assign_intake(id: str, request: Request):
    return _not_implemented(request)