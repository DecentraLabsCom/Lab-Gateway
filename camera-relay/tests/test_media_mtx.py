import json
import sys
from http.client import HTTPException
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import camera_relay
from camera_relay import MediaError, MediaMTX


class Headers:
    def __init__(self, values=None):
        self.values = values or {}

    def get_all(self, name, default=None):
        return self.values.get(name, default or [])

    def get(self, name, default=None):
        values = self.get_all(name)
        return values[0] if values else default


def test_exchange_returns_local_response_and_rejects_oversized_body(monkeypatch):
    class Response:
        status = 200
        headers = Headers()

        def __init__(self, body):
            self.body = body

        def read(self, limit):
            assert limit == 5
            return self.body

    class Connection:
        def __init__(self, body):
            self.response = Response(body)

        def request(self, method, path, body=None, headers=None):
            assert (method, path, body, headers) == ("GET", "/health", None, {})

        def getresponse(self):
            return self.response

        def close(self):
            pass

    monkeypatch.setattr(camera_relay, "HTTPConnection", lambda *_args, **_kwargs: Connection(b"ok"))
    status, _, body = MediaMTX.exchange(9997, "GET", "/health", max_bytes=4)
    assert (status, body) == (200, b"ok")

    monkeypatch.setattr(camera_relay, "HTTPConnection", lambda *_args, **_kwargs: Connection(b"12345"))
    with pytest.raises(MediaError, match="Oversized"):
        MediaMTX.exchange(9997, "GET", "/health", max_bytes=4)


@pytest.mark.parametrize("failure", [OSError("offline"), HTTPException("bad response")])
def test_exchange_wraps_local_transport_failures(monkeypatch, failure):
    class Connection:
        def request(self, *_args, **_kwargs):
            raise failure

        def close(self):
            pass

    monkeypatch.setattr(camera_relay, "HTTPConnection", lambda *_args, **_kwargs: Connection())
    with pytest.raises(MediaError, match="unavailable") as error:
        MediaMTX.exchange(9997, "GET", "/health")
    assert error.value.__cause__ is failure


def test_profiles_pages_filters_and_caches_catalog(monkeypatch):
    responses = {
        0: {"items": [
            {"name": "cam-desk-low"}, {"name": "cam-desk-high"}, {"name": "cam-lowless-high"},
            {"name": "invalid-name"},
        ], "pageCount": 2},
        1: {"items": [{"name": "cam-side-low"}, {"name": "cam-side-extra"}], "pageCount": 2},
    }
    calls = []

    def exchange(port, method, path, **_kwargs):
        calls.append((port, method, path))
        page = int(path.rsplit("=", 1)[1])
        return 200, Headers(), json.dumps(responses[page]).encode()

    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(exchange))
    media = MediaMTX()

    assert media.profiles() == {"desk": ["low", "high"], "side": ["low"]}
    assert media.profiles() == {"desk": ["low", "high"], "side": ["low"]}
    assert calls == [(9997, "GET", "/v3/config/paths/list?page=0"),
                     (9997, "GET", "/v3/config/paths/list?page=1")]


def test_profiles_rejects_bad_status_and_excessive_pagination(monkeypatch):
    media = MediaMTX()
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (502, Headers(), b"")))
    with pytest.raises(MediaError, match="catalog"):
        media.profiles()

    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (
        200, Headers(), b'{"items": [], "pageCount": 40}'
    )))
    with pytest.raises(MediaError, match="too large"):
        media.profiles()


def test_dynamic_source_add_replace_delete_uses_local_mediamtx_control_api(monkeypatch):
    calls = []

    def exchange(port, method, path, body=None, headers=None, **_kwargs):
        calls.append((port, method, path, json.loads(body) if body else None, headers))
        return 200, Headers(), b""

    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(exchange))
    media = MediaMTX()
    source = "rtsp://gateway:" + "a" * 48 + "@192.168.10.32:8554/cam-bench-low"

    media.set_source("cam-bench-low", source)
    media.set_source("cam-bench-low", source, replace=True)
    media.delete_source("cam-bench-low")

    assert calls == [
        (9997, "POST", "/v3/config/paths/add/cam-bench-low", {
            "source": source,
            "sourceOnDemand": True,
            "sourceOnDemandStartTimeout": "5s",
            "sourceOnDemandCloseAfter": "5s",
            "rtspTransport": "tcp",
        }, {"Content-Type": "application/json"}),
        (9997, "POST", "/v3/config/paths/replace/cam-bench-low", {
            "source": source,
            "sourceOnDemand": True,
            "sourceOnDemandStartTimeout": "5s",
            "sourceOnDemandCloseAfter": "5s",
            "rtspTransport": "tcp",
        }, {"Content-Type": "application/json"}),
        (9997, "DELETE", "/v3/config/paths/delete/cam-bench-low", None, None),
    ]


@pytest.mark.parametrize("status", [400, 500])
def test_dynamic_source_control_api_failures_are_sanitized(monkeypatch, status):
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (status, Headers(), b"secret")))
    with pytest.raises(MediaError, match="could not be registered") as error:
        MediaMTX().set_source("cam-bench-low", "rtsp://example.invalid/stream")
    assert "secret" not in str(error.value)


def test_ice_servers_parses_public_and_authenticated_turn_entries(monkeypatch):
    headers = Headers({"Link": [
        '<stun:stun.example:3478>; rel="ice-server", '
        '<turn:turn.example:3478?transport=udp>; rel="ice-server"; '
        'username="camera-user"; credential="p\\\"ass"; credential-type="password"'
    ]})
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (204, headers, b"")))

    assert MediaMTX().ice_servers("cam-desk-low") == [
        {"urls": "stun:stun.example:3478"},
        {"urls": "turn:turn.example:3478?transport=udp", "username": "camera-user", "credential": 'p"ass'},
    ]


def test_ice_servers_rejects_unexpected_status(monkeypatch):
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (200, Headers(), b"")))
    with pytest.raises(MediaError, match="ICE"):
        MediaMTX().ice_servers("cam-desk-low")


def test_offer_validates_status_and_resource_location(monkeypatch):
    media = MediaMTX()
    endpoint = "/cam-desk-low/whep"
    valid_headers = Headers({"Location": [endpoint + "/12345678-1234-1234-1234-123456789abc"]})
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (201, valid_headers, b"answer")))
    assert media.offer("cam-desk-low", b"offer") == (b"answer", valid_headers.get_all("Location")[0])

    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (503, Headers(), b"")))
    with pytest.raises(MediaError, match="rejected WebRTC offer path=cam-desk-low status=503"):
        media.offer("cam-desk-low", b"offer")

    bad_location = Headers({"Location": ["/other/path/12345678-1234-1234-1234-123456789abc"]})
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (201, bad_location, b"")))
    with pytest.raises(MediaError, match="invalid session"):
        media.offer("cam-desk-low", b"offer")


def test_hls_reuses_the_local_delivery_session_without_sending_browser_cookies(monkeypatch):
    calls = []

    def exchange(port, method, path, *, headers, max_bytes):
        calls.append((port, method, path, headers, max_bytes))
        return 200, Headers({"Content-Type": ["application/vnd.apple.mpegurl"]}), b"#EXTM3U\n"

    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(exchange))
    media = MediaMTX("relay-only-secret")
    assert media.hls("cam-desk-low", "video.m3u8", {"_HLS_msn": "3"}) == (
        200, "application/vnd.apple.mpegurl", b"#EXTM3U\n",
    )
    assert calls == [(8888, "GET", "/cam-desk-low/video.m3u8?_HLS_msn=3",
                      {"Authorization": "Bearer relay-only-secret"}, 4 * 1024 * 1024)]


@pytest.mark.parametrize("status", [200, 204, 404])
def test_close_accepts_already_closed_resources(monkeypatch, status):
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (status, Headers(), b"")))
    MediaMTX().close("/cam-desk-low/whep/peer")


def test_close_rejects_media_server_failure(monkeypatch):
    monkeypatch.setattr(MediaMTX, "exchange", staticmethod(lambda *_a, **_kw: (500, Headers(), b"")))
    with pytest.raises(MediaError, match="could not be closed"):
        MediaMTX().close("/cam-desk-low/whep/peer")


def test_gateway_pressure_uses_load_average_and_container_pressure(monkeypatch):
    monkeypatch.setattr(camera_relay.os, "getloadavg", lambda: (8.0, 0.0, 0.0), raising=False)
    monkeypatch.setattr(camera_relay.os, "cpu_count", lambda: 8)
    assert camera_relay.gateway_under_pressure()

    monkeypatch.setattr(camera_relay.os, "getloadavg", lambda: (0.0, 0.0, 0.0), raising=False)
    monkeypatch.setattr(camera_relay.Path, "read_text", lambda *_a, **_kw: "some avg10=10.00 avg60=2.00")
    assert camera_relay.gateway_under_pressure()

    monkeypatch.setattr(camera_relay.Path, "read_text", lambda *_a, **_kw: "some avg10=9.99 avg60=2.00")
    assert not camera_relay.gateway_under_pressure()

    def missing_file(*_args, **_kwargs):
        raise OSError("cgroup pressure data is unavailable")

    monkeypatch.setattr(camera_relay.Path, "read_text", missing_file)
    assert not camera_relay.gateway_under_pressure()
