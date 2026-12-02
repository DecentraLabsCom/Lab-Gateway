from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import Mock

from sqlalchemy import create_engine, text

from reservation_orchestrator import ReservationOrchestrator
from reservation_orchestrator import SchedulerProtocol


class _Registry:
    pass


class _Response:
    status_code = 200

    def __init__(self, body):
        self.body = body

    def json(self):
        return self.body


def _orchestrator(http_get=None, **env):
    values = {
        "OPS_RESERVATION_AUTOMATION": "false",
        "OPS_RESERVATION_SCAN_INTERVAL": "30",
        "OPS_RESERVATION_START_LEAD": "120",
        "OPS_RESERVATION_LOOKBACK": "21600",
        "OPS_RESERVATION_RETRY_COOLDOWN": "60",
        "OPS_RESERVATION_MAX_BATCH": "200",
        **env,
    }
    return ReservationOrchestrator(
        object(),
        _Registry(),
        parse_bool=lambda value, default=False: str(value).lower() in {"true", "1", "yes", "on"},
        get_env=lambda name, default=None: values.get(name, default),
        env_or_secret_file=lambda _name: values.get("RESERVATION_PROJECTION_TOKEN", ""),
        parse_reservation_datetime=lambda value: datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None,
        as_utc_datetime=lambda value: value if isinstance(value, datetime) else None,
        http_get=http_get or Mock(),
        sql_text=lambda value: value,
        bindparam=lambda *args, **kwargs: (args, kwargs),
        dispatch_start=Mock(),
        dispatch_end=Mock(),
        resolve_host_by_lab=lambda _lab_id: None,
        record_operation=Mock(),
        logger=Mock(),
        now=lambda: datetime(2026, 9, 14, 12, tzinfo=timezone.utc),
    )


def test_remote_candidates_preserve_auth_scope_window_and_filtering():
    now = datetime(2026, 9, 14, 12, tzinfo=timezone.utc)
    response = _Response(
        {
            "gatewayId": "lite.example",
            "reservations": [
                {
                    "transactionHash": "reservation-1",
                    "labId": "lab-1",
                    "startTime": (now + timedelta(seconds=30)).isoformat().replace("+00:00", "Z"),
                    "endTime": (now + timedelta(hours=1)).isoformat().replace("+00:00", "Z"),
                    "status": "confirmed",
                },
                {"transactionHash": "invalid", "labId": "", "status": "CONFIRMED"},
            ],
        }
    )
    http_get = Mock(return_value=response)
    orchestrator = _orchestrator(
        http_get=http_get,
        RESERVATION_PROJECTION_URL="https://full.example/projection",
        RESERVATION_PROJECTION_GATEWAY_ID="Lite.Example",
        RESERVATION_PROJECTION_TOKEN="projection-secret",
    )

    rows = orchestrator._fetch_remote_candidates(now)

    assert rows == [
        {
            "transaction_hash": "reservation-1",
            "lab_id": "lab-1",
            "start_time": now + timedelta(seconds=30),
            "end_time": now + timedelta(hours=1),
            "status": "CONFIRMED",
        }
    ]
    http_get.assert_called_once()
    assert http_get.call_args.kwargs["headers"] == {
        "X-Gateway-ID": "lite.example",
        "X-Reservation-Projection-Token": "projection-secret",
    }


def test_camera_reservation_checks_current_lite_projection():
    reservation = "0x" + "a" * 64
    row = {
        "transactionHash": reservation, "labId": "42", "status": "ACTIVE",
        "startTime": "2026-09-14T11:00:00Z", "endTime": "2026-09-14T13:00:00Z",
    }
    http_get = Mock(return_value=_Response({"gatewayId": "lite.example", "reservations": [row]}))
    orchestrator = _orchestrator(
        http_get=http_get,
        RESERVATION_PROJECTION_URL="https://full.example/projection",
        RESERVATION_PROJECTION_GATEWAY_ID="lite.example",
        RESERVATION_PROJECTION_TOKEN="projection-secret",
    )
    assert orchestrator.has_active_reservation(reservation, "42")
    assert http_get.call_args.kwargs["params"]["from"] == http_get.call_args.kwargs["params"]["to"]
    assert not orchestrator.has_active_reservation(reservation, "43")
    row["status"] = "CANCELLED"
    assert not orchestrator.has_active_reservation(reservation, "42")


def test_camera_reservation_checks_full_database_and_rejects_cancellation():
    orchestrator = _orchestrator()
    orchestrator.engine = create_engine("sqlite://")
    orchestrator.sql_text = text
    with orchestrator.engine.begin() as conn:
        conn.execute(text("CREATE TABLE lab_reservations (transaction_hash TEXT, lab_id TEXT, status TEXT, start_time DATETIME, end_time DATETIME)"))
        conn.execute(text("INSERT INTO lab_reservations VALUES ('booking', '42', 'CONFIRMED', '2026-09-14 11:00:00', '2026-09-14 13:00:00')"))
    assert orchestrator.has_active_reservation("booking", "42")
    assert not orchestrator.has_active_reservation("booking", "43")
    with orchestrator.engine.begin() as conn:
        conn.execute(text("UPDATE lab_reservations SET status='CANCELLED'"))
    assert not orchestrator.has_active_reservation("booking", "42")


def test_register_preserves_disabled_and_enabled_job_contract():
    class _Scheduler(SchedulerProtocol):
        def __init__(self):
            self.calls = []

        def add_job(self, *args: Any, **kwargs: Any) -> None:
            self.calls.append((args, kwargs))

    disabled_scheduler = _Scheduler()
    assert _orchestrator().register(disabled_scheduler) == 0
    assert disabled_scheduler.calls == []

    enabled_scheduler = _Scheduler()
    enabled = _orchestrator(OPS_RESERVATION_AUTOMATION="true")
    assert enabled.register(enabled_scheduler) == 1
    assert len(enabled_scheduler.calls) == 1
    assert enabled_scheduler.calls[0][1]["id"] == "reservation-orchestrator"
    assert enabled_scheduler.calls[0][1]["replace_existing"] is True


def test_dispatch_start_resolves_the_current_host_from_the_lab_id():
    resolver = Mock(return_value={"name": "station-current"})
    dispatch = Mock(return_value=({"success": True}, 200))
    orchestrator = _orchestrator()
    orchestrator.resolve_host_by_lab = resolver
    orchestrator.dispatch_start = dispatch
    orchestrator.projection_url = "https://provider.example/reservations/projection"

    reservation = {
        "transaction_hash": "reservation-1",
        "lab_id": "lab-1",
        "status": None,
    }
    orchestrator._dispatch_start(reservation)

    resolver.assert_called_once_with("lab-1")
    dispatch.assert_called_once()
    payload = dispatch.call_args.args[0]
    assert payload["reservationId"] == "reservation-1"
    assert payload["host"] == "station-current"
    assert payload["labId"] == "lab-1"
    assert len(payload["prepareAttempt"]) == 32
    assert payload["prepareAttempt"].isalnum()
    assert dispatch.call_args.kwargs == {"authoritative_reservation": reservation}


def test_local_dispatch_keeps_current_gateway_reservation_lookup():
    resolver = Mock(return_value={"name": "station-current"})
    dispatch = Mock(return_value=({"success": True}, 200))
    orchestrator = _orchestrator()
    orchestrator.resolve_host_by_lab = resolver
    orchestrator.dispatch_start = dispatch
    reservation = {
        "transaction_hash": "reservation-1",
        "lab_id": "lab-1",
        "start_time": datetime(2026, 9, 14, 12, tzinfo=timezone.utc),
        "end_time": datetime(2026, 9, 14, 13, tzinfo=timezone.utc),
        "status": "CONFIRMED",
    }

    orchestrator._dispatch_start(reservation)

    dispatch.assert_called_once()
    payload = dispatch.call_args.args[0]
    assert payload["reservationId"] == "reservation-1"
    assert payload["host"] == "station-current"
    assert payload["labId"] == "lab-1"
    assert len(payload["prepareAttempt"]) == 32
    assert payload["prepareAttempt"].isalnum()
    assert dispatch.call_args.kwargs == {}


def test_dispatch_end_passes_the_selected_reservation_to_the_lifecycle_handler():
    resolver = Mock(return_value={"name": "station-current"})
    dispatch = Mock(return_value=({"success": True}, 200))
    orchestrator = _orchestrator()
    orchestrator.resolve_host_by_lab = resolver
    orchestrator.dispatch_end = dispatch
    orchestrator.projection_url = "https://provider.example/reservations/projection"
    reservation = {
        "transaction_hash": "reservation-2",
        "lab_id": "lab-2",
        "start_time": datetime(2026, 9, 14, 11, tzinfo=timezone.utc),
        "end_time": datetime(2026, 9, 14, 12, tzinfo=timezone.utc),
        "status": "ACTIVE",
    }

    orchestrator._dispatch_end(reservation)

    resolver.assert_called_once_with("lab-2")
    dispatch.assert_called_once()
    payload = dispatch.call_args.args[0]
    assert payload["reservationId"] == "reservation-2"
    assert payload["host"] == "station-current"
    assert payload["labId"] == "lab-2"
    assert len(payload["releaseAttempt"]) == 32
    assert payload["releaseAttempt"].isalnum()
    assert dispatch.call_args.kwargs == {"authoritative_reservation": reservation}


def test_station_close_fallback_waits_three_minutes_and_requires_fresh_idle_station_state():
    disconnected_at = datetime(2026, 9, 14, 12, 0, 0)
    orchestrator = _orchestrator(
        OPS_RESERVATION_DISCONNECT_CLOSE_FALLBACK_SECONDS="180",
    )
    orchestrator.now = lambda: disconnected_at + timedelta(seconds=179)
    row = {"_lifecycle_disconnected_at": disconnected_at}

    assert orchestrator.disconnect_close_fallback == 180
    assert orchestrator._disconnect_close_fallback_due(row) is False

    orchestrator.now = lambda: disconnected_at + timedelta(seconds=180)
    assert orchestrator._disconnect_close_fallback_due(row) is True

    fresh_idle_status = {
        "timestamp": disconnected_at + timedelta(seconds=180),
        "localModeEnabled": False,
        "sessions": {
            "queryOk": True,
            "remoteClientStateKnown": True,
            "remoteClientConnected": False,
            "localSessionActive": False,
        },
    }
    assert orchestrator._station_disconnect_close_fallback_at(row, fresh_idle_status) == (
        disconnected_at + timedelta(seconds=180)
    )

    connected_status = {
        **fresh_idle_status,
        "sessions": {
            **fresh_idle_status["sessions"],
            "remoteClientConnected": True,
        },
    }
    assert orchestrator._station_disconnect_close_fallback_at(row, connected_status) is None
