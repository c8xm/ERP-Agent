"""Warehouse packing photo upload & retrieval endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict

from erp_agent.api.deps import get_tenant_id, require_internal_auth
from erp_agent.core.config import Settings, get_settings
from erp_agent.core.tenant import validate_tenant_id
from erp_agent.storage.media import MediaStorageService

router = APIRouter(prefix="/media", tags=["media"])


class PackingPhotoUploadResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    object_key: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    url: str


def get_media_storage(settings: Settings = Depends(get_settings)) -> MediaStorageService:
    return MediaStorageService(
        base_dir=settings.media_local_dir,
        bucket=settings.minio_bucket_media,
    )


@router.post(
    "/packing-photos",
    response_model=PackingPhotoUploadResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_internal_auth)],
)
async def upload_packing_photo(
    file: UploadFile = File(...),
    order_ref: str | None = Form(default=None),
    tenant_id: str = Depends(get_tenant_id),
    storage: MediaStorageService = Depends(get_media_storage),
) -> PackingPhotoUploadResponse:
    data = await file.read()
    stored = storage.save_packing_photo(
        tenant_id=tenant_id,
        content_type=file.content_type or "application/octet-stream",
        data=data,
        order_ref=order_ref,
    )
    return PackingPhotoUploadResponse(
        tenant_id=stored.tenant_id,
        object_key=stored.object_key,
        filename=stored.filename,
        content_type=stored.content_type,
        size_bytes=stored.size_bytes,
        sha256=stored.sha256,
        url=stored.url,
    )


@router.get("/files/{tenant_id}/{filename}")
async def get_packing_photo(
    tenant_id: str,
    filename: str,
    storage: MediaStorageService = Depends(get_media_storage),
) -> Response:
    safe_tenant = validate_tenant_id(tenant_id)
    data, content_type = storage.read_packing_photo(tenant_id=safe_tenant, filename=filename)
    return Response(content=data, media_type=content_type)
