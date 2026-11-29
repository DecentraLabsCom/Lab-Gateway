import os
import sys
from typing import Any

import pytest
import requests

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from power.drivers.base import PowerDriverError
from power.drivers.netio_json import NetioJsonDriver, NetioJsonError, NetioResponse
from power.registry import PowerRegistry


def status_payload():
    return {
        "Agent": {"Model": "PowerPDU 4C", "Version": "3.1.0"},
        "Outputs": [
            {"ID": 1, "Name": "PLC", "State": 0, "Action": 6, "Load": 12.5},
            {"ID": 2, "Name": "HMI", "State": 1, "Action": 6, "Load": 0},
        ],
    }


class FakeResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeHttpClient:
    def __init__(self):
        self.get_calls = []
        self.post_calls = []
        self.next_get = status_payload()
        self.next_post = status_payload()

    def get(self, url, *, auth, timeout, verify):
        self.get_calls.append({"url": url, "auth": auth, "timeout": timeout, "verify": verify})
        return FakeResponse(200, self.next_get)

    def post(self, url, *, json, auth, timeout, verify):
        self.post_calls.append(
            {"url": url, "json": json, "auth": auth, "timeout": timeout, "verify": verify}
        )
        return FakeResponse(200, self.next_post)


def build_driver(client=None, sleep_fn=None):
    return NetioJsonDriver(
        "netio-lab-01",
        "192.0.2.10",
        port=8080,
        config={"path": "/netio.json", "timeoutSeconds": 3, "retries": 1},
        credentials={"username": "netio", "password": "secret"},
        client=client or FakeHttpClient(),
        sleep_fn=sleep_fn,
    )


def test_discovery_recovers_from_a_transport_timeout_and_invalid_json_object():
    class IntermittentClient(FakeHttpClient):
        def __init__(self):
            super().__init__()
            self.attempts = iter([requests.Timeout("timeout"), FakeResponse(200, []), FakeResponse(200, status_payload())])

        def get(self, url: str, *, auth: Any, timeout: int, verify: bool) -> NetioResponse:
            result = next(self.attempts)
            if isinstance(result, Exception):
                raise result
            return result

    waits = []
    driver = NetioJsonDriver("pdu", "192.0.2.10", config={"retries": 2},
                            client=IntermittentClient(), sleep_fn=waits.append)

    assert driver.discover()["outletCount"] == 2
    assert waits == [0, 0]


@pytest.mark.parametrize(("status", "code"), [(401, "AUTHENTICATION_FAILED"), (403, "JSON_API_FORBIDDEN")])
def test_configuration_read_does_not_retry_when_appliance_denies_access(status, code):
    class DeniedClient(FakeHttpClient):
        def get(self, url, **options):
            super().get(url, **options)
            return FakeResponse(status, {"message": "vendor diagnostic"})

    client = DeniedClient()
    waits = []
    driver = build_driver(client=client, sleep_fn=waits.append)
    with pytest.raises(NetioJsonError) as error:
        driver.read_configuration()
    assert error.value.error_code == code
    assert len(client.get_calls) == 1
    assert waits == []


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ({"Outputs": {}}, "does not contain Outputs"),
        ({"Outputs": [False]}, "invalid output"),
        ({"Outputs": [{"ID": 0}]}, "invalid output ID"),
        ({"Outputs": [{"ID": 1, "State": "unavailable"}]}, "invalid output state"),
    ],
)
def test_malformed_power_readback_cannot_be_used_as_success(payload, message):
    client = FakeHttpClient()
    client.next_get = payload
    with pytest.raises(NetioJsonError, match=message) as error:
        build_driver(client).get_outlet_state("1")
    assert error.value.error_code == "INVALID_RESPONSE"


def test_boolean_states_are_supported_and_missing_outlets_are_distinguished():
    client = FakeHttpClient()
    client.next_get = {"Outputs": [{"ID": 1, "State": True}]}
    driver = build_driver(client)
    assert driver.get_outlet_state("1")["state"] == "on"
    with pytest.raises(NetioJsonError) as error:
        driver.get_outlet_state("2")
    assert error.value.error_code == "OUTLET_NOT_FOUND"


@pytest.mark.parametrize("port", ["invalid", 65536])
def test_controller_configuration_rejects_ports_it_cannot_connect_to(port):
    with pytest.raises(NetioJsonError, match="port is invalid") as error:
        NetioJsonDriver("pdu", "192.0.2.10", port=port)
    assert error.value.error_code == "CONFIGURATION"


def test_discovery_reports_an_unavailable_appliance_without_claiming_outlets():
    class UnavailableClient(FakeHttpClient):
        def get(self, url, **options):
            super().get(url, **options)
            return FakeResponse(503, {"message": "maintenance"})

    client = UnavailableClient()
    result = build_driver(client).discover()
    assert result["reachable"] is False
    assert result["errorCode"] == "HTTP_503"
    assert "outletCount" not in result
    assert len(client.get_calls) == 2


def test_netio_driver_reads_identity_and_outlets_and_uses_basic_auth():
    client = FakeHttpClient()
    driver = build_driver(client)

    assert driver.discover() == {
        "reachable": True,
        "driver": "netio-json",
        "controllerId": "netio-lab-01",
        "model": "PowerPDU 4C",
        "firmware": "3.1.0",
        "outletCount": 2,
    }
    assert driver.list_outlets() == [
        {"outlet": "1", "name": "PLC", "state": "off", "load": 12.5},
        {"outlet": "2", "name": "HMI", "state": "on", "load": 0},
    ]
    assert client.get_calls[-1] == {
        "url": "http://192.0.2.10:8080/netio.json",
        "auth": ("netio", "secret"),
        "timeout": 3,
        "verify": True,
    }


def test_netio_reads_output_names_but_rejects_configuration_writes():
    client = FakeHttpClient()
    driver = build_driver(client)

    assert driver.read_configuration() == {
        "writable": False,
        "fields": ["name"],
        "outlets": [
            {
                "outlet": "1",
                "name": "PLC",
                "state": "off",
                "deviceConfig": {},
                "deviceConfigWritable": False,
                "deviceConfigFields": ["name"],
                "load": 12.5,
            },
            {
                "outlet": "2",
                "name": "HMI",
                "state": "on",
                "deviceConfig": {},
                "deviceConfigWritable": False,
                "deviceConfigFields": ["name"],
                "load": 0,
            },
        ],
    }

    with pytest.raises(NetioJsonError, match="managed in the NETIO web interface"):
        driver.apply_configuration({
            "outlets": [{"outlet": "1", "name": "PLC updated"}],
        })


def test_netio_driver_posts_on_off_and_cycles_with_explicit_states():
    client = FakeHttpClient()
    slept = []
    driver = build_driver(client, slept.append)

    assert driver.set_outlet_state("1", "on") == {
        "outlet": "1",
        "state": "off",
        "success": True,
    }
    assert client.post_calls[-1]["json"] == {"Outputs": [{"ID": 1, "Action": 1}]}

    result = driver.cycle_outlet("2", off_seconds=7)
    assert result["outlet"] == "2"
    assert result["success"] is True
    assert slept == [7]
    assert [call["json"] for call in client.post_calls[-2:]] == [
        {"Outputs": [{"ID": 2, "Action": 0}]},
        {"Outputs": [{"ID": 2, "Action": 1}]},
    ]


def test_netio_driver_rejects_unknown_states_and_sanitizes_http_errors():
    client = FakeHttpClient()
    driver = build_driver(client)
    client.next_post = {"Outputs": [{"ID": 1, "State": 9, "Action": 6}]}

    with pytest.raises(NetioJsonError, match="unknown output state"):
        driver.set_outlet_state("1", "on")

    class UnauthorizedClient(FakeHttpClient):
        def get(self, url, *, auth, timeout, verify):
            return FakeResponse(401, {"error": "do not expose credentials"})

    with pytest.raises(NetioJsonError) as error:
        build_driver(UnauthorizedClient()).list_outlets()
    assert error.value.error_code == "AUTHENTICATION_FAILED"
    assert "credentials" not in str(error.value).lower()


def test_registry_builds_netio_driver_from_provider_credential_reference():
    registry = PowerRegistry.from_config(
        {
            "controllers": [
                {
                    "id": "netio-lab-01",
                    "name": "NETIO lab strip",
                    "driver": "netio-json",
                    "host": "192.0.2.10",
                    "port": 80,
                    "credentialRef": "netio-lab-01-http",
                    "config": {"path": "/netio.json", "useHttps": False},
                }
            ],
            "outlets": [{"controllerId": "netio-lab-01", "outlet": "1"}],
        },
        credential_resolver=lambda reference: {
            "username": "netio",
            "password": "secret",
        },
    )

    controller = registry.get("netio-lab-01")
    assert controller.driver.__class__.__name__ == "NetioJsonDriver"
    assert controller.definition.credential_ref == "netio-lab-01-http"


def test_netio_driver_rejects_invalid_outlet_id():
    driver = build_driver()

    with pytest.raises(PowerDriverError, match="positive integer"):
        driver.get_outlet_state("socket-a")
