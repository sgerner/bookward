FROM --platform=$BUILDPLATFORM ghcr.io/astral-sh/uv:0.13.10-python3.12-trixie-slim@sha256:a3fdff607889036fef414975e3701d14a2b6734ffec10cbdd5ce60d2b6c8853a AS export
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv export --locked --offline --no-dev --format requirements.txt --no-annotate --no-header --no-emit-project -o requirements.txt \
    && uv export --locked --offline --only-group build --format requirements.txt --no-annotate --no-header -o build-requirements.txt

FROM --platform=$BUILDPLATFORM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS build
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=export /app/build-requirements.txt ./
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r build-requirements.txt
COPY pyproject.toml ./
COPY afterword_engine ./afterword_engine
RUN pip wheel --no-cache-dir --no-deps --no-build-isolation --no-index --wheel-dir /wheels .

FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AFTERWORD_DB=/data/afterword.db AFTERWORD_BACKUP_DIR=/backups OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini tzdata \
    && rm -rf /var/lib/apt/lists/*
COPY --from=export /app/requirements.txt ./
RUN pip install --no-cache-dir --no-deps --require-hashes --only-binary=:all: -r requirements.txt \
    && rm requirements.txt
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-deps --no-index --only-binary=:all: --find-links /wheels bookward-engine \
    && pip check \
    && rm -rf /wheels
RUN useradd --create-home --uid 10001 afterword \
    && mkdir -p /data /backups \
    && chown -R afterword:afterword /app /data /backups
USER afterword
VOLUME ["/data", "/backups"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"]
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "afterword_engine.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "25"]
