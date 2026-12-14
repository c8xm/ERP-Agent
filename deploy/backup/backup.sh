#!/bin/sh
set -eu

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BACKUP_DIR="/backups"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
RAW_DUMP="${BACKUP_DIR}/${PGDATABASE}_${TIMESTAMP}.dump"
ENC_DUMP="${RAW_DUMP}.enc"
SHA_FILE="${ENC_DUMP}.sha256"

if [ -z "${BACKUP_ENCRYPTION_KEY:-}" ]; then
  echo "[backup] ERROR: BACKUP_ENCRYPTION_KEY must be set." >&2
  exit 1
fi

echo "[backup] Starting encrypted PostgreSQL backup at ${TIMESTAMP}..."
pg_dump --format=custom --no-owner --no-privileges -f "${RAW_DUMP}"

# Encrypt with AES-256-CBC + PBKDF2 (100k iterations)
openssl enc -aes-256-cbc -pbkdf2 -iter 100000 -salt \
  -in "${RAW_DUMP}" \
  -out "${ENC_DUMP}" \
  -pass env:BACKUP_ENCRYPTION_KEY

rm -f "${RAW_DUMP}"
sha256sum "${ENC_DUMP}" > "${SHA_FILE}"

# Optional upload to MinIO object storage
if [ -n "${MINIO_ENDPOINT:-}" ] && [ -n "${MINIO_ROOT_USER:-}" ] && [ -n "${MINIO_ROOT_PASSWORD:-}" ]; then
  mc alias set backup-minio "${MINIO_ENDPOINT}" "${MINIO_ROOT_USER}" "${MINIO_ROOT_PASSWORD}" >/dev/null
  mc cp "${ENC_DUMP}" "backup-minio/${MINIO_BUCKET_BACKUPS:-erp-backups}/"
  mc cp "${SHA_FILE}" "backup-minio/${MINIO_BUCKET_BACKUPS:-erp-backups}/"
  echo "[backup] Uploaded encrypted backup to MinIO bucket ${MINIO_BUCKET_BACKUPS:-erp-backups}."
fi

# Prune local backups older than retention window
find "${BACKUP_DIR}" -type f \( -name "*.dump.enc" -o -name "*.sha256" \) -mtime "+${RETENTION_DAYS}" -delete
echo "[backup] Completed encrypted backup: ${ENC_DUMP}"
