import base64

import httpx
import pytest

import fmu_aas_generator as aas


def encoded(identifier):
    return base64.urlsafe_b64encode(identifier.encode()).decode().rstrip("=")


def file(name, path, content_type):
    return {"modelType": "File", "idShort": name, "value": path, "contentType": content_type}


@pytest.fixture
def basyx(monkeypatch):
    replies = {}
    requests = []
    client = httpx.AsyncClient

    def respond(request):
        requests.append(request.url.path)
        response = replies[request.url.path]
        if isinstance(response, Exception):
            raise response
        if isinstance(response, httpx.Response):
            return response
        status, body = response
        return httpx.Response(status, json=body)

    def build_client(**kwargs):
        return client(transport=httpx.MockTransport(respond), **kwargs)

    monkeypatch.setattr(aas, "BASYX_AAS_URL", "http://basyx.example.test")
    monkeypatch.setattr(aas, "_aas_request_headers", dict)
    monkeypatch.setattr(aas.httpx, "AsyncClient", build_client)
    return replies, requests


@pytest.mark.asyncio
async def test_handover_reads_nested_assets_for_the_linked_lab_only(basyx):
    replies, requests = basyx
    lab = "42"
    shell_id = f"urn:decentralabs:lab:{lab}"
    handover = aas._submodel_id_for_handover(lab)
    shell_path, handover_path = f"/shells/{encoded(shell_id)}", f"/submodels/{encoded(handover)}"
    digest = "a" * 64
    glb = f"/digital-twin-scenes/{lab}/{digest}.glb"
    webapp = f"/digital-twin-apps/{lab}/{digest}/index.html"
    replies[shell_path] = (200, {"id": shell_id, "submodels": [{"keys": [{"value": handover}]}]})
    replies[handover_path] = (200, {"id": handover, "submodelElements": [
        file("Scene", glb, "model/gltf-binary"),
        file("OtherLab", glb.replace("/42/", "/43/"), "model/gltf-binary"),
        file("Remote", f"https://basyx.example.test{webapp}", "text/html"),
        file("WrongType", webapp, "application/octet-stream"),
        {"modelType": "SubmodelElementCollection", "value": [
            None,
            file("App", webapp, "Text/HTML; charset=utf-8"),
            file("MissingPath", None, "text/html"),
        ]},
    ]})

    assert await aas.get_handover_visual_assets(lab) == [
        {"submodelId": handover, "elementIdShort": "Scene", "url": glb,
         "contentType": "model/gltf-binary", "renderer": "glb"},
        {"submodelId": handover, "elementIdShort": "App", "url": webapp,
         "contentType": "text/html", "renderer": "threejs-app"},
    ]
    assert requests == [shell_path, handover_path]


@pytest.mark.asyncio
async def test_handover_does_not_fetch_unlinked_submodel_and_distinguishes_unavailable_shell(basyx):
    replies, requests = basyx
    shell_id = "urn:decentralabs:lab:42"
    shell_path = f"/shells/{encoded(shell_id)}"
    replies[shell_path] = (200, {"id": shell_id, "submodelIds": ["urn:other"]})

    assert await aas.get_handover_visual_assets("42") == []
    assert requests == [shell_path]

    replies[shell_path] = (404, {})
    assert await aas.get_handover_visual_assets("42") == []

    replies[shell_path] = httpx.ConnectError("unavailable")
    with pytest.raises(RuntimeError, match="references are unavailable"):
        await aas.get_handover_visual_assets("42")


@pytest.mark.asyncio
@pytest.mark.parametrize(("response", "error"), [
    (httpx.Response(503), "BaSyx serialization failed: 503"),
    (httpx.Response(200, headers={"content-type": "text/html"}, text="maintenance"),
     "BaSyx serialization returned an invalid content type"),
    (httpx.Response(200, headers={"content-type": "application/asset-administration-shell-package+xml"},
                    content=b"not-a-package"),
     "BaSyx serialization returned an invalid archive"),
    (httpx.ConnectError("unavailable"), "BaSyx unreachable"),
])
async def test_aasx_serialization_never_returns_bytes_for_failed_upstream_export(basyx, response, error):
    replies, requests = basyx
    replies["/serialization"] = response
    result = await aas.serialize_aasx_resources(shell_ids=["urn:test:shell"], submodel_ids=[])
    assert result == {"error": error}
    assert requests == ["/serialization"]


@pytest.mark.asyncio
async def test_aasx_serialization_requires_nonempty_resource_ids_before_contacting_basyx(basyx):
    _, requests = basyx
    assert await aas.serialize_aasx_resources(shell_ids=[], submodel_ids=[]) == {
        "error": "AASX package has no BaSyx resource IDs",
    }
    assert await aas.serialize_aasx_resources(shell_ids=[], submodel_ids=[" "]) == {
        "error": "AAS submodel resource ID is invalid",
    }
    assert requests == []


@pytest.mark.asyncio
async def test_handover_requires_basyx_response_identity_on_both_requests(basyx):
    replies, requests = basyx
    shell_id = "urn:decentralabs:lab:42"
    handover = aas._submodel_id_for_handover("42")
    shell_path, handover_path = f"/shells/{encoded(shell_id)}", f"/submodels/{encoded(handover)}"
    replies[shell_path] = (200, {"id": "urn:decentralabs:lab:43", "submodelIds": [handover]})
    with pytest.raises(RuntimeError, match="shell reference is invalid"):
        await aas.get_handover_visual_assets("42")
    assert requests == [shell_path]

    replies[shell_path] = (200, {"id": shell_id, "submodelIds": [handover]})
    replies[handover_path] = (404, {})
    assert await aas.get_handover_visual_assets("42") == []
    replies[handover_path] = (503, {})
    with pytest.raises(RuntimeError, match="handover submodel could not be read"):
        await aas.get_handover_visual_assets("42")
    replies[handover_path] = (200, {"id": "urn:other"})
    with pytest.raises(RuntimeError, match="handover submodel reference is invalid"):
        await aas.get_handover_visual_assets("42")
