# Security Policy

## Scope

This project is a self-hosted, zero-trust-oriented AI agent stack. Security reports are welcome for issues involving:

- container escape or privilege-escalation paths caused by project configuration
- unintended host port exposure or network-boundary violations
- server-side request forgery (SSRF), DNS-rebinding, or egress-policy bypasses
- default-deny tool-policy or execution-budget bypasses
- dependency, image, or supply-chain integrity problems
- accidental exposure or logging of secrets, credentials, or sensitive prompts

Docker network segmentation is only one layer of the security model. Reports that identify realistic cross-network or cross-service attack paths are particularly valuable.

## Reporting a vulnerability

Do not open a public issue or pull request for an unpatched vulnerability. Do not include real secrets, personal data, private prompts, or production infrastructure details in a report.

If this repository is hosted on GitHub, use GitHub's private vulnerability reporting workflow. Otherwise, contact the repository maintainer through the private channel used to distribute this repository.

Include, where possible:

1. affected commit, image tag, or file path
2. security impact and attack prerequisites
3. minimal reproduction steps
4. relevant logs with secrets redacted
5. proposed mitigation, if known

## Supported versions

The project is in early phased development and has no numbered release line. Only the current repository state is considered supported. Security fixes are not guaranteed to be backported.

## Security expectations

Contributors and operators should preserve these defaults unless a documented design review explicitly changes them:

- no `:latest` or otherwise floating image tags
- pinned and hash-locked dependencies
- required environment interpolation with no silent Compose fallback values
- non-root containers
- `cap_drop: [ALL]`
- `no-new-privileges:true`
- read-only root filesystems where practical
- explicit CPU, memory, and PID limits
- no Docker socket mounts in agent services
- no direct host publication of the harness
- default-deny tool authorization
- deterministic per-run execution budgets
- RFC1918, loopback, link-local, metadata-address, and non-canonical IP egress denial

## Known architectural limitations

- Docker networks segment membership but do not alone provide complete zero-trust enforcement.
- The harness is intentionally multi-homed and therefore is the controlled pivot between trust zones.
- Because the harness is attached to `web_egress`, it technically has outbound network capability. The smoke and RAG ingestion paths intentionally invoke SearXNG, Firecrawl, Playwright, and validated target URLs through that zone.
- SearXNG is intentionally exposed only through its internal Docker network alias, but every member of `web_egress` can technically reach it because Docker network membership is not service-level authentication.
- SearXNG itself egresses to public upstream search engines. Public engines may observe query content and can rate-limit, CAPTCHA, or suspend automated traffic.
- Firecrawl Local uses bearer-token authentication and `FIRECRAWL_CLOUD=off`, but extraction requests still cause the service to contact target websites directly.
- The deterministic smoke graph passes content from up to three untrusted web sources into the local inference model. Source text is explicitly delimited and the prompt treats that content as data rather than instructions, but prompt-injection resistance is not a guarantee; smoke output must not yet be used to authorize actions or tool calls.
- The upstream Playwright rendering service does not implement application-level authentication; access is currently controlled only by Docker network membership. Its default `pnpm start` command is bypassed so Corepack does not download a package manager at runtime, but the image remains an upstream prebuilt dependency.
- The upstream Playwright service starts Chromium with `--no-sandbox`. Container isolation, a numeric non-root user, dropped capabilities, no-new-privileges, read-only state, resource limits, and upstream network guards mitigate but do not eliminate renderer-compromise risk.
- The policy module validates URL syntax and IP literals, and the smoke/RAG extraction paths now resolve target hostnames immediately before use and reject the URL when any resolved A/AAAA address is loopback, private, link-local, multicast, reserved, or otherwise non-public. This reduces simple DNS-rebinding risk, but it is not complete connection pinning: downstream HTTP clients still perform their own resolution and connections are not yet cryptographically or socket-level pinned to the validated address. Firecrawl Local and the Playwright service provide additional runtime network protections.
- The LAN admin UI is intentionally unauthenticated under the current deployment decision. Anyone able to reach its published LAN port can invoke the gateway through the server-side BFF, so network reachability is the authorization boundary. The UI backend and gateway credential must therefore never be exposed beyond the trusted LAN, and the admin port should be bound or firewalled narrowly when the LAN is not fully trusted.
- `agent-admin-ui` itself remains on internal `ingress` with no host port. The separate `agent-admin-ui-edge` TCP proxy is the only admin exposure component and is dual-homed on `ingress` and the non-internal `admin_edge` network. It forwards TCP only to the admin UI, but Docker network membership alone does not authenticate upstream callers.
- The admin UI keeps the gateway key server-side and must never render it into HTML, JavaScript, browser responses, or logs. Its static assets are local-only, use no external CDN resources, and are served with CSP, frame-denial, no-referrer, and nosniff headers.
- The ingress gateway and MCP server attach only to `ingress` and have no direct Docker-network path to inference, web-egress, or state services. They can still invoke the exposed harness execution and RAG endpoints, so the independent gateway and MCP bearer keys are high-value secrets and must be rotated if exposed.
- The MCP server invokes harness smoke/RAG endpoints directly rather than passing through the gateway. It therefore implements its own bearer verification, exact Host/Origin validation, request-size bound, validation, sanitized upstream errors, and rate limiting. Its key must not reuse the gateway key.
- Gateway and MCP bearer verification use constant-time comparison. Rate limiting is an in-memory fixed window, is reset by restart, and is not distributed across future replicas.
- Gateway and MCP access logs are structured JSON limited to metadata such as correlation ID, MCP method/tool or route, outcome/status, and latency. They must not include bearer tokens, authorization headers, secrets, full request bodies, or prompt text.
- Gateway-to-harness and MCP-to-harness traffic is plaintext inside the internal `ingress` network. Docker network isolation is the transport-confidentiality boundary; harness service-to-service authorization, TLS, and cryptographic service identity remain roadmap controls.
- Gateway CORS and MCP browser origins are disabled by default through explicit empty origin lists. Wildcard origins are rejected; any future cross-origin browser client must use exact configured origins. The LAN admin UI intentionally uses same-origin requests rather than CORS. MCP Host validation likewise uses exact configured values and rejects wildcards.
- PostgreSQL checkpoint contents can include user prompts, selected URLs, extracted untrusted web content, synthesis output, errors, and step traces. The PostgreSQL named volume must be treated as sensitive data, included only in protected backups, and never exposed through a host port. PostgreSQL audit events intentionally store bounded operational metadata rather than raw prompts or document text, but they still reveal operational activity and correlation/thread relationships and must receive the same access-control handling.
- Qdrant vector payloads can include source text and caller metadata. The Qdrant named volume must receive the same access-control and backup handling as other sensitive application data.
- PostgreSQL currently uses SCRAM authentication but plaintext transport inside the internal `state` network. Qdrant currently uses API-key authentication but plaintext HTTP/gRPC transport inside that network. Docker network isolation is the transport-confidentiality boundary; TLS and cryptographic service identity remain roadmap controls.
- The PostgreSQL role created by the official image is a database-cluster superuser. The cluster is dedicated to the harness, but separate migration/runtime least-privilege roles remain planned hardening work.
- LangGraph checkpoint deserialization uses strict msgpack handling and no pickle fallback. Smoke graph state is constrained to JSON-compatible primitives and LangChain/LangGraph safe built-in types; operators must not reintroduce arbitrary project objects into checkpointed state without reviewing deserialization allowlists.
- RAG payloads in Qdrant can contain source text, URLs, thread/correlation provenance, ingestion timestamps, and caller metadata. Treat the Qdrant volume as sensitive data, scope deletion operations narrowly, and do not expose collection contents to unauthorized operators.
- Qdrant telemetry and CORS are disabled and data-bearing API operations require an API key. Qdrant's `/healthz` endpoint remains intentionally unauthenticated for local container healthchecks.
- Qdrant's gRPC listener remains enabled because upstream environment configuration cannot represent the null value required to disable it. It is API-key protected and confined to the internal `state` network, but it is additional attack surface that should be disabled in a future hardening iteration.
- Durable checkpoints change deletion semantics: clearing chat state or retracting content requires explicit checkpoint/thread retention and deletion procedures that are not yet implemented.
- External Docker networks are host-global; sufficiently privileged Docker users and projects can attach additional containers to them.
