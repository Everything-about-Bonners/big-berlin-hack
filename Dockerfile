FROM python:3.12-slim
WORKDIR /srv/app
# HOME/TMPDIR point at the only writable path: the root fs is read-only in compose (tmpfs /tmp).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp TMPDIR=/tmp
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
# Fixed UID so volumes/scanners see a stable non-root user. App files stay root-owned (read-only for app).
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY app ./app
COPY web ./web
COPY docs/amtshelfer.md ./docs/amtshelfer.md
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/api/health',timeout=2)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
