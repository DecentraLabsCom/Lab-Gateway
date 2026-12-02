"""Validate and transfer camera sources exported by a managed Lab Station."""

import ipaddress
import json
import re
from urllib.parse import urlsplit


CAMERA_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
PROFILE = re.compile(r"^(low|high)$")
SOURCE_ENTRY = re.compile(r"^  cam-([a-z0-9][a-z0-9-]{0,47})-(low|high):$")
SOURCE_VALUE = re.compile(r"^    source: (rtsp://[^\s]+)$")
GATEWAY_PASSWORD = re.compile(r"^[a-f0-9]{48}$")


class CameraStationError(ValueError):
    """The selected Station camera export is missing or invalid."""


def parse_station_camera_catalog(raw):
    """Return a bounded public catalog containing camera IDs and profiles only."""
    if not isinstance(raw, str) or len(raw) > 16384:
        raise CameraStationError("Station camera inventory is invalid")
    try:
        payload = json.loads(raw.lstrip("\ufeff"))
    except (TypeError, json.JSONDecodeError) as exc:
        raise CameraStationError("Station camera inventory is invalid") from exc
    cameras = payload.get("cameras") if isinstance(payload, dict) else None
    if not isinstance(cameras, list) or len(cameras) > 64:
        raise CameraStationError("Station camera inventory is invalid")
    result = []
    seen = set()
    for camera in cameras:
        if not isinstance(camera, dict):
            raise CameraStationError("Station camera inventory is invalid")
        camera_id = camera.get("id")
        profiles = camera.get("profiles")
        if (
            not isinstance(camera_id, str)
            or not CAMERA_ID.fullmatch(camera_id)
            or camera_id in seen
            or not isinstance(profiles, list)
            or not profiles
            or len(profiles) > 2
            or any(not isinstance(value, str) or not PROFILE.fullmatch(value) for value in profiles)
            or len(set(profiles)) != len(profiles)
            or "low" not in profiles
        ):
            raise CameraStationError("Station camera inventory is invalid")
        seen.add(camera_id)
        result.append({"id": camera_id, "profiles": [value for value in ("low", "high") if value in profiles]})
    return result


def parse_station_camera_export(raw, camera_id, station_address=None):
    """Validate the Station-generated read-only RTSP block before relay import."""
    if not isinstance(camera_id, str) or not CAMERA_ID.fullmatch(camera_id):
        raise CameraStationError("Camera ID is invalid")
    expected_address = None
    if station_address is not None:
        try:
            expected_address = ipaddress.ip_address(str(station_address).strip())
        except ValueError as exc:
            raise CameraStationError("Station camera address is invalid") from exc
        if not isinstance(expected_address, ipaddress.IPv4Address) or not expected_address.is_private:
            raise CameraStationError("Station camera address is invalid")
    if not isinstance(raw, str) or not raw or len(raw) > 16384:
        raise CameraStationError("Station camera source is invalid")

    lines = [line for line in raw.lstrip("\ufeff").splitlines() if line]
    if not lines or len(lines) % 2:
        raise CameraStationError("Station camera source is invalid")
    profiles = {}
    for index in range(0, len(lines), 2):
        entry = SOURCE_ENTRY.fullmatch(lines[index])
        source_line = SOURCE_VALUE.fullmatch(lines[index + 1])
        if not entry or not source_line or entry.group(1) != camera_id:
            raise CameraStationError("Station camera source is invalid")
        profile = entry.group(2)
        source = source_line.group(1)
        if profile in profiles:
            raise CameraStationError("Station camera source is invalid")
        try:
            parsed = urlsplit(source)
            password = parsed.password or ""
            address = ipaddress.ip_address(parsed.hostname or "")
            port = parsed.port
        except (ValueError, TypeError) as exc:
            raise CameraStationError("Station camera source is invalid") from exc
        if (
            parsed.scheme != "rtsp"
            or parsed.username != "gateway"
            or not GATEWAY_PASSWORD.fullmatch(password)
            or not isinstance(address, ipaddress.IPv4Address)
            or not address.is_private
            or (expected_address is not None and address != expected_address)
            or port is None
            or not 1024 <= port <= 65535
            or parsed.path != f"/cam-{camera_id}-{profile}"
            or parsed.query
            or parsed.fragment
        ):
            raise CameraStationError("Station camera source is invalid")
        if expected_address is None:
            expected_address = address
        profiles[profile] = source
    if "low" not in profiles:
        raise CameraStationError("Station camera source is invalid")
    return {"stationAddress": str(expected_address), "profiles": profiles}


__all__ = ["CameraStationError", "parse_station_camera_catalog", "parse_station_camera_export"]
