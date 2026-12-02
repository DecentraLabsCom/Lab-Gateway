import ssl

import pytest

import winrm_certificate_probe as probe
from errors import WinRMTrustError


class FakeTlsSocket:
    def __init__(self, certificate=b"station-certificate"):
        self.certificate = certificate
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.closed = True

    def getpeercert(self, *, binary_form):
        assert binary_form is True
        return self.certificate


class FakeConnection:
    def close(self):
        return None


class FakeTlsContext:
    def __init__(self):
        self.check_hostname = True
        self.verify_mode = ssl.CERT_REQUIRED
        self.wrapped = []

    def wrap_socket(self, connection, *, server_hostname):
        self.wrapped.append((connection, server_hostname))
        return FakeTlsSocket()


def test_fetches_bounded_certificate_from_configured_winrm_host_without_trusting_it(monkeypatch):
    context = FakeTlsContext()
    calls = []
    connection = FakeConnection()

    monkeypatch.setattr(probe.ssl, "SSLContext", lambda protocol: calls.append(("context", protocol)) or context)
    monkeypatch.setattr(
        probe.socket,
        "create_connection",
        lambda address, timeout: calls.append(("connect", address, timeout)) or connection,
    )

    certificate = probe.fetch_winrm_peer_certificate({
        "address": "192.168.1.50",
        "management": {"transport": "winrm", "port": 5986},
    })

    assert certificate == b"station-certificate"
    assert calls == [
        ("connect", ("192.168.1.50", 5986), probe.CONNECT_TIMEOUT_SECONDS),
        ("context", ssl.PROTOCOL_TLS_CLIENT),
    ]
    assert context.check_hostname is False
    assert context.verify_mode == ssl.CERT_NONE
    assert context.wrapped == [(connection, "192.168.1.50")]


def test_certificate_probe_rejects_non_winrm_hosts_before_connecting(monkeypatch):
    monkeypatch.setattr(probe.socket, "create_connection", lambda *_args, **_kwargs: pytest.fail("connected"))

    with pytest.raises(WinRMTrustError) as error:
        probe.fetch_winrm_peer_certificate({
            "address": "192.168.1.50",
            "management": {"transport": "ssh", "port": 22},
        })

    assert error.value.code == "WINRM_CERTIFICATE_FETCH_UNSUPPORTED"


def test_certificate_probe_rejects_invalid_port(monkeypatch):
    monkeypatch.setattr(probe.socket, "create_connection", lambda *_args, **_kwargs: pytest.fail("connected"))

    with pytest.raises(WinRMTrustError) as error:
        probe.fetch_winrm_peer_certificate({
            "address": "192.168.1.50",
            "management": {"transport": "winrm", "port": 70000},
        })

    assert error.value.code == "WINRM_CERTIFICATE_FETCH_UNSUPPORTED"


def test_certificate_probe_maps_connection_errors_without_leaking_network_details(monkeypatch):
    monkeypatch.setattr(
        probe.socket,
        "create_connection",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("internal socket path")),
    )

    with pytest.raises(WinRMTrustError) as error:
        probe.fetch_winrm_peer_certificate({
            "address": "192.168.1.50",
            "winrm_port": 5986,
        })

    assert error.value.code == "WINRM_CERTIFICATE_FETCH_FAILED"
    assert "internal socket path" not in str(error.value)


def test_certificate_probe_rejects_empty_or_oversized_peer_certificates(monkeypatch):
    contexts = iter((FakeTlsSocket(b""), FakeTlsSocket(b"x" * (probe.MAX_CERTIFICATE_BYTES + 1))))
    monkeypatch.setattr(probe.ssl, "SSLContext", lambda _protocol: type(
        "Context", (), {"wrap_socket": lambda _self, _connection, **_kwargs: next(contexts)}
    )())
    monkeypatch.setattr(probe.socket, "create_connection", lambda *_args, **_kwargs: FakeConnection())

    for _ in range(2):
        with pytest.raises(WinRMTrustError) as error:
            probe.fetch_winrm_peer_certificate({"address": "192.168.1.50", "winrm_port": 5986})
        assert error.value.code == "WINRM_CERTIFICATE_INVALID"
