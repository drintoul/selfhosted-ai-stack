# Contributing

## Design principles

- Keep services independently buildable, deployable, and upgradeable.
- Do not add placeholder services for future phases unless the phase design explicitly approves them.
- Treat the harness as the controlled pivot between trust zones.
- Prefer deterministic, testable policy enforcement over implicit framework behavior.
- Keep public exposure opt-in, explicit, and documented.

## Required development constraints

- Use exact image tags and, where practical, verified image digests. Never use `:latest`.
- Keep Python dependencies inside containers; do not install project dependencies on the host.
- Regenerate `requirements.txt` or `requirements-dev.txt` with hashes whenever a corresponding `.in` file changes.
- Use required `${VAR:?}` interpolation in Compose files. Do not introduce hidden `${VAR:-default}` fallbacks.
- Mirror every new environment variable in the relevant `.env.example`.
- Do not commit `.env` files, credentials, tokens, private prompts, or generated runtime data.
- Do not mount the Docker socket into agent services.
- Preserve non-root execution, dropped capabilities, `no-new-privileges`, read-only filesystems, and explicit resource limits.

## Local setup

```bash
cp networks/.env.example networks/.env
chmod 600 networks/.env
./networks/bootstrap.sh
./networks/verify.sh

cd services/harness
cp .env.example .env
chmod 600 .env
docker compose build
docker compose up -d
```

## Verification

Run the Docker-only test suite before submitting changes:

```bash
cd services/harness
./scripts/test.sh
```

The script builds and runs the dedicated Compose test target:

```bash
docker compose --profile test build harness-test
docker compose --profile test run --rm harness-test
```

The test container runs with networking disabled. Tests that require live network access do not belong in this suite without an explicit design decision and a separate test target.

Also validate Compose syntax and shell scripts when changing them:

```bash
cd services/harness
docker compose config --quiet
bash -n scripts/test.sh ../../networks/bootstrap.sh ../../networks/verify.sh
```

## Policy changes

Changes to the SSRF, budget, or tool-policy modules require tests for both allowed and denied behavior. At minimum, consider:

- RFC1918, loopback, link-local, metadata, multicast, reserved, and unspecified IP ranges
- IPv4-mapped or otherwise encoded IP representations
- non-canonical decimal, octal-style, and hexadecimal IPv4 hostnames
- exact budget boundaries and overrun behavior
- unknown LangGraph nodes and default-deny tool behavior

Live adapters must not bypass the policy module. Before a hostname is used for a real connection, resolve it, validate every resulting address, and connect only to a validated address.

## Commit and review expectations

- Keep changes focused and explain why the change is needed.
- Include regression tests for bug fixes.
- Update documentation when behavior, security boundaries, or operational commands change.
- Call out intentional security exceptions prominently; do not hide them in unrelated changes.
