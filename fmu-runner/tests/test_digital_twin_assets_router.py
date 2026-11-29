import io
import hashlib
import json
import struct
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

import digital_twin_assets_router as assets_router
from digital_twin_assets_router import create_digital_twin_assets_router


_ADMIN_TOKEN = "test-admin-token"
_FMU_ACCESS_KEY = "SmartWarehouseCell.fmu"


def _glb(document: dict | None = None) -> bytes:
    json_chunk = json.dumps(
        document or {"asset": {"version": "2.0"}}, separators=(",", ":")
    ).encode()
    json_chunk += b" " * (-len(json_chunk) % 4)
    total_length = 12 + 8 + len(json_chunk)
    return struct.pack("<4sII", b"glTF", 2, total_length) + struct.pack(
        "<II", len(json_chunk), 0x4E4F534A
    ) + json_chunk


def _webapp_archive(entries: dict[str, bytes] | None = None) -> bytes:
    payloads = entries or {
        "index.html": b'<!doctype html><html><script type="module" src="./app.js"></script></html>',
        "app.js": b"window.ready = true;",
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in payloads.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def _fmu_with_ref_assets(related_files: list[tuple[str, str]], entries: dict[str, bytes]) -> bytes:
    manifest_items = "".join(
        f'<Related type="{media_type}" source="{source}" role="other" />'
        for media_type, source in related_files
    )
    manifest = (
        '<fmiReferences xmlns:fmi-ls="http://fmi-standard.org/fmi-ls-manifest" '
        'fmi-ls:fmi-ls-name="org.fmi-standard.fmi-ls-ref" '
        'fmi-ls:fmi-ls-version="1.0.0-beta.1">'
        f"{manifest_items}</fmiReferences>"
    ).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "extra/org.fmi-standard.fmi-ls-ref/fmi-ls-manifest.xml",
            manifest,
        )
        for name, payload in entries.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def _client(
    tmp_path: Path,
    *,
    fmu_backend_mode: str = "station",
    fmu_data_root: Path | None = None,
    resolve_local_fmu_path=None,
    station_base_url: str = "",
    station_internal_token: str = "",
) -> TestClient:
    app = FastAPI()
    app.include_router(
        create_digital_twin_assets_router(
            asset_root=tmp_path / "scenes",
            lab_manager_token=_ADMIN_TOKEN,
            fmu_backend_mode=fmu_backend_mode,
            fmu_data_root=fmu_data_root or tmp_path / "fmu-data",
            resolve_local_fmu_path=resolve_local_fmu_path,
            station_base_url=station_base_url,
            station_internal_token=station_internal_token,
        )
    )
    return TestClient(app)


def test_glb_validation_accepts_numeric_translation_and_rotation_inputs_alongside_outputs():
    report = assets_router._validate_glb_bindings(
        {
            "nodes": [{
                "name": "Gate",
                "extras": {"fmiBindings": [
                    {"variable": "gatePosition", "target": "position.x", "scale": 2, "offset": 1},
                    {"variable": "loadAngle", "target": "rotation.x"},
                    {"variable": "loadPosition", "target": "rotation.x"},
                    {"variable": "gateOpen", "target": "visible"},
                ]},
            }],
        },
        {"modelVariables": [
            {"name": "gatePosition", "causality": "input", "type": "Real"},
            {"name": "loadAngle", "causality": "input", "type": "Real"},
            {"name": "loadPosition", "causality": "output", "type": "Real"},
            {"name": "gateOpen", "causality": "output", "type": "Boolean"},
        ]},
    )

    assert report == {
        "assetType": "glb",
        "status": "passed",
        "bindingCount": 4,
        "validBindingCount": 4,
        "issueCount": 0,
        "issues": [],
        "message": "Scene bindings match this FMU's declared inputs and outputs.",
    }


def test_glb_validation_warns_when_input_binding_cannot_be_dragged():
    report = assets_router._validate_glb_bindings(
        {
            "nodes": [{
                "name": "Gate",
                "extras": {"fmiBindings": [
                    {"variable": "gateOpen", "target": "position.x"},
                    {"variable": "gatePosition", "target": "material.color"},
                    {"variable": "fixedGatePosition", "target": "position.z", "scale": 0},
                ]},
            }],
        },
        {"modelVariables": [
            {"name": "gateOpen", "causality": "input", "type": "Boolean"},
            {"name": "gatePosition", "causality": "input", "type": "Real"},
            {"name": "fixedGatePosition", "causality": "input", "type": "Real"},
        ]},
    )

    assert report["status"] == "warning"
    assert report["validBindingCount"] == 0
    assert [issue["code"] for issue in report["issues"]] == [
        "non_numeric_input",
        "unsupported_input_target",
        "non_invertible_input_binding",
    ]


def test_glb_validation_allows_input_binding_to_share_its_output_scene_target():
    report = assets_router._validate_glb_bindings(
        {
            "nodes": [{
                "name": "Gate",
                "extras": {"fmiBindings": [
                    {"variable": "gatePosition", "target": "position.x"},
                    {"variable": "actualPosition", "target": "position.x"},
                ]},
            }],
        },
        {"modelVariables": [
            {"name": "gatePosition", "causality": "input", "type": "Real"},
            {"name": "actualPosition", "causality": "output", "type": "Real"},
        ]},
    )

    assert report["status"] == "passed"
    assert report["validBindingCount"] == 2
    assert report["issues"] == []


def test_upload_requires_admin_authentication(tmp_path):
    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=_glb(),
        headers={"Content-Type": "model/gltf-binary"},
    )

    assert response.status_code == 401
    assert not (tmp_path / "scenes" / "42").exists()


def test_upload_valid_glb_is_stored_by_content_hash(tmp_path):
    content = _glb()
    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "model/gltf-binary",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )
    digest = hashlib.sha256(content).hexdigest()

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "path": f"/digital-twin-scenes/42/{digest}.glb",
        "contentType": "model/gltf-binary",
        "sha256": digest,
        "size": len(content),
        "validation": {
            "assetType": "glb",
            "status": "not_checked",
            "bindingCount": 0,
            "validBindingCount": 0,
            "issueCount": 0,
            "issues": [],
            "message": "FMU variable metadata was unavailable, so scene bindings could not be checked.",
        },
    }
    assert (tmp_path / "scenes" / "42" / f"{digest}.glb").read_bytes() == content


def test_upload_valid_threejs_app_is_unpacked_by_archive_hash(tmp_path):
    content = _webapp_archive()
    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )
    digest = hashlib.sha256(content).hexdigest()
    app_root = tmp_path / "scenes" / "42" / digest

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "path": f"/digital-twin-apps/42/{digest}/index.html",
        "contentType": "text/html",
        "sha256": digest,
        "size": len(content),
        "files": 2,
        "validation": {
            "assetType": "threejs-app",
            "status": "passed",
            "message": "The application bundle structure is valid. Marketplace will confirm app startup when the viewer opens it.",
        },
    }
    assert (app_root / "index.html").read_bytes().startswith(b"<!doctype html>")
    assert (app_root / "app.js").read_bytes() == b"window.ready = true;"


def test_threejs_app_upload_accepts_provider_defined_static_asset_extensions(tmp_path):
    content = _webapp_archive({
        "index.html": b"<!doctype html><html><script type=module src='./app.js'></script></html>",
        "app.js": b"window.ready = true;",
        "textures/warehouse.ktx2": b"texture-bytes",
        "shaders/warehouse.glsl": b"void main() {}",
    })

    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )
    digest = hashlib.sha256(content).hexdigest()
    app_root = tmp_path / "scenes" / "42" / digest

    assert response.status_code == 200
    assert response.json()["files"] == 4
    assert (app_root / "textures" / "warehouse.ktx2").read_bytes() == b"texture-bytes"
    assert (app_root / "shaders" / "warehouse.glsl").read_bytes() == b"void main() {}"


def test_threejs_app_upload_rejects_native_executable_assets(tmp_path):
    content = _webapp_archive({
        "index.html": b"<!doctype html><html></html>",
        "assets/tool.exe": b"executable-bytes",
    })

    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )

    assert response.status_code == 400
    assert "must not contain executable files" in response.json()["detail"]


def test_threejs_app_root_is_traversable_by_read_only_openresty(tmp_path, monkeypatch):
    chmod_calls = []
    original_chmod = assets_router.os.chmod

    def record_chmod(path, mode, *args, **kwargs):
        chmod_calls.append((Path(path), mode))
        return original_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(assets_router.os, "chmod", record_chmod)
    content = _webapp_archive()
    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )
    digest = hashlib.sha256(content).hexdigest()
    app_root = tmp_path / "scenes" / "42" / digest

    assert response.status_code == 200
    assert (app_root, 0o755) in chmod_calls


def test_reimport_makes_existing_threejs_app_directories_traversable(tmp_path, monkeypatch):
    content = _webapp_archive({
        "index.html": b"<!doctype html><html></html>",
        "assets/app.js": b"window.ready = true;",
    })
    digest = hashlib.sha256(content).hexdigest()
    app_root = tmp_path / "scenes" / "42" / digest
    nested_directory = app_root / "assets"
    nested_directory.mkdir(parents=True)
    (app_root / "index.html").write_bytes(b"<!doctype html><html></html>")
    (nested_directory / "app.js").write_bytes(b"window.ready = true;")

    chmod_calls = []
    original_chmod = assets_router.os.chmod

    def record_chmod(path, mode, *args, **kwargs):
        chmod_calls.append((Path(path), mode))
        return original_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(assets_router.os, "chmod", record_chmod)
    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )

    assert response.status_code == 200
    assert (app_root, 0o755) in chmod_calls
    assert (nested_directory, 0o755) in chmod_calls


def test_threejs_app_upload_rejects_zip_path_traversal(tmp_path):
    content = _webapp_archive({
        "index.html": b"<!doctype html><html></html>",
        "../escape.js": b"window.escaped = true;",
    })
    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )

    assert response.status_code == 400
    assert "unsafe path" in response.json()["detail"]
    assert not (tmp_path / "scenes" / "42").exists()


def test_threejs_app_upload_rejects_single_asset_over_marketplace_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(assets_router, "_MAX_WEBAPP_ASSET_BYTES", 1024)
    content = _webapp_archive({
        "index.html": b"<!doctype html><html></html>",
        "app.js": b"x" * 1025,
    })

    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )

    assert response.status_code == 413
    assert "asset exceeds 50 MiB" in response.json()["detail"]
    assert not (tmp_path / "scenes" / "42").exists()


def test_threejs_app_upload_rejects_paths_deeper_than_marketplace_supports(tmp_path):
    content = _webapp_archive({
        "index.html": b"<!doctype html><html></html>",
        "a/b/c/d/e/f/g/h/i.js": b"window.ready = true;",
    })

    response = _client(tmp_path).put(
        "/admin/digital-twin-assets/42",
        content=content,
        headers={
            "Content-Type": "application/zip",
            "X-Digital-Twin-Admin-Token": _ADMIN_TOKEN,
        },
    )

    assert response.status_code == 400
    assert "path is too deep" in response.json()["detail"]
    assert not (tmp_path / "scenes" / "42").exists()


def test_import_from_local_gateway_uses_companion_glb_and_auth(tmp_path):
    data_root = tmp_path / "fmu-data"
    fmu_path = data_root / "SmartWarehouseCell.fmu"
    scene_path = fmu_path.with_suffix(".glb")
    fmu_path.parent.mkdir(parents=True)
    fmu_path.write_bytes(b"FMU placeholder")
    content = _glb()
    scene_path.write_bytes(content)
    resolved_access_keys = []

    def resolve_local_fmu_path(access_key: str) -> Path:
        resolved_access_keys.append(access_key)
        return data_root / access_key

    response = _client(
        tmp_path,
        fmu_backend_mode="local",
        fmu_data_root=data_root,
        resolve_local_fmu_path=resolve_local_fmu_path,
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "glb"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    assert response.status_code == 200
    assert response.json()["source"] == "gateway"
    assert response.json()["accessKey"] == _FMU_ACCESS_KEY
    assert response.json()["sha256"] == hashlib.sha256(content).hexdigest()
    assert resolved_access_keys == [_FMU_ACCESS_KEY]


def test_import_from_local_gateway_uses_companion_threejs_app(tmp_path):
    data_root = tmp_path / "fmu-data"
    fmu_path = data_root / "SmartWarehouseCell.fmu"
    app_path = data_root / "SmartWarehouseCell.webapp.zip"
    fmu_path.parent.mkdir(parents=True)
    fmu_path.write_bytes(b"FMU placeholder")
    content = _webapp_archive()
    app_path.write_bytes(content)

    response = _client(
        tmp_path,
        fmu_backend_mode="local",
        fmu_data_root=data_root,
        resolve_local_fmu_path=lambda access_key: data_root / access_key,
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": "SmartWarehouseCell.fmu", "assetType": "threejs-app"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    digest = hashlib.sha256(content).hexdigest()
    assert response.status_code == 200
    assert response.json()["path"] == f"/digital-twin-apps/42/{digest}/index.html"
    assert response.json()["source"] == "gateway"
    assert (tmp_path / "scenes" / "42" / digest / "index.html").is_file()


def test_import_auto_prefers_ref_webapp_to_ref_glb_and_legacy_companions(tmp_path):
    data_root = tmp_path / "fmu-data"
    fmu_path = data_root / "SmartWarehouseCell.fmu"
    fmu_path.parent.mkdir(parents=True)
    fmu_path.write_bytes(_fmu_with_ref_assets(
        [
            ("model/gltf-binary", "../../visualizations/cell.glb"),
            ("application/zip", "../../visualizations/cell.webapp.zip"),
        ],
        {
            "visualizations/cell.glb": _glb(),
            "visualizations/cell.webapp.zip": _webapp_archive(),
        },
    ))
    fmu_path.with_suffix(".glb").write_bytes(_glb({"asset": {"version": "2.0"}, "scene": "legacy"}))
    fmu_path.with_suffix(".webapp.zip").write_bytes(_webapp_archive({
        "index.html": b"<!doctype html><html>legacy</html>",
    }))
    ref_app = zipfile.ZipFile(fmu_path).read("visualizations/cell.webapp.zip")

    response = _client(
        tmp_path,
        fmu_backend_mode="local",
        fmu_data_root=data_root,
        resolve_local_fmu_path=lambda access_key: data_root / access_key,
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "auto"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    digest = hashlib.sha256(ref_app).hexdigest()
    assert response.status_code == 200
    assert response.json()["assetType"] == "threejs-app"
    assert response.json()["assetSource"] == "fmi-ls-ref"
    assert response.json()["sha256"] == digest
    assert (tmp_path / "scenes" / "42" / digest / "index.html").read_bytes().startswith(b"<!doctype html>")


def test_import_auto_prefers_legacy_webapp_to_ref_glb(tmp_path):
    data_root = tmp_path / "fmu-data"
    fmu_path = data_root / "SmartWarehouseCell.fmu"
    fmu_path.parent.mkdir(parents=True)
    fmu_path.write_bytes(_fmu_with_ref_assets(
        [("model/gltf-binary", "../../visualizations/cell.glb")],
        {"visualizations/cell.glb": _glb()},
    ))
    sibling_app = _webapp_archive()
    fmu_path.with_suffix(".webapp.zip").write_bytes(sibling_app)

    response = _client(
        tmp_path,
        fmu_backend_mode="local",
        fmu_data_root=data_root,
        resolve_local_fmu_path=lambda access_key: data_root / access_key,
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "auto"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    assert response.status_code == 200
    assert response.json()["assetType"] == "threejs-app"
    assert response.json()["assetSource"] == "legacy-sibling"
    assert response.json()["sha256"] == hashlib.sha256(sibling_app).hexdigest()


def test_import_auto_uses_legacy_sibling_when_ref_is_absent(tmp_path):
    data_root = tmp_path / "fmu-data"
    fmu_path = data_root / "SmartWarehouseCell.fmu"
    fmu_path.parent.mkdir(parents=True)
    fmu_path.write_bytes(_fmu_with_ref_assets(
        [("application/zip", "https://example.test/remote.webapp.zip")],
        {},
    ))
    content = _webapp_archive()
    fmu_path.with_suffix(".webapp.zip").write_bytes(content)

    response = _client(
        tmp_path,
        fmu_backend_mode="local",
        fmu_data_root=data_root,
        resolve_local_fmu_path=lambda access_key: data_root / access_key,
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "auto"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    assert response.status_code == 200
    assert response.json()["assetType"] == "threejs-app"
    assert response.json()["assetSource"] == "legacy-sibling"
    assert response.json()["sha256"] == hashlib.sha256(content).hexdigest()


def test_import_from_station_fetches_authenticated_companion_glb(tmp_path, monkeypatch):
    content = _glb()
    station_requests = []

    class FakeResponse:
        status_code = 200
        headers = {
            "content-type": "model/gltf-binary",
            "content-length": str(len(content)),
        }

        async def aiter_bytes(self):
            yield content[:8]
            yield content[8:]

    class FakeStream:
        async def __aenter__(self):
            return FakeResponse()

        async def __aexit__(self, *_):
            return False

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            station_requests.append({"clientOptions": kwargs})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def stream(self, method, url, *, params, headers):
            station_requests.append({"method": method, "url": url, "params": params, "headers": headers})
            return FakeStream()

    monkeypatch.setattr(assets_router.httpx, "AsyncClient", FakeAsyncClient)
    response = _client(
        tmp_path,
        fmu_backend_mode="station",
        station_base_url="http://lab-station:8080/api/",
        station_internal_token="station-secret",
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "glb"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    assert response.status_code == 200
    assert response.json()["source"] == "station"
    assert response.json()["sha256"] == hashlib.sha256(content).hexdigest()
    assert station_requests[1] == {
        "method": "GET",
        "url": "http://lab-station:8080/api/internal/fmu/companion-asset",
        "params": {"assetType": "glb"},
        "headers": {
            "X-Internal-Session-Token": "station-secret",
            "X-FMU-Access-Key": _FMU_ACCESS_KEY,
        },
    }


@pytest.fixture
def station_import(tmp_path, monkeypatch):
    http_client = httpx.AsyncClient

    def request_companion(respond, asset_type):
        monkeypatch.setattr(assets_router.httpx, "AsyncClient", lambda **kwargs: http_client(
            transport=httpx.MockTransport(respond), **kwargs,
        ))
        return _client(tmp_path, station_base_url="http://station.example.test",
                       station_internal_token="test-station-token").post(
            "/admin/digital-twin-assets/42/from-fmu",
            json={"accessKey": _FMU_ACCESS_KEY, "assetType": asset_type},
            headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
        )

    return request_companion


@pytest.mark.parametrize(
    ("content_type", "length", "status", "detail"),
    [
        ("text/html", None, 502, "invalid digital twin asset type"),
        ("model/gltf-binary", "unknown", 502, "invalid digital twin asset response"),
        ("model/gltf-binary", "129", 413, "exceeds the size limit"),
        ("model/gltf-binary", None, 413, "exceeds the size limit"),
    ],
)
def test_station_companion_import_rejects_bad_stream_without_publishing(
    tmp_path, monkeypatch, station_import, content_type, length, status, detail,
):
    class Chunks(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"a" * 70
            yield b"b" * 70

    def respond(_request):
        headers = {"content-type": content_type}
        if length is not None:
            headers["content-length"] = length
        return httpx.Response(200, headers=headers, stream=Chunks())

    monkeypatch.setattr(assets_router, "_MAX_SCENE_BYTES", 128)
    response = station_import(respond, "glb")

    assert response.status_code == status
    assert detail in response.json()["detail"]
    assert not (tmp_path / "scenes").exists()


@pytest.mark.parametrize(("upstream", "status"), [
    (httpx.Response(404), 404),
    (httpx.ReadTimeout("no data"), 504),
    (httpx.ConnectError("no station"), 502),
])
def test_station_companion_import_distinguishes_missing_asset_and_unreachable_station(
    tmp_path, station_import, upstream, status,
):
    def respond(_request):
        if isinstance(upstream, Exception):
            raise upstream
        return upstream

    response = station_import(respond, "auto")

    assert response.status_code == status
    assert not (tmp_path / "scenes").exists()


def test_local_preview_validates_identity_and_publishes_both_companion_formats(tmp_path):
    models = tmp_path / "fmu-data"
    models.mkdir()
    fmu = models / _FMU_ACCESS_KEY
    fmu.write_bytes(b"local preview model")
    glb = _glb()
    webapp = _webapp_archive()
    fmu.with_suffix(".glb").write_bytes(glb)
    fmu.with_suffix(".webapp.zip").write_bytes(webapp)
    root = tmp_path / "scenes"
    args = {
        "root": root, "access_key": _FMU_ACCESS_KEY, "fmu_data_root": models,
        "resolve_local_fmu_path": lambda access_key: models / access_key,
    }
    with pytest.raises(ValueError, match="does not match its FMU"):
        assets_router.store_local_preview_assets(lab_id="local_demo_" + "0" * 24, **args)
    assert not root.exists()

    lab_id = "local_demo_" + hashlib.sha256(_FMU_ACCESS_KEY.encode()).hexdigest()[:24]
    assets = assets_router.store_local_preview_assets(lab_id=lab_id, **args)
    glb_digest = hashlib.sha256(glb).hexdigest()
    app_digest = hashlib.sha256(webapp).hexdigest()
    assert assets == [
        {"path": f"/digital-twin-apps/{lab_id}/{app_digest}/index.html",
         "contentType": "text/html", "renderer": "threejs-app"},
        {"path": f"/digital-twin-scenes/{lab_id}/{glb_digest}.glb",
         "contentType": "model/gltf-binary", "renderer": "glb"},
    ]
    assert (root / lab_id / f"{glb_digest}.glb").read_bytes() == glb
    assert (root / lab_id / app_digest / "index.html").is_file()


def test_local_preview_handles_missing_model_and_refuses_resolved_model_outside_data_root(tmp_path):
    models = tmp_path / "fmu-data"
    models.mkdir()
    outside_model = tmp_path / _FMU_ACCESS_KEY
    outside_model.write_bytes(b"not in the data root")
    outside_model.with_suffix(".glb").write_bytes(_glb())
    root = tmp_path / "scenes"
    args = {
        "root": root,
        "lab_id": "local_demo_" + hashlib.sha256(_FMU_ACCESS_KEY.encode()).hexdigest()[:24],
        "access_key": _FMU_ACCESS_KEY,
        "fmu_data_root": models,
    }

    assert assets_router.store_local_preview_assets(
        resolve_local_fmu_path=lambda key: models / key, **args,
    ) == []
    with pytest.raises(ValueError, match="Invalid local preview companion asset path"):
        assets_router.store_local_preview_assets(
            resolve_local_fmu_path=lambda _key: outside_model, **args,
        )
    assert not root.exists()


def test_local_preview_does_not_publish_an_asset_above_the_size_limit(tmp_path, monkeypatch):
    fmu = tmp_path / _FMU_ACCESS_KEY
    fmu.touch()
    fmu.with_suffix(".glb").write_bytes(_glb())
    monkeypatch.setattr(assets_router, "_MAX_SCENE_BYTES", 4)
    root = tmp_path / "scenes"

    with pytest.raises(HTTPException) as error:
        assets_router.store_local_preview_assets(
            root=root,
            lab_id="local_demo_" + hashlib.sha256(_FMU_ACCESS_KEY.encode()).hexdigest()[:24],
            access_key=_FMU_ACCESS_KEY,
            fmu_data_root=tmp_path,
            resolve_local_fmu_path=lambda _key: fmu,
        )

    assert error.value.status_code == 413
    assert not root.exists()


def test_import_from_station_fetches_authenticated_threejs_app(tmp_path, monkeypatch):
    content = _webapp_archive()
    station_requests = []

    class FakeResponse:
        status_code = 200
        headers = {
            "content-type": "application/zip",
            "content-length": str(len(content)),
        }

        async def aiter_bytes(self):
            yield content[:8]
            yield content[8:]

    class FakeStream:
        async def __aenter__(self):
            return FakeResponse()

        async def __aexit__(self, *_):
            return False

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            station_requests.append({"clientOptions": kwargs})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def stream(self, method, url, *, params, headers):
            station_requests.append({"method": method, "url": url, "params": params, "headers": headers})
            return FakeStream()

    monkeypatch.setattr(assets_router.httpx, "AsyncClient", FakeAsyncClient)
    response = _client(
        tmp_path,
        fmu_backend_mode="station",
        station_base_url="http://lab-station:8080/api/",
        station_internal_token="station-secret",
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": "SmartWarehouseCell.fmu", "assetType": "threejs-app"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    digest = hashlib.sha256(content).hexdigest()
    assert response.status_code == 200
    assert response.json()["path"] == f"/digital-twin-apps/42/{digest}/index.html"
    assert station_requests[1] == {
        "method": "GET",
        "url": "http://lab-station:8080/api/internal/fmu/companion-asset",
        "params": {"assetType": "threejs-app"},
        "headers": {
            "X-Internal-Session-Token": "station-secret",
            "X-FMU-Access-Key": "SmartWarehouseCell.fmu",
        },
    }


def test_import_from_station_auto_uses_the_type_selected_by_ref_discovery(tmp_path, monkeypatch):
    content = _webapp_archive()
    station_requests = []

    class FakeResponse:
        status_code = 200
        headers = {
            "content-type": "application/zip",
            "content-length": str(len(content)),
            "x-digital-twin-asset-type": "threejs-app",
            "x-digital-twin-asset-source": "fmi-ls-ref",
        }

        async def aiter_bytes(self):
            yield content

    class FakeStream:
        async def __aenter__(self):
            return FakeResponse()

        async def __aexit__(self, *_):
            return False

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            station_requests.append({"clientOptions": kwargs})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def stream(self, method, url, *, params, headers):
            station_requests.append({"method": method, "url": url, "params": params, "headers": headers})
            return FakeStream()

    monkeypatch.setattr(assets_router.httpx, "AsyncClient", FakeAsyncClient)
    response = _client(
        tmp_path,
        fmu_backend_mode="station",
        station_base_url="http://lab-station:8080/api/",
        station_internal_token="station-secret",
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "auto"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    assert response.status_code == 200
    assert response.json()["assetType"] == "threejs-app"
    assert response.json()["source"] == "station"
    assert response.json()["assetSource"] == "fmi-ls-ref"
    assert station_requests[1]["params"] == {"assetType": "auto"}


def test_import_from_station_auto_falls_back_for_executor_without_auto_support(tmp_path, monkeypatch):
    content = _webapp_archive()
    station_requests = []

    class FakeResponse:
        def __init__(self, status_code, body=b"", headers=None):
            self.status_code = status_code
            self.body = body
            self.headers = headers or {}

        async def aread(self):
            return self.body

        async def aiter_bytes(self):
            yield self.body

    class FakeStream:
        def __init__(self, response):
            self.response = response

        async def __aenter__(self):
            return self.response

        async def __aexit__(self, *_):
            return False

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            station_requests.append({"clientOptions": kwargs})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def stream(self, method, url, *, params, headers):
            station_requests.append({"method": method, "url": url, "params": params, "headers": headers})
            if params["assetType"] == "auto":
                response = FakeResponse(400, b'{"detail":"INVALID_COMPANION_ASSET_TYPE"}')
            else:
                response = FakeResponse(
                    200,
                    content,
                    {"content-type": "application/zip", "content-length": str(len(content))},
                )
            return FakeStream(response)

    monkeypatch.setattr(assets_router.httpx, "AsyncClient", FakeAsyncClient)
    response = _client(
        tmp_path,
        fmu_backend_mode="station",
        station_base_url="http://lab-station:8080/api/",
        station_internal_token="station-secret",
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "auto"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    assert response.status_code == 200
    assert response.json()["assetType"] == "threejs-app"
    assert response.json()["assetSource"] == "legacy-sibling"
    assert [request["params"]["assetType"] for request in station_requests[1:]] == ["auto", "threejs-app"]


def test_import_rejects_external_glb_resources(tmp_path):
    external_scene = _glb(
        {
            "asset": {"version": "2.0"},
            "buffers": [{"uri": "https://example.test/scene.bin"}],
        }
    )
    data_root = tmp_path / "fmu-data"
    fmu_path = data_root / _FMU_ACCESS_KEY
    fmu_path.parent.mkdir(parents=True)
    fmu_path.write_bytes(b"FMU placeholder")
    fmu_path.with_suffix(".glb").write_bytes(external_scene)

    response = _client(
        tmp_path,
        fmu_backend_mode="local",
        fmu_data_root=data_root,
        resolve_local_fmu_path=lambda access_key: data_root / access_key,
    ).post(
        "/admin/digital-twin-assets/42/from-fmu",
        json={"accessKey": _FMU_ACCESS_KEY, "assetType": "glb"},
        headers={"X-Digital-Twin-Admin-Token": _ADMIN_TOKEN},
    )

    assert response.status_code == 400
    assert "external resources" in response.json()["detail"]
