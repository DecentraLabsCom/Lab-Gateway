import sys
from pathlib import Path

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera_access_blueprint import create_camera_access_blueprint


RESERVATION = "0x" + "a" * 64


def make_client(active=True):
    calls = []
    app = Flask(__name__)
    app.register_blueprint(create_camera_access_blueprint(
        has_active_reservation=lambda reservation, lab: calls.append((reservation, lab)) or active
    ))
    return app.test_client(), calls


def test_camera_reservation_endpoint_returns_active_status_and_forwards_scope():
    client, calls = make_client()

    response = client.get(f"/api/camera-reservation?reservation={RESERVATION.upper()}&lab=12")

    assert response.status_code == 204
    assert calls == [(RESERVATION, "12")]


def test_camera_reservation_endpoint_denies_inactive_reservations():
    client, calls = make_client(active=False)

    response = client.get(f"/api/camera-reservation?reservation={RESERVATION}&lab=12")

    assert response.status_code == 403
    assert calls == [(RESERVATION, "12")]


def test_camera_reservation_endpoint_validates_reservation_and_lab_before_lookup():
    client, calls = make_client()

    invalid = (
        "/api/camera-reservation?reservation=booking&lab=12",
        f"/api/camera-reservation?reservation=0x{'a' * 63}&lab=12",
        f"/api/camera-reservation?reservation=0x{'g' * 64}&lab=12",
        f"/api/camera-reservation?reservation={RESERVATION}&lab=0",
        f"/api/camera-reservation?reservation={RESERVATION}&lab=01",
        f"/api/camera-reservation?reservation={RESERVATION}&lab=1.2",
        f"/api/camera-reservation?reservation={RESERVATION}&lab={'1' * 79}",
    )

    assert [client.get(path).status_code for path in invalid] == [400] * len(invalid)
    assert calls == []
