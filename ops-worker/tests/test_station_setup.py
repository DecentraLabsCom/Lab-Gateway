import hashlib
from typing import Any

from flask import Flask
import pytest
from sqlalchemy import create_engine, text
from werkzeug.test import TestResponse

from station_rdp_template import create_station_rdp_template_blueprint
import winrm_enrollment
from winrm_enrollment import create_winrm_enrollment_blueprint


def _response_json(response: TestResponse) -> dict[str, Any]:
    payload = response.get_json()
    assert isinstance(payload, dict)
    return payload


def test_windows_enrollment_is_host_bound_and_single_use():
    app = Flask(__name__)
    saved = []
    host = {"address": "192.168.10.17", "platform": "windows"}
    cert = b"WinRM certificate bytes"
    app.register_blueprint(create_winrm_enrollment_blueprint(
        find_host=lambda name: host if name == "workbench" else None,
        project_host=lambda row: {
            **row, "profile": "hybrid", "credentialRef": "workbench",
            "managementCredentials": {"configured": False},
        },
        fetch_certificate=lambda row: cert,
        save_credentials=lambda *args: saved.append(args),
        reload_hosts=lambda: (1, None),
    ))
    client = app.test_client()
    issue = "/api/station/hosts/workbench/winrm-enrollment"
    url = "/api/station/winrm-enrollment/redeem"
    stale_code = _response_json(client.post(issue))["code"]
    latest = client.post(issue)
    assert latest.status_code == 201
    assert latest.headers["Cache-Control"] == "no-store"
    headers = {"X-Station-Enrollment-Code": _response_json(latest)["code"]}
    assert client.get(url, headers={"X-Station-Enrollment-Code": stale_code}).status_code == 401
    assert _response_json(client.get(url, headers=headers)) == {
        "host": "workbench", "address": host["address"], "profile": "hybrid", "port": 5986,
    }

    password = "W!" + "01ab" * 16
    payload = {"password": password, "fingerprint": "0" * 64}
    assert client.post(url, headers=headers, json=payload).status_code == 409
    assert not saved
    payload["fingerprint"] = hashlib.sha256(cert).hexdigest()
    host["address"] = "192.168.10.18"
    assert client.post(url, headers=headers, json=payload).status_code == 409
    host["address"] = "192.168.10.17"
    assert _response_json(client.post(url, headers=headers, json=payload)) == {"saved": True}
    assert saved == [("workbench", r".\LabGatewaySvc", password)]
    assert client.post(url, headers=headers, json=payload).status_code == 401


def test_rdp_template_preserves_credentials_and_requires_a_current_preview():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE guacamole_connection (connection_id INTEGER PRIMARY KEY, connection_name TEXT, protocol TEXT)"))
        conn.execute(text(
            "CREATE TABLE guacamole_connection_parameter "
            "(connection_id INTEGER, parameter_name TEXT, parameter_value TEXT, PRIMARY KEY (connection_id, parameter_name))"
        ))
        conn.execute(text("INSERT INTO guacamole_connection VALUES (1, 'Linux bench', 'rdp')"))
        conn.execute(text("INSERT INTO guacamole_connection_parameter VALUES "
                          "(1, 'hostname', '192.168.10.4'), (1, 'password', 'saved pass'), "
                          "(1, 'security', 'tls'), (1, 'remote-app', 'old-app')"))
    app = Flask(__name__)
    host = {"address": "192.168.10.4", "platform": "linux", "management": {"transport": "ssh"}}
    app.register_blueprint(create_station_rdp_template_blueprint(
        find_host=lambda _name: host, get_engine=lambda: engine,
    ))
    client = app.test_client()
    url = "/api/station/hosts/bench/connections/1/rdp-template"
    preview = _response_json(client.get(url))
    assert {"parameter": "disable-gfx", "before": None, "after": "true"} in preview["changes"]
    assert "saved pass" not in repr(preview)
    assert client.post(url, json={"changes": []}).status_code == 409
    assert _response_json(client.post(url, json={"changes": preview["changes"]}))["applied"]
    assert not _response_json(client.get(url))["changes"]
    with engine.connect() as conn:
        stored = dict(conn.execute(text(
            "SELECT parameter_name, parameter_value FROM guacamole_connection_parameter"
        )).all())
        assert stored["password"] == "saved pass"
        assert stored["security"] == "tls"
        assert "remote-app" not in stored
    host["address"] = "192.168.10.5"
    assert client.get(url).status_code == 409


def test_windows_rdp_template_uses_registered_remote_app_path_and_defaults_security_only_when_unset():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE guacamole_connection (connection_id INTEGER PRIMARY KEY, connection_name TEXT, protocol TEXT)"))
        conn.execute(text(
            "CREATE TABLE guacamole_connection_parameter "
            "(connection_id INTEGER, parameter_name TEXT, parameter_value TEXT, PRIMARY KEY (connection_id, parameter_name))"
        ))
        conn.execute(text("INSERT INTO guacamole_connection VALUES (7, 'Windows bench', 'rdp')"))
        conn.execute(text("INSERT INTO guacamole_connection_parameter VALUES "
                          "(7, 'hostname', '192.168.10.7'), (7, 'password', 'keep-me'), "
                          "(7, 'initial-program', 'old-app.exe')"))
    host = {
        "address": "192.168.10.7",
        "platform": "windows",
        "management": {"transport": "winrm", "port": 5986},
        "labstation_exe": r"D:\Lab Station\LabStation.exe",
    }
    app = Flask(__name__)
    app.register_blueprint(create_station_rdp_template_blueprint(
        find_host=lambda _name: host, get_engine=lambda: engine,
    ))
    client = app.test_client()
    url = "/api/station/hosts/windows-bench/connections/7/rdp-template"

    preview = client.get(url)
    assert preview.status_code == 200
    preview_body = _response_json(preview)
    changes = {change["parameter"]: change["after"] for change in preview_body["changes"]}
    assert changes == {
        "security": "any",
        "remote-app": r"D:\Lab Station\remote-app\AppControl.exe",
        "remote-app-dir": r"D:\Lab Station\remote-app",
        "initial-program": None,
    }
    assert "keep-me" not in repr(preview_body)

    assert _response_json(client.post(url, json={"changes": preview_body["changes"]}))["applied"] is True
    with engine.connect() as conn:
        stored = dict(conn.execute(text(
            "SELECT parameter_name, parameter_value FROM guacamole_connection_parameter WHERE connection_id = 7"
        )).all())
    assert stored["password"] == "keep-me"
    assert stored["remote-app"] == r"D:\Lab Station\remote-app\AppControl.exe"


def test_windows_rdp_template_preserves_an_explicit_security_mode():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE guacamole_connection (connection_id INTEGER PRIMARY KEY, connection_name TEXT, protocol TEXT)"))
        conn.execute(text(
            "CREATE TABLE guacamole_connection_parameter "
            "(connection_id INTEGER, parameter_name TEXT, parameter_value TEXT, PRIMARY KEY (connection_id, parameter_name))"
        ))
        conn.execute(text("INSERT INTO guacamole_connection VALUES (8, 'Windows bench', 'rdp')"))
        conn.execute(text("INSERT INTO guacamole_connection_parameter VALUES "
                          "(8, 'hostname', '192.168.10.8'), (8, 'security', 'tls')"))
    host = {
        "address": "192.168.10.8",
        "platform": "windows",
        "management": {"transport": "winrm", "port": 5986},
        "labstation_exe": r"D:\Lab Station\LabStation.exe",
    }
    app = Flask(__name__)
    app.register_blueprint(create_station_rdp_template_blueprint(
        find_host=lambda _name: host, get_engine=lambda: engine,
    ))

    response = app.test_client().get("/api/station/hosts/windows-bench/connections/8/rdp-template")

    assert response.status_code == 200
    assert "security" not in {change["parameter"] for change in _response_json(response)["changes"]}


@pytest.mark.parametrize("host", [
    None,
    {"address": "192.168.10.7", "platform": "linux", "management": {"transport": "winrm"}},
    {"address": "192.168.10.7", "platform": "windows", "management": {"transport": "winrm", "port": 5985}},
    {"address": "192.168.10.7", "platform": "windows", "management": {"transport": "winrm", "port": 5986}, "profile": "fmu-only"},
])
def test_rdp_template_is_unavailable_for_unmanaged_or_unsupported_stations(host):
    app = Flask(__name__)
    app.register_blueprint(create_station_rdp_template_blueprint(
        find_host=lambda _name: host, get_engine=lambda: None,
    ))

    response = app.test_client().get("/api/station/hosts/station/connections/1/rdp-template")

    assert response.status_code == 404


def test_rdp_template_rejects_non_rdp_and_non_station_connections():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE guacamole_connection (connection_id INTEGER PRIMARY KEY, connection_name TEXT, protocol TEXT)"))
        conn.execute(text(
            "CREATE TABLE guacamole_connection_parameter "
            "(connection_id INTEGER, parameter_name TEXT, parameter_value TEXT, PRIMARY KEY (connection_id, parameter_name))"
        ))
        conn.execute(text("INSERT INTO guacamole_connection VALUES (1, 'SSH', 'ssh')"))
        conn.execute(text("INSERT INTO guacamole_connection VALUES (2, 'Other RDP', 'rdp')"))
        conn.execute(text("INSERT INTO guacamole_connection_parameter VALUES (2, 'hostname', '192.168.10.8')"))
    host = {"address": "192.168.10.7", "platform": "linux", "management": {"transport": "ssh"}}
    app = Flask(__name__)
    app.register_blueprint(create_station_rdp_template_blueprint(
        find_host=lambda _name: host, get_engine=lambda: engine,
    ))
    client = app.test_client()

    assert client.get("/api/station/hosts/station/connections/1/rdp-template").status_code == 404
    assert client.get("/api/station/hosts/station/connections/2/rdp-template").status_code == 409


def test_winrm_enrollment_requires_a_windows_host_with_unconfigured_https_management():
    host = {"address": "192.168.10.17", "management": {"transport": "winrm", "port": 5986}}
    projected = {"platform": "windows", "address": host["address"], "credentialRef": "workbench",
                 "profile": "hybrid", "managementCredentials": {"configured": False}}
    app = Flask(__name__)
    app.register_blueprint(create_winrm_enrollment_blueprint(
        find_host=lambda _name: host,
        project_host=lambda _row: projected,
        fetch_certificate=lambda _row: b"unused",
        save_credentials=lambda *_args: None,
        reload_hosts=lambda: (1, None),
    ))
    client = app.test_client()
    issue = "/api/station/hosts/workbench/winrm-enrollment"

    assert client.post(issue).status_code == 201
    projected["managementCredentials"]["configured"] = True
    assert client.post(issue).status_code == 409
    projected["managementCredentials"]["configured"] = False
    projected["platform"] = "linux"
    assert client.post(issue).status_code == 404
    projected["platform"] = "windows"
    host["management"]["port"] = 5985
    assert client.post(issue).status_code == 404


def test_winrm_enrollment_expiry_invalid_payload_and_reload_retry(monkeypatch):
    now = {"value": 100.0}
    monkeypatch.setattr(winrm_enrollment.time, "monotonic", lambda: now["value"])
    certificate = b"valid certificate"
    saved = []
    host = {"address": "192.168.10.17", "management": {"transport": "winrm", "port": 5986}}
    app = Flask(__name__)
    app.register_blueprint(create_winrm_enrollment_blueprint(
        find_host=lambda _name: host,
        project_host=lambda _row: {
            **_row, "platform": "windows", "profile": "dedicated", "credentialRef": "workbench",
            "managementCredentials": {"configured": False},
        },
        fetch_certificate=lambda _row: certificate,
        save_credentials=lambda *args: saved.append(args),
        reload_hosts=lambda: (1, "catalog reload unavailable"),
    ))
    client = app.test_client()
    issue = "/api/station/hosts/workbench/winrm-enrollment"
    redeem = "/api/station/winrm-enrollment/redeem"
    code = _response_json(client.post(issue))["code"]
    headers = {"X-Station-Enrollment-Code": code}
    assert client.post(redeem, headers=headers, json={"password": "short", "fingerprint": "0" * 64}).status_code == 400

    now["value"] += 901
    assert client.get(redeem, headers=headers).status_code == 401
    assert not saved

    now["value"] = 200.0
    code = _response_json(client.post(issue))["code"]
    headers = {"X-Station-Enrollment-Code": code}
    password = "W!" + "01ab" * 16
    payload = {"password": password, "fingerprint": hashlib.sha256(certificate).hexdigest()}
    result = client.post(redeem, headers=headers, json=payload)
    assert result.status_code == 202
    assert _response_json(result) == {"saved": True, "reloadRequired": True}
    assert saved == [("workbench", r".\LabGatewaySvc", password)]
    assert client.post(redeem, headers=headers, json=payload).status_code == 401
