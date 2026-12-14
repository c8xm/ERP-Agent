"""Packing photo storage service with strict MIME/size validation and tenant isolation."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from erp_agent.core.exceptions import NotFoundError, ValidationError

ALLOWED_IMAGE_CONTENT_TYPES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
MAX_PACKING_PHOTO_BYTES = 10 * 1024 * 1024  # 10 MiB


@dataclass(frozen=True)
class StoredMediaObject:
    tenant_id: str
    object_key: str
    filename: str
    content_type: str
    size_bytes: int
    sha256: str
    url: str


class MediaStorageService:
    """Stores tenant-isolated warehouse packing photos with safe filename generation."""

    def __init__(self, *, base_dir: str | Path, bucket: str = "erp-packing-photos") -> None:
        self._base_dir = Path(base_dir)
        self._bucket = bucket

    def save_packing_photo(
        self,
        *,
        tenant_id: str,
        content_type: str,
        data: bytes,
        order_ref: str | None = None,
    ) -> StoredMediaObject:
        normalized_ct = content_type.split(";")[0].strip().lower()
        ext = ALLOWED_IMAGE_CONTENT_TYPES.get(normalized_ct)
        if ext is None:
            raise ValidationError(
                f"Unsupported image content_type '{content_type}'. Allowed: JPEG, PNG, WebP.",
                details={"content_type": content_type},
            )
        if not data:
            raise ValidationError("Uploaded packing photo is empty.")
        if len(data) > MAX_PACKING_PHOTO_BYTES:
            raise ValidationError(
                f"Packing photo exceeds maximum size of {MAX_PACKING_PHOTO_BYTES} bytes.",
                details={"size_bytes": len(data)},
            )

        digest = hashlib.sha256(data).hexdigest()
        prefix = f"{order_ref.strip()}_" if order_ref and order_ref.strip().isalnum() else ""
        filename = f"{prefix}{uuid4().hex[:12]}{ext}"
        tenant_dir = self._base_dir / tenant_id
        tenant_dir.mkdir(parents=True, exist_ok=True)
        target_path = tenant_dir / filename
        target_path.write_bytes(data)

        object_key = f"{self._bucket}/{tenant_id}/{filename}"
        url = f"/api/v1/media/files/{tenant_id}/{filename}"
        return StoredMediaObject(
            tenant_id=tenant_id,
            object_key=object_key,
            filename=filename,
            content_type=normalized_ct,
            size_bytes=len(data),
            sha256=digest,
            url=url,
        )

    def read_packing_photo(self, *, tenant_id: str, filename: str) -> tuple[bytes, str]:
        if "/" in filename or "\\" in filename or ".." in filename:
            raise ValidationError("Invalid media filename.")
        path = self._base_dir / tenant_id / filename
        if not path.is_file():
            raise NotFoundError(f"Packing photo '{filename}' not found.")

        ext = path.suffix.lower()
        ct_map = {v: k for k, v in ALLOWED_IMAGE_CONTENT_TYPES.items()}
        content_type = ct_map.get(ext, "application/octet-stream")
        return path.read_bytes(), content_type
