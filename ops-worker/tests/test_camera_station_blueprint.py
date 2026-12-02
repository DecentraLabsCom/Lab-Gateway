import json
from collections.abc import Mapping
from typing import Any, Literal

from camera_station_blueprint import create_camera_station_blueprint


PASSWORD = "a" * 48
SOURCE = f"rtsp://gateway:{PASSWORD}@192.168.10.32:8554/cam-workbench-low"


def result(stdout, exit_code=0):
    return {"stdout": stdout, "exitCode": exit_code, "exit_code": exit_code}


def setup_blueprint(
    *, catalog=None, exported=None, register=None, access_key="guac:id:5",
    host: Mapping[str, Any] | None | Literal["default"] = "default",
):
    calls = []
    selected_host: Mapping[str, Any] | None
    if host == "default":
        selected_host = {"name": "station-1", "address": "192.168.10.32"}
    else:
        selected_host = host

    def run_station_command(target, command, args):
        calls.append((target, command, args))
        if args == ["catalog"]:
            return result(catalog or json.dumps({"cameras": [{"id": "workbench", "profiles": ["low"]}]}))
        if args == ["export", "workbench"]:
            return result(exported or f"  cam-workbench-low:\n    source: {SOURCE}\n")
        return result("", 2)

    def register_camera(**kwargs):
        calls.append(("register", kwargs))
        if register:
            return register(**kwargs)
        return {"camera": {"id": kwargs["camera_id"], "profiles": ["low"]}}

    blueprint = create_camera_station_blueprint(
        resolve_host_by_lab=lambda lab: selected_host if lab == "12" else None,
        resolve_lab_access_key=lambda lab: access_key if lab == "12" else None,
        run_station_command=run_station_command,
        register_camera=register_camera,
    )
    from flask import Flask

    app = Flask(__name__)
    app.register_blueprint(blueprint)
    return app.test_client(), calls


def test_lists_station_cameras_through_the_lab_managed_by_operations():
    client, calls = setup_blueprint()

    response = client.get("/api/camera-station/labs/12/5/sources")

    assert response.status_code == 200
    assert response.json == {"cameras": [{"id": "workbench", "profiles": ["low"]}]}
    assert calls == [({"name": "station-1", "address": "192.168.10.32"}, "camera", ["catalog"])]


def test_import_reads_source_server_side_registers_and_returns_no_credentials():
    client, calls = setup_blueprint()

    response = client.post(
        "/api/camera-station/labs/12/5/cameras/workbench/import",
    )

    assert response.status_code == 201
    assert response.json == {"camera": {"id": "workbench", "profiles": ["low"]}}
    assert PASSWORD not in response.get_data(as_text=True)
    assert calls[0][1:] == ("camera", ["catalog"])
    assert calls[1][1:] == ("camera", ["export", "workbench"])
    assert calls[2][0] == "register"
    assert calls[2][1]["profiles"] == {"low": SOURCE}
    assert calls[2][1] == {
        "camera_id": "workbench",
        "profiles": {"low": SOURCE},
        "station_address": "192.168.10.32",
    }


def test_import_supports_station_camera_nic_separate_from_management_address():
    client, calls = setup_blueprint(
        exported=f"  cam-workbench-low:\n    source: rtsp://gateway:{PASSWORD}@192.168.10.32:8554/cam-workbench-low\n",
        host={"name": "station-1", "address": "192.168.20.32"},
    )

    response = client.post(
        "/api/camera-station/labs/12/5/cameras/workbench/import",
    )

    assert response.status_code == 201
    assert calls[-1][1]["station_address"] == "192.168.10.32"


def test_rejects_a_lab_connection_that_no_longer_maps_to_the_station():
    client, calls = setup_blueprint(access_key="guac:id:6")

    response = client.get("/api/camera-station/labs/12/5/sources")

    assert response.status_code == 409
    assert calls == []


def test_rejects_missing_station_mapping_and_invalid_path_identifiers():
    client, calls = setup_blueprint(access_key="guac:id:5")

    assert client.get("/api/camera-station/labs/12/5/sources").status_code == 200
    assert client.get("/api/camera-station/labs/0/5/sources").status_code == 400
    assert client.get("/api/camera-station/labs/12/2147483648/sources").status_code == 400
    assert len(calls) == 1

    client, calls = setup_blueprint(access_key="guac:id:5", host=None)
    assert client.get("/api/camera-station/labs/12/5/sources").status_code == 404
    assert calls == []


def test_rejects_invalid_camera_id_and_camera_not_returned_by_station():
    client, calls = setup_blueprint()

    missing = client.post("/api/camera-station/labs/12/5/cameras/other/import", json={"label": "Other"})
    invalid = client.post("/api/camera-station/labs/12/5/cameras/bad_id/import")

    assert missing.status_code == 404
    assert invalid.status_code == 400
    assert len(calls) == 1


def test_station_failure_is_sanitized_and_relay_failure_is_reported():
    def failed_register(**_kwargs):
        raise RuntimeError(f"private relay detail {PASSWORD}")

    client, calls = setup_blueprint(register=failed_register)

    response = client.post("/api/camera-station/labs/12/5/cameras/workbench/import")
    assert response.status_code == 503
    assert PASSWORD not in response.get_data(as_text=True)
    assert "private relay detail" not in response.get_data(as_text=True)
    assert calls[-1][0] == "register"

    client, _ = setup_blueprint(catalog="not json")
    unavailable = client.get("/api/camera-station/labs/12/5/sources")
    assert unavailable.status_code == 502
    payload = unavailable.get_json()
    assert payload is not None
    assert payload["code"] == "STATION_CAMERA_INVENTORY_INVALID"


def test_catalog_failure_exposes_a_sanitized_station_reason_and_transport():
    from camera_station_blueprint import create_camera_station_blueprint
    from flask import Flask

    app = Flask(__name__)
    app.register_blueprint(create_camera_station_blueprint(
        resolve_host_by_lab=lambda _lab: {"name": "station-1"},
        resolve_lab_access_key=lambda _lab: "guac:id:5",
        run_station_command=lambda *_args: {
            "exitCode": 2,
            "stderr": "Camera command failed for rtsp://operator:source-secret@192.168.10.44/live.",
            "transport": "ssh",
        },
        register_camera=lambda **_kwargs: {},
    ))

    response = app.test_client().get("/api/camera-station/labs/12/5/sources")

    assert response.status_code == 503
    assert response.json == {
        "error": "Station camera command failed (exit code 2): Camera command failed for rtsp://[credentials]@192.168.10.44/live.",
        "code": "STATION_CAMERA_COMMAND_FAILED",
        "transport": "ssh",
    }


def test_catalog_preserves_station_transport_errors():
    from camera_station_blueprint import create_camera_station_blueprint
    from flask import Flask
    from station_errors import StationUnreachable

    def run_station_command(*_args):
        raise StationUnreachable("SSH host key confirmation is required", "ssh")

    app = Flask(__name__)
    app.register_blueprint(create_camera_station_blueprint(
        resolve_host_by_lab=lambda _lab: {"name": "station-1"},
        resolve_lab_access_key=lambda _lab: "guac:id:5",
        run_station_command=run_station_command,
        register_camera=lambda **_kwargs: {},
    ))

    response = app.test_client().get("/api/camera-station/labs/12/5/sources")

    assert response.status_code == 502
    assert response.json == {
        "error": "SSH host key confirmation is required",
        "code": "STATION_UNREACHABLE",
        "transport": "ssh",
    }


def test_empty_station_inventory_is_successful_and_not_reported_as_unavailable():
    client, _ = setup_blueprint(catalog=json.dumps({"cameras": []}))

    response = client.get("/api/camera-station/labs/12/5/sources")

    assert response.status_code == 200
    assert response.json == {"cameras": []}


def test_gateway_source_conflict_is_returned_without_internal_details():
    from camera_station_client import CameraRelayConflict

    def conflict(**_kwargs):
        raise CameraRelayConflict("private relay conflict")

    client, _ = setup_blueprint(register=conflict)

    response = client.post(
        "/api/camera-station/labs/12/5/cameras/workbench/import",
    )

    assert response.status_code == 409
    payload = response.get_json()
    assert payload is not None
    assert payload["code"] == "CAMERA_SOURCE_CONFLICT"
    assert "private relay conflict" not in response.get_data(as_text=True)
