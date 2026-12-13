# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SERVICE_NAME=verdict HOME=/tmp HEARTBEAT_FILE=/tmp/heartbeat
WORKDIR /srv

COPY verdict/requirements.txt .
RUN pip install -r requirements.txt
COPY shared /tmp/shared
RUN pip install /tmp/shared && rm -rf /tmp/shared
COPY verdict/verdict ./verdict
# The scheduled jobs (Azure Container Apps jobs) run from this image too.
COPY scheduler/handler.py ./scheduler/handler.py

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import os,time,sys; sys.exit(0 if time.time()-os.path.getmtime('/tmp/heartbeat')<90 else 1)"
CMD ["python", "-m", "verdict.main"]
