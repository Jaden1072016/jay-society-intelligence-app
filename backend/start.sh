#!/bin/sh
# Web service entrypoint: apply migrations, then serve API + PWA.
set -e
alembic upgrade head
exec uvicorn jsi.api.app:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*' --no-access-log
