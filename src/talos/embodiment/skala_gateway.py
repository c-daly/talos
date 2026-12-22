"""Expose the existing guarded Skala gym as a bounded Talos body session.

The gateway is operated beside the simulator. Its client receives only the
body-relative scan and command result. The raw gym state and world controls
remain on the operator/backend network.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
from pathlib import Path
import socketserver
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4

from talos.embodiment.bounded_session import EXCHANGE, MAX_MESSAGE, BodyUnavailable
from talos.embodiment.spec import EntitySpec, validate_command

LOG = logging.getLogger(__name__)
SCAN_SIZE = 36


class SkalaGym:
    """One lease on Skala's gym; the existing guard executes and expires pulses."""

    def __init__(
        self, url: str, parameters: dict[str, Any], geometry: dict[str, Any]
    ) -> None:
        self.url = url.rstrip("/")
        port = urlsplit(url).port
        if urlsplit(url).scheme != "http" or port is None:
            raise ValueError("expected an explicit HTTP gym endpoint")
        self.host_header = f"127.0.0.1:{port}"
        self.max_linear = float(parameters["maximum_linear_speed_m_s"])
        self.max_angular = float(parameters["maximum_angular_speed_rad_s"])
        tracks = geometry["track_bounds"]
        self.spacing = abs(
            tracks["left_track"]["origin_m"][1] - tracks["right_track"]["origin_m"][1]
        )
        if not all(
            math.isfinite(value) and value > 0
            for value in (self.max_linear, self.max_angular, self.spacing)
        ):
            raise ValueError("invalid body limits")
        limit = self.max_linear + self.spacing * self.max_angular / 2
        self.manifest: dict[str, Any] = {
            "type": "manifest",
            "exchange": EXCHANGE,
            "entity_id": uuid4().hex,
            "kind": "body",
            "world_frame": "body",
            "clock": "realtime",
            "sensors": [
                {
                    "name": "range_scan",
                    "dtype": "float32",
                    "shape": [SCAN_SIZE],
                    "units": "m",
                    "frame": "body",
                    "rate_hz": parameters["lidar_rate_hz"],
                    "low": [parameters["lidar_min_range_m"]] * SCAN_SIZE,
                    "high": [parameters["lidar_max_range_m"]] * SCAN_SIZE,
                    "angles_rad": [i * math.tau / SCAN_SIZE for i in range(SCAN_SIZE)],
                }
            ],
            "actuators": [
                {
                    "name": "track_pulse",
                    "dtype": "float32",
                    "shape": [3],
                    "units": "m/s,m/s,s",
                    "frame": "body",
                    "low": [-limit, -limit, 0.05],
                    "high": [limit, limit, 2.0],
                    "description": "Left and right track velocities and bounded duration",
                    "constraints": {
                        "mean_speed_max": self.max_linear,
                        "track_difference_max": self.spacing * self.max_angular,
                    },
                }
            ],
        }
        self.spec = EntitySpec.from_manifest(self.manifest)
        self._token: str | None = None
        self._sequence = 0
        self._last_capture = -math.inf

    def _request(self, path: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        headers = {"Host": self.host_header, "Content-Type": "application/json"}
        payload = None if data is None else json.dumps(data, allow_nan=False).encode()
        request = Request(self.url + "/api/gym/" + path, data=payload, headers=headers)
        try:
            with urlopen(request, timeout=25.0) as response:
                result = json.load(response)
            if not isinstance(result, dict):
                raise ValueError("gym response is not an object")
            return result
        except HTTPError as exc:
            LOG.warning("Skala rejected %s with HTTP %s", path, exc.code)
            status = "rejected" if exc.code == 400 else "uncertain"
            raise BodyUnavailable(status, "body rejected the request") from exc
        except (OSError, ValueError) as exc:
            raise BodyUnavailable("uncertain", "body connection failed") from exc

    def connect(self) -> None:
        reply = self._request("start", {})
        token = reply.get("session")
        if not isinstance(token, str) or not token:
            raise BodyUnavailable("unavailable", "body control was not granted")
        self._token = token
        self._sequence = 0
        self._last_capture = -math.inf
        # Verify the selected backend actually offers a fresh range scan.
        self.observe()

    def _observation(self, state: dict[str, Any]) -> dict[str, Any] | None:
        if not state.get("ready") or not state.get("running"):
            raise BodyUnavailable("unavailable", "body is not ready or lease ended")
        if state.get("last_sequence") != self._sequence:
            raise BodyUnavailable("uncertain", "body command sequence changed")
        scan = state.get("scan")
        capture, now = state.get("scan_time"), state.get("time")
        if (
            not isinstance(scan, list)
            or len(scan) != SCAN_SIZE
            or isinstance(capture, bool)
            or not isinstance(capture, (float, int))
            or isinstance(now, bool)
            or not isinstance(now, (int, float))
            or not math.isfinite(capture)
            or not math.isfinite(now)
            or not 0 <= now - capture <= 0.5
            or any(
                value is not None
                and (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                )
                for value in scan
            )
        ):
            raise BodyUnavailable("unavailable", "invalid range observation")
        if capture <= self._last_capture:
            return None
        self._last_capture = float(capture)
        # Never return gym state, odometry, tokens, world or backend identifiers.
        return {
            "observation": {"range_scan": scan},
            "capture_time": capture,
            "body_time": now,
        }

    def observe(self) -> dict[str, Any]:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            observation = self._observation(self._request("state"))
            if observation is not None:
                return observation
            time.sleep(0.05)
        raise BodyUnavailable("uncertain", "no fresh body observation")

    def execute(self, command: dict[str, Any]) -> dict[str, Any]:
        try:
            validate_command(self.spec, command)
            if set(command) != {"track_pulse"}:
                raise ValueError("expected one track pulse")
            left, right, duration = command["track_pulse"]
            if (
                abs((left + right) / 2) > self.max_linear
                or abs((right - left) / self.spacing) > self.max_angular
            ):
                raise ValueError("coupled drive bounds exceeded")
        except (ValueError, TypeError) as exc:
            raise BodyUnavailable("rejected", str(exc)) from exc
        if self._token is None:
            raise BodyUnavailable("unavailable", "body lease ended")
        # Check the current epoch before granting another command.
        before = self.observe()
        reply = self._request(
            "action",
            {
                "session": self._token,
                "sequence": self._sequence + 1,
                "left": left,
                "right": right,
                "duration": duration,
            },
        )
        self._sequence += 1
        observation = self._observation(reply)
        if observation is None or not isinstance(reply.get("settled"), bool):
            raise BodyUnavailable("uncertain", "command lacks fresh stop feedback")
        elapsed = reply.get("command_elapsed")
        if (
            not isinstance(elapsed, (int, float))
            or not math.isfinite(elapsed)
            or elapsed < duration
        ):
            raise BodyUnavailable("uncertain", "command duration not confirmed")
        return {
            **observation,
            "before": before,
            "settled": reply["settled"],
            "command_elapsed": elapsed,
        }

    def close(self) -> None:
        token, self._token = self._token, None
        if token is not None:
            try:
                self._request("stop", {"session": token})
            except BodyUnavailable:
                LOG.warning("Body stop not acknowledged; existing guard expires motion")


class Gateway(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        url: str,
        parameters: dict[str, Any],
        geometry: dict[str, Any],
    ) -> None:
        self.url, self.parameters, self.geometry = url, parameters, geometry
        self.owner = threading.Lock()
        super().__init__(address, Handler)


class Handler(socketserver.StreamRequestHandler):
    server: Gateway

    def send(self, value: dict[str, Any]) -> None:
        self.wfile.write(json.dumps(value, allow_nan=False).encode() + b"\n")
        self.wfile.flush()

    def handle(self) -> None:
        if not self.server.owner.acquire(blocking=False):
            self.send({"type": "error", "status": "busy"})
            return
        body: SkalaGym | None = None
        try:
            self.request.settimeout(30.0)
            body = SkalaGym(
                self.server.url, self.server.parameters, self.server.geometry
            )
            try:
                body.connect()
            except BodyUnavailable as exc:
                self.send({"type": "error", "status": exc.status})
                return
            self.send(body.manifest)
            last_request = 0
            while True:
                line = self.rfile.readline(MAX_MESSAGE + 1)
                if not line or len(line) > MAX_MESSAGE or not line.endswith(b"\n"):
                    return
                request = json.loads(line)
                if not isinstance(request, dict):
                    return
                request_id = request.pop("request_id", None)
                kind = request.pop("type", None)
                entity = request.pop("entity_id", None)
                if (
                    not isinstance(request_id, int)
                    or isinstance(request_id, bool)
                    or request_id != last_request + 1
                    or entity != body.manifest["entity_id"]
                ):
                    return
                last_request = request_id
                reply = {
                    "type": "result",
                    "request_id": request_id,
                    "entity_id": entity,
                }
                try:
                    if kind == "observe" and not request:
                        result = body.observe()
                    elif kind == "cmd":
                        result = body.execute(request)
                    else:
                        raise BodyUnavailable("rejected", "unknown body request")
                    self.send({**reply, "status": "ok", **result})
                except BodyUnavailable as exc:
                    self.send({**reply, "status": exc.status, "reason": str(exc)})
                    if exc.status != "rejected":
                        return
        except (OSError, ValueError, BodyUnavailable):
            LOG.exception("Body session ended")
        finally:
            if body is not None:
                body.close()
            self.server.owner.release()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gym", required=True)
    parser.add_argument("--parameters", required=True, type=Path)
    parser.add_argument("--geometry", required=True, type=Path)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", default=18821, type=int)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    with Gateway(
        (args.bind, args.port),
        args.gym,
        json.loads(args.parameters.read_text()),
        json.loads(args.geometry.read_text()),
    ) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
