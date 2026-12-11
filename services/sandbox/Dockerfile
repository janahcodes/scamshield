# syntax=docker/dockerfile:1
# Microsoft's Playwright image: Ubuntu + Chromium + the libraries it needs.
# The tag must match playwright== in requirements.txt.
FROM mcr.microsoft.com/playwright/python:v1.66.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SERVICE_NAME=sandbox HOME=/tmp HEARTBEAT_FILE=/tmp/heartbeat
WORKDIR /srv

COPY sandbox/requirements.txt .
RUN pip install --break-system-packages -r requirements.txt
COPY shared /tmp/shared
RUN pip install --break-system-packages /tmp/shared && rm -rf /tmp/shared
COPY sandbox/sandbox ./sandbox

# pwuser is the image's unprivileged user. In ECS the root filesystem is also
# read-only; Chromium writes only to /tmp, which is a separate scratch volume.
USER pwuser

# Healthy while the worker loop keeps touching its heartbeat (every <= 20 s).
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
  CMD python3 -c "import os,time,sys; sys.exit(0 if time.time()-os.path.getmtime('/tmp/heartbeat')<90 else 1)"
CMD ["python3", "-m", "sandbox.main"]
