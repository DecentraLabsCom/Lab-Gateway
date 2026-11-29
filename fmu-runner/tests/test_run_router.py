from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from run_router import create_run_router


def _build_app(access_policy=None):
    claims = {
        "labId": "lab-1",
        "reservationKey": "res-1",
        "pucHash": "puc-1",
        "accessKey": "model.fmu",
        "resourceType": "fmu",
    }

    async def verify_jwt():
        return claims

    async def get_effective_policy(_claims):
        return access_policy

    backend = MagicMock()
    backend.run_authorized_simulation = AsyncMock(
        return_value={"status": "completed", "simId": "executor-sim", "result": [1]},
    )
    enforce_fmu_claim = MagicMock()
    request_payload = MagicMock(return_value={"labId": "lab-1", "simId": "gateway-sim"})
    extract_authorization = MagicMock(return_value="Bearer token")
    observation = AsyncMock(return_value=True)
    new_simulation_id = MagicMock(return_value="gateway-sim")

    app = FastAPI()
    app.include_router(create_run_router(
        verify_jwt=verify_jwt,
        enforce_fmu_claim=enforce_fmu_claim,
        get_station_backend=lambda: backend,
        simulation_request_payload=request_payload,
        extract_authorization_header=extract_authorization,
        record_browser_session_started=observation,
        new_simulation_id=new_simulation_id,
        get_effective_policy=get_effective_policy if access_policy is not None else None,
    ))
    return {
        "client": TestClient(app),
        "backend": backend,
        "enforce_fmu_claim": enforce_fmu_claim,
        "request_payload": request_payload,
        "extract_authorization": extract_authorization,
        "observation": observation,
        "new_simulation_id": new_simulation_id,
    }


def test_run_router_forwards_authorized_request_and_returns_gateway_sim_id():
    state = _build_app()
    response = state["client"].post(
        "/api/v1/simulations/run",
        headers={"Authorization": "Bearer token"},
        json={"labId": "lab-1", "reservationKey": "res-1"},
    )

    assert response.status_code == 200
    assert response.json() == {"status": "completed", "simId": "gateway-sim", "result": [1]}
    state["backend"].build_authorized_context.assert_called_once()
    state["observation"].assert_awaited_once()
    state["backend"].run_authorized_simulation.assert_awaited_once()
    state["request_payload"].assert_called_once()
    state["extract_authorization"].assert_called_once()


def test_run_router_does_not_forward_when_observation_fails():
    state = _build_app()
    state["observation"].side_effect = HTTPException(status_code=503, detail="observation unavailable")

    response = state["client"].post("/api/v1/simulations/run", json={"labId": "lab-1"})

    assert response.status_code == 503
    assert response.json() == {"detail": "observation unavailable"}
    state["backend"].run_authorized_simulation.assert_not_awaited()


def test_run_router_rejects_disallowed_variables_before_forwarding():
    state = _build_app({
        "variables": {
            "speed": {"read": True, "writeAt": []},
            "secretInput": {"read": False, "writeAt": []},
        },
    })

    response = state["client"].post(
        "/api/v1/simulations/run",
        json={"labId": "lab-1", "parameters": {"secretInput": 7}},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": "Variable access denied by the effective FMU policy"}
    state["backend"].build_authorized_context.assert_not_called()
    state["backend"].run_authorized_simulation.assert_not_awaited()
    state["observation"].assert_not_awaited()


def test_run_rejects_scheduled_writes_that_are_only_allowed_during_initialization():
    state = _build_app({"variables": {"gain": {"read": True, "writeAt": ["initialization"]}}})
    response = state["client"].post("/api/v1/simulations/run", json={
        "parameters": {"gain": 2},
        "inputSchedule": [{"time": 0.5, "values": {"gain": 5}}],
    })
    assert response.status_code == 403
    state["backend"].build_authorized_context.assert_not_called()
    state["observation"].assert_not_awaited()


def test_run_does_not_start_a_simulation_when_policy_is_unavailable():
    state = _build_app({})
    response = state["client"].post("/api/v1/simulations/run", json={"labId": "lab-1"})
    assert response.status_code == 503
    assert response.json()["detail"] == "FMU access policy is unavailable"
    state["observation"].assert_not_awaited()


def test_run_router_filters_unreadable_values_before_returning_results():
    state = _build_app({
        "variables": {
            "speed": {"read": True, "writeAt": []},
            "internalLoad": {"read": False, "writeAt": []},
        },
    })
    state["backend"].run_authorized_simulation.return_value = {
        "status": "completed",
        "outputs": {"speed": 4.5, "internalLoad": 12},
        "simId": "executor-sim",
    }

    response = state["client"].post("/api/v1/simulations/run", json={"labId": "lab-1"})

    assert response.status_code == 200
    assert response.json() == {
        "status": "completed",
        "outputs": {"speed": 4.5},
        "simId": "gateway-sim",
    }


def test_job_response_uses_gateway_observation_id_for_status_and_result():
    state = _build_app()
    state["backend"].submit_authorized_job = AsyncMock(return_value={
        "id": "executor-private",
        "simId": "executor-private",
        "status": "queued",
        "statusUrl": "/internal/jobs/executor-private",
    })
    response = state["client"].post(
        "/api/v1/simulations/jobs",
        json={"labId": "lab-1", "reservationKey": "res-1"},
    )
    assert response.status_code == 202
    assert response.json() == {
        "id": "gateway-sim", "simId": "gateway-sim", "status": "queued",
        "statusUrl": "/api/v1/simulations/gateway-sim",
        "resultUrl": "/api/v1/simulations/gateway-sim/result",
    }
    state["observation"].assert_awaited_once()
    state["backend"].submit_authorized_job.assert_awaited_once()


def test_batch_forwards_ordered_scenarios_under_one_observation():
    state = _build_app()
    submit = AsyncMock(return_value={"status": "queued"})
    state["backend"].submit_authorized_batch = submit
    response = state["client"].post("/api/v1/simulations/batches", json={
        "labId": 7,
        "reservationKey": "res-1",
        "options": {"stopTime": 4},
        "scenarios": [
            {"label": "baseline", "parameters": {"speed": 2}},
            {"label": "short", "options": {"stopTime": 2}},
        ],
    })

    assert response.status_code == 202
    assert response.json()["id"] == "gateway-sim"
    submission = submit.await_args
    assert submission is not None
    assert submission.kwargs["request_payload"] == {
        "labId": "7", "reservationKey": "res-1", "batchId": "gateway-sim",
        "options": {"stopTime": 4},
        "scenarios": [
            {"label": "baseline", "parameters": {"speed": 2}, "options": {}},
            {"label": "short", "parameters": {}, "options": {"stopTime": 2}},
        ],
    }
    assert state["observation"].await_args.args[2] == "gateway-sim"


@pytest.mark.parametrize(("operation", "method", "body"), [
    ("jobs", "submit_authorized_job", {"labId": "lab-1"}),
    ("batches", "submit_authorized_batch", {"labId": "lab-1", "scenarios": [{}]}),
])
def test_unsupported_submission_does_not_record_an_execution_start(operation, method, body):
    state = _build_app()
    setattr(state["backend"], method, None)

    response = state["client"].post(f"/api/v1/simulations/{operation}", json=body)

    assert response.status_code == 501
    state["observation"].assert_not_awaited()
    state["new_simulation_id"].assert_not_called()
