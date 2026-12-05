import sqlite3
import sys
from pathlib import Path

import pytest
from werkzeug.exceptions import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import camera_relay
from camera_relay import CameraRelay, MediaError, Peer, create_app


class Media:
    def __init__(self, names=("bench", "scope")):
        self.names = names
        self.configured = {}
        self.deleted = []
        self.fail_source = False
        self.fail_delete_source = None

    def profiles(self):
        result = {name: ["low", "high"] for name in self.names}
        for path in self.configured:
            camera, profile = path.removeprefix("cam-").rsplit("-", 1)
            result.setdefault(camera, []).append(profile)
        result = {camera: [profile for profile in ("low", "high") if profile in profiles]
                  for camera, profiles in result.items()}
        return result

    def set_source(self, path, source, *, replace=False):
        if self.fail_source:
            raise MediaError("private source failure")
        if path in self.configured and not replace:
            raise MediaError("path already exists")
        self.configured[path] = source

    def delete_source(self, path):
        if self.fail_delete_source is True or self.fail_delete_source == path:
            raise MediaError("private source delete failure")
        self.deleted.append(path)
        self.configured.pop(path, None)

    def ice_servers(self, path):
        return [{"urls": f"stun:{path}.example"}]

    def offer(self, path, sdp):
        return b"answer", f"/{path}/whep/{len(sdp):08d}-1234-1234-1234-123456789abc"

    def close(self, _resource):
        pass


@pytest.fixture
def service(tmp_path):
    clock = [1000]
    relay = CameraRelay(tmp_path / "cameras.db", Media(), lambda: clock[0], lambda: False)
    app = create_app(relay, "internal")
    admin = {"X-Camera-Key": "internal"}
    viewer = {
        **admin,
        "X-Camera-Session": "a" * 64,
        "X-Camera-Lab": "12",
        "X-Camera-Connection": "5",
        "X-Camera-Expires": "1050",
    }
    client = app.test_client()
    client.put("/admin/labs/12/5/bench", json={"label": "Workbench"}, headers=admin)
    return relay, client, admin, viewer, clock


def offer(client, viewer, *, content_type="application/sdp", data=b"v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"):
    return client.post("/viewer/feeds/bench/low", data=data, content_type=content_type, headers=viewer)


def test_admin_lists_sources_and_assignments_and_no_cache(service):
    _, client, admin, _, _ = service

    sources = client.get("/admin/sources", headers=admin)
    assert sources.status_code == 200
    assert sources.json["sources"] == [
        {"id": "bench", "profiles": ["low", "high"], "origin": "static"},
        {"id": "scope", "profiles": ["low", "high"], "origin": "static"},
    ]
    assert sources.headers["Cache-Control"] == "no-store"
    assert client.get("/admin/labs/12/5", headers=admin).json == {
        "cameras": [{"id": "bench", "label": "Workbench"}]
    }
    assert client.get("/admin/labs/0/5", headers=admin).status_code == 400
    assert client.get("/admin/labs/12/2147483648", headers=admin).status_code == 400


def test_authentication_rejects_empty_or_wrong_keys_and_malformed_viewer_scope(service):
    _, client, admin, viewer, _ = service
    assert client.get("/admin/sources").status_code == 401
    assert client.get("/admin/sources", headers={"X-Camera-Key": "wrong"}).status_code == 401
    assert create_app(service[0], "").test_client().get("/admin/sources").status_code == 401

    invalid_viewers = (
        {"X-Camera-Session": "short"},
        {"X-Camera-Lab": "0"},
        {"X-Camera-Connection": "2147483648"},
        {"X-Camera-Expires": "not-a-time"},
        {"X-Camera-Expires": "1000"},
    )
    assert [client.get("/viewer/", headers={**viewer, **changed}).status_code
            for changed in invalid_viewers] == [403] * len(invalid_viewers)


def test_assignment_validates_ids_label_and_source_and_supports_delete(service):
    _, client, admin, _, _ = service
    assert client.put("/admin/labs/0/5/bench", json={"label": "Desk"}, headers=admin).status_code == 400
    assert client.put("/admin/labs/12/5/bad_name", json={"label": "Desk"}, headers=admin).status_code == 400
    for payload in (None, {}, {"label": 12}, {"label": "   "}, {"label": "x" * 81}):
        assert client.put("/admin/labs/12/5/scope", json=payload, headers=admin).status_code == 400
    assert client.put("/admin/labs/12/5/missing", json={"label": "Missing"}, headers=admin).status_code == 404
    assert client.put("/admin/labs/12/5/scope", json={"label": "  Scope  "}, headers=admin).status_code == 204
    assert client.delete("/admin/labs/12/5/scope", headers=admin).status_code == 204


def station_import_payload(camera="workbench", profiles=None):
    password = "a" * 48
    profiles = profiles or {"low": f"rtsp://gateway:{password}@192.168.10.32:8554/cam-{camera}-low"}
    return {
        "camera": camera,
        "stationAddress": "192.168.10.32",
        "profiles": profiles,
    }


def test_station_import_registers_on_demand_paths_without_assigning_or_returning_secrets(service):
    relay, client, admin, _, _ = service
    payload = station_import_payload("workbench", {
        "low": "rtsp://gateway:" + "a" * 48 + "@192.168.10.32:8554/cam-workbench-low",
        "high": "rtsp://gateway:" + "b" * 48 + "@192.168.10.32:8554/cam-workbench-high",
    })

    response = client.post("/admin/import", json=payload, headers=admin)

    assert response.status_code == 201
    assert response.json == {"camera": {"id": "workbench", "profiles": ["low", "high"]}}
    assert "a" * 48 not in response.get_data(as_text=True)
    assert relay.media.configured == {
        "cam-workbench-low": payload["profiles"]["low"],
        "cam-workbench-high": payload["profiles"]["high"],
    }
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]
    assert relay.media.profiles()["workbench"] == ["low", "high"]
    assert CameraRelay(relay.database, Media()).managed_sources() == [
        ("workbench", "high", payload["profiles"]["high"]),
        ("workbench", "low", payload["profiles"]["low"]),
    ]
    assert client.get("/admin/sources", headers=admin).json["sources"][-1]["origin"] == "station"


def test_lab_manager_saves_a_gateway_reachable_ip_camera_without_a_lab_assignment(service):
    relay, client, admin, _, _ = service
    password = "camera-secret"
    response = client.post("/admin/network", json={
        "camera": "pump-room",
        "profiles": {
            "low": f"rtsp://operator:{password}@192.168.20.44:554/live/sub",
            "high": f"rtsp://operator:{password}@192.168.20.44:554/live/main",
        },
    }, headers=admin)

    assert response.status_code == 201
    assert response.json == {"camera": {"id": "pump-room", "profiles": ["low", "high"]}}
    assert password not in response.get_data(as_text=True)
    assert relay.media.configured == {
        "cam-pump-room-low": f"rtsp://operator:{password}@192.168.20.44:554/live/sub",
        "cam-pump-room-high": f"rtsp://operator:{password}@192.168.20.44:554/live/main",
    }
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]
    assert relay.managed_sources("pump-room") == [
        ("pump-room", "high", f"rtsp://operator:{password}@192.168.20.44:554/live/main"),
        ("pump-room", "low", f"rtsp://operator:{password}@192.168.20.44:554/live/sub"),
    ]
    source = next(item for item in client.get("/admin/sources", headers=admin).json["sources"]
                  if item["id"] == "pump-room")
    assert source["origin"] == "gateway"


def test_source_editor_returns_gateway_urls_only_to_authenticated_no_store_requests(service):
    _, client, admin, _, _ = service
    low = "rtsp://operator:low-secret@192.168.20.44:554/live/sub"
    high = "rtsps://operator:high-secret@192.168.20.44:554/live/main"
    assert client.post("/admin/network", json={
        "camera": "pump-room",
        "profiles": {"low": low, "high": high},
    }, headers=admin).status_code == 201

    unauthorized = client.get("/admin/sources/pump-room")
    response = client.get("/admin/sources/pump-room", headers=admin)
    inventory = client.get("/admin/sources", headers=admin).json["sources"]
    listed_source = next(item for item in inventory if item["id"] == "pump-room")

    assert unauthorized.status_code == 401
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json == {"camera": "pump-room", "profiles": {"low": low, "high": high}}
    assert listed_source == {"id": "pump-room", "profiles": ["low", "high"], "origin": "gateway"}


def test_source_editor_refuses_station_static_and_missing_sources(service):
    _, client, admin, _, _ = service
    assert client.post("/admin/import", json=station_import_payload(), headers=admin).status_code == 201

    station = client.get("/admin/sources/workbench", headers=admin)
    static = client.get("/admin/sources/bench", headers=admin)
    missing = client.get("/admin/sources/no-camera", headers=admin)

    assert station.status_code == 409
    assert station.json["code"] == "CAMERA_SOURCE_NOT_GATEWAY_MANAGED"
    assert static.status_code == 409
    assert static.json["code"] == "CAMERA_SOURCE_NOT_GATEWAY_MANAGED"
    assert missing.status_code == 404


def test_gateway_source_edit_updates_only_submitted_profiles_and_never_returns_urls(service):
    relay, client, admin, _, _ = service
    original_low = "rtsp://operator:original-secret@192.168.20.44:554/live/sub"
    original_high = "rtsp://operator:original-secret@192.168.20.44:554/live/main"
    replacement_high = "rtsps://operator:new-secret@192.168.20.45:322/live/main"
    assert client.post("/admin/network", json={
        "camera": "pump-room",
        "profiles": {"low": original_low, "high": original_high},
    }, headers=admin).status_code == 201
    assert client.put("/admin/labs/12/5/pump-room", json={"label": "Pump room"}, headers=admin).status_code == 204

    response = client.patch("/admin/network/pump-room", json={
        "profiles": {"high": replacement_high},
    }, headers=admin)

    assert response.status_code == 200
    assert response.json == {"camera": {"id": "pump-room", "profiles": ["low", "high"]}}
    assert "secret" not in response.get_data(as_text=True)
    assert relay.media.configured == {
        "cam-pump-room-low": original_low,
        "cam-pump-room-high": replacement_high,
    }
    assert relay.managed_sources("pump-room") == [
        ("pump-room", "high", replacement_high),
        ("pump-room", "low", original_low),
    ]
    assert relay.assignments("12", "5") == [
        {"id": "pump-room", "label": "Pump room"}, {"id": "bench", "label": "Workbench"},
    ]
    source_listing = client.get("/admin/sources", headers=admin).json["sources"]
    pump_room_listing = next(item for item in source_listing if item["id"] == "pump-room")
    assert pump_room_listing == {"id": "pump-room", "profiles": ["low", "high"], "origin": "gateway"}
    assert "original-secret" not in str(source_listing)
    assert "new-secret" not in str(source_listing)


def test_gateway_source_edit_rejects_empty_updates_and_protected_sources(service):
    _, client, admin, _, _ = service
    assert client.post("/admin/network", json={
        "camera": "pump-room",
        "profiles": {"low": "rtsp://operator:secret@192.168.20.44:554/live/sub"},
    }, headers=admin).status_code == 201
    assert client.post("/admin/import", json=station_import_payload(), headers=admin).status_code == 201

    empty_update = client.patch("/admin/network/pump-room", json={"profiles": {}}, headers=admin)
    static_update = client.patch("/admin/network/bench", json={
        "profiles": {"low": "rtsp://operator:secret@192.168.20.44:554/live/sub"},
    }, headers=admin)
    station_update = client.patch("/admin/network/workbench", json={
        "profiles": {"low": "rtsp://operator:secret@192.168.20.44:554/live/sub"},
    }, headers=admin)

    assert empty_update.status_code == 400
    assert empty_update.json["code"] == "CAMERA_SOURCE_INVALID"
    assert static_update.status_code == 409
    assert static_update.json["code"] == "CAMERA_SOURCE_CONFLICT"
    assert station_update.status_code == 409
    assert station_update.json["code"] == "CAMERA_SOURCE_CONFLICT"


def test_gateway_source_delete_removes_paths_all_assignments_and_expires_live_peers(service):
    relay, client, admin, _, _ = service
    assert client.post("/admin/network", json={
        "camera": "pump-room",
        "profiles": {
            "low": "rtsp://operator:secret@192.168.20.44:554/live/sub",
            "high": "rtsp://operator:secret@192.168.20.44:554/live/main",
        },
    }, headers=admin).status_code == 201
    assert client.put("/admin/labs/12/5/pump-room", json={"label": "Pump room"}, headers=admin).status_code == 204
    assert client.put("/admin/labs/13/6/pump-room", json={"label": "Pump room"}, headers=admin).status_code == 204
    peer = Peer("a" * 64, "12", "5", "pump-room", 1100, "/pump-room/resource")
    relay.peers["active"] = peer

    response = client.delete("/admin/sources/pump-room", headers=admin)

    assert response.status_code == 200
    assert response.json == {"camera": "pump-room", "removedAssignments": 2}
    assert "secret" not in response.get_data(as_text=True)
    assert set(relay.media.deleted) == {"cam-pump-room-low", "cam-pump-room-high"}
    assert relay.media.configured == {}
    assert relay.managed_sources("pump-room") == []
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]
    assert relay.assignments("13", "6") == []
    assert peer.deadline == 0
    assert all(item["id"] != "pump-room" for item in client.get("/admin/sources", headers=admin).json["sources"])


def test_source_delete_refuses_station_and_static_sources(service):
    relay, client, admin, _, _ = service
    assert client.post("/admin/import", json=station_import_payload(), headers=admin).status_code == 201

    station_response = client.delete("/admin/sources/workbench", headers=admin)
    static_response = client.delete("/admin/sources/bench", headers=admin)

    assert station_response.status_code == 409
    assert station_response.json["code"] == "CAMERA_SOURCE_NOT_GATEWAY_MANAGED"
    assert static_response.status_code == 409
    assert static_response.json["code"] == "CAMERA_SOURCE_NOT_GATEWAY_MANAGED"
    assert relay.media.deleted == []
    assert relay.managed_source_origins() == {"workbench": "station"}
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]


def test_source_delete_rolls_back_paths_and_assignments_when_media_delete_fails(service):
    relay, client, admin, _, _ = service
    assert client.post("/admin/network", json={
        "camera": "pump-room",
        "profiles": {
            "low": "rtsp://operator:secret@192.168.20.44:554/live/sub",
            "high": "rtsp://operator:secret@192.168.20.44:554/live/main",
        },
    }, headers=admin).status_code == 201
    assert client.put("/admin/labs/12/5/pump-room", json={"label": "Pump room"}, headers=admin).status_code == 204
    relay.media.fail_delete_source = "cam-pump-room-low"

    response = client.delete("/admin/sources/pump-room", headers=admin)

    assert response.status_code == 503
    assert response.json == {"error": "Camera relay or source is unavailable."}
    assert relay.managed_sources("pump-room") == [
        ("pump-room", "high", "rtsp://operator:secret@192.168.20.44:554/live/main"),
        ("pump-room", "low", "rtsp://operator:secret@192.168.20.44:554/live/sub"),
    ]
    assert relay.media.configured == {
        "cam-pump-room-high": "rtsp://operator:secret@192.168.20.44:554/live/main",
        "cam-pump-room-low": "rtsp://operator:secret@192.168.20.44:554/live/sub",
    }
    assert relay.assignments("12", "5") == [
        {"id": "pump-room", "label": "Pump room"}, {"id": "bench", "label": "Workbench"},
    ]


def test_existing_source_database_migration_classifies_station_urls_as_protected(tmp_path):
    database = tmp_path / "legacy-cameras.db"
    station_source = "rtsp://gateway:" + "a" * 48 + "@192.168.10.32:8554/cam-workbench-low"
    with sqlite3.connect(database) as db:
        db.execute("""
            CREATE TABLE managed_sources (
                camera TEXT NOT NULL, profile TEXT NOT NULL, source TEXT NOT NULL,
                PRIMARY KEY (camera, profile)
            )
        """)
        db.executemany("INSERT INTO managed_sources VALUES (?, ?, ?)", [
            ("workbench", "low", station_source),
            ("pump-room", "low", "rtsp://operator:secret@192.168.20.44/live"),
        ])

    relay = CameraRelay(database, Media(names=()))

    assert relay.managed_source_origins() == {"pump-room": "gateway", "workbench": "station"}


def test_network_source_endpoint_rejects_assignment_fields(service):
    relay, client, admin, _, _ = service

    response = client.post("/admin/network", json={
        "camera": "pump-room",
        "lab": "12",
        "connection": "5",
        "label": "Pump room",
        "profiles": {"low": "rtsp://192.168.20.44/live"},
    }, headers=admin)

    assert response.status_code == 400
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]


@pytest.mark.parametrize("source", [
    "http://192.168.20.44/live",
    "rtsp://203.0.113.10/live",
    "rtsp://127.0.0.1/live",
    "rtsp://camera.local/live",
    "rtsp://192.168.20.44:70000/live",
    "rtsp://192.168.20.44/live#fragment",
])
def test_lab_manager_rejects_unsafe_or_invalid_direct_camera_urls(service, source):
    _, client, admin, _, _ = service

    response = client.post("/admin/network", json={
        "camera": "pump-room",
        "profiles": {"low": source},
    }, headers=admin)

    assert response.status_code == 400
    assert response.json["code"] == "CAMERA_SOURCE_INVALID"


def test_lab_manager_cannot_overwrite_a_configured_gateway_source(service):
    _, client, admin, _, _ = service

    response = client.post("/admin/network", json={
        "camera": "bench",
        "profiles": {"low": "rtsp://192.168.20.44/live"},
    }, headers=admin)

    assert response.status_code == 409
    assert response.json["code"] == "CAMERA_SOURCE_CONFLICT"


def test_station_import_is_idempotent_and_updates_only_relay_managed_paths_without_assignment(service):
    relay, client, admin, _, _ = service
    payload = station_import_payload()
    assert client.post("/admin/import", json=payload, headers=admin).status_code == 201
    response = client.post("/admin/import", json=payload, headers=admin)

    assert response.status_code == 201
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]
    assert len(relay.media.configured) == 1


def test_direct_gateway_source_cannot_reclassify_a_station_managed_camera(service):
    relay, client, admin, _, _ = service
    assert client.post("/admin/import", json=station_import_payload(), headers=admin).status_code == 201

    response = client.post("/admin/network", json={
        "camera": "workbench",
        "profiles": {"low": "rtsp://operator:secret@192.168.10.44:554/live"},
    }, headers=admin)

    assert response.status_code == 409
    assert response.json["code"] == "CAMERA_SOURCE_CONFLICT"
    assert relay.managed_source_origins() == {"workbench": "station"}
    assert relay.managed_sources("workbench") == [
        ("workbench", "low", station_import_payload()["profiles"]["low"]),
    ]


def test_station_import_validates_payload_and_protects_existing_static_paths(service):
    relay, client, admin, _, _ = service
    assert client.post("/admin/import", json=station_import_payload("bench"), headers=admin).status_code == 409
    assert client.post("/admin/import", json={"camera": "../../tmp"}, headers=admin).status_code == 400
    bad_source = station_import_payload(profiles={"low": "rtsp://user:pass@203.0.113.1:8554/cam-workbench-low"})
    assert client.post("/admin/import", json=bad_source, headers=admin).status_code == 400
    duplicate = station_import_payload(profiles={
        "low": "rtsp://gateway:" + "a" * 48 + "@192.168.10.32:8554/cam-workbench-low",
        "extra": "rtsp://gateway:" + "b" * 48 + "@192.168.10.32:8554/cam-workbench-extra",
    })
    assert client.post("/admin/import", json=duplicate, headers=admin).status_code == 400
    assert not relay.media.configured
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]


def test_station_import_saves_source_even_when_a_laboratory_is_at_assignment_capacity(service):
    relay, client, admin, _, _ = service
    assert client.delete("/admin/labs/12/5/bench", headers=admin).status_code == 204
    relay.media.names = tuple(f"static-{index}" for index in range(6))
    for index in range(6):
        assert client.put(f"/admin/labs/12/5/static-{index}", json={"label": f"Static {index}"}, headers=admin).status_code == 204

    response = client.post("/admin/import", json=station_import_payload(), headers=admin)

    assert response.status_code == 201
    assert relay.media.configured == {
        "cam-workbench-low": station_import_payload()["profiles"]["low"],
    }
    assert relay.assignments("12", "5") == [
        {"id": f"static-{index}", "label": f"Static {index}"} for index in range(6)
    ]


def test_station_import_removes_a_managed_profile_when_station_export_no_longer_has_it(service):
    relay, client, admin, _, _ = service
    high = "rtsp://gateway:" + "b" * 48 + "@192.168.10.32:8554/cam-workbench-high"
    payload = station_import_payload("workbench", {
        "low": "rtsp://gateway:" + "a" * 48 + "@192.168.10.32:8554/cam-workbench-low",
        "high": high,
    })
    assert client.post("/admin/import", json=payload, headers=admin).status_code == 201

    payload["profiles"] = {"low": payload["profiles"]["low"]}
    assert client.post("/admin/import", json=payload, headers=admin).status_code == 201

    assert relay.media.deleted == ["cam-workbench-high"]
    assert relay.managed_sources() == [("workbench", "low", payload["profiles"]["low"])]


def test_managed_sources_are_reapplied_to_mediamtx_after_relay_restart(service):
    relay, client, admin, _, _ = service
    payload = station_import_payload()
    assert client.post("/admin/import", json=payload, headers=admin).status_code == 201

    restarted_media = Media(names=())
    restarted = CameraRelay(relay.database, restarted_media)
    restarted.restore_managed_sources()

    assert restarted_media.configured == {
        "cam-workbench-low": payload["profiles"]["low"],
    }


def test_station_import_rolls_back_media_when_control_api_fails(service):
    relay, client, admin, _, _ = service
    relay.media.fail_source = True

    response = client.post("/admin/import", json=station_import_payload(), headers=admin)

    assert response.status_code == 503
    assert relay.assignments("12", "5") == [{"id": "bench", "label": "Workbench"}]
    assert client.get("/admin/sources", headers=admin).json["sources"] == [
        {"id": "bench", "profiles": ["low", "high"], "origin": "static"},
        {"id": "scope", "profiles": ["low", "high"], "origin": "static"},
    ]


def test_camera_assignment_limit_is_six_but_existing_camera_can_be_renamed(service):
    relay, client, admin, _, _ = service
    relay.media.names = tuple(f"cam-{index}" for index in range(7))
    assert client.delete("/admin/labs/12/5/bench", headers=admin).status_code == 204
    for index in range(6):
        response = client.put(f"/admin/labs/12/5/cam-{index}", json={"label": f"Camera {index}"}, headers=admin)
        assert response.status_code == 204
    assert client.put("/admin/labs/12/5/cam-0", json={"label": "Renamed"}, headers=admin).status_code == 204
    assert client.put("/admin/labs/12/5/cam-6", json={"label": "Seventh"}, headers=admin).status_code == 409


def test_viewer_can_list_empty_assignment_and_fetch_ice_configuration(service):
    relay, client, admin, viewer, _ = service
    assert client.delete("/admin/labs/12/5/bench", headers=admin).status_code == 204
    assert client.get("/viewer/", headers=viewer).json == {"connectionId": "5", "cameras": [], "maxProfile": "high"}
    assert client.get("/viewer/feeds/bench/low", headers=viewer).status_code == 404
    assert client.put("/admin/labs/12/5/bench", json={"label": "Workbench"}, headers=admin).status_code == 204
    assert client.get("/viewer/feeds/bench/low", headers=viewer).json == {
        "iceServers": [{"urls": "stun:cam-bench-low.example"}]
    }

    relay.media.ice_servers = lambda _path: (_ for _ in ()).throw(MediaError("offline"))
    assert client.get("/viewer/feeds/bench/low", headers=viewer).status_code == 503
    assert client.get("/viewer/feeds/bench/unknown", headers=viewer).status_code == 404


def test_offer_rejects_wrong_content_type_non_video_sdp_and_large_body(service):
    _, client, _, viewer, _ = service
    assert offer(client, viewer, content_type="application/json").status_code == 415
    assert offer(client, viewer, data=b"v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n").status_code == 400
    assert offer(client, viewer, data=b"m=video 9 RTP\r\nm=video 9 RTP\r\n").status_code == 400
    assert offer(client, viewer, data=b"v=0\r\nm=video 9 RTP\r\n" + b"a" * (49 * 1024)).status_code == 413


def test_hls_checks_assignment_before_forwarding_each_asset(service):
    relay, _, admin, viewer, _ = service
    client = create_app(relay, admin["X-Camera-Key"], transport="hls").test_client()
    calls = []

    def read(path, asset, parameters):
        calls.append((path, asset, parameters))
        return 200, "application/vnd.apple.mpegurl", b"#EXTM3U\n"

    relay.media.hls = read
    url = "/viewer/hls/bench/low/index.m3u8?_HLS_msn=12&_HLS_part=3&_HLS_skip=YES"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={**viewer, "X-Camera-Connection": "6"}).status_code == 404
    response = client.get(url, headers=viewer)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.data == b"#EXTM3U\n"
    assert calls == [("cam-bench-low", "index.m3u8", {"_HLS_msn": "12", "_HLS_part": "3", "_HLS_skip": "YES"})]


@pytest.mark.parametrize("suffix", ["index.html", "a.mp4?token=forged", "index.m3u8?_HLS_msn=1&_HLS_msn=2"])
def test_hls_rejects_unexpected_files_and_queries(service, suffix):
    relay, _, admin, viewer, _ = service
    client = create_app(relay, admin["X-Camera-Key"], transport="hls").test_client()
    assert client.get(f"/viewer/hls/bench/low/{suffix}", headers=viewer).status_code == 400


def test_turn_issues_relay_only_credentials_after_assignment_check(service):
    relay, _, admin, viewer, _ = service
    client = create_app(relay, admin["X-Camera-Key"], transport="turn", turn_host="turn.example.com",
                        turn_secret="temporary-shared-secret").test_client()
    url = "/viewer/feeds/bench/low"
    assert client.get(url, headers={**viewer, "X-Camera-Lab": "13"}).status_code == 404
    config = client.get(url, headers=viewer).json
    assert config is not None
    assert config["iceTransportPolicy"] == "relay"
    server, = config["iceServers"]
    assert server["urls"] == "turns:turn.example.com:443?transport=tcp"
    assert int(server["username"].split(":", 1)[0]) <= int(viewer["X-Camera-Expires"])
    expected = camera_relay.base64.b64encode(camera_relay.hmac.digest(
        b"temporary-shared-secret", server["username"].encode(), "sha1"))
    assert server["credential"] == expected.decode()


def test_media_failure_cleans_up_peer_and_returns_service_unavailable(service, caplog):
    relay, client, _, viewer, _ = service
    relay.media.offer = lambda *_args: (_ for _ in ()).throw(MediaError("offline"))

    response = offer(client, viewer)

    assert response.status_code == 503
    assert response.json == {"error": "Camera relay or source is unavailable."}
    assert relay.peers == {}
    assert "Camera media request failed: offline" in caplog.text


@pytest.mark.parametrize("peer_count,session_count", [(camera_relay.MAX_PEERS, 0), (0, camera_relay.MAX_PEERS_PER_SESSION)])
def test_offer_enforces_global_and_per_session_peer_limits(service, peer_count, session_count):
    relay, client, _, viewer, _ = service
    relay.peers = {
        str(index): Peer("b" * 64 if index >= session_count else viewer["X-Camera-Session"],
                         "12", "5", "bench", 1100)
        for index in range(peer_count + session_count)
    }

    assert offer(client, viewer).status_code == 429


def test_peer_renewal_and_close_require_live_reservation_binding(service):
    _, client, _, viewer, clock = service
    response = offer(client, viewer)
    peer_url = response.headers["Location"].replace("/guacamole/cameras/", "/viewer/")
    assert response.status_code == 201
    assert client.post(peer_url, headers={**viewer, "X-Camera-Lab": "13"}).status_code == 404
    clock[0] = 1024
    assert client.post(peer_url, headers=viewer).status_code == 404
    assert client.delete(peer_url, headers=viewer).status_code == 404


def test_offer_rechecks_assignment_after_the_initial_profile_check(service, monkeypatch):
    relay, _, _, viewer, _ = service
    original_assignments = relay.assignments
    calls = []

    def remove_between_checks(lab, connection):
        calls.append((lab, connection))
        return original_assignments(lab, connection) if len(calls) == 1 else []

    monkeypatch.setattr(relay, "assignments", remove_between_checks)
    with pytest.raises(HTTPException) as error:
        relay.open(viewer["X-Camera-Session"], "12", "5", 1050, "bench", "low", b"offer")

    assert error.value.code == 404
    assert calls == [("12", "5"), ("12", "5")]
    assert relay.peers == {}


def test_offer_rejects_reservation_that_expires_before_peer_creation(service):
    relay, _, _, viewer, clock = service
    with pytest.raises(HTTPException) as error:
        relay.open(viewer["X-Camera-Session"], "12", "5", clock[0], "bench", "low", b"offer")

    assert error.value.code == 403
    assert relay.peers == {}


def test_offer_reaps_media_if_reservation_expires_during_negotiation(service):
    relay, _, _, viewer, clock = service
    closed = []
    relay.media.offer = lambda *_args: (clock.__setitem__(0, 1024) or b"answer", "/peer/resource")
    relay.media.close = closed.append

    with pytest.raises(HTTPException) as error:
        relay.open(viewer["X-Camera-Session"], "12", "5", 1050, "bench", "low", b"offer")

    assert error.value.code == 403
    relay.reap()
    assert closed == ["/peer/resource"]


def test_reaper_keeps_peer_when_media_close_fails(service):
    relay, client, _, viewer, clock = service
    response = offer(client, viewer)
    peer_url = response.headers["Location"].replace("/guacamole/cameras/", "/viewer/")
    peer_id = peer_url.rsplit("/", 1)[1]
    relay.media.close = lambda _resource: (_ for _ in ()).throw(MediaError("offline"))
    clock[0] = 1024

    with pytest.raises(MediaError):
        relay.reap()

    assert peer_id in relay.peers
