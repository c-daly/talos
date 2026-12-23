# Talos

[![CI](https://github.com/c-daly/talos/actions/workflows/ci.yml/badge.svg)](https://github.com/c-daly/talos/actions/workflows/ci.yml)

**Sensor/actuator abstraction layer for [Project LOGOS](https://github.com/c-daly/logos)**

Talos provides hardware abstraction: simulated sensors (camera, depth, IMU) and actuators (motors, grippers) for developing the cognitive architecture without physical hardware.

## Quick Start

### Telemetry

Talos records actuator details in its bounded local `TelemetryRecorder`. When
embedded in another LOGOS application, it emits actuator event counts and body
execution spans through the process's existing OpenTelemetry providers.
Standalone simulations can opt into Foundry's shared telemetry lifecycle:

```python
from talos import telemetry_session
from talos.scenarios.pick_and_place import PickAndPlaceScenario

with telemetry_session():
    scenario = PickAndPlaceScenario()
    success, actions = scenario.execute_pick_and_place("cup", "shelf")
```

The host endpoint defaults to `http://localhost:4317`, matching
[logos-otel](https://github.com/c-daly/logos-otel). Set an empty
`OTEL_EXPORTER_OTLP_ENDPOINT` or `OTEL_SDK_DISABLED=true` for independent local
execution. The session flushes telemetry at exit.

### Installation and examples

```bash
# Install
poetry install

# Test
./scripts/run_tests.sh unit

# Run examples
poetry run python examples/sensor_example.py
```

### Docker

```bash
docker pull ghcr.io/c-daly/talos:latest
docker run -p 8002:8002 \
  -e MILVUS_HOST=localhost \
  -e MILVUS_PORT=<TALOS_PORTS.milvus_grpc> \
  ghcr.io/c-daly/talos:latest
```

## Simulated Hardware

### Sensors

```python
from talos.sensors import SimulatedCamera, SimulatedDepth, SimulatedIMU

camera = SimulatedCamera(resolution=(640, 480))
depth = SimulatedDepth(resolution=(320, 240))
imu = SimulatedIMU()

image = camera.read()
depth_map = depth.read()
acceleration, gyroscope = imu.read()
```

### Actuators

```python
from talos.actuators import SimulatedMotor, SimulatedGripper

motor = SimulatedMotor(name="arm_joint_1")
gripper = SimulatedGripper()

motor.set_position(45.0)
gripper.close()
```

## Pick-and-Place Scenario

```python
from talos.scenarios import PickAndPlaceScenario

scenario = PickAndPlaceScenario()
scenario.run()
```

## Integration Tests

```bash
./scripts/run_tests.sh integration
```

The native integration launcher starts Milvus and its dependencies on the
57xxx test ports. The complete generated stack is available for cross-service
tests that include Sophia.

Environment overrides:
- `REUSE_EXISTING_STACK=1` - Skip docker compose up
- `KEEP_STACK_RUNNING=1` - Leave services running after tests

## CI Parity

```bash
poetry install --with dev
poetry run ruff check src tests
poetry run black --check src tests
poetry run mypy src
poetry run pytest --cov=talos --cov-report=term-missing --cov-fail-under=60
```

## Documentation

- [LOGOS Getting Started](https://github.com/c-daly/logos/blob/main/docs/guides/GETTING_STARTED.md)
- [Architecture Overview](https://github.com/c-daly/logos/blob/main/docs/architecture/ARCHITECTURE.md)
- [Testing Guide](https://github.com/c-daly/logos/blob/main/docs/guides/TESTING.md)

## License

MIT - see [LICENSE](LICENSE)
