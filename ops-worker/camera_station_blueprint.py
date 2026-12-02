"""Lab Manager workflow for importing a managed Station camera source."""

import re
from collections.abc import Callable, Mapping
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

from camera_station_client import CameraRelayConflict
from camera_station_service import (
    CameraStationError,
    parse_station_camera_catalog,
    parse_station_camera_export,
)
from station_errors import StationError


LAB_ID = re.compile(r"^[1-9][0-9]{0,77}$")
CONNECTION_ID = re.compile(r"^[1-9][0-9]{0,9}$")
ACCESS_KEY = re.compile(r"^guac:id:([1-9][0-9]{0,9})$")
CAMERA_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


class StationCameraCommandFailure(RuntimeError):
    def __init__(self, message, transport):
        super().__init__(message)
        self.message = message
        self.transport = transport


def station_error_response(error):
    if isinstance(error, StationCameraCommandFailure):
        status = 503
        code = "STATION_CAMERA_COMMAND_FAILED"
    elif isinstance(error, StationError):
        status = 401 if error.code == "STATION_AUTH_FAILED" else 409 if error.code in {
            "STATION_TRUST_REQUIRED", "STATION_TRUST_MISMATCH"
        } else 502
        code = error.code
    else:
        status = 502
        code = "STATION_CAMERA_INVENTORY_INVALID"
    payload = {"error": error.message if hasattr(error, "message") else str(error), "code": code}
    transport = getattr(error, "transport", None)
    if transport:
        payload["transport"] = transport
    return jsonify(payload), status


def safe_station_detail(value):
    if not isinstance(value, str):
        return ""
    detail = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    detail = re.sub(r"(?i)(rtsps?://)[^/@\s]+@", r"\1[credentials]@", detail)
    return detail[:240]


def create_camera_station_blueprint(
    *,
    resolve_host_by_lab: Callable[[str], Optional[Dict[str, Any]]],
    resolve_lab_access_key: Callable[[str], Optional[str]],
    run_station_command: Callable[..., Dict[str, Any]],
    register_camera: Callable[..., Dict[str, Any]],
) -> Blueprint:
    """Create the internal endpoint for managed camera catalog and import."""
    blueprint = Blueprint("camera_station", __name__)

    def mapped_station(lab_id: str, connection_id: str):
        if (
            not LAB_ID.fullmatch(lab_id)
            or not CONNECTION_ID.fullmatch(connection_id)
            or int(connection_id) > 2147483647
        ):
            return None, (jsonify(error="Laboratory or connection is invalid", code="CAMERA_LAB_INVALID"), 400)
        access_key = str(resolve_lab_access_key(lab_id) or "")
        match = ACCESS_KEY.fullmatch(access_key)
        if not match or match.group(1) != connection_id:
            return None, (jsonify(error="Laboratory connection changed; reload Lab Manager", code="CAMERA_LAB_CHANGED"), 409)
        host = resolve_host_by_lab(lab_id)
        if not isinstance(host, Mapping):
            return None, (jsonify(error="No managed Station is mapped to this laboratory", code="STATION_NOT_MAPPED"), 404)
        return host, None

    def command_stdout(host: Mapping[str, Any], args):
        result = run_station_command(dict(host), "camera", args)
        try:
            exit_code = int(result.get("exitCode", result.get("exit_code", 2)))
        except (TypeError, ValueError):
            exit_code = 2
        if exit_code >= 2:
            detail = safe_station_detail(result.get("stderr"))
            if not detail:
                message = safe_station_detail(result.get("message"))
                if message not in {"failure", "Station camera inventory read", "Station camera source exported"}:
                    detail = message
            explanation = f": {detail}" if detail else "."
            transport = result.get("transport")
            raise StationCameraCommandFailure(
                f"Station camera command failed (exit code {exit_code}){explanation}",
                transport if isinstance(transport, str) else None,
            )
        stdout = result.get("stdout")
        if not isinstance(stdout, str):
            raise CameraStationError("Station camera response is invalid")
        return stdout

    @blueprint.get("/api/camera-station/labs/<lab_id>/<connection_id>/sources")
    def station_sources(lab_id, connection_id):
        host, failure = mapped_station(lab_id, connection_id)
        if failure:
            return failure
        try:
            cameras = parse_station_camera_catalog(command_stdout(host, ["catalog"]))
        except (StationCameraCommandFailure, StationError) as error:
            return station_error_response(error)
        except CameraStationError:
            return jsonify(error="Station returned an invalid camera inventory", code="STATION_CAMERA_INVENTORY_INVALID"), 502
        except Exception:
            return jsonify(error="Station camera inventory is unavailable", code="STATION_CAMERA_INVENTORY_UNAVAILABLE"), 503
        return jsonify(cameras=cameras)

    @blueprint.post("/api/camera-station/labs/<lab_id>/<connection_id>/cameras/<camera_id>/import")
    def import_station_camera(lab_id, connection_id, camera_id):
        if not CAMERA_ID.fullmatch(camera_id):
            return jsonify(error="Camera ID is invalid", code="CAMERA_ID_INVALID"), 400
        payload = request.get_json(silent=True)
        label = payload.get("label") if isinstance(payload, dict) else None
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
            return jsonify(error="Camera label must contain 1 to 80 characters", code="CAMERA_LABEL_INVALID"), 400
        host, failure = mapped_station(lab_id, connection_id)
        if failure:
            return failure
        try:
            cameras = parse_station_camera_catalog(command_stdout(host, ["catalog"]))
            if not any(camera["id"] == camera_id for camera in cameras):
                return jsonify(error="Camera is not configured on the mapped Station", code="STATION_CAMERA_NOT_FOUND"), 404
            exported = command_stdout(host, ["export", camera_id])
            # The Station camera listener can use a separate Gateway-facing
            # NIC from the WinRM/SSH management address; trust the validated
            # private endpoint in its generated source block.
            parsed = parse_station_camera_export(exported, camera_id)
            registered = register_camera(
                camera_id=camera_id,
                profiles=parsed["profiles"],
                station_address=parsed["stationAddress"],
                lab_id=lab_id,
                connection_id=connection_id,
                label=label.strip(),
            )
        except (StationCameraCommandFailure, StationError) as error:
            return station_error_response(error)
        except CameraStationError:
            return jsonify(error="Station camera source could not be validated", code="STATION_CAMERA_SOURCE_INVALID"), 422
        except CameraRelayConflict:
            return jsonify(error="The Gateway already has six cameras assigned or this source conflicts", code="CAMERA_IMPORT_CONFLICT"), 409
        except Exception:
            return jsonify(error="Station camera could not be imported", code="STATION_CAMERA_IMPORT_FAILED"), 503
        return jsonify(registered), 201

    return blueprint


__all__ = ["create_camera_station_blueprint"]
