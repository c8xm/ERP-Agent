FROM postgres:16-alpine

RUN apk add --no-cache openssl curl tzdata \
    && curl -fsSL https://dl.min.io/client/mc/release/linux-amd64/mc -o /usr/local/bin/mc \
    && chmod +x /usr/local/bin/mc

WORKDIR /backup-runner
COPY backup.sh /backup-runner/backup.sh
RUN chmod +x /backup-runner/backup.sh && mkdir -p /backups

ENTRYPOINT ["/bin/sh", "-c", "echo \"${BACKUP_CRON:-0 3 * * *} /backup-runner/backup.sh >> /proc/1/fd/1 2>&1\" > /etc/crontabs/root && crond -f -l 2"]
