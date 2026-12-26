FROM ghcr.io/astral-sh/uv:0.12.15@sha256:62f8c047d0a0e9ece6b53fc63df902585a67a47a7f318ddec4a37db586edc8e3 AS uv
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS base

FROM base AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /srv/twiggy
COPY pyproject.toml uv.lock ./
RUN --mount=type=secret,id=build_ca_bundle,target=/run/secrets/build_ca_bundle \
    if test -s /run/secrets/build_ca_bundle; then export SSL_CERT_FILE=/run/secrets/build_ca_bundle; fi && \
    uv sync --locked --no-dev --no-install-project --python /usr/local/bin/python --no-cache

FROM base AS runtime
WORKDIR /srv/twiggy
ENV PATH="/srv/twiggy/.venv/bin:${PATH}" \
    PORT=8000 TWIGGY_DB=/var/lib/twiggy/twiggy.sqlite3 \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN groupadd --gid 10001 twiggy && useradd --uid 10001 --gid twiggy --no-create-home twiggy && \
    install -d -o twiggy -g twiggy -m 700 /var/lib/twiggy
COPY --from=dependencies /srv/twiggy/.venv ./.venv
COPY app ./app
COPY static ./static
COPY --chown=twiggy:twiggy twiggy_genie_v1/restaurants.json twiggy_genie_v1/dishes.json ./twiggy_genie_v1/
USER twiggy
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3).close()"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--timeout-graceful-shutdown", "20", "--no-access-log"]
