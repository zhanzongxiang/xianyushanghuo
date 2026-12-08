FROM python:3.11-slim-bookworm

ARG SOURCE_REVISION=unknown
LABEL org.opencontainers.image.title="XianYu cloud synchronization" \
      org.opencontainers.image.revision="${SOURCE_REVISION}"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app
WORKDIR /app

COPY deploy/requirements-cloud.txt /app/deploy/requirements-cloud.txt
RUN pip install --no-cache-dir -r deploy/requirements-cloud.txt \
    && groupadd --gid 10001 xianyu-cloud \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin xianyu-cloud

# Keep desktop automation, customer configuration and runtime data out of the image.
COPY xianyu_pipeline/__init__.py xianyu_pipeline/admin_auth.py \
     xianyu_pipeline/cloud_gateway.py xianyu_pipeline/cloud_admin.py \
     xianyu_pipeline/cloud_grants.py xianyu_pipeline/cloud_shared.py \
     xianyu_pipeline/database_storage.py xianyu_pipeline/data_server.py \
     xianyu_pipeline/data_protocol.py xianyu_pipeline/models.py \
     xianyu_pipeline/telegram_sources.py /app/xianyu_pipeline/
COPY xianyu_pipeline/static/cloud_admin.html xianyu_pipeline/static/cloud_admin_login.html \
     xianyu_pipeline/static/cloud_admin.css xianyu_pipeline/static/cloud_admin.js \
     xianyu_pipeline/static/workbench.css xianyu_pipeline/static/lucide.js \
     xianyu_pipeline/static/LUCIDE-LICENSE.txt /app/xianyu_pipeline/static/
COPY deploy/cloud_healthcheck.py /app/deploy/cloud_healthcheck.py

USER 10001:10001
CMD ["python", "-m", "xianyu_pipeline.cloud_gateway", "--config", "/etc/xianyu-cloud/gateway.json", "--host", "127.0.0.1", "--port", "8781"]
