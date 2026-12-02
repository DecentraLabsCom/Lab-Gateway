import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from camera_relay import CameraRelay, create_app


class Media:
    def __init__(self):
        self.offers = []
        self.closed = []

    def profiles(self):
        return {"bench": ["low", "high"], "scope": ["low"]}

    def ice_servers(self, path):
        return []

    def offer(self, path, sdp):
        self.offers.append((path, sdp))
        return b"answer", f"/{path}/whep/media-secret-{len(self.offers)}"

    def close(self, resource):
        self.closed.append(resource)


@pytest.fixture
def relay(tmp_path):
    media = Media()
    clock = [1000]
    pressure = [False]
    instance = CameraRelay(tmp_path / "cameras.db", media, lambda: clock[0], lambda: pressure[0])
    app = create_app(instance, "internal")
    admin = {"X-Camera-Key": "internal"}
    viewer = {
        **admin,
        "X-Camera-Session": "a" * 64,
        "X-Camera-Lab": "12",
        "X-Camera-Connection": "5",
        "X-Camera-Expires": "1050",
    }
    client = app.test_client()
    response = client.put("/admin/labs/12/5/bench", json={"label": "Workbench"}, headers=admin)
    assert response.status_code == 204
    return instance, client, media, clock, pressure, viewer, admin


def offer(client, viewer, profile="low"):
    return client.post(f"/viewer/feeds/bench/{profile}", data=b"v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
                       content_type="application/sdp", headers=viewer)


def test_internal_and_reservation_boundaries(relay):
    _, client, media, clock, _, viewer, admin = relay
    assert client.get("/admin/sources").status_code == 401
    assert client.get("/viewer/", headers=admin).status_code == 403
    assert client.get("/viewer/", headers=viewer).json == {
        "connectionId": "5",
        "cameras": [{"id": "bench", "label": "Workbench", "profiles": ["low", "high"]}],
        "maxProfile": "high",
    }
    for changed in ({"X-Camera-Lab": "13"}, {"X-Camera-Connection": "6"}):
        assert offer(client, {**viewer, **changed}).status_code == 404
    audio = client.post("/viewer/feeds/bench/low", headers=viewer, content_type="application/sdp",
                        data=b"v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n")
    assert audio.status_code == 400
    clock[0] = 1050
    assert offer(client, viewer).status_code == 403
    assert media.offers == []


def test_media_lease_is_owned_and_expires_at_reservation_end(relay):
    instance, client, media, clock, _, viewer, _ = relay
    clock[0] = 1040
    response = offer(client, viewer)
    assert response.status_code == 201
    assert response.data == b"answer"
    assert response.headers["Location"].startswith("/guacamole/cameras/peers/")
    assert "media-secret" not in response.headers["Location"]
    path = response.headers["Location"].replace("/guacamole/cameras/", "/viewer/")
    assert client.delete(path, headers={**viewer, "X-Camera-Session": "b" * 64}).status_code == 404
    assert client.post(path, headers=viewer).json == {"maxProfile": "high"}
    clock[0] = 1050
    instance.reap()
    assert media.closed == ["/cam-bench-low/whep/media-secret-1"]


def test_load_caps_quality_and_removing_a_camera_ends_playback(relay):
    instance, client, media, _, pressure, viewer, admin = relay
    pressure[0] = True
    assert offer(client, viewer, "high").status_code == 409
    response = offer(client, viewer)
    path = response.headers["Location"].replace("/guacamole/cameras/", "/viewer/")
    assert client.post(path, headers=viewer).json == {"maxProfile": "low"}
    assert client.delete("/admin/labs/12/5/bench", headers=admin).status_code == 204
    assert client.post(path, headers=viewer).status_code == 404
    instance.reap()
    assert len(media.closed) == 1


def test_no_renewal_or_explicit_close_releases_media(relay):
    instance, client, media, clock, _, viewer, _ = relay
    response = offer(client, viewer)
    path = response.headers["Location"].replace("/guacamole/cameras/", "/viewer/")
    assert client.delete(path, headers=viewer).status_code == 204
    instance.reap()
    assert len(media.closed) == 1
    assert offer(client, viewer).status_code == 201
    clock[0] += 25
    instance.reap()
    assert len(media.closed) == 2


def test_admin_only_assigns_known_sources_and_persists(relay):
    instance, client, media, clock, pressure, _, admin = relay
    assert client.put("/admin/labs/12/5/unknown", json={"label": "Unknown"}, headers=admin).status_code == 404
    assert client.put("/admin/labs/12/5/scope", json={"label": "   "}, headers=admin).status_code == 400
    reloaded = CameraRelay(instance.database, media, lambda: clock[0], lambda: pressure[0])
    assert reloaded.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]
