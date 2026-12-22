import threading
from collections.abc import Iterator
from typing import Any

import pytest

from talos.embodiment.bounded_session import BodyUnavailable, BoundedBodySession
from talos.embodiment.skala_gateway import Gateway, SkalaGym


class Gym:
    def __init__(self) -> None:
        self.running = False
        self.sequence = 0
        self.capture = 0.0
        self.commands: list[dict[str, Any]] = []
        self.stopped = threading.Event()
        self.stale = False
        self.lose_feedback = False

    def request(self, path: str, data: dict[str, Any] | None = None) -> dict[str, Any]:
        if path == "start":
            self.running = True
            self.sequence = 0
            return {"session": "private-token"}
        if path == "stop":
            assert data is not None
            assert data["session"] == "private-token"
            self.running = False
            self.stopped.set()
            return {}
        if path == "action":
            assert data is not None
            assert data["session"] == "private-token"
            assert data["sequence"] == self.sequence + 1
            self.commands.append(data)
            self.sequence += 1
            if self.lose_feedback:
                self.stale = True
        if not self.stale:
            self.capture += 0.2
        return {
            "ready": True,
            "running": self.running,
            "last_sequence": self.sequence,
            "scan": [1.5] * 36,
            "scan_time": self.capture,
            "time": self.capture + (1.0 if self.stale else 0.05),
            "pose": [20, 30, 40],
            "scenario": "private-world",
            "settled": True,
            "command_elapsed": 0.7,
        }


@pytest.fixture
def gateway(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Gym, tuple[str, int]]]:
    gym = Gym()
    monkeypatch.setattr(SkalaGym, "_request", lambda _, *args: gym.request(*args))
    parameters = {
        "maximum_linear_speed_m_s": 0.25,
        "maximum_angular_speed_rad_s": 0.8,
        "lidar_rate_hz": 5,
        "lidar_min_range_m": 0.15,
        "lidar_max_range_m": 12,
    }
    geometry = {
        "track_bounds": {
            "left_track": {"origin_m": [0, 0.143, 0]},
            "right_track": {"origin_m": [0, -0.143, 0]},
        }
    }
    with Gateway(
        ("127.0.0.1", 0), "http://localhost:1234", parameters, geometry
    ) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield gym, server.server_address
        finally:
            server.shutdown()
            thread.join()


def test_exclusive_bounded_session(gateway: tuple[Gym, tuple[str, int]]) -> None:
    gym, address = gateway
    body = BoundedBodySession(*address)
    try:
        with pytest.raises(BodyUnavailable, match="not granted") as error:
            BoundedBodySession(*address)
        assert error.value.status == "busy"
        current = body.observe()
        with pytest.raises(BodyUnavailable, match="coupled drive bounds"):
            body.execute({"track_pulse": [-0.3, 0.3, 0.6]})
        with pytest.raises(ValueError, match="finite"):
            body.execute({"track_pulse": [float("nan"), 0, 0.6]})
        assert gym.commands == []
        outcome = body.execute({"track_pulse": [0.1, 0.1, 0.6]})
        assert current["capture_time"] < outcome["before"]["capture_time"]
        assert outcome["before"]["capture_time"] < outcome["capture_time"]
        assert outcome["settled"] is True
        assert set(outcome["observation"]) == {"range_scan"}
        assert set(outcome["before"]["observation"]) == {"range_scan"}
        assert "pose" not in outcome and "scenario" not in outcome
        assert len(gym.commands) == 1
    finally:
        body.close()
    assert gym.stopped.wait(2)


def test_bad_feedback_releases_session_without_replaying(
    gateway: tuple[Gym, tuple[str, int]],
) -> None:
    gym, address = gateway
    body = BoundedBodySession(*address)
    try:
        gym.stale = True
        with pytest.raises(BodyUnavailable, match="invalid range observation"):
            body.execute({"track_pulse": [0.1, 0.1, 0.6]})
        with pytest.raises(BodyUnavailable, match="session has ended"):
            body.execute({"track_pulse": [0.1, 0.1, 0.6]})
        assert gym.commands == []
    finally:
        body.close()
    assert gym.stopped.wait(2)


def test_command_with_lost_feedback_is_never_replayed(
    gateway: tuple[Gym, tuple[str, int]],
) -> None:
    gym, address = gateway
    body = BoundedBodySession(*address)
    try:
        gym.lose_feedback = True
        with pytest.raises(BodyUnavailable):
            body.execute({"track_pulse": [0.1, 0.1, 0.6]})
        with pytest.raises(BodyUnavailable, match="session has ended"):
            body.execute({"track_pulse": [0.1, 0.1, 0.6]})
        assert len(gym.commands) == 1
    finally:
        body.close()
    assert gym.stopped.wait(2)
