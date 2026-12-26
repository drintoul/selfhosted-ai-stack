ARG QDRANT_UPSTREAM_IMAGE
FROM ${QDRANT_UPSTREAM_IMAGE}

USER root
RUN groupadd --gid 10001 qdrant \
    && useradd --uid 10001 --gid qdrant --home-dir /qdrant --shell /usr/sbin/nologin qdrant \
    && mkdir -p /qdrant/data/storage /qdrant/data/snapshots \
    && chown -R qdrant:qdrant /qdrant/data

USER qdrant
