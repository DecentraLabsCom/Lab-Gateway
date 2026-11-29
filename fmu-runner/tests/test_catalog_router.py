from unittest.mock import AsyncMock, MagicMock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from catalog_router import create_catalog_router


def _client(*, claims, policy=None, public_metadata_payload=None, presets=None):
    async def verify():
        return claims

    enforce_claim = MagicMock()
    get_metadata = AsyncMock(return_value={"internal": "metadata"})
    public_metadata = MagicMock(return_value=public_metadata_payload or {"modelName": "Demo"})
    list_fmus = AsyncMock(return_value={"fmus": [{"filename": "demo.fmu"}]})
    async def get_policy(_claims):
        return policy

    app = FastAPI()
    app.include_router(create_catalog_router(
        verify_jwt=verify,
        enforce_fmu_claim=enforce_claim,
        get_authorized_model_metadata=get_metadata,
        public_model_metadata=public_metadata,
        list_authorized_fmu=list_fmus,
        get_authorized_parameter_sets=AsyncMock(return_value=presets) if presets is not None else None,
        get_effective_policy=get_policy if policy is not None else None,
    ))
    return app, TestClient(app), enforce_claim, get_metadata, public_metadata, list_fmus


def test_consumer_access_projects_run_defaults_without_revealing_hidden_dependency_edges():
    policy = {
        "variables": {
            "command": {"read": False, "writeAt": ["runtime"]},
            "speed": {"read": True, "writeAt": []},
            "secret": {"read": False, "writeAt": []},
        },
        "modelVariables": [
            {"name": "command", "valueReference": 1, "causality": "input", "start": 5},
            {"name": "speed", "valueReference": 2, "causality": "output"},
            {"name": "secret", "valueReference": 3, "causality": "output"},
        ],
        "modelDescription": {
            "name": "Private model name",
            "fmiVersion": "3.0",
            "simulationType": "CoSimulation",
            "defaultStartTime": 0,
            "defaultStepSize": 0.125,
            "defaultTolerance": float("inf"),
            "numberOfEventIndicators": 2,
            "numberOfContinuousStates": True,
            "supportsCoSimulation": True,
            "supportsModelExchange": False,
            "timeUnit": " s ",
            "capabilities": {
                "canHandleVariableCommunicationStepSize": True,
                "fixedInternalStepSize": 0.125,
                "maxOutputDerivativeOrder": 2,
                "recommendedIntermediateInputSmoothness": 65,
                "unrecognized": True,
            },
            "modelExchangeCapabilities": {"needsCompletedIntegratorStep": False, "unrecognized": True},
            "modelStructure": {
                "outputs": [
                    {"valueReference": 2, "dependencies": [3, 1],
                     "dependencyNames": ["secret", "command"], "dependenciesKind": ["fixed", "dependent"]},
                    {"name": "secret", "valueReference": 3, "dependencies": [1]},
                ],
                "derivatives": [
                    {"name": "speed", "stateValueReference": 1, "dependencies": [1]},
                ],
            },
        },
    }
    _, client, *_ = _client(claims={"labId": "1", "reservationKey": "r", "pucHash": "u"}, policy=policy)

    response = client.get("/api/v1/simulations/access")

    assert response.status_code == 200
    data = response.json()
    assert data["fmiVersion"] == "3.0"
    assert data["simulationType"] == "CoSimulation"
    assert set(data["variables"]) == {"command", "speed"}
    assert "start" not in next(item for item in data["modelVariables"] if item["name"] == "command")
    assert data["modelDescription"] == {
        "defaultStartTime": 0.0, "defaultStepSize": 0.125,
        "supportsCoSimulation": True, "supportsModelExchange": False, "timeUnit": "s",
        "numberOfEventIndicators": 2,
        "capabilities": {
            "canHandleVariableCommunicationStepSize": True,
            "maxOutputDerivativeOrder": 2, "fixedInternalStepSize": 0.125,
        },
        "modelExchangeCapabilities": {"needsCompletedIntegratorStep": False},
        "modelStructure": {
            "outputs": [{"name": "speed", "dependencyNames": ["command"], "dependenciesKind": ["dependent"]}],
            "derivatives": [{"name": "speed", "stateName": "command", "dependencyNames": ["command"]}],
        },
    }


def test_parameter_set_endpoint_preserves_complete_presets_and_reports_unavailable_policy():
    presets = [
        {"id": "allowed", "name": "Standard run", "parameters": {"gain": 2}},
        {"id": "incomplete", "name": "Another run", "parameters": {"gain": 3, "hidden": 4}},
    ]
    policy = {
        "variables": {"gain": {"read": False, "writeAt": ["initialization"]}},
        "modelVariables": [{"name": "gain", "causality": "parameter", "variability": "fixed"}],
    }
    claims = {"labId": "1", "reservationKey": "r", "pucHash": "u"}
    _, client, *_ = _client(claims=claims, policy=policy, presets=presets)
    assert client.get("/api/v1/simulations/parameter-sets").json() == {
        "fmiLsParameterPresets": [
            {"id": "allowed", "name": "Standard run", "description": "", "parameters": {"gain": 2}},
        ],
    }
    policy.clear()
    response = client.get("/api/v1/simulations/parameter-sets")
    assert response.status_code == 503
    assert response.json() == {"detail": "FMU parameter access policy is unavailable"}


def test_describe_route_enforces_provider_describe_and_returns_public_metadata():
    _, client, enforce_claim, get_metadata, public_metadata, _ = _client(
        claims={"accessKey": "demo.fmu"},
    )

    response = client.get("/api/v1/simulations/describe?fmuFileName=demo.fmu")

    assert response.status_code == 200
    assert response.json() == {"modelName": "Demo"}
    enforce_claim.assert_called_once_with({"accessKey": "demo.fmu"}, allow_provider_describe=True)
    get_metadata.assert_awaited_once_with(
        claims={"accessKey": "demo.fmu"},
        requested_fmu_filename="demo.fmu",
        include_internal_variables=False,
    )
    public_metadata.assert_called_once_with({"internal": "metadata"})


def test_list_route_enforces_regular_claims_and_returns_backend_payload():
    _, client, enforce_claim, _, _, list_fmus = _client(
        claims={"accessKey": "demo.fmu"},
    )

    response = client.get("/api/v1/fmu/list")

    assert response.status_code == 200
    assert response.json() == {"fmus": [{"filename": "demo.fmu"}]}
    enforce_claim.assert_called_once_with({"accessKey": "demo.fmu"})
    list_fmus.assert_awaited_once_with(claims={"accessKey": "demo.fmu"})


def test_describe_route_keeps_required_query_validation():
    _, client, _, _, _, _ = _client(claims={"accessKey": "demo.fmu"})

    response = client.get("/api/v1/simulations/describe")

    assert response.status_code == 422


def test_provider_describe_does_not_require_reservation_access_policy():
    async def verify():
        return {"accessKey": "demo.fmu", "scope": "fmu:describe", "purpose": "provider-describe"}

    get_policy = AsyncMock(side_effect=AssertionError("provider describe has no consumer policy context"))
    app = FastAPI()
    app.include_router(create_catalog_router(
        verify_jwt=verify,
        enforce_fmu_claim=MagicMock(),
        get_authorized_model_metadata=AsyncMock(return_value={"modelVariables": []}),
        public_model_metadata=lambda value: {"modelVariables": []},
        list_authorized_fmu=AsyncMock(),
        get_effective_policy=get_policy,
    ))

    response = TestClient(app).get("/api/v1/simulations/describe?fmuFileName=demo.fmu")

    assert response.status_code == 200
    assert response.json() == {"modelVariables": []}
    get_policy.assert_not_awaited()


def test_list_route_preserves_claim_guard_errors():
    async def verify():
        return {"accessKey": "demo.fmu"}

    def reject(_claims):
        raise HTTPException(status_code=403, detail="forbidden")

    app = FastAPI()
    app.include_router(create_catalog_router(
        verify_jwt=verify,
        enforce_fmu_claim=reject,
        get_authorized_model_metadata=AsyncMock(),
        public_model_metadata=lambda value: value,
        list_authorized_fmu=AsyncMock(),
    ))

    response = TestClient(app).get("/api/v1/fmu/list")

    assert response.status_code == 403
    assert response.json() == {"detail": "forbidden"}


def test_describe_and_effective_permissions_hide_denied_variables():
    policy = {
        "policySource": "fmi-default",
        "policyVersion": "opaque-digest",
        "variables": {
            "command": {"read": False, "writeAt": ["initialization"]},
            "speed": {"read": True, "writeAt": []},
            "secret": {"read": False, "writeAt": []},
        },
        "modelVariables": [
            {"name": "command", "causality": "input", "start": 0.0},
            {"name": "speed", "causality": "output", "start": 0.0},
        ],
    }
    public = {
        "modelName": "Demo",
        "modelVariables": [
            {"name": "command", "causality": "input"},
            {"name": "speed", "causality": "output"},
            {"name": "secret", "causality": "output"},
        ],
    }
    _, client, _, _, _, _ = _client(
        claims={
            "labId": "lab-1", "accessKey": "demo.fmu", "resourceType": "fmu",
            "reservationKey": "res-1", "pucHash": "puc-1",
        },
        policy=policy,
        public_metadata_payload=public,
    )

    describe = client.get("/api/v1/simulations/describe?fmuFileName=demo.fmu")
    access = client.get("/api/v1/simulations/access")

    assert describe.status_code == 200
    assert [item["name"] for item in describe.json()["modelVariables"]] == ["command", "speed"]
    assert access.status_code == 200
    assert access.json() == {
        "policySource": "fmi-default",
        "policyVersion": "opaque-digest",
        "variables": {
            "command": {"read": False, "writeAt": ["initialization"]},
            "speed": {"read": True, "writeAt": []},
        },
        "modelVariables": [
            {"name": "command", "causality": "input"},
            {"name": "speed", "causality": "output", "start": 0},
        ],
    }
