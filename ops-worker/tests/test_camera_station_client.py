import pytest

from camera_station_client import CameraRelayUnavailable, register_camera_with_relay


PASSWORD = "a" * 48
SOURCE = f"rtsp://gateway:{PASSWORD}@192.168.10.32:8554/cam-workbench-low"


class Response:
    status_code = 201

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload


def test_register_camera_posts_source_only_to_private_relay_and_returns_sanitized_result():
    calls = []

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return Response({"camera": {"id": "workbench", "profiles": ["low"]}})

    result = register_camera_with_relay(
        base_url="http://camera-relay:8080/",
        internal_token="internal",
        post=post,
        camera_id="workbench",
        profiles={"low": SOURCE},
        station_address="192.168.10.32",
        lab_id="12",
        connection_id="5",
        label="Workbench",
    )

    assert result == {"camera": {"id": "workbench", "profiles": ["low"]}}
    assert calls == [("http://camera-relay:8080/admin/import", {
        "json": {
            "camera": "workbench",
            "profiles": {"low": SOURCE},
            "stationAddress": "192.168.10.32",
            "lab": "12",
            "connection": "5",
            "label": "Workbench",
        },
        "headers": {"X-Camera-Key": "internal"},
        "timeout": 8,
    })]
    assert PASSWORD not in str(result)


@pytest.mark.parametrize("status", [400, 503])
def test_relay_http_failures_do_not_return_the_response_body(status):
    class FailedResponse:
        status_code = status

        def json(self):
            return {"error": f"private detail {PASSWORD}"}

    with pytest.raises(CameraRelayUnavailable) as error:
        register_camera_with_relay(
            base_url="http://camera-relay:8080",
            internal_token="internal",
            post=lambda *_args, **_kwargs: FailedResponse(),
            camera_id="workbench",
            profiles={"low": SOURCE},
            station_address="192.168.10.32",
            lab_id="12",
            connection_id="5",
            label="Workbench",
        )
    assert PASSWORD not in str(error.value)


def test_relay_conflicts_are_distinguished_from_service_unavailability():
    class ConflictResponse:
        status_code = 409

    with pytest.raises(CameraRelayUnavailable) as error:
        register_camera_with_relay(
            base_url="http://camera-relay:8080",
            internal_token="internal",
            post=lambda *_args, **_kwargs: ConflictResponse(),
            camera_id="workbench",
            profiles={"low": SOURCE},
            station_address="192.168.10.32",
            lab_id="12",
            connection_id="5",
            label="Workbench",
        )
    assert error.type.__name__ == "CameraRelayConflict"


def test_relay_response_must_match_imported_camera_and_profiles():
    with pytest.raises(CameraRelayUnavailable, match="invalid result"):
        register_camera_with_relay(
            base_url="http://camera-relay:8080",
            internal_token="internal",
            post=lambda *_args, **_kwargs: Response({"camera": {"id": "other", "profiles": ["low"]}}),
            camera_id="workbench",
            profiles={"low": SOURCE},
            station_address="192.168.10.32",
            lab_id="12",
            connection_id="5",
            label="Workbench",
        )
