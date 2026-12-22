# Integration Testing with LOGOS Infrastructure

Talos's native integration tests use Milvus and simulated body components. The stack configuration is
**generated from LOGOS** using the `render-test-stacks` command, ensuring consistency
across all repos.

## Stack Configuration

The test stack files are located in `containers/`:
- `docker-compose.test.yml` - shared generated infrastructure for native and connected tests
- `docker-compose.test.sophia.yml` - Optional Sophia stub service
- `.env.test` - Environment variables for the stack
- `STACK_VERSION` - fingerprint of the generated configuration

### Port Allocation

Talos uses the 57xxx host port range for its generated test stack.
| Service | Host Port | Container Port |
|---------|----------------------------------|----------------|
| Neo4j HTTP | 57474 | 7474 |
| Neo4j Bolt | 57687 | 7687 |
| Milvus gRPC | 57530 | 19530 |
| Milvus Health | 57091 | 9091 |
| Redis | 6379 (override `TALOS_TEST_REDIS_PORT`) | 6379 |

## Recommended Workflow: `scripts/run_integration_stack.sh`

```bash
cd /home/fearsidhe/projects/LOGOS/talos
./scripts/run_integration_stack.sh                # starts stack + runs pytest -m integration -v
./scripts/run_integration_stack.sh tests/integration/test_milvus_comprehensive.py -k metadata
```

Alternative (standard runner):

```bash
./scripts/run_tests.sh integration
```

The helper:

1. Checks the published test ports before starting services.
2. Uses `docker compose ps -q` to locate the actual container IDs from
	 `containers/docker-compose.test.yml` (override with `COMPOSE_FILE`).
3. Waits for Milvus to become healthy, with log tailing on failure.
4. Exports the expected `MILVUS_*` variables, then runs pytest.

### Environment Overrides

| Variable | Description |
| --- | --- |
| `COMPOSE_FILE` | Path to the compose file (defaults to `containers/docker-compose.test.yml`). |
| `COMPOSE_CMD` | Change the compose binary, e.g. `COMPOSE_CMD="docker compose --project-name talos-test"`. |
| `HEALTH_TIMEOUT` | Seconds to wait for each service before failing (default 180). |
| `REUSE_EXISTING_STACK=1` | Skip `docker compose up`; assumes the stack is already running. |
| `KEEP_STACK_RUNNING=1` | Leave services running after pytest completes. |
| `RUN_TESTS=0` | Start the stack (and optionally keep it up) without invoking pytest. |
| `PYTEST_BIN` | Override the pytest command (default `poetry run pytest`). |
| `TALOS_REPO_ROOT` | Override automatic detection of the repository root (used by tests and scripts). |
| `MILVUS_HOST`, `MILVUS_PORT` | Milvus connection info (defaults to `localhost` and the published test port). |

Examples:

```bash
# Keep services running for manual debugging
KEEP_STACK_RUNNING=1 ./scripts/run_integration_stack.sh

# Reuse an existing stack and only run a subset of tests
REUSE_EXISTING_STACK=1 ./scripts/run_integration_stack.sh tests/integration/test_milvus_comprehensive.py -k metadata

# Bring up services but skip pytest (useful for local dev shells)
RUN_TESTS=0 KEEP_STACK_RUNNING=1 ./scripts/run_integration_stack.sh

# Use different MinIO host ports if the defaults are unavailable
TALOS_TEST_MINIO_API_PORT=25900 TALOS_TEST_MINIO_CONSOLE_PORT=25901 ./scripts/run_integration_stack.sh
```

## Manual Workflow (Fallback)

To start the isolated native test stack manually from the Talos repo:

```bash
docker compose -f containers/docker-compose.test.yml up -d --wait milvus
docker compose -f containers/docker-compose.test.yml ps
```

Milvus and its etcd and MinIO dependencies start together. To run a full
connected stack, use the generated Compose file with the selected services and
optional Sophia overlay.

Then, from the Talos repository:

```bash
# Run unit + integration tests
export MILVUS_HOST=localhost
export MILVUS_PORT=57530
poetry run pytest

# Only integration tests
poetry run pytest -m integration

# Targeted files
poetry run pytest tests/integration/test_milvus_comprehensive.py -v
poetry run pytest tests/integration/test_sensor_suite.py -v
poetry run pytest tests/integration/test_e2e_scenario.py -v
```

## Test Behavior & Coverage

- Milvus-dependent integration tests skip when the service is unavailable. Local sensor and actuator integration tests can run independently.
- Example host test environment (the generated `.env.test` uses internal service addresses):

	```bash
	export MILVUS_HOST="localhost"
	export MILVUS_PORT="57530"
	```

- CI enforces **60%** coverage:

	```bash
	poetry run pytest --cov=talos --cov-report=term-missing --cov-report=xml
	```

## Regenerating Stack Files

If you need to update the stack configuration:

```bash
# From the LOGOS repo
cd /path/to/logos
poetry run python infra/scripts/render_test_stacks.py --repo talos

# Copy the generated files to talos
poetry run python infra/scripts/copy_test_stacks.py --repo talos
```

`STACK_VERSION` fingerprints the generated configuration.

## Troubleshooting

### Script exits early

- Port conflicts: choose available `TALOS_TEST_*_PORT` overrides or set
	`REUSE_EXISTING_STACK=1` if you intentionally started a custom test stack.
- Health timeout: inspect the streamed logs printed by the script, then rerun.

### Tests Skip: "Milvus not available"

```bash
docker ps | grep milvus
nc -zv localhost 57530
```

### Clean Slate

```bash
cd /path/to/talos
docker compose -f containers/docker-compose.test.yml down -v
docker compose -f containers/docker-compose.test.yml up -d milvus
```

## CI/CD

Integration tests are marked with `@pytest.mark.integration` and can be selectively run
in CI pipelines. Use the helper locally to match CI expectations before opening a PR.
