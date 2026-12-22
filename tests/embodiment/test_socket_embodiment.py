import json
import socket
import threading
import time
from typing import Any
import pytest
from talos.embodiment.socket_embodiment import SocketEmbodiment

MANIFEST_LINE = (
    json.dumps(
        {
            "type": "manifest",
            "entity_id": "creature-0",
            "kind": "sim",
            "world_frame": "3d",
            "clock": "realtime",
            "sensors": [
                {
                    "name": "odom",
                    "dtype": "float32",
                    "shape": [6],
                    "units": "m,m/s,rad,rad/s",
                    "frame": "world",
                    "rate_hz": 20,
                    "tier": "core",
                }
            ],
            "actuators": [
                {
                    "name": "cmd_vel",
                    "dtype": "float32",
                    "shape": [2],
                    "low": [0.0, -1.5],
                    "high": [2.0, 1.5],
                    "units": "m/s,rad/s",
                    "frame": "body",
                    "tier": "core",
                }
            ],
        }
    )
    + "\n"
)


class FakeSim:
    """Minimal Unity stand-in: sends manifest + one obs, records received cmds."""

    def __init__(self) -> None:
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.received: list[dict[str, Any]] = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        conn, _ = self.srv.accept()
        conn.sendall(MANIFEST_LINE.encode())
        conn.sendall(
            (
                json.dumps(
                    {
                        "type": "obs",
                        "entity_id": "creature-0",
                        "sim_time": 1.0,
                        "odom": [0, 0, 0, 0.5, 0.2, 0.0],
                    }
                )
                + "\n"
            ).encode()
        )
        buf = b""
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                if line.strip():
                    self.received.append(json.loads(line))


def test_describe_and_read() -> None:
    sim = FakeSim()
    emb = SocketEmbodiment("127.0.0.1", sim.port)
    emb.connect()
    try:
        spec = emb.describe()
        assert spec.entity_id == "creature-0"
        assert spec.actuator("cmd_vel").space.shape == (2,)
        deadline = time.time() + 2.0
        while emb.read().sim_time == 0.0 and time.time() < deadline:
            time.sleep(0.01)
        res = emb.read()
        assert res.sim_time == 1.0
        assert res.obs["odom"][3] == 0.5
        assert "entity_id" not in res.obs
    finally:
        emb.close()
        sim.srv.close()


def test_command_validates_then_sends() -> None:
    sim = FakeSim()
    emb = SocketEmbodiment("127.0.0.1", sim.port)
    emb.connect()
    try:
        emb.command({"cmd_vel": [1.0, 0.3]})
        deadline = time.time() + 2.0
        while not sim.received and time.time() < deadline:
            time.sleep(0.01)
        assert sim.received[0] == {
            "type": "cmd",
            "entity_id": "creature-0",
            "cmd_vel": [1.0, 0.3],
        }
        try:
            emb.command({"cmd_vel": [9.0, 0.0]})
            assert False, "expected ValueError"
        except ValueError:
            pass
    finally:
        emb.close()
        sim.srv.close()


def test_obs_line_split_across_packets() -> None:
    """A JSON obs message split across two TCP sends must still parse as one line."""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    obs_line = json.dumps(
        {
            "type": "obs",
            "entity_id": "creature-0",
            "sim_time": 1.0,
            "odom": [0, 0, 0, 0.5, 0.2, 0.0],
        }
    )

    def _serve() -> None:
        conn, _ = srv.accept()
        conn.sendall(MANIFEST_LINE.encode())
        split = len(obs_line) // 2
        conn.sendall(obs_line[:split].encode())
        time.sleep(0.05)
        conn.sendall((obs_line[split:] + "\n").encode())
        while conn.recv(4096):
            pass
        conn.close()

    threading.Thread(target=_serve, daemon=True).start()

    emb = SocketEmbodiment("127.0.0.1", port)
    emb.connect()
    try:
        deadline = time.time() + 2.0
        while emb.read().sim_time == 0.0 and time.time() < deadline:
            time.sleep(0.01)
        assert emb.read().sim_time == 1.0
    finally:
        emb.close()
        srv.close()


def test_paused_stream_resumes_and_unexpected_eof_is_visible() -> None:
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        resume = threading.Event()
        disconnect = threading.Event()

        def serve() -> None:
            conn, _ = srv.accept()
            with conn:
                conn.sendall(MANIFEST_LINE.encode())
                assert resume.wait(3)
                conn.sendall(b'{"type":"obs","sim_time":2,"odom":[0,0,0,0,0,0]}\n')
                assert disconnect.wait(3)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        emb = SocketEmbodiment("127.0.0.1", srv.getsockname()[1], connect_timeout=0.1)
        emb.connect()
        try:
            time.sleep(0.2)
            resume.set()
            deadline = time.monotonic() + 2
            while emb.read().sim_time != 2 and time.monotonic() < deadline:
                time.sleep(0.01)
            assert emb.read().sim_time == 2
            disconnect.set()
            thread.join(2)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                try:
                    emb.read()
                except RuntimeError:
                    break
                time.sleep(0.01)
            with pytest.raises(RuntimeError, match="stream ended"):
                emb.read()
        finally:
            resume.set()
            disconnect.set()
            emb.close()
            thread.join(2)


def test_bad_manifest_closes_connection() -> None:
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        closed = threading.Event()

        def serve() -> None:
            conn, _ = srv.accept()
            with conn:
                conn.sendall(b'{"type":"invalid"}\n')
                conn.settimeout(2)
                if conn.recv(1) == b"":
                    closed.set()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        emb = SocketEmbodiment("127.0.0.1", srv.getsockname()[1])
        with pytest.raises(ValueError, match="manifest"):
            emb.connect()
        assert closed.wait(2)
        thread.join(2)


def test_stalled_body_command_has_independent_timeout() -> None:
    manifest = json.loads(MANIFEST_LINE)
    manifest["actuators"][0].update(shape=[100000], low=None, high=None)
    with socket.socket() as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        finish = threading.Event()

        def serve() -> None:
            conn, _ = srv.accept()
            with conn:
                conn.sendall((json.dumps(manifest) + "\n").encode())
                assert finish.wait(3)

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        emb = SocketEmbodiment("127.0.0.1", srv.getsockname()[1], connect_timeout=0.2)
        try:
            emb.connect()
            assert emb._sock is not None
            emb._sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            start = time.monotonic()
            with pytest.raises(TimeoutError, match="command timed out"):
                emb.command({"cmd_vel": [0.25] * 100000})
            assert time.monotonic() - start < 2
            with pytest.raises(RuntimeError, match="stream ended"):
                emb.read()
        finally:
            finish.set()
            emb.close()
            thread.join(2)


def test_stream_can_use_high_socket_descriptor(monkeypatch: pytest.MonkeyPatch) -> None:
    fcntl = pytest.importorskip("fcntl")
    resource = pytest.importorskip("resource")
    limit, _ = resource.getrlimit(resource.RLIMIT_NOFILE)
    if 0 <= limit <= 1024:
        pytest.skip("descriptor limit does not allow a high socket descriptor")
    original_connect = socket.create_connection

    def high_descriptor(*args: Any, **kwargs: Any) -> socket.socket:
        with original_connect(*args, **kwargs) as original:
            descriptor = fcntl.fcntl(original.fileno(), fcntl.F_DUPFD, 1024)
        return socket.socket(fileno=descriptor)

    monkeypatch.setattr(socket, "create_connection", high_descriptor)
    sim = FakeSim()
    emb = SocketEmbodiment("127.0.0.1", sim.port)
    try:
        emb.connect()
        assert emb._sock is not None and emb._sock.fileno() >= 1024
        deadline = time.monotonic() + 2
        while emb.read().sim_time != 1.0 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert emb.read().sim_time == 1.0
        emb.command({"cmd_vel": [0.5, 0.0]})
        deadline = time.monotonic() + 2
        while not sim.received and time.monotonic() < deadline:
            time.sleep(0.01)
        assert sim.received[0]["cmd_vel"] == [0.5, 0.0]
    finally:
        emb.close()
        sim.srv.close()
