# syntax=docker/dockerfile:1
# Build context: services/ (so the shared package can be copied in).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SERVICE_NAME=api HOME=/tmp
WORKDIR /srv

# Tesseract reads text in uploaded screenshots when OCR_PROVIDER=tesseract
# (local runs). In AWS the API uses Amazon Textract instead.
ARG WITH_TESSERACT=1
RUN if [ "$WITH_TESSERACT" = "1" ]; then apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*; fi

COPY api/requirements.txt .
RUN pip install -r requirements.txt
COPY shared /tmp/shared
RUN pip install /tmp/shared && rm -rf /tmp/shared
COPY api/app ./app

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*"]
