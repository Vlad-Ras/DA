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


@router.post("/uploads")
async def create_upload(request: Request):
    return _not_implemented(request)


@router.get("/uploads/{id}")
async def get_upload(id: str, request: Request):
    return _not_implemented(request)


@router.patch("/uploads/{id}")
async def append_upload(id: str, request: Request):
    return _not_implemented(request)


@router.delete("/uploads/{id}")
async def cancel_upload(id: str, request: Request):
    return _not_implemented(request)


@router.post("/uploads/{id}/complete")
async def complete_upload(id: str, request: Request):
    return _not_implemented(request)


@router.get("/files")
async def list_files(request: Request):
    return _not_implemented(request)


@router.get("/files/{id}")
async def get_file(id: str, request: Request):
    return _not_implemented(request)


@router.delete("/files/{id}")
async def delete_file(id: str, request: Request):
    return _not_implemented(request)


@router.get("/files/{id}/versions")
async def list_versions(id: str, request: Request):
    return _not_implemented(request)


@router.get("/files/{id}/versions/{versionId}")
async def get_version(id: str, versionId: str, request: Request):
    return _not_implemented(request)


@router.get("/files/{id}/versions/{versionId}/download")
async def download_version(id: str, versionId: str, request: Request):
    return _not_implemented(request)


@router.post("/files/{id}/versions/{versionId}/restore")
async def restore_version(id: str, versionId: str, request: Request):
    return _not_implemented(request)


@router.post("/files/{id}/restore")
async def restore_file(id: str, request: Request):
    return _not_implemented(request)


@router.get("/intake")
async def list_intake(request: Request):
    return _not_implemented(request)


@router.get("/intake/{id}")
async def get_intake(id: str, request: Request):
    return _not_implemented(request)


@router.put("/intake/{id}/assignment")
async def assign_intake(id: str, request: Request):
    return _not_implemented(request)