import pytest

from camera_station_service import CameraStationError, parse_station_camera_export


PASSWORD = "a" * 48


def export(*profiles):
    return "\r\n".join(
        line
        for profile in profiles
        for line in (
            f"  cam-workbench-{profile}:",
            f"    source: rtsp://gateway:{PASSWORD}@192.168.10.32:8554/cam-workbench-{profile}",
        )
    )


def test_parses_station_gateway_sources_without_exposing_credentials():
    parsed = parse_station_camera_export(export("low", "high"), "workbench", "192.168.10.32")

    assert parsed == {
        "stationAddress": "192.168.10.32",
        "profiles": {
            "low": f"rtsp://gateway:{PASSWORD}@192.168.10.32:8554/cam-workbench-low",
            "high": f"rtsp://gateway:{PASSWORD}@192.168.10.32:8554/cam-workbench-high",
        },
    }


def test_export_derives_gateway_facing_address_when_management_nic_differs():
    parsed = parse_station_camera_export(export("low"), "workbench")

    assert parsed["stationAddress"] == "192.168.10.32"


@pytest.mark.parametrize(
    "source,camera_id,station_address",
    [
        ("", "workbench", "192.168.10.32"),
        (export("high"), "workbench", "192.168.10.32"),
        (export("low").replace("cam-workbench-low", "cam-other-low"), "workbench", "192.168.10.32"),
        (export("low").replace("192.168.10.32", "192.168.10.33"), "workbench", "192.168.10.32"),
        (export("low").replace("8554", "65536"), "workbench", "192.168.10.32"),
        (export("low") + "\n# unmanaged configuration", "workbench", "192.168.10.32"),
        (export("low").replace(PASSWORD, "short"), "workbench", "192.168.10.32"),
        (export("low"), "../workbench", "192.168.10.32"),
        (export("low"), "workbench", "127.0.0.1"),
    ],
)
def test_rejects_untrusted_or_malformed_station_source(source, camera_id, station_address):
    with pytest.raises(CameraStationError):
        parse_station_camera_export(source, camera_id, station_address)


def test_rejects_duplicate_profiles_and_never_reflects_password_in_error():
    source = export("low", "low").replace(PASSWORD, "b" * 48)

    with pytest.raises(CameraStationError) as error:
        parse_station_camera_export(source, "workbench", "192.168.10.32")

    assert "b" * 48 not in str(error.value)
