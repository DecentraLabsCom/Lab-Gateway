import pytest
from pydantic import ValidationError

from simulation_request import BatchSimulationRequest, SimulationRequest


def test_schedule_normalizes_time_and_keeps_different_inputs_at_the_same_instant():
    request = SimulationRequest(inputSchedule=[
        {"time": 1, "values": {"setpoint": [3.5, 4.5]}},
        {"time": 1.0, "values": {"enabled": False}},
    ])

    assert request.model_dump()["inputSchedule"] == [
        {"time": 1.0, "values": {"setpoint": [3.5, 4.5]}},
        {"time": 1.0, "values": {"enabled": False}},
    ]
    assert type(request.inputSchedule[0]["time"]) is float


def test_schedule_rejects_two_values_for_the_same_variable_at_one_instant():
    with pytest.raises(ValidationError, match="one scheduled value"):
        SimulationRequest(inputSchedule=[
            {"time": 1, "values": {"setpoint": 3}},
            {"time": 1.0, "values": {"setpoint": 4}},
        ])


@pytest.mark.parametrize(
    ("event", "message"),
    [
        ({"time": 1, "values": {}, "label": "extra"}, "only time and values"),
        ({"time": True, "values": {"u": 0}}, "finite numbers"),
        ({"time": float("inf"), "values": {"u": 0}}, "finite numbers"),
        ({"time": 1, "values": {}}, "at least one value"),
    ],
)
def test_malformed_schedule_never_becomes_an_executor_request(event, message):
    with pytest.raises(ValidationError, match=message):
        SimulationRequest(inputSchedule=[event])


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({"": 1}, "parameter names"),
        ({"u": {"value": 1}}, "scalar or arrays"),
        ({"u": [[[[[1]]]]]}, "array is too large"),
        ({"u": [[1] * 1024] * 5}, "array is too large"),
        ({"u": float("nan")}, "finite JSON values"),
        ({"u": "x" * 4097}, "value is too large"),
        ({"u": "é" * 3000}, "payload exceeds 16 KiB"),
    ],
)
def test_batch_enforces_parameter_limits_per_scenario(parameters, message):
    with pytest.raises(ValidationError, match=message) as error:
        BatchSimulationRequest.model_validate({
            "labId": "7",
            "scenarios": [
                {"label": "baseline", "parameters": {"u": 0}},
                {"label": "variant", "parameters": parameters},
            ],
        })
    assert error.value.errors()[0]["loc"] == ("scenarios", 1, "parameters")


@pytest.mark.parametrize(
    ("checkpoint", "message"),
    [
        ({"time": float("nan")}, "checkpoint is invalid"),
        ({"state": "x" * 4096}, "checkpoint exceeds 4 KiB"),
    ],
)
def test_invalid_checkpoint_is_rejected_at_request_boundary(checkpoint, message):
    with pytest.raises(ValidationError, match=message):
        SimulationRequest(checkpoint=checkpoint)


def test_simulation_request_preserves_defaults_and_payload_fields():
    request = SimulationRequest(parameters={"mass": 1.5}, options={"stopTime": 2})

    assert request.reservationKey is None
    assert request.labId is None
    assert request.parameters == {"mass": 1.5}
    assert request.options == {"stopTime": 2}


@pytest.mark.parametrize("value, expected", [("42", "42"), (42, "42"), (0, "0")])
def test_simulation_request_normalizes_string_and_integer_lab_ids(value, expected):
    assert SimulationRequest(labId=value).labId == expected


@pytest.mark.parametrize("value", [True, False, 1.5, []])
def test_simulation_request_rejects_non_string_non_integer_lab_ids(value):
    with pytest.raises(ValidationError):
        SimulationRequest(labId=value)


def test_simulation_request_accepts_models_with_more_than_32_fmi_parameters():
    request = SimulationRequest(parameters={f"parameter_{index}": index for index in range(34)})
    assert len(request.parameters) == 34


def test_simulation_request_rejects_excessive_parameter_maps():
    with pytest.raises(ValidationError, match="at most 256 parameters"):
        SimulationRequest(parameters={f"parameter_{index}": index for index in range(257)})


def test_simulation_request_obeys_configured_gateway_parameter_limit(monkeypatch):
    monkeypatch.setattr("simulation_request._MAX_SIMULATION_PARAMETERS", 64)
    request = SimulationRequest(parameters={f"parameter_{index}": index for index in range(64)})
    assert len(request.parameters) == 64
    with pytest.raises(ValidationError, match="at most 64 parameters"):
        SimulationRequest(parameters={f"parameter_{index}": index for index in range(65)})
