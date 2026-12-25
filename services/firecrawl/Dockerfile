ARG FIRECRAWL_RUST_BUILD_IMAGE
ARG FIRECRAWL_DEBIAN_RUNTIME_IMAGE
FROM ${FIRECRAWL_RUST_BUILD_IMAGE} AS build
ARG FIRECRAWL_LOCAL_VERSION
RUN test -n "${FIRECRAWL_LOCAL_VERSION}" \
    && cargo install firecrawl-local --version "${FIRECRAWL_LOCAL_VERSION}" --locked --root /out

FROM ${FIRECRAWL_DEBIAN_RUNTIME_IMAGE}
RUN groupadd --gid 10001 firecrawl \
    && useradd --uid 10001 --gid firecrawl --home-dir /home/firecrawl --shell /usr/sbin/nologin firecrawl
COPY --from=build /out/bin/firecrawl-local /usr/local/bin/firecrawl-local
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
USER 10001:10001
ENTRYPOINT ["/usr/local/bin/firecrawl-local"]
