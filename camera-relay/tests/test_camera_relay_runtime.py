import signal as system_signal
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import camera_relay
from camera_relay import MediaError


class Process:
    def __init__(self, *, returncode: int | None = 0, timeout: bool = False):
        self.returncode = returncode
        self.timeout = timeout
        self.terminated = False
        self.killed = False
        self.waits: list[float | None] = []

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self):
        self.terminated = True

    def wait(self, timeout: float | None = None):
        self.waits.append(timeout)
        if self.timeout and len(self.waits) == 1 and timeout is not None:
            raise subprocess.TimeoutExpired("/mediamtx", timeout)

    def kill(self):
        self.killed = True


class Server:
    def __init__(self):
        self.closed = False

    def run(self):
        pass

    def close(self):
        self.closed = True


def run_main(monkeypatch, *, secret=" internal ", process=None, thread_alive=False, reap_error=None):
    process = process or Process()
    server = Server()
    installed_signal_handlers = {}

    monkeypatch.setattr(camera_relay.Path, "read_text", lambda *_args, **_kwargs: secret)
    monkeypatch.setattr(camera_relay.subprocess, "Popen", lambda *_args, **_kwargs: process)
    monkeypatch.setattr(camera_relay.signal, "signal", lambda sig, handler: installed_signal_handlers.setdefault(sig, handler))

    class Relay:
        def __init__(self, *_args, **_kwargs):
            pass

        def reap(self):
            if reap_error:
                raise reap_error

        def managed_sources(self):
            return []

    class Thread:
        def __init__(self, *, target, daemon):
            assert daemon is True
            self.target = target

        def start(self):
            pass

        def is_alive(self):
            return thread_alive

    waitress_server = SimpleNamespace(create_server=lambda *args, **kwargs: server)
    waitress = SimpleNamespace(server=waitress_server)
    monkeypatch.setitem(sys.modules, "waitress", waitress)
    monkeypatch.setitem(sys.modules, "waitress.server", waitress_server)
    monkeypatch.setattr(camera_relay, "CameraRelay", Relay)
    monkeypatch.setattr(camera_relay, "Thread", Thread)
    return process, server, installed_signal_handlers


def test_main_stops_media_when_waitress_or_mediamtx_exits(monkeypatch):
    process, server, handlers = run_main(monkeypatch)

    with pytest.raises(RuntimeError, match="Camera service exited"):
        camera_relay.main()

    assert process.terminated
    assert process.waits == [3]
    assert server.closed
    with pytest.raises(SystemExit) as exit_error:
        handlers[system_signal.SIGTERM](system_signal.SIGTERM, None)
    assert exit_error.value.code == 0


def test_main_rejects_empty_internal_secret_before_starting_process(monkeypatch):
    process, server, _ = run_main(monkeypatch, secret="   ")

    with pytest.raises(RuntimeError, match="credential is empty"):
        camera_relay.main()

    assert not process.terminated
    assert not server.closed


def test_main_stops_service_if_expired_peer_cannot_be_revoked(monkeypatch, caplog):
    process, server, _ = run_main(monkeypatch, process=Process(returncode=None), thread_alive=True,
                                  reap_error=MediaError("media down"))

    with pytest.raises(MediaError, match="media down"):
        camera_relay.main()

    assert "stopping the camera relay" in caplog.text
    assert process.terminated
    assert server.closed


def test_main_reaps_peers_before_sleeping_and_exiting(monkeypatch):
    process, server, _ = run_main(monkeypatch, process=Process(returncode=None), thread_alive=True)

    def stop_after_reap(_seconds):
        raise RuntimeError("stop polling loop")

    monkeypatch.setattr(camera_relay.time, "sleep", stop_after_reap)
    with pytest.raises(RuntimeError, match="stop polling loop"):
        camera_relay.main()

    assert process.terminated
    assert server.closed


def test_main_kills_media_process_if_graceful_shutdown_times_out(monkeypatch):
    process, server, _ = run_main(monkeypatch, process=Process(timeout=True))

    with pytest.raises(RuntimeError, match="Camera service exited"):
        camera_relay.main()

    assert process.terminated
    assert process.killed
    assert process.waits == [3, None]
    assert server.closed
