"""The bounded request/reply extension of the Talos body socket interface."""

from __future__ import annotations

import json
import math
import socket
from typing import Any, cast

from opentelemetry import trace
from opentelemetry.trace import StatusCode

from talos.embodiment.spec import EntitySpec, validate_command

MAX_MESSAGE = 65536
EXCHANGE = "bounded-v1"
tracer = trace.get_tracer(__name__)


class BodyUnavailable(RuntimeError):
    """A body command was rejected, interrupted or could not be observed."""

    def __init__(self, status: str, reason: str) -> None:
        super().__init__(reason)
        self.status = status


class BoundedBodySession:
    """Discover and query a body that supports bounded command results.

    The older realtime SocketEmbodiment stream is still supported independently.
    A bounded exchange associates fresh feedback with one command. A timed-out
    connection is closed rather than replaying a possibly executed command.
    """

    def __init__(self, host: str, port: int, timeout: float = 35.0) -> None:
        self._socket = socket.create_connection((host, port), timeout)
        self._reader = self._socket.makefile("rb")
        self._closed = False
        self._request = 0
        self._last_capture = -math.inf
        try:
            self._manifest = self._receive()
            if self._manifest.get("type") == "error":
                raise BodyUnavailable(
                    str(self._manifest.get("status", "unavailable")),
                    "body session was not granted",
                )
            if (
                self._manifest.get("type") != "manifest"
                or self._manifest.get("exchange") != EXCHANGE
            ):
                raise BodyUnavailable("incompatible", "bounded exchange not offered")
            self._spec = EntitySpec.from_manifest(self._manifest)
        except Exception:
            self.close()
            raise

    def _receive(self) -> dict[str, Any]:
        raw = self._reader.readline(MAX_MESSAGE + 1)
        if not raw or len(raw) > MAX_MESSAGE or not raw.endswith(b"\n"):
            raise BodyUnavailable("unavailable", "incomplete body message")
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise BodyUnavailable("incompatible", "expected a body message")
        return value

    def describe(self) -> dict[str, Any]:
        return cast(dict[str, Any], json.loads(json.dumps(self._manifest)))

    def _exchange(self, kind: str, command: dict[str, Any]) -> dict[str, Any]:
        with tracer.start_as_current_span(
            "talos.body.exchange",
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            span.set_attribute("body.operation", kind)
            try:
                result = self._send_exchange(kind, command)
            except BodyUnavailable as error:
                span.set_status(StatusCode.ERROR, "BodyUnavailable")
                span.set_attribute("body.status", error.status)
                raise
            span.set_attribute("body.request_id", result["request_id"])
            return result

    def _send_exchange(self, kind: str, command: dict[str, Any]) -> dict[str, Any]:
        if self._closed:
            raise BodyUnavailable("unavailable", "body session has ended")
        self._request += 1
        request = {
            **command,
            "type": kind,
            "entity_id": self._spec.entity_id,
            "request_id": self._request,
        }
        try:
            data = json.dumps(request, allow_nan=False).encode() + b"\n"
            self._socket.sendall(data)
            response = self._receive()
            if (
                response.get("type") != "result"
                or response.get("request_id") != self._request
            ):
                raise BodyUnavailable("uncertain", "mismatched body response")
            self._check_identity(response)
            if "before" in response:
                self._check_identity(response["before"], nested=True)
            status = response.get("status")
            if status != "ok":
                raise BodyUnavailable(
                    str(status), str(response.get("reason", "rejected"))
                )
            before = None
            if kind == "cmd":
                before = self._observation(response["before"])
            observation = self._observation(response)
            result = {
                **observation,
                "request_id": self._request,
                "settled": response.get("settled"),
                "command_elapsed": response.get("command_elapsed"),
            }
            if before is not None:
                result["before"] = before
            return result
        except BodyUnavailable as exc:
            if exc.status != "rejected":
                self.close()
            raise
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            self.close()
            raise BodyUnavailable("uncertain", "body exchange interrupted") from exc

    def _check_identity(self, message: dict[str, Any], *, nested: bool = False) -> None:
        """Before samples may omit the session ID. No sample can override the manifest."""
        if not isinstance(message, dict):
            raise ValueError("invalid body response")
        if not nested or "entity_id" in message:
            if message.get("entity_id") != self._spec.entity_id:
                raise BodyUnavailable("uncertain", "mismatched session identity")
        if "body_id" in message and (
            self._spec.body_id is None or message["body_id"] != self._spec.body_id
        ):
            raise BodyUnavailable("uncertain", "mismatched body identity")

    def _observation(self, response: dict[str, Any]) -> dict[str, Any]:
        if self._spec.body_id is not None and any(
            type(response[key]) not in (int, float)
            for key in ("capture_time", "body_time")
        ):
            raise ValueError("expected numeric body timestamps")
        captured = float(response["capture_time"])
        body_time = float(response["body_time"])
        if (
            not math.isfinite(captured)
            or not math.isfinite(body_time)
            or not self._last_capture < captured <= body_time
        ):
            raise BodyUnavailable("uncertain", "body observation is stale")
        result: dict[str, Any] = {
            "capture_time": captured,
            "body_time": body_time,
        }
        if self._spec.body_id is not None:
            result.update(body_id=self._spec.body_id, entity_id=self._spec.entity_id)
        for key in ("observation", "sensor_status", "sensor_times"):
            if key != "observation" and key not in response:
                continue
            raw = response[key]
            if not isinstance(raw, dict):
                raise ValueError(f"invalid {key}")
            result[key] = {
                s.name: raw[s.name] for s in self._spec.sensors if s.name in raw
            }
        self._last_capture = captured
        return result

    def observe(self) -> dict[str, Any]:
        return self._exchange("observe", {})

    def execute(self, command: dict[str, Any]) -> dict[str, Any]:
        validate_command(self._spec, command)
        return self._exchange("cmd", command)

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._socket.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._reader.close()
            self._socket.close()
