# check=skip=InvalidDefaultArgInFrom
ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE} AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src

WORKDIR /app
RUN groupadd --gid 10001 harness \
    && useradd --uid 10001 --gid harness --home-dir /tmp --shell /usr/sbin/nologin harness

FROM base AS runtime
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements.txt \
    && python -m pip check
COPY src/ ./src/
USER 10001:10001
CMD ["python", "-m", "harness.main"]

FROM runtime AS test
USER root
COPY requirements-dev.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r requirements-dev.txt \
    && python -m pip check
COPY tests/ ./tests/
USER 10001:10001
CMD ["python", "-m", "pytest", "tests", "-q", "-p", "no:cacheprovider"]
