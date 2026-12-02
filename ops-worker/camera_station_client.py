"""Server-to-server registration of a Station camera in the Gateway relay."""

from collections.abc import Callable, Mapping
from typing import Any, Dict


class CameraRelayUnavailable(RuntimeError):
    """The private camera relay could not register the Station source."""


class CameraRelayConflict(CameraRelayUnavailable):
    """The import conflicts with an existing source or lab camera limit."""


def register_camera_with_relay(
    *,
    base_url: str,
    internal_token: str,
    post: Callable[..., Any],
    camera_id: str,
    profiles: Mapping[str, str],
    station_address: str,
    lab_id: str,
    connection_id: str,
    label: str,
) -> Dict[str, Any]:
    """Send source credentials only to the private relay and return its safe result."""
    if not base_url or not internal_token:
        raise CameraRelayUnavailable("Camera relay is not configured")
    payload = {
        "camera": camera_id,
        "profiles": dict(profiles),
        "stationAddress": station_address,
        "lab": lab_id,
        "connection": connection_id,
        "label": label,
    }
    try:
        response = post(
            base_url.rstrip("/") + "/admin/import",
            json=payload,
            headers={"X-Camera-Key": internal_token},
            timeout=8,
        )
        if response.status_code == 409:
            raise CameraRelayConflict("Camera source conflicts with Gateway configuration")
        if response.status_code != 201:
            raise CameraRelayUnavailable("Camera relay rejected the source")
        result = response.json()
    except CameraRelayUnavailable:
        raise
    except Exception:
        raise CameraRelayUnavailable("Camera relay is unavailable") from None

    camera = result.get("camera") if isinstance(result, Mapping) else None
    imported_profiles = camera.get("profiles") if isinstance(camera, Mapping) else None
    expected_profiles = [profile for profile in ("low", "high") if profile in profiles]
    if (
        not isinstance(camera, Mapping)
        or camera.get("id") != camera_id
        or imported_profiles != expected_profiles
    ):
        raise CameraRelayUnavailable("Camera relay returned an invalid result")
    return {"camera": {"id": camera_id, "profiles": expected_profiles}}


__all__ = ["CameraRelayConflict", "CameraRelayUnavailable", "register_camera_with_relay"]
