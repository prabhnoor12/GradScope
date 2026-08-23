FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GRADSCOPE_DB=/data/gradscope.db \
    GRADSCOPE_REQUIRE_AUTH=true

WORKDIR /app

COPY pyproject.toml README.md ./
COPY gradscope ./gradscope
RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir ".[server,system,postgres,enterprise-auth]" \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin gradscope \
    && mkdir -p /data \
    && chown -R gradscope:gradscope /app /data

USER gradscope
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"

CMD ["uvicorn", "gradscope.server:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
