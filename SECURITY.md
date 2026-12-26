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
- Because the harness is attached to `web_egress`, it technically has outbound network capability even though the current minimal agent path does not yet invoke search or other external tools.
- SearXNG is intentionally exposed only through its internal Docker network alias, but every member of `web_egress` can technically reach it because Docker network membership is not service-level authentication.
- SearXNG itself egresses to public upstream search engines. Public engines may observe query content and can rate-limit, CAPTCHA, or suspend automated traffic.
- Firecrawl Local uses bearer-token authentication and `FIRECRAWL_CLOUD=off`, but extraction requests still cause the service to contact target websites directly.
- The deterministic smoke graph passes untrusted web content into the local inference model. The prompt treats that content as data rather than instructions, but prompt-injection resistance is not a guarantee; smoke output must not yet be used to authorize actions or tool calls.
- The upstream Playwright rendering service does not implement application-level authentication; access is currently controlled only by Docker network membership. Its default `pnpm start` command is bypassed so Corepack does not download a package manager at runtime, but the image remains an upstream prebuilt dependency.
- The upstream Playwright service starts Chromium with `--no-sandbox`. Container isolation, a numeric non-root user, dropped capabilities, no-new-privileges, read-only state, resource limits, and upstream network guards mitigate but do not eliminate renderer-compromise risk.
- The current policy module validates URL syntax and IP literals but does not perform live DNS resolution or connection pinning. The search adapter uses it to filter result URLs before returning them to callers, and the scrape/browser adapters validate target and redirected URLs before use or return. Firecrawl Local and the Playwright service provide additional runtime network protections, but the harness does not yet validate every resolved address or connect only to a validated address.
- External Docker networks are host-global; sufficiently privileged Docker users and projects can attach additional containers to them.
