"""Test the client against an independently implemented wire endpoint."""

from collections.abc import Iterator
from contextlib import closing
import json
import socketserver
import threading
from typing import Any

import pytest

from talos.embodiment.bounded_session import BodyUnavailable, BoundedBodySession


MANIFEST = {
    "type": "manifest",
    "exchange": "bounded-v1",
    "entity_id": "body-session",
    "kind": "body",
    "world_frame": "body",
    "clock": "realtime",
    "sensors": [{"name": "sample", "dtype": "float32", "shape": [1], "rate_hz": 1}],
    "actuators": [
        {"name": "pulse", "dtype": "float32", "shape": [1], "low": [-1], "high": [1]}
    ],
}


class Endpoint(socketserver.TCPServer):
    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.manifest: dict[str, Any] = MANIFEST.copy()
        self.overrides: dict[str, Any] = {}
        self.requests: list[dict[str, Any]] = []
        self.failure = ""


class Handler(socketserver.StreamRequestHandler):
    server: Endpoint

    def send(self, message: dict[str, Any]) -> None:
        self.wfile.write(json.dumps(message).encode() + b"\n")

    def handle(self) -> None:
        self.send(self.server.manifest)
        for line in self.rfile:
            request = json.loads(line)
            self.server.requests.append(request)
            capture = float(len(self.server.requests) * 2)
            reply = {
                "type": "result",
                "entity_id": request["entity_id"],
                "request_id": request["request_id"],
                "status": "ok",
                "observation": {"sample": [1.5], "extra": "not advertised"},
                "capture_time": capture,
                "body_time": capture + 0.05,
            }
            if request["type"] == "cmd":
                reply.update(
                    before={
                        "observation": {"sample": [1.0], "extra": "not advertised"},
                        "capture_time": capture - 1,
                        "body_time": capture - 0.95,
                    },
                    settled=True,
                    command_elapsed=0.5,
                )
            if self.server.failure == "eof":
                return
            if self.server.failure == "mismatch":
                reply["request_id"] += 1
            if self.server.failure == "stale":
                reply["capture_time"] = 0
            if self.server.failure == "rejected":
                reply.pop("before", None)
                reply.update(status="rejected", reason="command unavailable")
            self.send({**reply, **self.server.overrides})


@pytest.fixture
def endpoint() -> Iterator[Endpoint]:
    with Endpoint() as server:
        thread = threading.Thread(
            target=server.serve_forever, args=(0.05,), daemon=True
        )
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def test_client_discovers_and_pairs_feedback(endpoint: Endpoint) -> None:
    body = BoundedBodySession(*endpoint.server_address)
    try:
        assert body.describe() == MANIFEST
        current = body.observe()
        assert "entity_id" not in current and "body_id" not in current
        with pytest.raises(ValueError, match="finite"):
            body.execute({"pulse": [float("nan")]})
        assert len(endpoint.requests) == 1
        outcome = body.execute({"pulse": [0.5]})
        assert current["capture_time"] < outcome["before"]["capture_time"]
        assert outcome["before"]["capture_time"] < outcome["capture_time"]
        assert outcome["settled"] is True
        assert outcome["before"]["observation"] == {"sample": [1.0]}
        assert outcome["observation"] == {"sample": [1.5]}
        assert endpoint.requests[-1]["pulse"] == [0.5]
    finally:
        body.close()


def test_sensor_only_session_retains_provenance_across_reconnect(
    endpoint: Endpoint,
) -> None:
    endpoint.manifest.update(
        body_id="MIRA",
        time_basis="sim_seconds",
        sensors=[
            dict(
                name="camera", dtype="uint8", shape=[1, 1, 3], frame="front", rate_hz=30
            ),
            dict(name="imu", dtype="float32", shape=[3], frame="base", rate_hz=100),
            dict(name="lidar", dtype="float32", shape=[3], frame="top", rate_hz=10),
        ],
        actuators=[],
    )
    readings = {"camera": [[[0, 128, 255]]], "imu": [0.0, 0.0, 0.0]}
    states = {"camera": "present", "imu": "quiet", "lidar": "unavailable"}
    times = {"camera": 1.99, "imu": 2.0}
    endpoint.overrides.update(
        observation={**readings, "extra": [1]},
        sensor_status={**states, "extra": "present"},
        sensor_times={**times, "extra": 2.0},
    )
    with closing(BoundedBodySession(*endpoint.server_address)) as body:
        assert body.describe() == endpoint.manifest
        first = body.observe()
        assert first["observation"] == readings
        assert first["sensor_status"] == states
        assert first["sensor_times"] == times
        assert first["capture_time"] == 2.0
        assert first["body_time"] == 2.05
        with pytest.raises(ValueError, match="unknown actuator"):
            body.execute({"pulse": [0.5]})
    endpoint.manifest["entity_id"] = "next-session"
    endpoint.overrides["body_id"] = "MIRA"
    with closing(BoundedBodySession(*endpoint.server_address)) as body:
        second = body.observe()
    assert first["body_id"] == second["body_id"] == "MIRA"
    assert first["entity_id"] == "body-session"
    assert second["entity_id"] == "next-session"
    assert endpoint.requests == [
        {"type": "observe", "entity_id": session, "request_id": 1}
        for session in ["body-session", "next-session"]
    ]


def test_command_before_and_after_share_the_manifest_identity(
    endpoint: Endpoint,
) -> None:
    endpoint.manifest["body_id"] = "Skala"
    endpoint.overrides["body_id"] = "Skala"
    with closing(BoundedBodySession(*endpoint.server_address)) as body:
        result = body.execute({"pulse": [0.5]})
    for observation in (result["before"], result):
        assert observation["body_id"] == "Skala"
        assert observation["entity_id"] == "body-session"


@pytest.mark.parametrize(
    "identified, overrides",
    [
        (True, {"body_id": "skala"}),
        (True, {"body_id": None}),
        (False, {"body_id": "Skala"}),
        (False, {"body_id": None}),
        (True, {"entity_id": "wrong-session", "body_id": "Skala"}),
        (True, {"status": "rejected", "before": {"body_id": "MIRA"}}),
        (True, {"status": "rejected", "before": {"entity_id": "other-session"}}),
        (
            True,
            {
                "before": {
                    "body_id": "MIRA",
                    "capture_time": 1.0,
                    "body_time": 1.05,
                    "observation": {"sample": [1.0]},
                }
            },
        ),
    ],
)
def test_conflicting_identity_ends_the_session_without_replay(
    endpoint: Endpoint, identified: bool, overrides: dict[str, Any]
) -> None:
    if identified:
        endpoint.manifest["body_id"] = "Skala"
    endpoint.overrides = overrides
    with closing(BoundedBodySession(*endpoint.server_address)) as body:
        with pytest.raises(BodyUnavailable) as error:
            body.execute({"pulse": [0.5]})
        assert error.value.status == "uncertain"
        with pytest.raises(BodyUnavailable, match="session has ended"):
            body.observe()
    assert len(endpoint.requests) == 1


@pytest.mark.parametrize("field", ["sensor_times", "sensor_status"])
def test_malformed_metadata_cannot_silently_disappear(
    endpoint: Endpoint, field: str
) -> None:
    endpoint.overrides[field] = ["sample"]
    with closing(BoundedBodySession(*endpoint.server_address)) as body:
        with pytest.raises(BodyUnavailable) as error:
            body.observe()
        assert error.value.status == "uncertain"


@pytest.mark.parametrize(
    "field, value",
    [("capture_time", True), ("body_time", "2.05"), ("capture_time", 10**400)],
    ids=["boolean", "string", "overflow"],
)
def test_named_session_requires_numeric_times(
    endpoint: Endpoint, field: str, value: object
) -> None:
    endpoint.manifest["body_id"] = "MIRA"
    endpoint.overrides[field] = value
    with closing(BoundedBodySession(*endpoint.server_address)) as body:
        with pytest.raises(BodyUnavailable) as error:
            body.observe()
        assert error.value.status == "uncertain"
        with pytest.raises(BodyUnavailable, match="session has ended"):
            body.observe()


@pytest.mark.parametrize("failure", ["stale", "mismatch", "eof"])
def test_uncertain_result_closes_without_replay(
    endpoint: Endpoint, failure: str
) -> None:
    body = BoundedBodySession(*endpoint.server_address)
    try:
        body.observe()
        endpoint.failure = failure
        with pytest.raises(BodyUnavailable):
            body.execute({"pulse": [0.5]})
        with pytest.raises(BodyUnavailable, match="session has ended"):
            body.execute({"pulse": [0.5]})
        assert len(endpoint.requests) == 2
    finally:
        body.close()


@pytest.mark.parametrize(
    "named, overrides",
    [
        (False, {}),
        (True, {}),
        (True, {"before": {"body_id": "Skala", "entity_id": "body-session"}}),
    ],
)
def test_rejected_command_keeps_session_available(
    endpoint: Endpoint, named: bool, overrides: dict[str, Any]
) -> None:
    if named:
        endpoint.manifest["body_id"] = "Skala"
    body = BoundedBodySession(*endpoint.server_address)
    try:
        endpoint.failure = "rejected"
        endpoint.overrides = overrides
        with pytest.raises(BodyUnavailable, match="command unavailable"):
            body.execute({"pulse": [0.5]})
        endpoint.failure = ""
        endpoint.overrides = {}
        assert body.observe()["capture_time"] == 4
    finally:
        body.close()
