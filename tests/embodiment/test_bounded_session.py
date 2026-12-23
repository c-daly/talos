"""Test the client against an independently implemented wire endpoint."""

from collections.abc import Iterator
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
        self.requests: list[dict[str, Any]] = []
        self.failure = ""


class Handler(socketserver.StreamRequestHandler):
    server: Endpoint

    def send(self, message: dict[str, Any]) -> None:
        self.wfile.write(json.dumps(message).encode() + b"\n")

    def handle(self) -> None:
        self.send(MANIFEST)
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
                reply.update(status="rejected", reason="command unavailable")
            self.send(reply)


@pytest.fixture
def endpoint() -> Iterator[Endpoint]:
    with Endpoint() as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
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


def test_rejected_command_keeps_session_available(endpoint: Endpoint) -> None:
    body = BoundedBodySession(*endpoint.server_address)
    try:
        endpoint.failure = "rejected"
        with pytest.raises(BodyUnavailable, match="command unavailable"):
            body.execute({"pulse": [0.5]})
        endpoint.failure = ""
        assert body.observe()["capture_time"] == 4
    finally:
        body.close()
