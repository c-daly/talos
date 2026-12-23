from __future__ import annotations
import json
import selectors
import socket
import threading
import time
from typing import Any, Optional
from talos.embodiment.spec import EntitySpec, StepResult, validate_command


class SocketEmbodiment:
    """Realtime Embodiment over a newline-delimited JSON TCP socket (see doc 04 §6)."""

    def __init__(self, host: str, port: int, connect_timeout: float = 5.0) -> None:
        self._host, self._port = host, port
        self._timeout = connect_timeout
        self._sock: Optional[socket.socket] = None
        self._spec: Optional[EntitySpec] = None
        self._latest = StepResult(obs={}, sim_time=0.0)
        self._lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._failure: Exception | None = None

    def connect(self) -> None:
        if self._sock is not None:
            raise RuntimeError("body is already connected")
        self._stop.clear()
        self._failure = None
        self._spec = None
        self._latest = StepResult(obs={}, sim_time=0.0)
        try:
            self._sock = socket.create_connection(
                (self._host, self._port), self._timeout
            )
            self._sock.setblocking(False)
            buffer = bytearray()
            manifest = json.loads(
                self._receive_line(self._sock, buffer, time.monotonic() + self._timeout)
            )
            if not isinstance(manifest, dict) or manifest.get("type") != "manifest":
                raise ValueError("first line must be the manifest")
            self._spec = EntitySpec.from_manifest(manifest)
            thread = threading.Thread(
                target=self._reader, args=(self._sock, buffer), daemon=True
            )
            thread.start()
            self._thread = thread
        except Exception:
            self.close()
            raise

    def _receive_line(
        self, sock: socket.socket, buffer: bytearray, deadline: float | None = None
    ) -> bytes:
        """Retain partial lines and use independent read and write deadlines."""
        with selectors.DefaultSelector() as selector:
            selector.register(sock, selectors.EVENT_READ)
            while b"\n" not in buffer:
                if self._stop.is_set():
                    raise EOFError("body stream closed")
                wait = 0.2
                if deadline is not None:
                    wait = min(wait, deadline - time.monotonic())
                    if wait <= 0:
                        raise TimeoutError("body manifest timed out")
                if not selector.select(wait):
                    continue
                try:
                    chunk = sock.recv(65536)
                except BlockingIOError:
                    continue
                if not chunk:
                    raise EOFError("body stream closed")
                buffer.extend(chunk)
        line, _, rest = buffer.partition(b"\n")
        buffer[:] = rest
        return bytes(line)

    def _reader(self, sock: socket.socket, buffer: bytearray) -> None:
        failure: Exception = EOFError("body stream closed")
        try:
            while not self._stop.is_set():
                line = self._receive_line(sock, buffer).strip()
                if not line:
                    continue
                msg = json.loads(line)
                if msg.get("type") == "obs" and self._spec is not None:
                    obs = {
                        s.name: msg[s.name] for s in self._spec.sensors if s.name in msg
                    }
                    with self._lock:
                        self._latest = StepResult(
                            obs=obs, sim_time=float(msg["sim_time"])
                        )
        except (
            EOFError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            failure = exc
        finally:
            with self._lock:
                if not self._stop.is_set():
                    self._failure = failure

    def describe(self) -> EntitySpec:
        if self._spec is None:
            raise RuntimeError("call connect() first")
        return self._spec

    def read(self) -> StepResult:
        with self._lock:
            if self._failure is not None:
                raise RuntimeError("body observation stream ended") from self._failure
            return self._latest

    def command(self, cmd: dict[str, Any]) -> None:
        sock = self._sock
        if self._spec is None or sock is None:
            raise RuntimeError("call connect() first")
        with self._lock:
            if self._failure is not None:
                raise RuntimeError("body observation stream ended") from self._failure
        validate_command(self._spec, cmd)
        payload = {**cmd, "type": "cmd", "entity_id": self._spec.entity_id}
        data = memoryview((json.dumps(payload, allow_nan=False) + "\n").encode("utf-8"))
        deadline = time.monotonic() + self._timeout
        if not self._send_lock.acquire(timeout=self._timeout):
            raise TimeoutError("another body command is still sending")
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(sock, selectors.EVENT_WRITE)
                while data:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError("body command timed out")
                    try:
                        sent = sock.send(data)
                    except BlockingIOError:
                        continue
                    if sent == 0:
                        raise ConnectionError("body command stream closed")
                    data = data[sent:]
        except (OSError, ValueError) as exc:
            # A partial line may already have reached the peer. End the session.
            with self._lock:
                self._failure = exc
            self.close()
            raise
        finally:
            self._send_lock.release()

    def close(self) -> None:
        self._stop.set()
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            if self._thread is not None:
                self._thread.join()
                self._thread = None
            sock.close()
