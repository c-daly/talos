# End-to-End Tests

This directory contains Talos's end-to-end (e2e) integration tests and their supporting infrastructure.

## Directory Structure

```
containers/
├── .env.test
├── STACK_VERSION
├── docker-compose.test.yml
└── docker-compose.test.sophia.yml
```

## Stack Configuration

The test stack is **generated from LOGOS** using the `render-test-stacks` command. This ensures consistency across all repos.

The legacy `tests/e2e/stack/talos/` path links to `containers/` for existing
commands. The default Compose project is now `talos-test`; if an older
`talos` project is running, inspect and stop that project explicitly using
`docker compose -p talos -f containers/docker-compose.test.yml ps -a` and then
the same command with `down`.

### Services

Talos's native integration tests require Milvus for vector similarity search.
The full generated stack also contains infrastructure for connected services,
including Neo4j for Sophia.

### Port Allocation

Talos uses the 57xxx host port range for its generated test stack.
| Service | Host Port | Container Port |
|---------|----------------------------------|----------------|
| Neo4j HTTP | 57474 | 7474 |
| Neo4j Bolt | 57687 | 7687 |
| Milvus gRPC | 57530 | 19530 |
| Milvus Health | 57091 | 9091 |
| Redis | 6379 (override `TALOS_TEST_REDIS_PORT`) | 6379 |

## Running Integration Tests

### Using the Helper Script

```bash
# Run all integration tests
./scripts/run_integration_stack.sh

# Run specific tests
./scripts/run_integration_stack.sh tests/integration/test_specific.py -v
```

The script will:
1. Start Milvus and its supporting etcd and MinIO services
2. Wait for all services to be healthy
3. Run pytest with the specified arguments
4. Clean up containers on exit

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `TALOS_REPO_ROOT` | Override repo root detection | Auto-detected |
| `HEALTH_TIMEOUT` | Seconds to wait for services | 180 |
| `COMPOSE_CMD` | Docker compose command | `docker compose` |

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
