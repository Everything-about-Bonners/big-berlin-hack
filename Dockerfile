FROM python:3.12-slim
WORKDIR /srv/app
# HOME/TMPDIR point at the only writable path: the root fs is read-only in compose (tmpfs /tmp).
# WEB_CONCURRENCY = uvicorn worker processes (uvicorn reads it as the --workers default). 5: the app is CPU-bound
# at ~100 users (PDF filling ~0.2 s CPU each, one GIL per process); ~90 MB per worker, mem_limit 1g.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp TMPDIR=/tmp WEB_CONCURRENCY=5
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
# DejaVu: the generated packet sheets (index, what to bring) print every UI language (app/packet.py).
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
# Fixed UID so volumes/scanners see a stable non-root user. App files stay root-owned (read-only for app).
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY app ./app
COPY web ./web
COPY docs/amtshelfer.md ./docs/amtshelfer.md
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/api/health',timeout=2)"
# Keep-alive 130 s > Caddy's 2 min upstream idle timeout: uvicorn's 5 s default closes connections Caddy is
# about to reuse (a race that surfaces as a 502 / "connection closed" under load).
# Graceful shutdown: on SIGTERM finish in-flight answers (streams take up to ~20 s) before exiting.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--timeout-graceful-shutdown", "50", "--timeout-keep-alive", "130"]
