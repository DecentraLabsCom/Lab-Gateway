#!/usr/bin/env python3
"""
Ops worker: WoL + WinRM wrapper + heartbeat poller for Lab Station hosts.
Exposes a small Flask API and optional scheduler.
"""
import json
import hmac
import ipaddress
import logging
import os
import re
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Pattern, Protocol, Sequence, Set, Tuple, cast

from cryptography.fernet import Fernet
from flask import Response, jsonify, request, stream_with_context
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename
import wakeonlan as _wakeonlan
import requests
import winrm
from camera_station_client import register_camera_with_relay
from ops_app_factory import create_app, register_blueprints
from wake_ops_persistence import get_schedule as _get_wake_ops_schedule_impl
from wake_ops_persistence import latest_wake_operation as _latest_wake_operation_impl
from wake_ops_persistence import save_schedule as _save_wake_ops_schedule_impl
from shutdown_ops_persistence import (
    claim_weekly_run as _claim_shutdown_ops_weekly_run_impl,
    enabled_weekly_schedules as _get_shutdown_ops_weekly_schedules_impl,
    finish_weekly_run as _finish_shutdown_ops_weekly_run_impl,
    get_schedule as _get_shutdown_ops_schedule_impl,
    save_schedule as _save_shutdown_ops_schedule_impl,
)
from wake_ops_service import (
    execute_wake_ops_cycle,
    is_schedule_due,
    normalize_schedule,
    scheduled_occurrence,
)
from shutdown_ops_service import normalize_shutdown_ops_schedule
from entrypoint import (
    configure_logging as _configure_logging_impl,
    run as _run_entrypoint_impl,
)
from entrypoint_runtime import create_entrypoint_runtime
from entrypoint_context import EntrypointContext
from app_hooks import (
    check_ops_internal_auth as _check_ops_internal_auth_impl,
    handle_unexpected_exception as _handle_unexpected_exception_impl,
    internal_error_response as _internal_error_response_impl,
    request_id_from_headers as _request_id_from_headers_impl,
    requires_ops_internal_auth as _requires_ops_internal_auth_impl,
    sanitize_log_value as _sanitize_log_value_impl,
)
from app_hooks_runtime import create_app_hooks_runtime
from app_hooks_context import AppHooksContext
from runtime_context import RuntimeContext
from runtime_composition import compose_worker_app
from live_callable import LiveCallable
from apscheduler.schedulers.background import BackgroundScheduler
from waitress import serve
import ops_aas_generator as aas_generator
from errors import (
    WINRM_CERTIFICATE_EXPIRED_MESSAGE,
    WINRM_CERTIFICATE_INVALID_MESSAGE,
    WINRM_CERTIFICATE_NOT_YET_VALID_MESSAGE,
    WINRM_CERTIFICATE_REQUIRED_MESSAGE,
    WINRM_CREDENTIALS_REQUIRED_MESSAGE,
    WINRM_FINGERPRINT_CONFIRMATION_REQUIRED_MESSAGE,
    WINRM_FINGERPRINT_MISMATCH_MESSAGE,
    WINRM_TLS_FAILED_MESSAGE,
    WINRM_TRUST_ERROR_MESSAGES,
    WINRM_TRUST_REF_MISMATCH_MESSAGE,
    WINRM_TRUST_REQUIRED_CODE,
    WINRM_TRUST_REQUIRED_MESSAGE,
    WinRMTrustError,
    build_winrm_trust_error_payload as _build_winrm_trust_error_payload_impl,
    is_missing_winrm_credentials_error,
)
from winrm_trust import (
    _certificate_matches_host,
    _format_certificate_datetime,
    _parse_winrm_certificate_bytes as _parse_winrm_certificate_bytes_impl,
    normalize_trust_ref as _normalize_trust_ref_impl,
    resolve_trust_file_path as _resolve_trust_file_path_impl,
    resolve_trust_root as _resolve_trust_root_impl,
    _resolve_winrm_trust_file_path,
    trust_ref_for_host as _trust_ref_for_host_impl,
    _winrm_certificate_metadata,
    validate_winrm_certificate as _validate_winrm_certificate_impl,
    WINRM_CERTIFICATE_MAX_BYTES as _WINRM_CERTIFICATE_MAX_BYTES_DEFAULT,
)
from winrm_certificate_probe import fetch_winrm_peer_certificate as _fetch_winrm_peer_certificate_impl
from winrm_trust_store import (
    delete_trust_files as _delete_trust_files_impl,
    materialize_trust_pem as _materialize_trust_pem_impl,
    read_trust_certificate as _read_trust_certificate_impl,
    read_trust_metadata as _read_trust_metadata_file,
    write_trust_bytes as _write_trust_bytes_impl,
    write_trust_metadata as _write_trust_metadata_file,
)
from winrm_trust_service import inspect_winrm_trust as _inspect_winrm_trust_impl
from winrm_trust_operations import (
    certificate_response_metadata as _certificate_response_metadata_impl,
    delete_trust_certificate as _delete_trust_certificate_impl,
    read_certificate_upload as _read_certificate_upload_impl,
    request_value as _trust_request_value_impl,
    store_trust_certificate as _store_trust_certificate_impl,
    trust_http_status as _trust_http_status_impl,
)
from winrm_trust_runtime import create_winrm_trust_runtime
from winrm_trust_context import WinRMTrustContext
from winrm_trust_service import (
    load_winrm_trust as _load_winrm_trust_impl,
    refresh_winrm_trust_store as _refresh_winrm_trust_store_impl,
)
from winrm_command_builders import (
    build_labstation_command as _build_labstation_command_impl,
    build_read_remote_file_command as _build_read_remote_file_command_impl,
    build_remove_remote_file_command as _build_remove_remote_file_command_impl,
    build_write_remote_file_command as _build_write_remote_file_command_impl,
)
from heartbeat_values import (
    choose_wol_mac as _choose_wol_mac_impl,
    extract_nic_candidates_from_heartbeat as _extract_nic_candidates_from_heartbeat_impl,
    normalize_mac as _normalize_mac_impl,
    parse_boolish as _parse_boolish_impl,
)
from heartbeat_values import suggest_mac_from_heartbeat as _suggest_mac_from_heartbeat_impl
from heartbeat_context import HeartbeatContext
from heartbeat_runtime import create_heartbeat_runtime
from winrm_credentials_resolution import (
    credential_ref_for_host as _credential_ref_for_host_impl,
    normalize_credential_ref as _normalize_credential_ref_impl,
)
from host_catalog import (
    catalog_bool as _catalog_bool_impl,
    resolve_addresses as _resolve_addresses_impl,
    validate_winrm_catalog as _validate_winrm_catalog_impl,
)
from wol_defaults import DEFAULT_WOL_PING_TIMEOUT_SECONDS
from station_wake import (
    management_port as _station_management_port,
    management_transport as _station_management_transport,
    station_identity_matches as _station_identity_matches,
    wait_for_station_identity as _wait_for_station_identity,
)
from host_registry import HostRegistry
from fmu_station_enrollment import FmuStationConfig
from host_config_service import (
    load_dynamic_config as _load_dynamic_config_impl,
    load_host_config as _load_host_config_impl,
    resolve_host_secret_refs as _resolve_host_secret_refs_impl,
    update_dynamic_host as _update_dynamic_host_impl,
    upsert_dynamic_host as _upsert_dynamic_host_impl,
    write_dynamic_config as _write_dynamic_config_impl,
)
from host_config_runtime import create_host_config_runtime
from host_config_context import HostConfigContext
from host_reload_service import reload_hosts as _reload_hosts_impl
from host_reload_runtime import create_host_reload_runtime
from host_reload_context import HostReloadContext
from host_inventory_context import HostInventoryContext
from host_inventory_runtime import create_host_inventory_runtime
from host_discovery_values import (
    probe_labstation_http as _probe_labstation_http_impl,
    response_looks_like_labstation as _response_looks_like_labstation_impl,
)
from host_discovery_service import (
    discover_labstation_candidate as _discover_labstation_candidate_impl,
)
from host_discovery_runtime import create_host_discovery_runtime
from host_discovery_context import HostDiscoveryContext
from host_heartbeat_discovery import (
    discover_heartbeat_hint as _discover_heartbeat_hint_impl,
)
from host_heartbeat_paths import (
    build_heartbeat_path_candidates as _build_heartbeat_path_candidates_impl,
    query_labstation_task_heartbeat_path as _query_labstation_task_heartbeat_path_impl,
)
from guacamole_connection_lookup import (
    guacamole_name_candidates as _guacamole_name_candidates_impl,
    normalize_match_key as _normalize_match_key_impl,
    resolve_guacamole_connection as _resolve_guacamole_connection_impl,
)
from guacamole_connection_values import (
    parse_guacamole_selector as _parse_guacamole_selector_impl,
    safe_connection_response as _safe_connection_response_impl,
)
from guacamole_catalog_service import (
    load_guacamole_connections as _load_guacamole_connections_impl,
)
from lab_resolution_composition import create_lab_resolution_composition
from guacamole_runtime import create_guacamole_runtime
from guacamole_context import GuacamoleContext
from guacamole_dsn import build_guacamole_dsn as _build_guacamole_dsn_impl
from ops_dsn import build_ops_dsn as _build_ops_dsn_impl
from datetime_values import (
    as_utc_datetime as _as_utc_datetime_impl,
    to_iso as _to_iso_impl,
)
from input_values import (
    coerce_bool as _coerce_bool_impl,
    normalize_args as _normalize_args_impl,
    parse_bool as _parse_bool_impl,
    parse_recipients as _parse_recipients_impl,
)
from input_context import InputContext
from input_runtime import create_input_runtime
from database_health import database_is_usable as _database_is_usable_impl
from database_context import DatabaseContext
from database_runtime import create_database_runtime
from demo_values import (
    canonical_demo_lab_id as _canonical_demo_lab_id_impl,
    get_mandatory_field as _get_mandatory_field_impl,
)
from demo_readiness_service import build_demo_readiness as _build_demo_readiness_impl
from demo_operations import (
    build_demo_context as _build_demo_context_impl,
    handle_demo_end as _handle_demo_end_impl,
    handle_demo_event as _handle_demo_event_impl,
    handle_demo_start as _handle_demo_start_impl,
    host_is_ready as _demo_host_is_ready_impl,
    operation_completed as _demo_operation_completed_impl,
    record_demo_event as _record_demo_event_impl,
)
from demo_runtime import create_demo_runtime
from demo_context import DemoContext
from host_catalog_io import (
    merge_host_configs as _merge_host_configs_impl,
    read_hosts_config as _read_hosts_config_impl,
)
from wol_service import wol_and_wait as _wol_and_wait_impl
from wol_context import WolContext
from wol_runtime import create_wol_runtime
from network_probe import (
    host_is_up as _host_is_up_impl,
    is_valid_ping_target as _is_valid_ping_target_impl,
    tcp_port_open as _tcp_port_open_impl,
)
from lab_status_probe import CachedLabTargetProber
from fmu_runner_status import CachedFmuRunnerStatus
from lab_status_wake import fetch_latest_wake_operations as _fetch_latest_wake_operations_impl
from operation_persistence import (
    record_reservation_operation as _record_reservation_operation_impl,
)
from notification_service import (
    check_failure_alert as _check_failure_alert_impl,
    notify_critical_failure as _notify_critical_failure_impl,
    send_failure_alert as _send_failure_alert_impl,
    should_send_failure_alert as _should_send_failure_alert_impl,
)
from timeline_service import (
    build_reservation_timeline as _build_reservation_timeline_impl,
    fetch_latest_heartbeat as _fetch_latest_heartbeat_impl,
    sanitize_limit as _sanitize_limit_impl,
    sanitize_offset as _sanitize_offset_impl,
    summarize_phases as _summarize_phases_impl,
)
from timeline_runtime import create_timeline_runtime
from timeline_context import TimelineContext
from local_mode_route import get_local_mode_flag_path as _get_local_mode_flag_path_impl
from guacamole_provision_service import (
    cleanup_expired_temporary_users as _cleanup_guacamole_users_impl,
    delete_temporary_user as _delete_guacamole_user_impl,
    provision_temporary_user as _provision_guacamole_user_impl,
)
from guacamole_provision_route import (
    check_guacamole_provisioner_auth as _check_guacamole_provisioner_auth_impl,
)
from reservation_runtime import create_reservation_orchestrator_class
from reservation_connection_lifecycle import _record_connection_event
from reservation_context import ReservationRuntimeContext
from winrm_runtime import create_winrm_runtime
from station_credentials import (
    delete_ssh_credential as delete_ssh_credential,
    generate_ssh_credential as generate_ssh_credential,
    load_ssh_credential,
    public_ssh_credential as public_ssh_credential,
)
from station_transport_factory import create_station_transport_runtime
from station_shutdown_policy import inspect_shutdown_status
from station_ssh_trust import (
    confirm_ssh_host_key as confirm_ssh_host_key,
    delete_ssh_trust as delete_ssh_trust,
    probe_ssh_host_key as probe_ssh_host_key,
    ssh_trust_status,
)
from winrm_context import WinRMContext
from reservation_operations import (
    handle_reservation_end as _handle_reservation_end_impl,
    handle_reservation_start as _handle_reservation_start_impl,
)
from reservation_lifecycle_runtime import create_reservation_lifecycle_runtime
from reservation_lifecycle_context import ReservationLifecycleContext
from station_lease import resolve_station_dispatch_request
from station_action_policy import StationActionPolicyError, _station_status
from reservation_execution_runtime import create_reservation_execution_runtime
from reservation_execution_context import ReservationExecutionContext
from reservation_steps import (
    perform_command_step as _perform_command_step_impl,
    perform_wake_step as _perform_wake_step_impl,
)
from session_observations import (
    SessionObservations,
    default_retry_delay_seconds as _default_retry_delay_seconds_impl,
)
from session_observation_runtime import create_session_observation_runtime
from session_observation_context import SessionObservationContext
from health_values import build_health_response as _build_health_response_impl
from operation_values import rows_to_operations as _rows_to_operations_impl
from host_provisioning_context import HostProvisioningContext
from host_provisioning_runtime import create_host_provisioning_runtime
from runtime_values import (
    DEFAULT_EVENTS_PATH,
    DEFAULT_HEARTBEAT_PATH,
    DEFAULT_LABSTATION_EXE,
    DEFAULT_LOCAL_MODE_FLAG_PATH,
    ENOUGH_DISCOVERY_SIGNALS,
    GUAC_SELECTOR_RE,
    HOST_NAME_RE,
    HTTP_HEADER_NAME_RE,
    MAC_RE,
    WINRM_CERTIFICATE_EXTENSIONS,
    WINRM_PORT,
    WINRM_TRUST_CERTIFICATE_NAME,
    WINRM_TRUST_METADATA_NAME,
    WINRM_TRUST_PEM_NAME,
    WINRM_TRUST_REF_RE,
)
from secret_values import env_or_secret_file as _env_or_secret_file_impl
from runtime_config import (
    is_lite_gateway as _is_lite_gateway_config_impl,
    load_runtime_paths,
    load_runtime_policy,
    publish_runtime_paths,
    publish_runtime_policy,
)
from runtime_state import (
    create_runtime_state,
    replace_host_registry as _replace_host_registry_impl,
)
from worker_compatibility_runtime import create_worker_compatibility_runtime
from worker_compatibility_context import WorkerCompatibilityContext
from runtime_services import create_runtime_services
from power_runtime_factory import create_power_runtime
from power_reservation_service import (
    execute_reservation_power_phase as _execute_reservation_power_phase_impl,
    host_local_mode_enabled as _host_local_mode_enabled_impl,
    project_power_operation as _project_power_operation_impl,
)
from winrm_credential_store import (
    decrypt_secret as _decrypt_secret_impl,
    encrypt_secret as _encrypt_secret_impl,
    fernet_key_is_usable as _fernet_key_is_usable_impl,
    load_credentials as _load_credentials_store_impl,
    load_fernet as _load_fernet_store_impl,
    read_credentials_store as _read_credentials_store_impl,
    save_credentials as _save_credentials_store_impl,
    write_credentials_store as _write_credentials_store_impl,
)
from credential_runtime import create_credential_runtime
from credential_context import CredentialContext
from scheduler_service import start_scheduler as _start_scheduler_impl
from scheduler_runtime import create_scheduler_runtime
from scheduler_context import SchedulerContext
from power.api import power_bp
from power.models import ValidationError as PowerValidationError
from power.credentials import PowerCredentialStore
from power.persistence import PowerOperationStore
from power.service import PowerRuntime


def wake(mac: str, *, host: str, port: int) -> None:
    """Send a WoL packet across wakeonlan package API versions."""
    sender = getattr(_wakeonlan, "wake", None)
    if callable(sender):
        sender(mac, host=host, port=port)
        return
    _wakeonlan.send_magic_packet(mac, ip_address=host, port=port)


def fetch_latest_wake_operations(connection: Any, lab_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
    """Load the bounded wake evidence used by the public status projection."""
    return _fetch_latest_wake_operations_impl(connection, lab_ids, sql_text=text)


# These aliases are installed by runtime factories below their dependency
# contexts. Keep their callable contracts explicit so static analyzers can
# understand the composition root without evaluating runtime publication.
_env_or_secret_file: Callable[..., str]
_sanitize_log_value: Callable[[Any], str]
_request_id: Callable[[], str]
internal_error_response: Callable[..., Any]
_requires_ops_internal_auth: Callable[[str], bool]
_fetch_latest_heartbeat: Callable[[Any, str], Optional[Dict[str, Any]]]
normalize_match_key: Callable[[Optional[Any]], str]
normalize_winrm_trust_ref: Callable[[Any], str]
handle_reservation_start: Callable[..., Tuple[Dict[str, Any], int]]
handle_reservation_end: Callable[..., Tuple[Dict[str, Any], int]]
_execute_reservation_power_phase: Callable[
    [str, Optional[str], Mapping[str, Any], str, Dict[str, Any]],
    Dict[str, Any],
]
class PerformWakeStep(Protocol):
    def __call__(
        self,
        host: Mapping[str, Any],
        reservation_id: str,
        lab_id: Optional[str],
        options: Dict[str, Any],
        *,
        verify_reachable: Optional[Callable[[Mapping[str, Any]], bool]] = None,
    ) -> Tuple[bool, Dict[str, Any]]: ...


perform_wake_step: PerformWakeStep
normalize_mac: Callable[[Any], str]
load_guacamole_connections: Callable[
    [], Tuple[List[Dict[str, Any]], Optional[str]]
]
parse_guacamole_selector: Callable[..., Any]


def _publish_host_registry(registry: Any) -> None:
    global HOSTS
    HOSTS = registry


_WORKER_COMPATIBILITY_CONTEXT = WorkerCompatibilityContext(
    get_is_lite_gateway_impl=lambda: _is_lite_gateway_config_impl,
    get_environ=lambda: os.environ,
    get_datetime=lambda: datetime,
    get_timezone=lambda: timezone,
    get_hosts=lambda: HOSTS,
    get_jsonify=lambda: jsonify,
    get_hosts_lock=lambda: HOSTS_LOCK,
    get_replace_host_registry_impl=lambda: _replace_host_registry_impl,
    get_reservation_automator=lambda: RESERVATION_AUTOMATOR,
    set_host_registry=_publish_host_registry,
)
_WORKER_COMPATIBILITY_RUNTIME = create_worker_compatibility_runtime(
    _WORKER_COMPATIBILITY_CONTEXT
)
_is_lite_gateway = _WORKER_COMPATIBILITY_RUNTIME.is_lite_gateway
_now_utc = _WORKER_COMPATIBILITY_RUNTIME.now_utc
_replace_host_registry = _WORKER_COMPATIBILITY_RUNTIME.replace_host_registry

_APP_HOOKS_CONTEXT = AppHooksContext(
    get_env_or_secret_file_impl=lambda: _env_or_secret_file_impl,
    get_logger=lambda: logging,
    get_sanitize_log_value_impl=lambda: _sanitize_log_value_impl,
    get_as_utc_datetime_impl=lambda: _as_utc_datetime_impl,
    get_datetime=lambda: datetime,
    get_timezone=lambda: timezone,
    get_request_headers=lambda: request.headers,
    get_request_path=lambda: request.path,
    get_request_id_from_headers_impl=lambda: _request_id_from_headers_impl,
    get_internal_error_response_impl=lambda: _internal_error_response_impl,
    get_request_id=lambda: _request_id,
    get_sanitize_log_value=lambda: _sanitize_log_value,
    get_handle_unexpected_exception_impl=lambda: _handle_unexpected_exception_impl,
    get_internal_error_response=lambda: internal_error_response,
    get_requires_ops_internal_auth_impl=lambda: _requires_ops_internal_auth_impl,
    get_check_ops_internal_auth_impl=lambda: _check_ops_internal_auth_impl,
    get_ops_internal_auth_header=lambda: OPS_INTERNAL_AUTH_HEADER,
    get_ops_internal_auth_token=lambda: OPS_INTERNAL_AUTH_TOKEN,
    get_requires_ops_internal_auth=lambda: _requires_ops_internal_auth,
    get_jsonify=lambda: jsonify,
)
_APP_HOOKS_RUNTIME = create_app_hooks_runtime(_APP_HOOKS_CONTEXT)
_env_or_secret_file = _APP_HOOKS_RUNTIME.env_or_secret_file
_sanitize_log_value = _APP_HOOKS_RUNTIME.sanitize_log_value
_as_utc_datetime = _APP_HOOKS_RUNTIME.as_utc_datetime
_parse_reservation_datetime = _APP_HOOKS_RUNTIME.parse_reservation_datetime
_request_id = _APP_HOOKS_RUNTIME.request_id
internal_error_response = _APP_HOOKS_RUNTIME.internal_error_response
_requires_ops_internal_auth = _APP_HOOKS_RUNTIME.requires_ops_internal_auth


_RUNTIME_PATHS = load_runtime_paths(
    environ=os.environ,
    secret_loader=_env_or_secret_file,
    default_config_path=os.path.join(os.path.dirname(__file__), "hosts.json"),
)
# These names are populated from the immutable runtime snapshot below. Keep
# their public types visible to static analyzers that cannot evaluate the
# dynamic namespace publication performed by ``publish_runtime_paths``.
CONFIG_PATH: str
DYNAMIC_CONFIG_PATH: str
OPS_CREDENTIALS_PATH: str
OPS_WINRM_TRUST_PATH: str
POWER_CONFIG_PATH: str
POWER_STATUS_CACHE_SECONDS: float
MYSQL_DSN: Optional[str]
GUACAMOLE_MYSQL_DSN: Optional[str]
OPS_MYSQL_DATABASE: Optional[str]
GUACAMOLE_MYSQL_DATABASE: Optional[str]
MYSQL_HOSTNAME: str
MYSQL_PORT: int
OPS_MYSQL_USER: str
OPS_MYSQL_PASSWORD: str
GUACAMOLE_MYSQL_USER: str
GUACAMOLE_MYSQL_PASSWORD: str
publish_runtime_paths(_RUNTIME_PATHS, globals())


_INPUT_CONTEXT = InputContext(
    coerce_bool=LiveCallable(globals(), '_coerce_bool_impl', _coerce_bool_impl),
    parse_bool=LiveCallable(globals(), '_parse_bool_impl', _parse_bool_impl),
    normalize_args=lambda value, default=None: _normalize_args_impl(value, default),
    parse_recipients=lambda value, default=None: _parse_recipients_impl(value, default),
)
_INPUT_RUNTIME = create_input_runtime(_INPUT_CONTEXT)
_coerce_bool = _INPUT_RUNTIME.coerce_bool
parse_bool = _INPUT_RUNTIME.parse_bool
normalize_args = _INPUT_RUNTIME.normalize_args
parse_recipients = _INPUT_RUNTIME.parse_recipients


_RUNTIME_POLICY = load_runtime_policy(
    environ=os.environ,
    secret_loader=_env_or_secret_file,
    parse_recipients=parse_recipients,
    http_header_pattern=HTTP_HEADER_NAME_RE,
    is_lite=_is_lite_gateway,
    log_error=logging.error,
)
# ``publish_runtime_policy`` preserves the worker's historical module-level
# names, so declare the values used by callers and tests for type checkers.
DEMO_USER: str
DEMO_LAB_ID: str
DEMO_CONNECTION_ID: str
DEMO_HEARTBEAT_MAX_AGE_SECONDS: int
LAB_STATUS_HEARTBEAT_MAX_AGE_SECONDS: int
LAB_STATUS_TARGET_PROBE_TIMEOUT_SECONDS: float
LAB_STATUS_TARGET_PROBE_CACHE_SECONDS: float
FMU_STATUS_URL: str
FMU_STATUS_TIMEOUT_SECONDS: float
FMU_STATUS_CACHE_SECONDS: float
FMU_STATUS_BACKEND: str
FMU_STATUS_STATION_HOST: str
FMU_STATUS_STATION_BASE_URL: str
DEMO_OPERATION_ID_RE: Pattern[str]
DEMO_EVENT_ACTIONS: Dict[str, str]
GUACAMOLE_TEMP_USER_CLEANUP_ENABLED: bool
GUACAMOLE_TEMP_USER_CLEANUP_INTERVAL_SECONDS: int
GUACAMOLE_PROVISIONER_TOKEN: str
GUACAMOLE_PROVISIONER_TOKEN_HEADER: str
WINRM_READ_TIMEOUT: int
WINRM_OPERATION_TIMEOUT: int
WINRM_ALLOWED_TRANSPORTS: Set[str]
WINRM_MANAGEMENT_CIDRS: List[str]
ALLOWED_WINRM_COMMANDS: Set[str]
TIMELINE_MAX_LIMIT: int
TIMELINE_DEFAULT_LIMIT: int
TIMELINE_PHASE_LOOKBACK: int
NOTIFICATION_SERVICE_URL: str
NOTIFICATION_SERVICE_ACCESS_TOKEN_HEADER: str
NOTIFICATION_SERVICE_ACCESS_TOKEN: str
NOTIFICATION_SERVICE_GATEWAY_ID: str
NOTIFICATION_SERVICE_ENABLED: bool
NOTIFICATION_SERVICE_RETRY_ATTEMPTS: int
NOTIFICATION_SERVICE_RETRY_BACKOFF_SECONDS: int
NOTIFICATION_SERVICE_RECIPIENTS: List[str]
OPS_ALERT_FAILURE_THRESHOLD: int
OPS_ALERT_WINDOW_SECONDS: int
OPS_ALERT_COOLDOWN_SECONDS: int
ACCESS_AUDIT_URL: str
SESSION_OBSERVER_GATEWAY_ID: str
SESSION_OBSERVER_SIGNING_SECRET: str
SESSION_OBSERVATION_OUTBOX_ENABLED: bool
SESSION_OBSERVATION_OUTBOX_INTERVAL_SECONDS: int
SESSION_OBSERVATION_OUTBOX_BATCH_SIZE: int
SESSION_OBSERVATION_OUTBOX_MAX_ATTEMPTS: int
SESSION_OBSERVATION_OUTBOX_REQUEST_TIMEOUT_SECONDS: int
SESSION_OBSERVATION_INGEST_TOKEN: str
OPS_INTERNAL_AUTH_TOKEN: str
OPS_INTERNAL_AUTH_HEADER: str
GUAC_ADMIN_USER: str
GUAC_ADMIN_PASS: str
GUAC_API_URL: str
GUAC_TOKEN_REVOCATION_INTERVAL_SECONDS: int
GUAC_TOKEN_REVOCATION_MAX_ATTEMPTS: int
GUACAMOLE_HISTORY_LOOKBACK_SECONDS: int
GUACAMOLE_HISTORY_RECONCILIATION_RETENTION_SECONDS: int
HEARTBEAT_SSE_INTERVAL_SECONDS: int
WAKE_OPS_ENABLED: bool
WAKE_OPS_INTERVAL_SECONDS: int
GATEWAY_TIMEZONE: str
DISCOVERY_TIMEOUT_SECONDS: float
DISCOVERY_LABSTATION_PORTS: List[int]
DISCOVERY_LABSTATION_PATHS: List[str]
DISCOVERY_HEARTBEAT_PATHS: List[str]
publish_runtime_policy(_RUNTIME_POLICY, globals())
# Keep the dynamically published values explicit for static analyzers.  The
# module-level names remain part of the worker's existing test/runtime seam.
ALLOWED_WINRM_COMMANDS = _RUNTIME_POLICY.allowed_winrm_commands
LAB_STATUS_HEARTBEAT_MAX_AGE_SECONDS = _RUNTIME_POLICY.lab_status_heartbeat_max_age_seconds
SESSION_OBSERVATION_INGEST_TOKEN = _RUNTIME_POLICY.session_observation_ingest_token
LAB_STATUS_TARGET_PROBE_TIMEOUT_SECONDS = _RUNTIME_POLICY.lab_status_target_probe_timeout_seconds
LAB_STATUS_TARGET_PROBE_CACHE_SECONDS = _RUNTIME_POLICY.lab_status_target_probe_cache_seconds
FMU_STATUS_URL = _RUNTIME_POLICY.fmu_status_url
FMU_STATUS_TIMEOUT_SECONDS = _RUNTIME_POLICY.fmu_status_timeout_seconds
FMU_STATUS_CACHE_SECONDS = _RUNTIME_POLICY.fmu_status_cache_seconds
FMU_STATUS_BACKEND = _RUNTIME_POLICY.fmu_status_backend
FMU_STATUS_STATION_HOST = _RUNTIME_POLICY.fmu_status_station_host
FMU_STATUS_STATION_BASE_URL = _RUNTIME_POLICY.fmu_status_station_base_url
FMU_STATION_INTERNAL_TOKEN = _env_or_secret_file("FMU_STATION_INTERNAL_TOKEN")
CAMERA_RELAY_URL = os.getenv("CAMERA_RELAY_URL", "http://camera-relay:8080")
# The Ops Worker is intentionally not a public API. OpenResty authenticates
# the operator at the edge and injects this separate, gateway-local credential.
OPS_INTERNAL_AUTH_TOKEN = _RUNTIME_POLICY.ops_internal_auth_token
OPS_INTERNAL_AUTH_HEADER = _RUNTIME_POLICY.ops_internal_auth_header
GUAC_ADMIN_USER = _RUNTIME_POLICY.guac_admin_user
GUAC_ADMIN_PASS = _RUNTIME_POLICY.guac_admin_pass
GUAC_API_URL = _RUNTIME_POLICY.guac_api_url
GUAC_TOKEN_REVOCATION_INTERVAL_SECONDS = _RUNTIME_POLICY.guac_token_revocation_interval_seconds
GUAC_TOKEN_REVOCATION_MAX_ATTEMPTS = _RUNTIME_POLICY.guac_token_revocation_max_attempts
GUACAMOLE_HISTORY_LOOKBACK_SECONDS = _RUNTIME_POLICY.guacamole_history_lookback_seconds
GUACAMOLE_HISTORY_RECONCILIATION_RETENTION_SECONDS = _RUNTIME_POLICY.guacamole_history_reconciliation_retention_seconds
HEARTBEAT_SSE_INTERVAL_SECONDS = _RUNTIME_POLICY.heartbeat_sse_interval_seconds
DISCOVERY_TIMEOUT_SECONDS = _RUNTIME_POLICY.discovery_timeout_seconds
DISCOVERY_LABSTATION_PORTS = _RUNTIME_POLICY.discovery_labstation_ports
DISCOVERY_LABSTATION_PATHS = _RUNTIME_POLICY.discovery_labstation_paths
DISCOVERY_HEARTBEAT_PATHS = _RUNTIME_POLICY.discovery_heartbeat_paths
_FERNET: Optional[Fernet] = None


def _set_cached_fernet(value: Optional[Fernet]) -> None:
    global _FERNET
    _FERNET = value


APP = create_app(
    __name__,
    internal_error_response=lambda context, exc: internal_error_response(context, exc),
    internal_auth_token=lambda: OPS_INTERNAL_AUTH_TOKEN,
    internal_auth_header=lambda: OPS_INTERNAL_AUTH_HEADER,
    requires_internal_auth=_requires_ops_internal_auth,
)


_CREDENTIAL_CONTEXT = CredentialContext(
    load_fernet_impl=LiveCallable(globals(), '_load_fernet_store_impl', _load_fernet_store_impl),
    get_cached_fernet=lambda: _FERNET,
    set_cached_fernet=_set_cached_fernet,
    get_load_fernet=lambda: _load_fernet,
    get_read_secret=lambda: _env_or_secret_file,
    get_fernet_factory=lambda: Fernet,
    normalize_credential_ref=LiveCallable(globals(), '_normalize_credential_ref_impl', _normalize_credential_ref_impl),
    credential_ref_for_host=LiveCallable(globals(), '_credential_ref_for_host_impl', _credential_ref_for_host_impl),
    read_credentials_store_impl=LiveCallable(globals(), '_read_credentials_store_impl', _read_credentials_store_impl),
    get_credentials_path=lambda: OPS_CREDENTIALS_PATH,
    write_credentials_store_impl=LiveCallable(globals(), '_write_credentials_store_impl', _write_credentials_store_impl),
    save_credentials_impl=LiveCallable(globals(), '_save_credentials_store_impl', _save_credentials_store_impl),
    load_credentials_impl=LiveCallable(globals(), '_load_credentials_store_impl', _load_credentials_store_impl),
    fernet_key_is_usable_impl=LiveCallable(globals(), '_fernet_key_is_usable_impl', _fernet_key_is_usable_impl),
    get_logger=lambda: logging,
)
_CREDENTIAL_RUNTIME = create_credential_runtime(_CREDENTIAL_CONTEXT)
_load_fernet = _CREDENTIAL_RUNTIME.load_fernet
normalize_credential_ref = _CREDENTIAL_RUNTIME.normalize_credential_ref
credential_ref_for_host = _CREDENTIAL_RUNTIME.credential_ref_for_host
save_winrm_credentials = _CREDENTIAL_RUNTIME.save_winrm_credentials
load_winrm_credentials = _CREDENTIAL_RUNTIME.load_winrm_credentials
winrm_credentials_configured = _CREDENTIAL_RUNTIME.winrm_credentials_configured


def station_credentials_configured(credential_ref: str, transport: str = "winrm") -> bool:
    """Check credential readiness for the selected management protocol."""
    if str(transport).lower() == "ssh":
        return load_ssh_credential(credential_ref) is not None
    return winrm_credentials_configured(credential_ref)
fernet_key_is_usable = _CREDENTIAL_RUNTIME.fernet_key_is_usable


WINRM_CERTIFICATE_MAX_BYTES = _WINRM_CERTIFICATE_MAX_BYTES_DEFAULT


_WINRM_TRUST_CONTEXT = WinRMTrustContext(
    normalize_winrm_trust_ref=lambda value: _normalize_trust_ref_impl(
        value,
        secure_filename=secure_filename,
        trust_ref_pattern=WINRM_TRUST_REF_RE,
    ),
    trust_http_status=LiveCallable(globals(), '_trust_http_status_impl', _trust_http_status_impl),
    winrm_trust_error_payload=lambda host_name, code: _build_winrm_trust_error_payload_impl(
        host_name,
        code,
        request_id=_request_id,
        trust_error_messages=WINRM_TRUST_ERROR_MESSAGES,
    ),
    winrm_trust_ref_for_host=lambda host: _trust_ref_for_host_impl(
        host,
        normalize_ref=normalize_winrm_trust_ref,
    ),
    winrm_trust_root=lambda: _resolve_trust_root_impl(
        OPS_WINRM_TRUST_PATH,
        realpath=os.path.realpath,
        abspath=os.path.abspath,
        trust_error_type=WinRMTrustError,
        invalid_message=WINRM_CERTIFICATE_INVALID_MESSAGE,
    ),
    winrm_trust_file_path=lambda host, filename: _resolve_trust_file_path_impl(
        host,
        filename,
        root=_winrm_trust_root(),
        trust_ref_for_host=winrm_trust_ref_for_host,
        resolve_path=_resolve_winrm_trust_file_path,
    ),
    winrm_trust_certificate_path=lambda host: _winrm_trust_file_path(
        host,
        WINRM_TRUST_CERTIFICATE_NAME,
    ),
    winrm_trust_pem_path=lambda host: _winrm_trust_file_path(
        host,
        WINRM_TRUST_PEM_NAME,
    ),
    parse_winrm_certificate=lambda path: _read_trust_certificate_impl(
        path,
        max_bytes=WINRM_CERTIFICATE_MAX_BYTES,
        parse_certificate_bytes=_parse_winrm_certificate_bytes,
    ),
    parse_winrm_certificate_bytes=lambda raw: _parse_winrm_certificate_bytes_impl(
        raw,
        max_bytes=WINRM_CERTIFICATE_MAX_BYTES,
    ),
    winrm_trust_metadata_path=lambda host: _winrm_trust_file_path(
        host,
        WINRM_TRUST_METADATA_NAME,
    ),
    write_winrm_trust_bytes=LiveCallable(globals(), '_write_trust_bytes_impl', _write_trust_bytes_impl),
    read_winrm_trust_metadata=lambda host: _read_trust_metadata_file(
        _winrm_trust_metadata_path(host)
    ),
    write_winrm_trust_metadata=lambda host, metadata: _write_trust_metadata_file(
        _winrm_trust_metadata_path(host),
        metadata,
        write_bytes=_write_winrm_trust_bytes,
    ),
    validate_winrm_certificate=lambda certificate, host: _validate_winrm_certificate_impl(
        certificate,
        host,
        winrm_trust_ref_for_host(host),
        certificate_matches_host=_certificate_matches_host,
        certificate_metadata=_winrm_certificate_metadata,
        trust_error_messages=WINRM_TRUST_ERROR_MESSAGES,
        invalid_message=WINRM_CERTIFICATE_INVALID_MESSAGE,
    ),
    read_winrm_certificate_upload=lambda: _read_certificate_upload_impl(
        files=request.files,
        content_length=request.content_length,
        body_reader=lambda: request.get_data(cache=False, as_text=False),
        max_bytes=WINRM_CERTIFICATE_MAX_BYTES,
        allowed_extensions=WINRM_CERTIFICATE_EXTENSIONS,
        secure_filename=secure_filename,
        trust_error_type=WinRMTrustError,
        required_code="WINRM_CERTIFICATE_REQUIRED",
        required_message=WINRM_CERTIFICATE_REQUIRED_MESSAGE,
        invalid_code="WINRM_TRUST_INVALID",
        invalid_message=WINRM_CERTIFICATE_INVALID_MESSAGE,
    ),
    winrm_trust_request_value=lambda name: _trust_request_value_impl(
        name,
        form=request.form,
        is_json=request.is_json,
        json_payload=request.get_json(silent=True) if request.is_json else None,
    ),
    winrm_certificate_response_metadata=lambda certificate, host, input_format: _certificate_response_metadata_impl(
        certificate,
        host,
        input_format,
        trust_ref_for_host=winrm_trust_ref_for_host,
        certificate_metadata=_winrm_certificate_metadata,
    ),
    store_winrm_trust_certificate=lambda host, certificate: _store_trust_certificate_impl(
        host,
        certificate,
        response_metadata=_winrm_certificate_response_metadata,
        write_bytes=_write_winrm_trust_bytes,
        certificate_path_for_host=winrm_trust_certificate_path,
        write_metadata=_write_winrm_trust_metadata,
        materialize_pem=_materialize_winrm_pem,
        inspect_trust=inspect_winrm_trust,
        format_datetime=_format_certificate_datetime,
        now=lambda: datetime.now(timezone.utc),
    ),
    delete_winrm_trust_certificate=lambda host: _delete_trust_certificate_impl(
        host,
        file_path_for_host=_winrm_trust_file_path,
        certificate_name=WINRM_TRUST_CERTIFICATE_NAME,
        pem_name=WINRM_TRUST_PEM_NAME,
        metadata_name=WINRM_TRUST_METADATA_NAME,
        delete_files=_delete_trust_files_impl,
    ),
    materialize_winrm_pem=lambda host, certificate: _materialize_trust_pem_impl(
        winrm_trust_pem_path(host),
        certificate,
        max_bytes=WINRM_CERTIFICATE_MAX_BYTES,
    ),
    inspect_winrm_trust=lambda host: _inspect_winrm_trust_impl(
        host,
        trust_ref_for_host=winrm_trust_ref_for_host,
        certificate_path_for_host=winrm_trust_certificate_path,
        is_file=os.path.isfile,
        parse_certificate=_parse_winrm_certificate,
        materialize_pem=_materialize_winrm_pem,
        certificate_metadata=_winrm_certificate_metadata,
        read_metadata=_read_winrm_trust_metadata,
        validate_certificate=_validate_winrm_certificate,
        format_datetime=_format_certificate_datetime,
        now=lambda: datetime.now(timezone.utc),
        trust_error_type=WinRMTrustError,
    ),
    load_winrm_trust=lambda host: _load_winrm_trust_impl(
        host,
        inspect_trust=inspect_winrm_trust,
        pem_path_for_host=winrm_trust_pem_path,
        required_code=WINRM_TRUST_REQUIRED_CODE,
        required_message=WINRM_TRUST_REQUIRED_MESSAGE,
        expired_message=WINRM_CERTIFICATE_EXPIRED_MESSAGE,
        not_yet_valid_message=WINRM_CERTIFICATE_NOT_YET_VALID_MESSAGE,
        trust_error_messages=WINRM_TRUST_ERROR_MESSAGES,
        invalid_message=WINRM_CERTIFICATE_INVALID_MESSAGE,
    ),
    refresh_winrm_trust_store=lambda hosts: _refresh_winrm_trust_store_impl(
        hosts,
        _winrm_trust_root(),
        trust_ref_for_host=winrm_trust_ref_for_host,
        inspect_trust=inspect_winrm_trust,
        sanitize_log_value=_sanitize_log_value,
        logger=logging,
    ),
)
_WINRM_TRUST_RUNTIME = create_winrm_trust_runtime(_WINRM_TRUST_CONTEXT)
_winrm_trust_http_status = _WINRM_TRUST_RUNTIME.trust_http_status
_winrm_trust_error_payload = _WINRM_TRUST_RUNTIME.winrm_trust_error_payload
normalize_winrm_trust_ref = _WINRM_TRUST_RUNTIME.normalize_winrm_trust_ref
winrm_trust_ref_for_host = _WINRM_TRUST_RUNTIME.winrm_trust_ref_for_host
_winrm_trust_root = _WINRM_TRUST_RUNTIME.winrm_trust_root
_winrm_trust_file_path = _WINRM_TRUST_RUNTIME.winrm_trust_file_path
winrm_trust_certificate_path = _WINRM_TRUST_RUNTIME.winrm_trust_certificate_path
winrm_trust_pem_path = _WINRM_TRUST_RUNTIME.winrm_trust_pem_path
_parse_winrm_certificate = _WINRM_TRUST_RUNTIME.parse_winrm_certificate
_parse_winrm_certificate_bytes = _WINRM_TRUST_RUNTIME.parse_winrm_certificate_bytes
_winrm_trust_metadata_path = _WINRM_TRUST_RUNTIME.winrm_trust_metadata_path
_write_winrm_trust_bytes = _WINRM_TRUST_RUNTIME.write_winrm_trust_bytes
_read_winrm_trust_metadata = _WINRM_TRUST_RUNTIME.read_winrm_trust_metadata
_write_winrm_trust_metadata = _WINRM_TRUST_RUNTIME.write_winrm_trust_metadata
_validate_winrm_certificate = _WINRM_TRUST_RUNTIME.validate_winrm_certificate
_read_winrm_certificate_upload = _WINRM_TRUST_RUNTIME.read_winrm_certificate_upload
_fetch_winrm_peer_certificate = _fetch_winrm_peer_certificate_impl
_winrm_trust_request_value = _WINRM_TRUST_RUNTIME.winrm_trust_request_value
_winrm_certificate_response_metadata = _WINRM_TRUST_RUNTIME.winrm_certificate_response_metadata
_store_winrm_trust_certificate = _WINRM_TRUST_RUNTIME.store_winrm_trust_certificate
_delete_winrm_trust_certificate = _WINRM_TRUST_RUNTIME.delete_winrm_trust_certificate
_materialize_winrm_pem = _WINRM_TRUST_RUNTIME.materialize_winrm_pem
inspect_winrm_trust = _WINRM_TRUST_RUNTIME.inspect_winrm_trust
load_winrm_trust = _WINRM_TRUST_RUNTIME.load_winrm_trust
refresh_winrm_trust_store = _WINRM_TRUST_RUNTIME.refresh_winrm_trust_store


_HOST_CONFIG_CONTEXT = HostConfigContext(
    read_hosts_config_impl=lambda path, missing_ok=True: _read_hosts_config_impl(
        path,
        missing_ok,
    ),
    merge_host_configs_impl=LiveCallable(globals(), '_merge_host_configs_impl', _merge_host_configs_impl),
    resolve_host_secret_refs_impl=LiveCallable(globals(), '_resolve_host_secret_refs_impl', _resolve_host_secret_refs_impl),
    get_credential_ref_for_host=lambda: credential_ref_for_host,
    get_credentials_configured=lambda: station_credentials_configured,
    get_logger=lambda: logging,
    catalog_bool_impl=LiveCallable(globals(), '_catalog_bool_impl', _catalog_bool_impl),
    resolve_addresses_impl=LiveCallable(globals(), '_resolve_addresses_impl', _resolve_addresses_impl),
    get_ip_address=lambda: ipaddress.ip_address,
    get_getaddrinfo=lambda: socket.getaddrinfo,
    validate_winrm_catalog_impl=LiveCallable(globals(), '_validate_winrm_catalog_impl', _validate_winrm_catalog_impl),
    get_management_cidrs=lambda: WINRM_MANAGEMENT_CIDRS,
    get_winrm_port=lambda: WINRM_PORT,
    get_trust_ref_pattern=lambda: WINRM_TRUST_REF_RE,
    get_catalog_bool=lambda: _catalog_bool,
    get_resolved_addresses=lambda: _resolved_addresses,
    load_host_config_impl=LiveCallable(globals(), '_load_host_config_impl', _load_host_config_impl),
    get_config_path=lambda: CONFIG_PATH,
    get_dynamic_config_path=lambda: DYNAMIC_CONFIG_PATH,
    get_read_hosts_config=lambda: read_hosts_config,
    get_merge_host_configs=lambda: merge_host_configs,
    get_validate_winrm_catalog=lambda: validate_winrm_catalog,
    get_resolve_host_secret_refs=lambda: resolve_host_secret_refs,
    build_ops_dsn_impl=LiveCallable(globals(), '_build_ops_dsn_impl', _build_ops_dsn_impl),
    get_mysql_dsn=lambda: MYSQL_DSN,
    get_ops_mysql_user=lambda: OPS_MYSQL_USER,
    get_ops_mysql_password=lambda: OPS_MYSQL_PASSWORD,
    get_ops_mysql_database=lambda: OPS_MYSQL_DATABASE,
    get_mysql_hostname=lambda: MYSQL_HOSTNAME,
    get_mysql_port=lambda: MYSQL_PORT,
    get_url_create=lambda: URL.create,
    build_guacamole_dsn_impl=LiveCallable(globals(), '_build_guacamole_dsn_impl', _build_guacamole_dsn_impl),
    get_guacamole_dsn=lambda: GUACAMOLE_MYSQL_DSN,
    get_guacamole_user=lambda: GUACAMOLE_MYSQL_USER,
    get_guacamole_password=lambda: GUACAMOLE_MYSQL_PASSWORD,
    get_guacamole_database=lambda: GUACAMOLE_MYSQL_DATABASE,
    get_parse_url=lambda: make_url,
    get_load_dynamic_config=lambda: load_dynamic_config,
    get_write_dynamic_config=lambda: write_dynamic_config,
    load_dynamic_config_impl=LiveCallable(globals(), '_load_dynamic_config_impl', _load_dynamic_config_impl),
    write_dynamic_config_impl=LiveCallable(globals(), '_write_dynamic_config_impl', _write_dynamic_config_impl),
    get_path_dirname=lambda: os.path.dirname,
    get_make_dirs=lambda: os.makedirs,
    get_open_file=lambda: open,
    get_dump_json=lambda: json.dump,
    get_replace_file=lambda: os.replace,
    upsert_dynamic_host_impl=LiveCallable(globals(), '_upsert_dynamic_host_impl', _upsert_dynamic_host_impl),
    get_normalize_match_key=lambda: normalize_match_key,
    get_sanitize_host_name=lambda: sanitize_host_name,
    get_normalize_mac=lambda: normalize_mac,
    get_host_get=lambda: HOSTS.get,
    update_dynamic_host_impl=LiveCallable(globals(), '_update_dynamic_host_impl', _update_dynamic_host_impl),
)
_HOST_CONFIG_RUNTIME = create_host_config_runtime(_HOST_CONFIG_CONTEXT)
read_hosts_config = _HOST_CONFIG_RUNTIME.read_hosts_config
merge_host_configs = _HOST_CONFIG_RUNTIME.merge_host_configs
resolve_host_secret_refs = _HOST_CONFIG_RUNTIME.resolve_host_secret_refs
_catalog_bool = _HOST_CONFIG_RUNTIME.catalog_bool
_resolved_addresses = _HOST_CONFIG_RUNTIME.resolved_addresses
validate_winrm_catalog = _HOST_CONFIG_RUNTIME.validate_winrm_catalog
load_config = _HOST_CONFIG_RUNTIME.load_config
build_ops_dsn = _HOST_CONFIG_RUNTIME.build_ops_dsn
build_guacamole_dsn = _HOST_CONFIG_RUNTIME.build_guacamole_dsn
load_dynamic_config = _HOST_CONFIG_RUNTIME.load_dynamic_config
write_dynamic_config = _HOST_CONFIG_RUNTIME.write_dynamic_config
upsert_dynamic_host = _HOST_CONFIG_RUNTIME.upsert_dynamic_host
update_dynamic_host = _HOST_CONFIG_RUNTIME.update_dynamic_host


_RUNTIME_STATE = create_runtime_state(
    load_hosts=load_config,
    registry_factory=HostRegistry,
    build_ops_dsn=build_ops_dsn,
    build_guacamole_dsn=build_guacamole_dsn,
    create_engine=create_engine,
)
HOSTS = _RUNTIME_STATE.hosts
HOSTS_LOCK = _RUNTIME_STATE.hosts_lock
DB_ENGINE: Optional[Engine] = _RUNTIME_STATE.db_engine
GUACAMOLE_DB_ENGINE: Optional[Engine] = _RUNTIME_STATE.guacamole_db_engine


_HEARTBEAT_CONTEXT = HeartbeatContext(
    parse_datetime=lambda value: datetime.fromisoformat(value),
    utc_timezone=timezone.utc,
    now=lambda: datetime.now(timezone.utc),
    sql_text=text,
    json_dumps=json.dumps,
    read_remote_file=lambda *args, **kwargs: read_remote_file(*args, **kwargs),
    get_db_engine=lambda: DB_ENGINE,
    sync_lab_to_basyx=LiveCallable(globals(), 'aas_generator.sync_lab_to_basyx', aas_generator.sync_lab_to_basyx),
    resolve_lab_ids_for_host=lambda host: resolve_lab_ids_for_host(host),
    get_logger=lambda: logging,
    get_host_registry=lambda: HOSTS,
    get_persist_heartbeat=lambda *args, **kwargs: persist_heartbeat(*args, **kwargs),
    get_poll_heartbeat=lambda *args, **kwargs: poll_heartbeat(*args, **kwargs),
    fetch_latest_heartbeat=lambda *args, **kwargs: _fetch_latest_heartbeat(
        *args,
        **kwargs,
    ),
    trust_error_type=WinRMTrustError,
    missing_credentials_predicate=LiveCallable(globals(), 'is_missing_winrm_credentials_error', is_missing_winrm_credentials_error),
    trust_error_payload=lambda host_name, code: _winrm_trust_error_payload(host_name, code),
    request_id=lambda: _request_id(),
    sanitize_log_value=lambda value: _sanitize_log_value(value),
    credentials_required_message=WINRM_CREDENTIALS_REQUIRED_MESSAGE,
    heartbeat_interval_seconds=HEARTBEAT_SSE_INTERVAL_SECONDS,
    sleep=LiveCallable(globals(), 'time.sleep', time.sleep),
)
_HEARTBEAT_RUNTIME = create_heartbeat_runtime(_HEARTBEAT_CONTEXT)
to_utc = _HEARTBEAT_RUNTIME.to_utc


_WINRM_CONTEXT = WinRMContext(
    get_winrm_port=lambda: WINRM_PORT,
    get_allowed_transports=lambda: WINRM_ALLOWED_TRANSPORTS,
    coerce_bool=lambda value: _coerce_bool(value),
    get_credential_ref_for_host=lambda host: credential_ref_for_host(host),
    get_load_credentials=lambda reference: load_winrm_credentials(reference),
    get_credentials_required_message=lambda: WINRM_CREDENTIALS_REQUIRED_MESSAGE,
    get_load_trust=lambda host: load_winrm_trust(host),
    get_session_factory=lambda: LiveCallable(globals(), 'winrm.Session', winrm.Session),
    get_ssl_error_type=lambda: requests.exceptions.SSLError,
    get_trust_error_type=lambda: WinRMTrustError,
    tls_error_code="WINRM_TLS_FAILED",
    tls_error_message=WINRM_TLS_FAILED_MESSAGE,
    get_default_executable=lambda: DEFAULT_LABSTATION_EXE,
    get_read_timeout_sec=lambda: WINRM_READ_TIMEOUT,
    get_operation_timeout_sec=lambda: WINRM_OPERATION_TIMEOUT,
    get_logger=lambda: logging,
    clock=LiveCallable(globals(), 'time.time', time.time),
    get_resolve_credentials=lambda: _winrm_credentials,
    get_resolve_policy=lambda: _winrm_connection_policy,
    get_create_session=lambda: create_winrm_session,
    get_run_method=lambda: run_winrm_method,
    get_build_labstation_command=lambda: _build_labstation_command_impl,
    get_build_read_remote_file_command=lambda: _build_read_remote_file_command_impl,
    get_build_write_remote_file_command=lambda: _build_write_remote_file_command_impl,
    get_build_remove_remote_file_command=lambda: _build_remove_remote_file_command_impl,
)
_WINRM_RUNTIME = create_winrm_runtime(_WINRM_CONTEXT)
_winrm_connection_policy = _WINRM_RUNTIME.winrm_connection_policy
_winrm_credentials = _WINRM_RUNTIME.winrm_credentials
create_winrm_session = _WINRM_RUNTIME.create_winrm_session
run_winrm_method = _WINRM_RUNTIME.run_winrm_method
run_labstation_command = _WINRM_RUNTIME.run_labstation_command
run_remote_powershell = _WINRM_RUNTIME.run_remote_powershell
read_remote_file = _WINRM_RUNTIME.read_remote_file
write_remote_file = _WINRM_RUNTIME.write_remote_file
remove_remote_file = _WINRM_RUNTIME.remove_remote_file


_STATION_TRANSPORT_RUNTIME = create_station_transport_runtime(
    run_winrm_command=_WINRM_RUNTIME.run_labstation_command,
    read_winrm_file=_WINRM_RUNTIME.read_remote_file,
    write_winrm_file=_WINRM_RUNTIME.write_remote_file,
    remove_winrm_file=_WINRM_RUNTIME.remove_remote_file,
    run_winrm_powershell=_WINRM_RUNTIME.run_remote_powershell,
)
run_station_command = _STATION_TRANSPORT_RUNTIME.execute
run_labstation_command = run_station_command
write_station_secret = _STATION_TRANSPORT_RUNTIME.write_secret
clear_station_secret = _STATION_TRANSPORT_RUNTIME.clear_secret
read_station_artifact = _STATION_TRANSPORT_RUNTIME.read_artifact
probe_station = _STATION_TRANSPORT_RUNTIME.probe
write_station_secret = _STATION_TRANSPORT_RUNTIME.write_secret
read_remote_file = _STATION_TRANSPORT_RUNTIME.read_remote_file
write_remote_file = _STATION_TRANSPORT_RUNTIME.write_remote_file
remove_remote_file = _STATION_TRANSPORT_RUNTIME.remove_remote_file


get_local_mode_flag_path = _get_local_mode_flag_path_impl


persist_heartbeat = _HEARTBEAT_RUNTIME.persist_heartbeat


_DATABASE_CONTEXT = DatabaseContext(
    database_is_usable=LiveCallable(globals(), '_database_is_usable_impl', _database_is_usable_impl),
    get_sql_text=lambda: text,
    get_logger=lambda: logging,
)
_DATABASE_RUNTIME = create_database_runtime(_DATABASE_CONTEXT)
database_is_usable = _DATABASE_RUNTIME.database_is_usable

_RESERVATION_EXECUTION_CONTEXT = ReservationExecutionContext(
    record_reservation_operation_impl=LiveCallable(globals(), '_record_reservation_operation_impl', _record_reservation_operation_impl),
    get_db_engine=lambda: DB_ENGINE,
    get_now_utc=lambda: _now_utc,
    get_sql_text=lambda: text,
    get_json_dumps=lambda: json.dumps,
    get_check_failure_alert=lambda: _check_failure_alert,
    check_failure_alert_impl=LiveCallable(globals(), '_check_failure_alert_impl', _check_failure_alert_impl),
    get_logger=lambda: logging,
    get_sanitize_log_value=lambda: _sanitize_log_value,
    project_power_operation_impl=LiveCallable(globals(), '_project_power_operation_impl', _project_power_operation_impl),
    get_record_reservation_operation=lambda: record_reservation_operation,
    host_local_mode_enabled_impl=LiveCallable(globals(), '_host_local_mode_enabled_impl', _host_local_mode_enabled_impl),
    get_fetch_latest_heartbeat=lambda: _fetch_latest_heartbeat,
    get_parse_bool=lambda: parse_bool,
    execute_reservation_power_phase_impl=LiveCallable(globals(), '_execute_reservation_power_phase_impl', _execute_reservation_power_phase_impl),
    get_power_runtime=lambda: POWER_RUNTIME,
    get_power_validation_error_type=lambda: PowerValidationError,
    get_host_local_mode_enabled=lambda: _host_local_mode_enabled,
    should_send_failure_alert_impl=LiveCallable(globals(), '_should_send_failure_alert_impl', _should_send_failure_alert_impl),
    get_notification_enabled=lambda: NOTIFICATION_SERVICE_ENABLED,
    get_notification_url=lambda: NOTIFICATION_SERVICE_URL,
    get_failure_threshold=lambda: OPS_ALERT_FAILURE_THRESHOLD,
    get_window_seconds=lambda: OPS_ALERT_WINDOW_SECONDS,
    get_cooldown_seconds=lambda: OPS_ALERT_COOLDOWN_SECONDS,
    get_should_send_failure_alert=lambda: _should_send_failure_alert,
    send_failure_alert_impl=LiveCallable(globals(), '_send_failure_alert_impl', _send_failure_alert_impl),
    get_send_failure_alert=lambda: _send_failure_alert,
    get_recipients=lambda: NOTIFICATION_SERVICE_RECIPIENTS,
    get_token_header=lambda: NOTIFICATION_SERVICE_ACCESS_TOKEN_HEADER,
    get_token=lambda: NOTIFICATION_SERVICE_ACCESS_TOKEN,
    get_notification_gateway_id=lambda: NOTIFICATION_SERVICE_GATEWAY_ID,
    get_retry_attempts=lambda: NOTIFICATION_SERVICE_RETRY_ATTEMPTS,
    get_retry_backoff_seconds=lambda: NOTIFICATION_SERVICE_RETRY_BACKOFF_SECONDS,
    get_http_post=lambda: requests.post,
    get_sleep=lambda: time.sleep,
    get_current_epoch=lambda: time.time,
    notify_critical_failure_impl=LiveCallable(globals(), '_notify_critical_failure_impl', _notify_critical_failure_impl),
    get_notify_critical_failure=lambda: notify_critical_failure,
    perform_wake_step_impl=LiveCallable(globals(), '_perform_wake_step_impl', _perform_wake_step_impl),
    get_wol_and_wait=lambda: wol_and_wait,
    get_run_labstation_command=lambda: run_labstation_command,
    perform_command_step_impl=LiveCallable(globals(), '_perform_command_step_impl', _perform_command_step_impl),
)
_RESERVATION_EXECUTION_RUNTIME = create_reservation_execution_runtime(
    _RESERVATION_EXECUTION_CONTEXT
)
record_reservation_operation = _RESERVATION_EXECUTION_RUNTIME.record_reservation_operation
_record_power_operation = _RESERVATION_EXECUTION_RUNTIME.record_power_operation
_host_local_mode_enabled = _RESERVATION_EXECUTION_RUNTIME.host_local_mode_enabled
_execute_reservation_power_phase = _RESERVATION_EXECUTION_RUNTIME.execute_reservation_power_phase
_should_send_failure_alert = _RESERVATION_EXECUTION_RUNTIME.should_send_failure_alert
_send_failure_alert = _RESERVATION_EXECUTION_RUNTIME.send_failure_alert
_check_failure_alert = _RESERVATION_EXECUTION_RUNTIME.check_failure_alert
notify_critical_failure = _RESERVATION_EXECUTION_RUNTIME.notify_critical_failure
perform_wake_step = _RESERVATION_EXECUTION_RUNTIME.perform_wake_step
perform_command_step = _RESERVATION_EXECUTION_RUNTIME.perform_command_step
poll_heartbeat = _HEARTBEAT_RUNTIME.poll_heartbeat


def _wake_ops_now() -> datetime:
    return datetime.now(timezone.utc)


def _wake_ops_schedule(host_name: str) -> Dict[str, Any]:
    return _get_wake_ops_schedule_impl(
        DB_ENGINE,
        host_name,
        default_timezone=GATEWAY_TIMEZONE,
        sql_text=text,
    )


def _shutdown_ops_schedule(host_name: str) -> Dict[str, Any]:
    return _get_shutdown_ops_schedule_impl(
        DB_ENGINE,
        host_name,
        default_timezone=GATEWAY_TIMEZONE,
        sql_text=text,
    )


def _shutdown_ops_save_schedule(host_name: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
    current = _shutdown_ops_schedule(host_name)
    normalized = normalize_shutdown_ops_schedule(payload, default_timezone=GATEWAY_TIMEZONE)
    weekly_fields = ("weeklyEnabled", "dayOfWeek", "hour", "minute", "timezone")
    reset_weekly_occurrence = any(
        current.get(field) != normalized[field] for field in weekly_fields
    )
    weekly_baseline = None
    if reset_weekly_occurrence and normalized["weeklyEnabled"]:
        weekly_baseline = scheduled_occurrence(
            _wake_ops_now(),
            {
                "enabled": True,
                "dayOfWeek": normalized["dayOfWeek"],
                "hour": normalized["hour"],
                "minute": normalized["minute"],
                "timezone": normalized["timezone"],
            },
        )
    return _save_shutdown_ops_schedule_impl(
        DB_ENGINE,
        host_name,
        normalized,
        default_timezone=GATEWAY_TIMEZONE,
        sql_text=text,
        now=_wake_ops_now,
        reset_weekly_occurrence=reset_weekly_occurrence,
        weekly_baseline=weekly_baseline,
    )


def _wake_ops_save_schedule(host_name: str, payload: Mapping[str, Any]) -> Dict[str, Any]:
    current = _wake_ops_schedule(host_name)
    normalized = normalize_schedule(payload, default_timezone=GATEWAY_TIMEZONE)
    return _save_wake_ops_schedule_impl(
        DB_ENGINE,
        host_name,
        normalized,
        sql_text=text,
        now=_wake_ops_now,
        last_scheduled_at=current.get("lastScheduledAt"),
        last_started_at=current.get("lastStartedAt"),
        last_finished_at=current.get("lastFinishedAt"),
        last_status=current.get("lastStatus"),
        last_message=current.get("lastMessage"),
        last_initial_power_state=current.get("lastInitialPowerState"),
    )


def _wake_ops_latest_wake(host_name: str) -> Optional[Dict[str, Any]]:
    return _latest_wake_operation_impl(DB_ENGINE, host_name, sql_text=text)


def _wake_ops_transport(host: Mapping[str, Any]) -> str:
    return _station_management_transport(host)


def _wol_host_is_up(target: str, timeout: float, probe_port: Optional[int] = None) -> bool:
    """Use the configured management listener for WoL reachability checks."""
    if not target or not _is_valid_ping_target(target):
        return False
    configured_port = WINRM_PORT if probe_port is None else probe_port
    try:
        port = int(configured_port)
    except (TypeError, ValueError):
        return False
    if not 1 <= port <= 65535:
        return False
    return tcp_port_open(target, port, timeout)


def _wake_ops_probe(host: Mapping[str, Any]) -> Optional[bool]:
    """Return true/false for verified on/off signals and None when ambiguous."""
    address = host.get("address") or host.get("ping_target")
    if not address or not _is_valid_ping_target(str(address)):
        return None
    transport = _wake_ops_transport(host)
    timeout = max(0.2, LAB_STATUS_TARGET_PROBE_TIMEOUT_SECONDS)
    if transport not in {"ssh", "winrm"}:
        return None
    probe_port = _station_management_port(host, transport)
    if probe_port is None:
        return None
    if not tcp_port_open(str(address), probe_port, timeout):
        return False
    try:
        probe = probe_station(host)
    except Exception as exc:  # pylint: disable=broad-except
        logging.warning(
            "Wake Ops could not verify %s Station identity for %s: %s",
            transport,
            host.get("name"),
            type(exc).__name__,
        )
        return None
    return True if _station_identity_matches(host, probe) else None


def _wake_ops_cycle_is_safe(host: Mapping[str, Any]) -> Optional[bool]:
    """Require a fresh Station status with no local use or active user session."""
    try:
        result = run_station_command(host, "status-json", [])
        if not isinstance(result, Mapping) or int(result.get("exitCode", 2)) >= 2:
            return None
        payload = json.loads(str(result.get("stdout") or ""))
    except Exception as exc:  # pylint: disable=broad-except
        logging.warning(
            "Wake Ops could not read Station status for %s: %s",
            host.get("name"), type(exc).__name__,
        )
        return None

    if not isinstance(payload, Mapping):
        return None
    status_value = payload.get("status")
    status = status_value if isinstance(status_value, Mapping) else payload
    safe, _reason = inspect_shutdown_status(status)
    return safe


def _wake_ops_initial_power_state(host: Mapping[str, Any]) -> str:
    probe = _wake_ops_probe(host)
    if probe is True:
        return "on"
    if probe is None:
        return "unknown"
    if not DB_ENGINE:
        return "off"
    try:
        with DB_ENGINE.connect() as connection:
            heartbeat = _fetch_latest_heartbeat(connection, host.get("name", ""))
    except Exception:  # pylint: disable=broad-except
        logging.exception("Unable to classify initial power state for %s", host.get("name"))
        return "unknown"
    if heartbeat and heartbeat.get("localMode") is True:
        return "unknown"
    if heartbeat:
        timestamp = to_utc(heartbeat.get("timestamp"))
        if timestamp and (_wake_ops_now() - timestamp).total_seconds() <= LAB_STATUS_HEARTBEAT_MAX_AGE_SECONDS:
            return "unknown"
    return "off"


def _wake_ops_wait_until_off(host: Mapping[str, Any], timeout_seconds: int = 180) -> bool:
    deadline = time.monotonic() + max(1, timeout_seconds)
    while time.monotonic() <= deadline:
        if _wake_ops_probe(host) is False:
            return True
        time.sleep(5)
    return False


def _wake_ops_shutdown(
    host: Mapping[str, Any],
    reservation_id: str,
    phase: str,
    lab_id: Optional[str],
) -> bool:
    action = f"wake_ops_shutdown_{phase}"
    safe_to_shutdown = _wake_ops_cycle_is_safe(host)
    if safe_to_shutdown is not True:
        message = (
            "Station reports local use or an active user session; Wake Ops skipped shutdown"
            if safe_to_shutdown is False
            else "Station shutdown guard is unavailable; Wake Ops skipped shutdown"
        )
        record_reservation_operation(
            reservation_id,
            lab_id,
            host.get("name", ""),
            action,
            "failed",
            False,
            response_code=409,
            message=message,
        )
        return False
    power_args = ["shutdown", "--delay=0", "--require-wake", "--require-idle"]
    power_args.append("--reason=Wake Ops weekly verification")
    result, _details = perform_command_step(
        dict(host),
        reservation_id,
        lab_id,
        action,
        "power",
        power_args,
    )
    return result


def _wake_ops_verify_station_identity(host: Mapping[str, Any]) -> bool:
    verified = _wait_for_station_identity(
        host,
        probe_station,
        DEFAULT_WOL_PING_TIMEOUT_SECONDS,
    )
    if not verified:
        logging.warning(
            "Wake operation could not verify Station identity for %s over %s",
            host.get("name"),
            _wake_ops_transport(host),
        )
    return verified


def _wake_ops_manual_wake(host_name: str) -> Dict[str, Any]:
    host = HOSTS.get(host_name)
    if not host:
        return {"host": host_name, "success": False, "status": "failed", "message": "Unknown host"}
    reservation_id = f"wake-ops:manual:{uuid.uuid4().hex}"
    lab_ids = resolve_lab_ids_for_host(dict(host))
    lab_id = str(lab_ids[0]) if lab_ids else None
    success, details = perform_wake_step(
        dict(host),
        reservation_id,
        lab_id,
        {},
        verify_reachable=_wake_ops_verify_station_identity,
    )
    return {"host": host_name, "reservationId": reservation_id, **details, "success": success}


def _wake_ops_cycle(
    host: Mapping[str, Any],
    reservation_id: str,
    lab_id: Optional[str],
) -> Dict[str, Any]:
    initial_state = _wake_ops_initial_power_state(host)
    if initial_state == "unknown":
        message = "Initial power state is not reliable; Wake Ops did not send a command"
        record_reservation_operation(
            reservation_id,
            lab_id,
            host.get("name", ""),
            "wake_ops_cycle",
            "failed",
            False,
            response_code=409,
            message=message,
        )
        return {
            "host": host.get("name", ""),
            "reservationId": reservation_id,
            "initialPowerState": initial_state,
            "success": False,
            "status": "failed",
            "message": message,
        }

    verify_reachable = _wake_ops_verify_station_identity
    result = execute_wake_ops_cycle(
        host,
        reservation_id,
        initial_power_state=initial_state,
        shutdown=lambda phase: _wake_ops_shutdown(host, reservation_id, phase, lab_id),
        wait_until_off=lambda: _wake_ops_wait_until_off(host),
        wake=lambda: perform_wake_step(
            dict(host),
            reservation_id,
            lab_id,
            {},
            verify_reachable=verify_reachable,
        )[0],
        now=_wake_ops_now,
    )
    record_reservation_operation(
        reservation_id,
        lab_id,
        host.get("name", ""),
        "wake_ops_cycle",
        result["status"],
        bool(result["success"]),
        response_code=200 if result["success"] else 502,
        payload={"initialPowerState": initial_state},
        message=result.get("message"),
    )
    return result


def run_wake_ops() -> None:
    if not DB_ENGINE:
        logging.warning("Wake Ops skipped because the operations database is unavailable")
        return
    now = _wake_ops_now()
    for host in HOSTS.all_hosts():
        host_name = host.get("name", "")
        try:
            schedule = _wake_ops_schedule(host_name)
            if not is_schedule_due(now, schedule, last_scheduled_at=schedule.get("lastScheduledAt")):
                continue
            occurrence = scheduled_occurrence(now, schedule)
            reservation_id = f"wake-ops:weekly:{host_name}:{occurrence.isoformat()}"
            lab_ids = resolve_lab_ids_for_host(dict(host))
            lab_id = str(lab_ids[0]) if lab_ids else None
            started_at = _wake_ops_now()
            _save_wake_ops_schedule_impl(
                DB_ENGINE,
                host_name,
                schedule,
                sql_text=text,
                now=_wake_ops_now,
                last_scheduled_at=occurrence,
                last_started_at=started_at,
                last_finished_at=schedule.get("lastFinishedAt"),
                last_status="running",
                last_message=None,
                last_initial_power_state=None,
            )
            result = _wake_ops_cycle(host, reservation_id, lab_id)
            _save_wake_ops_schedule_impl(
                DB_ENGINE,
                host_name,
                schedule,
                sql_text=text,
                now=_wake_ops_now,
                last_scheduled_at=occurrence,
                last_started_at=started_at,
                last_finished_at=_wake_ops_now(),
                last_status=result.get("status"),
                last_message=result.get("message"),
                last_initial_power_state=result.get("initialPowerState"),
            )
            logging.info("Wake Ops weekly verification for %s: %s", host_name, result.get("status"))
        except Exception:  # pylint: disable=broad-except
            logging.exception("Wake Ops weekly verification failed for %s", host_name)


def _shutdown_ops_execute(
    host: Mapping[str, Any],
    reservation_id: str,
    lab_id: Optional[str],
    *,
    action: str,
    reason: str,
    delay_seconds: int,
) -> Dict[str, Any]:
    host_name = str(host.get("name") or "")
    if _wake_ops_cycle_is_safe(host) is not True:
        message = "Station shutdown guard blocked the request or could not verify that it was safe"
        record_reservation_operation(
            reservation_id,
            lab_id,
            host_name,
            action,
            "blocked",
            False,
            response_code=409,
            message=message,
        )
        return {
            "host": host_name,
            "reservationId": reservation_id,
            "success": False,
            "status": "blocked",
            "message": message,
        }

    success, step = perform_command_step(
        dict(host),
        reservation_id,
        lab_id,
        action,
        "power",
        [
            "shutdown",
            f"--delay={delay_seconds}",
            "--require-idle",
            f"--reason={reason}",
        ],
    )
    if success and delay_seconds == 0:
        message = "Immediate guarded shutdown requested; Lab Station rechecks idle state"
    elif success:
        message = "Guarded shutdown scheduled; Lab Station will recheck idle state after the delay"
    else:
        message = step.get("message") or "Station shutdown command failed"
    return {
        "host": host_name,
        "reservationId": reservation_id,
        "success": success,
        "status": "completed" if success else "failed",
        "message": message,
        "step": step,
    }


def _shutdown_ops_manual_shutdown(host_name: str) -> Dict[str, Any]:
    host = HOSTS.get(host_name)
    if not host:
        return {"host": host_name, "success": False, "status": "failed", "message": "Unknown host"}
    reservation_id = f"shutdown-ops:manual:{uuid.uuid4().hex}"
    lab_ids = resolve_lab_ids_for_host(dict(host))
    lab_id = str(lab_ids[0]) if lab_ids else None
    return _shutdown_ops_execute(
        host,
        reservation_id,
        lab_id,
        action="shutdown_ops_manual",
        reason="Lab Manager Shutdown Ops manual request",
        delay_seconds=0,
    )


def run_shutdown_ops() -> None:
    if not DB_ENGINE:
        logging.warning("Shutdown Ops skipped because the operations database is unavailable")
        return
    now = _wake_ops_now()
    schedules = _get_shutdown_ops_weekly_schedules_impl(
        DB_ENGINE,
        default_timezone=GATEWAY_TIMEZONE,
        sql_text=text,
    )
    for schedule in schedules:
        host_name = str(schedule.get("host") or "")
        claimed_occurrence: Optional[datetime] = None
        try:
            weekly = {
                "enabled": schedule.get("weeklyEnabled", False),
                "dayOfWeek": schedule.get("dayOfWeek", 6),
                "hour": schedule.get("hour", 23),
                "minute": schedule.get("minute", 0),
                "timezone": schedule.get("timezone", GATEWAY_TIMEZONE),
            }
            if not is_schedule_due(now, weekly, last_scheduled_at=schedule.get("lastScheduledAt")):
                continue
            occurrence = scheduled_occurrence(now, weekly)
            started_at = _wake_ops_now()
            if not _claim_shutdown_ops_weekly_run_impl(
                DB_ENGINE,
                host_name,
                occurrence,
                started_at,
                sql_text=text,
            ):
                continue
            claimed_occurrence = occurrence

            reservation_id = f"shutdown-ops:weekly:{host_name}:{occurrence.isoformat()}"
            host = HOSTS.get(host_name)
            lab_ids = resolve_lab_ids_for_host(dict(host)) if host else []
            lab_id = str(lab_ids[0]) if lab_ids else None
            if not host:
                result = {
                    "success": False,
                    "status": "failed",
                    "message": "Scheduled host is no longer registered",
                }
            else:
                power_state = _wake_ops_probe(host)
                if power_state is False:
                    result = {
                        "success": True,
                        "status": "skipped",
                        "message": "Station is already off or its management endpoint is unreachable",
                    }
                    record_reservation_operation(
                        reservation_id,
                        lab_id,
                        host_name,
                        "shutdown_ops_weekly",
                        "skipped",
                        True,
                        response_code=200,
                        message=result["message"],
                    )
                elif power_state is None:
                    result = {
                        "success": False,
                        "status": "blocked",
                        "message": "Station state could not be verified; scheduled shutdown was skipped",
                    }
                    record_reservation_operation(
                        reservation_id,
                        lab_id,
                        host_name,
                        "shutdown_ops_weekly",
                        "blocked",
                        False,
                        response_code=409,
                        message=result["message"],
                    )
                else:
                    result = _shutdown_ops_execute(
                        host,
                        reservation_id,
                        lab_id,
                        action="shutdown_ops_weekly",
                        reason="Shutdown Ops weekly schedule",
                        delay_seconds=0,
                    )
            _finish_shutdown_ops_weekly_run_impl(
                DB_ENGINE,
                host_name,
                occurrence,
                _wake_ops_now(),
                str(result.get("status") or "failed"),
                result.get("message"),
                sql_text=text,
            )
            claimed_occurrence = None
            logging.info("Shutdown Ops weekly schedule for %s: %s", host_name, result.get("status"))
        except Exception:  # pylint: disable=broad-except
            if claimed_occurrence is not None:
                try:
                    _finish_shutdown_ops_weekly_run_impl(
                        DB_ENGINE,
                        host_name,
                        claimed_occurrence,
                        _wake_ops_now(),
                        "failed",
                        "Shutdown Ops execution failed; review Ops Worker logs",
                        sql_text=text,
                    )
                except Exception:  # pylint: disable=broad-except
                    logging.exception("Unable to persist Shutdown Ops failure for %s", host_name)
            logging.exception("Shutdown Ops weekly schedule failed for %s", host_name)


def _shutdown_ops_get_schedule(host_name: str) -> Dict[str, Any]:
    return _shutdown_ops_schedule(host_name)


def _wake_ops_get_schedule(host_name: str) -> Dict[str, Any]:
    return _wake_ops_schedule(host_name)

generate_heartbeat_stream = _HEARTBEAT_RUNTIME.generate_heartbeat_stream



_DEMO_CONTEXT = DemoContext(
    get_mandatory_field_impl=LiveCallable(globals(), '_get_mandatory_field_impl', _get_mandatory_field_impl),
    canonical_demo_lab_id_impl=LiveCallable(globals(), '_canonical_demo_lab_id_impl', _canonical_demo_lab_id_impl),
    build_demo_readiness_impl=LiveCallable(globals(), '_build_demo_readiness_impl', _build_demo_readiness_impl),
    get_demo_lab_id=lambda: DEMO_LAB_ID,
    get_demo_connection_id=lambda: DEMO_CONNECTION_ID,
    get_demo_user=lambda: DEMO_USER,
    get_demo_heartbeat_max_age=lambda: DEMO_HEARTBEAT_MAX_AGE_SECONDS,
    get_guacamole_db_engine=lambda: GUACAMOLE_DB_ENGINE,
    get_db_engine=lambda: DB_ENGINE,
    get_find_host_by_lab=lambda: resolve_host_by_lab,
    get_fetch_latest_heartbeat=lambda: _fetch_latest_heartbeat,
    get_to_utc=lambda: to_utc,
    get_sql_text=lambda: text,
    get_now=lambda: lambda: datetime.now(timezone.utc),
    get_logger=lambda: logging,
    build_demo_context_impl=LiveCallable(globals(), '_build_demo_context_impl', _build_demo_context_impl),
    get_demo_operation_id_pattern=lambda: DEMO_OPERATION_ID_RE,
    get_canonical_demo_lab_id=lambda: _canonical_demo_lab_id,
    operation_completed_impl=LiveCallable(globals(), '_demo_operation_completed_impl', _demo_operation_completed_impl),
    record_demo_event_impl=LiveCallable(globals(), '_record_demo_event_impl', _record_demo_event_impl),
    get_demo_event_actions=lambda: DEMO_EVENT_ACTIONS,
    get_record_reservation_operation=lambda: record_reservation_operation,
    demo_host_is_ready_impl=LiveCallable(globals(), '_demo_host_is_ready_impl', _demo_host_is_ready_impl),
    handle_demo_start_impl=LiveCallable(globals(), '_handle_demo_start_impl', _handle_demo_start_impl),
    get_demo_context=lambda: _demo_context,
    get_operation_completed=lambda: _demo_operation_completed,
    get_parse_bool=lambda: parse_bool,
    get_demo_host_is_ready=lambda: _demo_host_is_ready,
    get_reservation_start=lambda: handle_reservation_start,
    get_reservation_end=lambda: handle_reservation_end,
    get_record_demo_event=lambda: _record_demo_event,
    handle_demo_event_impl=LiveCallable(globals(), '_handle_demo_event_impl', _handle_demo_event_impl),
    handle_demo_end_impl=LiveCallable(globals(), '_handle_demo_end_impl', _handle_demo_end_impl),
)
_DEMO_RUNTIME = create_demo_runtime(_DEMO_CONTEXT)
_get_mandatory_field = _DEMO_RUNTIME.get_mandatory_field
_canonical_demo_lab_id = _DEMO_RUNTIME.canonical_demo_lab_id
demo_readiness = _DEMO_RUNTIME.demo_readiness
_demo_context = _DEMO_RUNTIME.demo_context
_demo_operation_completed = _DEMO_RUNTIME.operation_completed
_record_demo_event = _DEMO_RUNTIME.record_demo_event
_demo_host_is_ready = _DEMO_RUNTIME.host_is_ready
handle_demo_start = _DEMO_RUNTIME.handle_demo_start
handle_demo_event = _DEMO_RUNTIME.handle_demo_event
handle_demo_end = _DEMO_RUNTIME.handle_demo_end


def resolve_station_lease_context(
    reservation_id: str,
    lab_id: Optional[str],
    host: Mapping[str, Any],
    command: str,
    *,
    authoritative_reservation: Optional[Mapping[str, Any]] = None,
    reconciliation_attempt: Optional[str] = None,
    release_attempt: Optional[str] = None,
    prepare_attempt: Optional[str] = None,
    release_issued_at: Optional[Any] = None,
    prepare_issued_at: Optional[Any] = None,
) -> Dict[str, Any]:
    management_value = host.get("management")
    if isinstance(management_value, Mapping):
        management: Mapping[str, Any] = management_value
    else:
        management = {}
    transport = str(management.get("transport") or host.get("management_transport") or "winrm").lower()
    if transport not in {"ssh", "winrm"}:
        raise ValueError("dispatcher v2 lease requests require a supported station transport")
    lead = int(os.getenv("OPS_RESERVATION_START_LEAD", "120"))
    resolver_kwargs = {}
    if authoritative_reservation is not None:
        resolver_kwargs["authoritative_reservation"] = authoritative_reservation
    if reconciliation_attempt is not None:
        resolver_kwargs["reconciliation_attempt"] = reconciliation_attempt
    if release_attempt is not None:
        resolver_kwargs["release_attempt"] = release_attempt
    if prepare_attempt is not None:
        resolver_kwargs["prepare_attempt"] = prepare_attempt
    if release_issued_at is not None:
        resolver_kwargs["release_issued_at"] = release_issued_at
    if prepare_issued_at is not None:
        resolver_kwargs["prepare_issued_at"] = prepare_issued_at
    return resolve_station_dispatch_request(
        engine=DB_ENGINE,
        sql_text=text,
        reservation_id=str(reservation_id),
        lab_id=str(lab_id or ""),
        host_name=str(host.get("name") or ""),
        command=command,
        start_lead_seconds=lead,
        **resolver_kwargs,
    )


def _active_reservation_ids_for_station(
    host: Mapping[str, Any],
    now: datetime,
    *,
    authoritative_reservation: Optional[Mapping[str, Any]] = None,
) -> Set[str]:
    """Read the current authoritative reservation projection for a Station's labs."""
    lab_ids = [str(value).strip() for value in resolve_lab_ids_for_host(host) if str(value).strip()]
    if not lab_ids:
        raise StationActionPolicyError(
            "STATION_RESERVATION_STATE_UNKNOWN",
            "Station laboratory mapping is unavailable; remote-session handoff was not authorized",
        )

    automator = RESERVATION_AUTOMATOR
    lead_seconds = max(
        0,
        min(
            int(getattr(automator, "start_lead", os.getenv("OPS_RESERVATION_START_LEAD", "120"))),
            300,
        ),
    )
    deadline = now + timedelta(seconds=lead_seconds)
    if str(getattr(automator, "projection_url", "") or "").strip():
        try:
            rows = automator._fetch_remote_candidates(now, strict=True)
            active_ids = set()
            for row in rows:
                if str(row.get("lab_id") or "").strip() not in lab_ids:
                    continue
                if str(row.get("status") or "").upper() not in {"CONFIRMED", "ACTIVE"}:
                    continue
                start_time = automator.as_utc_datetime(row.get("start_time"))
                end_time = automator.as_utc_datetime(row.get("end_time"))
                if start_time is None or end_time is None:
                    raise ValueError("active reservation has invalid time bounds")
                if end_time < now or start_time > deadline:
                    continue
                reservation_id = str(row.get("transaction_hash") or "").strip()
                if not reservation_id:
                    raise ValueError("active reservation has no identity")
                active_ids.add(reservation_id)
        except Exception as exc:
            raise StationActionPolicyError(
                "STATION_RESERVATION_STATE_UNKNOWN",
                "Authoritative reservation projection is unavailable; remote-session handoff was not authorized",
            ) from exc
    else:
        if not DB_ENGINE:
            raise StationActionPolicyError(
                "STATION_RESERVATION_STATE_UNKNOWN",
                "Gateway reservation database is unavailable; remote-session handoff was not authorized",
            )
        query = text(
            """
            SELECT transaction_hash
            FROM lab_reservations
            WHERE lab_id IN :lab_ids
              AND status IN ('CONFIRMED', 'ACTIVE')
              AND end_time >= :now
              AND start_time <= :deadline
            """
        ).bindparams(bindparam("lab_ids", expanding=True))
        try:
            with DB_ENGINE.connect() as conn:
                rows = conn.execute(
                    query,
                    {"lab_ids": lab_ids, "now": now, "deadline": deadline},
                ).all()
            active_ids = set()
            for row in rows:
                reservation_id = str(row[0] or "").strip()
                if not reservation_id:
                    raise ValueError("active reservation has no identity")
                active_ids.add(reservation_id)
        except Exception as exc:
            raise StationActionPolicyError(
                "STATION_RESERVATION_STATE_UNKNOWN",
                "Gateway reservation projection is unavailable; remote-session handoff was not authorized",
            ) from exc

    if authoritative_reservation is not None:
        reservation_id = str(authoritative_reservation.get("transaction_hash") or "").strip()
        reservation_lab = str(authoritative_reservation.get("lab_id") or "").strip()
        reservation_status = str(authoritative_reservation.get("status") or "").upper()
        start_time = to_utc(authoritative_reservation.get("start_time"))
        end_time = to_utc(authoritative_reservation.get("end_time"))
        if (
            not reservation_id
            or (reservation_lab in lab_ids and reservation_status in {"CONFIRMED", "ACTIVE"}
                and (start_time is None or end_time is None))
        ):
            raise StationActionPolicyError(
                "STATION_RESERVATION_STATE_UNKNOWN",
                "Authoritative reservation details are incomplete; remote-session handoff was not authorized",
            )
        if (
            reservation_id
            and reservation_lab in lab_ids
            and reservation_status in {"CONFIRMED", "ACTIVE"}
            and start_time is not None
            and end_time is not None
            and start_time <= deadline
            and end_time >= now
        ):
            active_ids.add(reservation_id)

    return active_ids


def _reservation_has_existing_session_evidence(reservation_id: str, now: datetime) -> bool:
    """A prior successful Prepare or unexpired access token means the target may already be in use."""
    if not DB_ENGINE:
        raise StationActionPolicyError(
            "STATION_RESERVATION_STATE_UNKNOWN",
            "Gateway access-session records are unavailable; remote-session handoff was not authorized",
        )
    try:
        with DB_ENGINE.connect() as conn:
            token = conn.execute(
                text(
                    """
                    SELECT 1 FROM guacamole_token_revocation_queue
                    WHERE reservation_key = :reservation_id AND expires_at > :now
                    LIMIT 1
                    """
                ),
                {"reservation_id": reservation_id, "now": now},
            ).first()
            prepared = conn.execute(
                text(
                    """
                    SELECT 1 FROM reservation_operations
                    WHERE reservation_id = :reservation_id
                      AND action = 'prepare' AND success = 1
                    LIMIT 1
                    """
                ),
                {"reservation_id": reservation_id},
            ).first()
    except Exception as exc:
        raise StationActionPolicyError(
            "STATION_RESERVATION_STATE_UNKNOWN",
            "Gateway access-session records are unavailable; remote-session handoff was not authorized",
        ) from exc
    return token is not None or prepared is not None


def authorize_remote_session_handoff(
    host: Mapping[str, Any],
    status: Optional[Mapping[str, Any]] = None,
    reservation_id: Optional[str] = None,
    *,
    authoritative_reservation: Optional[Mapping[str, Any]] = None,
) -> List[str]:
    """Authorize handoff only for the exact remote LABUSER sessions observed by the Gateway."""
    if status is None:
        status = _station_status(host, run_station_command)
    sessions_value = status.get("sessions")
    sessions = sessions_value if isinstance(sessions_value, Mapping) else {}
    if sessions.get("queryOk") is not True:
        raise StationActionPolicyError(
            "STATION_SESSION_STATE_UNKNOWN",
            "Station session inventory is unavailable; remote-session handoff was not authorized",
        )
    remote_active = sessions.get("labUserRemoteActive", status.get("labUserRemoteActive"))
    if not isinstance(remote_active, bool):
        raise StationActionPolicyError(
            "STATION_SESSION_STATE_UNKNOWN",
            "Station remote LABUSER session state is unavailable; handoff was not authorized",
        )
    remote_ids_value = sessions.get("remoteLabUserSessionIds")
    if remote_ids_value is None:
        if remote_active:
            raise StationActionPolicyError(
                "STATION_SESSION_STATE_UNKNOWN",
                "Station did not report remote LABUSER session identities; handoff was not authorized",
            )
        return []
    if not isinstance(remote_ids_value, list):
        raise StationActionPolicyError(
            "STATION_SESSION_STATE_UNKNOWN",
            "Station remote LABUSER session inventory is invalid; handoff was not authorized",
        )
    if remote_active and not remote_ids_value:
        raise StationActionPolicyError(
            "STATION_SESSION_STATE_UNKNOWN",
            "Station reports a remote LABUSER session without its identity; handoff was not authorized",
        )
    if not remote_active and remote_ids_value:
        raise StationActionPolicyError(
            "STATION_SESSION_STATE_UNKNOWN",
            "Station remote LABUSER session state conflicts with its session IDs; handoff was not authorized",
        )
    remote_ids: List[str] = []
    for value in remote_ids_value:
        if not isinstance(value, str):
            raise StationActionPolicyError(
                "STATION_SESSION_STATE_UNKNOWN",
                "Station remote LABUSER session identity is invalid; handoff was not authorized",
            )
        session_id = value.strip()
        if not session_id or len(session_id) > 64 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", session_id):
            raise StationActionPolicyError(
                "STATION_SESSION_STATE_UNKNOWN",
                "Station remote LABUSER session identity is invalid; handoff was not authorized",
            )
        remote_ids.append(session_id)
    if len(remote_ids) != len(set(remote_ids)) or len(remote_ids) > 32:
        raise StationActionPolicyError(
            "STATION_SESSION_STATE_UNKNOWN",
            "Station remote LABUSER session inventory is ambiguous; handoff was not authorized",
        )
    if not remote_ids:
        return []
    option = "--unreserved-remote-labuser-sessions=" + ",".join(remote_ids)
    if len(option) > 256:
        raise StationActionPolicyError(
            "STATION_SESSION_STATE_UNKNOWN",
            "Station remote LABUSER session inventory is too large to authorize safely",
        )

    now = datetime.now(timezone.utc)
    active_reservations = _active_reservation_ids_for_station(
        host,
        now,
        authoritative_reservation=authoritative_reservation,
    )
    if reservation_id:
        target_id = str(reservation_id).strip()
        if authoritative_reservation is not None and str(
            authoritative_reservation.get("transaction_hash") or ""
        ).strip() != target_id:
            raise StationActionPolicyError(
                "STATION_RESERVATION_STATE_UNKNOWN",
                "Prepare reservation identity is inconsistent; remote-session handoff was not authorized",
            )
        has_existing_session = _reservation_has_existing_session_evidence(target_id, now)
        if has_existing_session:
            raise StationActionPolicyError(
                "STATION_REMOTE_SESSION_ACTIVE",
                "A remote LABUSER session may belong to an active reservation; prepare was not sent",
            )
        if target_id not in active_reservations:
            raise StationActionPolicyError(
                "STATION_RESERVATION_STATE_UNKNOWN",
                "The Prepare reservation is not active in the authoritative projection; remote-session handoff was not authorized",
            )
        protected = active_reservations - {target_id}
    else:
        protected = active_reservations
    if protected:
        raise StationActionPolicyError(
            "STATION_REMOTE_SESSION_ACTIVE",
            "A remote LABUSER session may belong to another active reservation; prepare was not sent",
        )
    return [option]


_RESERVATION_LIFECYCLE_CONTEXT = ReservationLifecycleContext(
    handle_reservation_start_impl=LiveCallable(globals(), '_handle_reservation_start_impl', _handle_reservation_start_impl),
    handle_reservation_end_impl=LiveCallable(globals(), '_handle_reservation_end_impl', _handle_reservation_end_impl),
    get_hosts=lambda: HOSTS,
    get_resolve_host_by_lab=lambda: resolve_host_by_lab,
    get_mandatory_field=lambda: _get_mandatory_field,
    get_parse_bool=lambda: parse_bool,
    get_execute_power_phase=lambda: _execute_reservation_power_phase,
    get_perform_wake_step=lambda: perform_wake_step,
    get_perform_command_step=lambda: perform_command_step,
    get_normalize_args=lambda: normalize_args,
    get_resolve_station_lease=lambda: resolve_station_lease_context,
    get_authorize_remote_session_handoff=lambda: authorize_remote_session_handoff,
    get_shutdown_ops_schedule=lambda: _shutdown_ops_get_schedule,
)
_RESERVATION_LIFECYCLE_RUNTIME = create_reservation_lifecycle_runtime(
    _RESERVATION_LIFECYCLE_CONTEXT
)
handle_reservation_start = _RESERVATION_LIFECYCLE_RUNTIME.handle_reservation_start
handle_reservation_end = _RESERVATION_LIFECYCLE_RUNTIME.handle_reservation_end


_TIMELINE_CONTEXT = TimelineContext(
    to_iso_impl=LiveCallable(globals(), '_to_iso_impl', _to_iso_impl),
    get_datetime=lambda: datetime,
    get_timezone=lambda: timezone,
    sanitize_limit_impl=LiveCallable(globals(), '_sanitize_limit_impl', _sanitize_limit_impl),
    get_default_limit=lambda: TIMELINE_DEFAULT_LIMIT,
    get_max_limit=lambda: TIMELINE_MAX_LIMIT,
    sanitize_offset_impl=LiveCallable(globals(), '_sanitize_offset_impl', _sanitize_offset_impl),
    rows_to_operations_impl=LiveCallable(globals(), '_rows_to_operations_impl', _rows_to_operations_impl),
    get_to_iso=lambda: _to_iso,
    build_reservation_timeline_impl=LiveCallable(globals(), '_build_reservation_timeline_impl', _build_reservation_timeline_impl),
    get_db_engine=lambda: DB_ENGINE,
    get_host_by_lab=lambda: resolve_host_by_lab,
    get_sql_text=lambda: text,
    get_rows_to_operations=lambda: cast(
        Callable[[Sequence[Mapping[str, Any]]], List[Dict[str, Any]]],
        _rows_to_operations,
    ),
    get_phase_lookback=lambda: TIMELINE_PHASE_LOOKBACK,
    get_fetch_latest_heartbeat=lambda: _fetch_latest_heartbeat,
    get_summarize_phases=lambda: _summarize_phases,
    fetch_latest_heartbeat_impl=LiveCallable(globals(), '_fetch_latest_heartbeat_impl', _fetch_latest_heartbeat_impl),
    get_json_loads=lambda: json.loads,
    summarize_phases_impl=LiveCallable(globals(), '_summarize_phases_impl', _summarize_phases_impl),
)
_TIMELINE_RUNTIME = create_timeline_runtime(_TIMELINE_CONTEXT)
_to_iso = _TIMELINE_RUNTIME.to_iso
_sanitize_limit = _TIMELINE_RUNTIME.sanitize_limit
_sanitize_offset = _TIMELINE_RUNTIME.sanitize_offset
_rows_to_operations = _TIMELINE_RUNTIME.rows_to_operations
build_reservation_timeline = _TIMELINE_RUNTIME.build_reservation_timeline
_fetch_latest_heartbeat = _TIMELINE_RUNTIME.fetch_latest_heartbeat
_summarize_phases = _TIMELINE_RUNTIME.summarize_phases

_HOST_DISCOVERY_CONTEXT = HostDiscoveryContext(
    is_valid_ping_target_impl=LiveCallable(globals(), '_is_valid_ping_target_impl', _is_valid_ping_target_impl),
    get_is_valid_ping_target=lambda: cast(Callable[[str], bool], _is_valid_ping_target),
    host_is_up_impl=LiveCallable(globals(), '_host_is_up_impl', _host_is_up_impl),
    get_winrm_port=lambda: WINRM_PORT,
    get_create_connection=lambda: socket.create_connection,
    get_logger=lambda: logging,
    normalize_match_key_impl=LiveCallable(globals(), '_normalize_match_key_impl', _normalize_match_key_impl),
    tcp_port_open_impl=LiveCallable(globals(), '_tcp_port_open_impl', _tcp_port_open_impl),
    get_discovery_timeout=lambda: DISCOVERY_TIMEOUT_SECONDS,
    response_looks_like_labstation_impl=LiveCallable(globals(), '_response_looks_like_labstation_impl', _response_looks_like_labstation_impl),
    normalize_mac_impl=LiveCallable(globals(), '_normalize_mac_impl', _normalize_mac_impl),
    get_mac_pattern=lambda: MAC_RE,
    parse_boolish_impl=LiveCallable(globals(), '_parse_boolish_impl', _parse_boolish_impl),
    extract_nic_candidates_impl=LiveCallable(globals(), '_extract_nic_candidates_from_heartbeat_impl', _extract_nic_candidates_from_heartbeat_impl),
    get_normalize_mac=lambda: normalize_mac,
    get_parse_boolish=lambda: parse_boolish,
    choose_wol_mac_impl=LiveCallable(globals(), '_choose_wol_mac_impl', _choose_wol_mac_impl),
    suggest_mac_from_heartbeat_impl=LiveCallable(globals(), '_suggest_mac_from_heartbeat_impl', _suggest_mac_from_heartbeat_impl),
    get_discovery_ports=lambda: DISCOVERY_LABSTATION_PORTS,
    get_discovery_paths=lambda: DISCOVERY_LABSTATION_PATHS,
    get_http_get=lambda: requests.get,
    get_request_exception=lambda: requests.RequestException,
    get_response_classifier=lambda: response_looks_like_labstation,
    get_suggest_mac=lambda: suggest_mac_from_heartbeat,
    probe_labstation_http_impl=LiveCallable(globals(), '_probe_labstation_http_impl', _probe_labstation_http_impl),
    query_labstation_task_heartbeat_path_impl=LiveCallable(globals(), '_query_labstation_task_heartbeat_path_impl', _query_labstation_task_heartbeat_path_impl),
    get_run_remote_powershell=lambda: run_remote_powershell,
    get_json_loads=lambda: json.loads,
    build_heartbeat_path_candidates_impl=LiveCallable(globals(), '_build_heartbeat_path_candidates_impl', _build_heartbeat_path_candidates_impl),
    get_query_task_path=lambda: query_labstation_task_heartbeat_path,
    get_heartbeat_paths=lambda: DISCOVERY_HEARTBEAT_PATHS,
    discover_heartbeat_hint_impl=LiveCallable(globals(), '_discover_heartbeat_hint_impl', _discover_heartbeat_hint_impl),
    get_credentials_configured=lambda: station_credentials_configured,
    get_path_candidates=lambda: build_heartbeat_path_candidates,
    get_read_remote_file=lambda: read_remote_file,
    get_suggested_mac=lambda: suggest_mac_from_heartbeat,
    guacamole_name_candidates_impl=LiveCallable(globals(), '_guacamole_name_candidates_impl', _guacamole_name_candidates_impl),
    get_load_guacamole_connections=lambda: load_guacamole_connections,
    get_normalize_match_key=lambda: normalize_match_key,
    resolve_guacamole_connection_impl=LiveCallable(globals(), '_resolve_guacamole_connection_impl', _resolve_guacamole_connection_impl),
    discover_labstation_candidate_impl=LiveCallable(globals(), '_discover_labstation_candidate_impl', _discover_labstation_candidate_impl),
    get_resolve_dns=lambda: socket.getaddrinfo,
    get_tcp_probe=lambda: tcp_port_open,
    get_http_probe=lambda: probe_labstation_http,
    get_heartbeat_hint=lambda: discover_heartbeat_hint,
    get_name_candidates=lambda: guacamole_name_candidates,
    get_events_path=lambda: DEFAULT_EVENTS_PATH,
)
_HOST_DISCOVERY_RUNTIME = create_host_discovery_runtime(_HOST_DISCOVERY_CONTEXT)
_is_valid_ping_target = _HOST_DISCOVERY_RUNTIME.is_valid_ping_target
host_is_up = _HOST_DISCOVERY_RUNTIME.host_is_up
normalize_match_key = _HOST_DISCOVERY_RUNTIME.normalize_match_key
tcp_port_open = _HOST_DISCOVERY_RUNTIME.tcp_port_open
response_looks_like_labstation = _HOST_DISCOVERY_RUNTIME.response_looks_like_labstation
normalize_mac = _HOST_DISCOVERY_RUNTIME.normalize_mac
parse_boolish = _HOST_DISCOVERY_RUNTIME.parse_boolish
suggest_mac_from_heartbeat = _HOST_DISCOVERY_RUNTIME.suggest_mac_from_heartbeat
probe_labstation_http = _HOST_DISCOVERY_RUNTIME.probe_labstation_http
query_labstation_task_heartbeat_path = _HOST_DISCOVERY_RUNTIME.query_labstation_task_heartbeat_path
build_heartbeat_path_candidates = _HOST_DISCOVERY_RUNTIME.build_heartbeat_path_candidates
discover_heartbeat_hint = _HOST_DISCOVERY_RUNTIME.discover_heartbeat_hint
guacamole_name_candidates = _HOST_DISCOVERY_RUNTIME.guacamole_name_candidates
resolve_guacamole_connection = _HOST_DISCOVERY_RUNTIME.resolve_guacamole_connection
discover_labstation_candidate = _HOST_DISCOVERY_RUNTIME.discover_labstation_candidate

_WOL_CONTEXT = WolContext(
    wol_and_wait=LiveCallable(globals(), '_wol_and_wait_impl', _wol_and_wait_impl),
    get_send_magic_packet=lambda: wake,
    get_sleep=lambda: time.sleep,
    get_host_is_up=lambda: _wol_host_is_up,
)
_WOL_RUNTIME = create_wol_runtime(_WOL_CONTEXT)
wol_and_wait = _WOL_RUNTIME.wol_and_wait


_HOST_PROVISIONING_CONTEXT = HostProvisioningContext(
    get_name_pattern=lambda: HOST_NAME_RE,
    normalize_mac=lambda value: normalize_mac(value),
    normalize_trust_ref=lambda value: normalize_winrm_trust_ref(value),
    get_sanitize_host_name=lambda value, fallback: sanitize_host_name(value, fallback),
    default_heartbeat_path=DEFAULT_HEARTBEAT_PATH,
    default_events_path=DEFAULT_EVENTS_PATH,
    default_labstation_exe=DEFAULT_LABSTATION_EXE,
    default_local_mode_flag_path=DEFAULT_LOCAL_MODE_FLAG_PATH,
)
_HOST_PROVISIONING_RUNTIME = create_host_provisioning_runtime(_HOST_PROVISIONING_CONTEXT)
sanitize_host_name = _HOST_PROVISIONING_RUNTIME.sanitize_host_name
build_provisioned_host = _HOST_PROVISIONING_RUNTIME.build_provisioned_host

_HOST_INVENTORY_CONTEXT = HostInventoryContext(
    get_host_registry=lambda: HOSTS,
    get_hosts_lock=lambda: HOSTS_LOCK,
    load_dynamic_config=lambda: load_dynamic_config(),
    load_guacamole_connections=lambda: load_guacamole_connections(),
    normalize_match_key=lambda value: normalize_match_key(value),
    credential_ref_for_host=lambda host: credential_ref_for_host(host),
    inspect_winrm_trust=lambda host: inspect_winrm_trust(host),
    winrm_credentials_configured=lambda credential_ref: winrm_credentials_configured(
        credential_ref
    ),
    station_credentials_configured=lambda credential_ref, transport: station_credentials_configured(
        credential_ref, transport
    ),
    inspect_ssh_trust=lambda host: ssh_trust_status(host),
)
_HOST_INVENTORY_RUNTIME = create_host_inventory_runtime(_HOST_INVENTORY_CONTEXT)
safe_host_inventory_entry = _HOST_INVENTORY_RUNTIME.safe_host_inventory_entry

_GUACAMOLE_CONTEXT = GuacamoleContext(
    get_load_connections_impl=lambda: _load_guacamole_connections_impl,
    get_db_engine=lambda: GUACAMOLE_DB_ENGINE,
    get_sql_text=lambda: text,
    get_logger=lambda: logging,
    get_request_headers=lambda: request.headers,
    get_check_auth_impl=lambda: _check_guacamole_provisioner_auth_impl,
    get_expected_token=lambda: GUACAMOLE_PROVISIONER_TOKEN,
    get_token_header=lambda: GUACAMOLE_PROVISIONER_TOKEN_HEADER,
    get_jsonify=lambda: jsonify,
    get_parse_selector_impl=lambda: _parse_guacamole_selector_impl,
    get_selector_pattern=lambda: GUAC_SELECTOR_RE,
    get_safe_connection_response_impl=lambda: _safe_connection_response_impl,
    get_provision_impl=lambda: _provision_guacamole_user_impl,
    get_parse_selector=lambda: parse_guacamole_selector,
    get_resolve_connection=lambda: resolve_guacamole_connection,
    get_safe_connection_response=lambda: safe_connection_response,
    get_datetime=lambda: datetime,
    get_timezone=lambda: timezone,
    get_delete_impl=lambda: _delete_guacamole_user_impl,
    get_cleanup_impl=lambda: _cleanup_guacamole_users_impl,
)
_GUACAMOLE_RUNTIME = create_guacamole_runtime(_GUACAMOLE_CONTEXT)
load_guacamole_connections = _GUACAMOLE_RUNTIME.load_guacamole_connections
require_guacamole_provisioner_auth = _GUACAMOLE_RUNTIME.require_guacamole_provisioner_auth
parse_guacamole_selector = _GUACAMOLE_RUNTIME.parse_guacamole_selector
safe_connection_response = _GUACAMOLE_RUNTIME.safe_connection_response
provision_guacamole_temporary_user = _GUACAMOLE_RUNTIME.provision_guacamole_temporary_user
delete_guacamole_temporary_user = _GUACAMOLE_RUNTIME.delete_guacamole_temporary_user
cleanup_expired_guacamole_temp_users = _GUACAMOLE_RUNTIME.cleanup_expired_guacamole_temp_users


_LAB_RESOLUTION_RUNTIME = create_lab_resolution_composition(
    _RUNTIME_POLICY,
    get_host_registry=lambda: HOSTS,
    get_guacamole_connections=lambda: load_guacamole_connections(),
    get_parse_selector=lambda: parse_guacamole_selector,
    get_normalize_key=lambda: normalize_match_key,
    get_http_get=lambda: requests.get,
    get_logger=lambda: logging,
    get_monotonic=lambda: time.monotonic,
)
resolve_host_by_lab = _LAB_RESOLUTION_RUNTIME.resolve_host_by_lab
resolve_lab_access_key = _LAB_RESOLUTION_RUNTIME.resolve_lab_access_key
resolve_lab_ids_for_host = _LAB_RESOLUTION_RUNTIME.resolve_lab_ids_for_host
resolve_lab_associations = _LAB_RESOLUTION_RUNTIME.resolve_lab_associations
resolve_lab_status_targets = _LAB_RESOLUTION_RUNTIME.resolve_lab_status_targets
def resolve_lab_resources() -> List[Dict[str, str]]:
    """Resolve catalog resources using this Gateway's active FMU backend."""
    return _LAB_RESOLUTION_RUNTIME.resolve_lab_resources(
        default_fmu_backend=FMU_STATUS_BACKEND,
    )


_LAB_STATUS_PROBER = CachedLabTargetProber(
    tcp_port_open=tcp_port_open,
    timeout_seconds=LAB_STATUS_TARGET_PROBE_TIMEOUT_SECONDS,
    cache_seconds=LAB_STATUS_TARGET_PROBE_CACHE_SECONDS,
    now=lambda: datetime.now(timezone.utc),
    monotonic=time.monotonic,
)
probe_lab_targets = _LAB_STATUS_PROBER.probe_targets

_FMU_STATUS_PROBER = CachedFmuRunnerStatus(
    http_get=requests.get,
    url=FMU_STATUS_URL,
    timeout_seconds=FMU_STATUS_TIMEOUT_SECONDS,
    cache_seconds=FMU_STATUS_CACHE_SECONDS,
    now=lambda: datetime.now(timezone.utc),
    monotonic=time.monotonic,
)
fetch_fmu_runner_status = _FMU_STATUS_PROBER.get_status


def read_fmu_runner_health() -> Dict[str, Any]:
    """Read the detailed private runner health for Lab Manager status only."""
    if not FMU_STATUS_URL:
        return {}
    try:
        response = requests.get(
            FMU_STATUS_URL,
            headers={"Accept": "application/json"},
            timeout=FMU_STATUS_TIMEOUT_SECONDS,
            allow_redirects=False,
        )
        payload = response.json()
    except Exception:  # pylint: disable=broad-except
        return {}
    return dict(payload) if isinstance(payload, Mapping) else {}

def build_host_inventory() -> Dict[str, Any]:
    """Build inventory while preserving the live worker patch point."""
    inventory = _HOST_INVENTORY_RUNTIME.build_host_inventory(
        safe_entry=safe_host_inventory_entry,
    )
    if str(FMU_STATUS_BACKEND or "").strip().lower() != "station":
        return inventory

    try:
        station_fmu_lab_ids = {
            normalize_match_key(resource.get("labId"))
            for resource in resolve_lab_resources()
            if isinstance(resource, Mapping)
            and str(resource.get("resourceType") or "").strip().lower() == "fmu"
            and str(resource.get("executionBackend") or "").strip().lower() == "station"
        }
        if not station_fmu_lab_ids:
            return inventory

        associated_hosts = {
            normalize_match_key(association.get("hostName"))
            for association in resolve_lab_associations()
            if isinstance(association, Mapping)
            and normalize_match_key(association.get("labId")) in station_fmu_lab_ids
        }
    except Exception as exc:  # pylint: disable=broad-except
        logging.warning("Unable to resolve FMU Station lab associations: %s", exc)
        return inventory

    for host in inventory.get("hosts", []):
        if isinstance(host, dict) and normalize_match_key(host.get("name")) in associated_hosts:
            host["hasStationFmuLab"] = True
    return inventory


poll_all_hosts = _HEARTBEAT_RUNTIME.poll_all_hosts
_load_aas_persisted_heartbeat = _HEARTBEAT_RUNTIME.load_persisted_heartbeat


_RESERVATION_RUNTIME_CONTEXT = ReservationRuntimeContext(
    get_parse_bool=lambda: parse_bool,
    get_env=lambda: os.getenv,
    get_env_or_secret_file=lambda: _env_or_secret_file,
    get_parse_reservation_datetime=lambda: _parse_reservation_datetime,
    get_as_utc_datetime=lambda: _as_utc_datetime,
    get_http_get=lambda: LiveCallable(globals(), 'requests.get', requests.get),
    get_sql_text=lambda: text,
    get_bindparam=lambda: bindparam,
    get_dispatch_start=lambda: lambda payload, authoritative_reservation=None: (
        handle_reservation_start(payload, authoritative_reservation=authoritative_reservation)
        if authoritative_reservation is not None
        else handle_reservation_start(payload)
    ),
    get_dispatch_end=lambda: lambda payload, authoritative_reservation=None, reconciliation_attempt=None, reconciliation_only=False: (
        handle_reservation_end(
            payload,
            authoritative_reservation=authoritative_reservation,
            reconciliation_attempt=reconciliation_attempt,
            reconciliation_only=reconciliation_only,
        )
        if authoritative_reservation is not None
        else handle_reservation_end(
            payload,
            reconciliation_attempt=reconciliation_attempt,
            reconciliation_only=reconciliation_only,
        )
    ),
    get_resolve_host_by_lab=lambda: resolve_host_by_lab,
    get_record_operation=lambda: lambda *args, **kwargs: record_reservation_operation(
        *args,
        **kwargs,
    ),
    get_logger=lambda: logging,
    get_now=lambda: lambda: datetime.now(timezone.utc),
    get_read_station_status=lambda: lambda host: run_station_command(host, "status-json", []),
)
ReservationOrchestrator = create_reservation_orchestrator_class(
    _RESERVATION_RUNTIME_CONTEXT
)
_ReservationOrchestratorFactory = cast(Any, ReservationOrchestrator)

_RUNTIME_SERVICES = create_runtime_services(
    power_factory=create_power_runtime,
    power_arguments={
        "extensions": APP.extensions,
        "db_engine": DB_ENGINE,
        "config_path": _RUNTIME_PATHS.power_config_path,
        "status_cache_ttl_seconds": _RUNTIME_PATHS.power_status_cache_seconds,
        "operation_store_factory": PowerOperationStore,
        "credential_store_factory": PowerCredentialStore.from_environment,
        "runtime_from_path": PowerRuntime.from_path,
        "runtime_from_config": PowerRuntime.from_config,
        "record_operation": _record_power_operation,
        "logger": logging,
    },
    reservation_factory=lambda engine, registry: _ReservationOrchestratorFactory(
        engine,
        registry,
    ),
    reservation_engine=DB_ENGINE,
    reservation_registry=HOSTS,
)
_POWER_RUNTIME_STATE = _RUNTIME_SERVICES.power_state
POWER_RUNTIME = _POWER_RUNTIME_STATE.runtime
RESERVATION_AUTOMATOR = _RUNTIME_SERVICES.reservation_automator


_SESSION_OBSERVATION_CONTEXT = SessionObservationContext(
    get_session_observations_factory=lambda: SessionObservations,
    get_db_engine=lambda: DB_ENGINE,
    get_guacamole_db_engine=lambda: GUACAMOLE_DB_ENGINE,
    get_encrypt_secret=lambda: lambda value: _encrypt_secret_impl(
        value,
        load_fernet=_load_fernet,
    ),
    get_decrypt_secret=lambda: lambda value: _decrypt_secret_impl(
        value,
        load_fernet=_load_fernet,
    ),
    get_http_get=lambda: requests.get,
    get_http_post=lambda: requests.post,
    get_http_delete=lambda: requests.delete,
    get_sql_text=lambda: text,
    get_integrity_error_type=lambda: IntegrityError,
    get_enqueue_session_observation=lambda: enqueue_session_observation,
    get_retry_delay=lambda: _default_retry_delay_seconds_impl,
    get_to_utc=lambda: to_utc,
    get_now=lambda: lambda: datetime.now(timezone.utc),
    get_current_epoch=lambda: time.time,
    get_config=lambda: {
        "access_audit_url": ACCESS_AUDIT_URL,
        "session_observer_gateway_id": SESSION_OBSERVER_GATEWAY_ID,
        "session_observer_signing_secret": SESSION_OBSERVER_SIGNING_SECRET,
        "session_observation_outbox_enabled": SESSION_OBSERVATION_OUTBOX_ENABLED,
        "session_observation_outbox_batch_size": SESSION_OBSERVATION_OUTBOX_BATCH_SIZE,
        "session_observation_outbox_max_attempts": SESSION_OBSERVATION_OUTBOX_MAX_ATTEMPTS,
        "session_observation_outbox_request_timeout_seconds": (
            SESSION_OBSERVATION_OUTBOX_REQUEST_TIMEOUT_SECONDS
        ),
        "guac_admin_user": GUAC_ADMIN_USER,
        "guac_admin_pass": GUAC_ADMIN_PASS,
        "guac_api_url": GUAC_API_URL,
        "guac_token_revocation_max_attempts": GUAC_TOKEN_REVOCATION_MAX_ATTEMPTS,
        "guacamole_history_lookback_seconds": GUACAMOLE_HISTORY_LOOKBACK_SECONDS,
        "guacamole_history_reconciliation_retention_seconds": (
            GUACAMOLE_HISTORY_RECONCILIATION_RETENTION_SECONDS
        ),
    },
    get_logger=lambda: logging,
    get_service=lambda: _session_observations_service(),
)
_SESSION_OBSERVATION_RUNTIME = create_session_observation_runtime(
    _SESSION_OBSERVATION_CONTEXT
)
_session_observations_service = _SESSION_OBSERVATION_RUNTIME.create_service
enqueue_guacamole_token_revocation = _SESSION_OBSERVATION_RUNTIME.enqueue_guacamole_token_revocation


process_guacamole_token_revocations = (
    _SESSION_OBSERVATION_RUNTIME.process_guacamole_token_revocations
)
enqueue_session_observation = _SESSION_OBSERVATION_RUNTIME.enqueue_session_observation


deliver_session_observation_outbox = _SESSION_OBSERVATION_RUNTIME.deliver_session_observation_outbox


_HOST_RELOAD_CONTEXT = HostReloadContext(
    reload_hosts=LiveCallable(globals(), '_reload_hosts_impl', _reload_hosts_impl),
    load_config=lambda: load_config(),
    registry_factory=LiveCallable(globals(), 'HostRegistry', HostRegistry),
    refresh_trust_store=lambda hosts: refresh_winrm_trust_store(hosts),
    replace_registry=lambda registry: _replace_host_registry(registry),
    get_logger=lambda: logging,
)
_HOST_RELOAD_RUNTIME = create_host_reload_runtime(_HOST_RELOAD_CONTEXT)
reload_hosts = _HOST_RELOAD_RUNTIME.reload_hosts


def _record_reservation_connection_event(payload: Any):
    try:
        grace_seconds = int(os.getenv("OPS_RESERVATION_DISCONNECT_GRACE_SECONDS", "120"))
    except (TypeError, ValueError):
        grace_seconds = 120
    return _record_connection_event(
        payload,
        db_engine=DB_ENGINE,
        sql_text=text,
        now=lambda: datetime.now(timezone.utc),
        grace_seconds=grace_seconds,
    )


_WORKER_BLUEPRINT_PROVIDERS = {
    "ALLOWED_WINRM_COMMANDS": ALLOWED_WINRM_COMMANDS,
    "CAMERA_RELAY_URL": CAMERA_RELAY_URL,
    "DB_ENGINE": DB_ENGINE,
    "authorize_remote_session_handoff": authorize_remote_session_handoff,
    "ENOUGH_DISCOVERY_SIGNALS": ENOUGH_DISCOVERY_SIGNALS,
    "FMU_STATION_INTERNAL_TOKEN": FMU_STATION_INTERNAL_TOKEN,
    "FMU_STATUS_BACKEND": FMU_STATUS_BACKEND,
    "FMU_STATUS_STATION_BASE_URL": FMU_STATUS_STATION_BASE_URL,
    "FMU_STATUS_STATION_HOST": FMU_STATUS_STATION_HOST,
    "FmuStationConfig": FmuStationConfig,
    "GUACAMOLE_DB_ENGINE": GUACAMOLE_DB_ENGINE,
    "HOSTS": HOSTS,
    "LAB_STATUS_HEARTBEAT_MAX_AGE_SECONDS": LAB_STATUS_HEARTBEAT_MAX_AGE_SECONDS,
    "Response": Response,
    "SESSION_OBSERVATION_INGEST_TOKEN": SESSION_OBSERVATION_INGEST_TOKEN,
    "WINRM_CREDENTIALS_REQUIRED_MESSAGE": WINRM_CREDENTIALS_REQUIRED_MESSAGE,
    "WINRM_FINGERPRINT_CONFIRMATION_REQUIRED_MESSAGE": WINRM_FINGERPRINT_CONFIRMATION_REQUIRED_MESSAGE,
    "WINRM_FINGERPRINT_MISMATCH_MESSAGE": WINRM_FINGERPRINT_MISMATCH_MESSAGE,
    "WINRM_TRUST_REF_MISMATCH_MESSAGE": WINRM_TRUST_REF_MISMATCH_MESSAGE,
    "WinRMTrustError": WinRMTrustError,
    "_build_health_response_impl": _build_health_response_impl,
    "_delete_winrm_trust_certificate": _delete_winrm_trust_certificate,
    "_fetch_latest_heartbeat": _fetch_latest_heartbeat,
    "_is_valid_ping_target": _is_valid_ping_target,
    "_load_aas_persisted_heartbeat": _load_aas_persisted_heartbeat,
    "_parse_winrm_certificate_bytes": _parse_winrm_certificate_bytes,
    "_read_winrm_certificate_upload": _read_winrm_certificate_upload,
    "_fetch_winrm_peer_certificate": _fetch_winrm_peer_certificate,
    "_request_id": _request_id,
    "_rows_to_operations": _rows_to_operations,
    "_sanitize_limit": _sanitize_limit,
    "_sanitize_log_value": _sanitize_log_value,
    "_sanitize_offset": _sanitize_offset,
    "_store_winrm_trust_certificate": _store_winrm_trust_certificate,
    "_validate_winrm_certificate": _validate_winrm_certificate,
    "_wake_ops_get_schedule": _wake_ops_get_schedule,
    "_wake_ops_latest_wake": _wake_ops_latest_wake,
    "_wake_ops_manual_wake": _wake_ops_manual_wake,
    "_wake_ops_now": _wake_ops_now,
    "_wake_ops_save_schedule": _wake_ops_save_schedule,
    "_winrm_certificate_response_metadata": _winrm_certificate_response_metadata,
    "_winrm_trust_error_payload": _winrm_trust_error_payload,
    "_winrm_trust_http_status": _winrm_trust_http_status,
    "_winrm_trust_request_value": _winrm_trust_request_value,
    "aas_generator": aas_generator,
    "build_host_inventory": build_host_inventory,
    "build_provisioned_host": build_provisioned_host,
    "build_reservation_timeline": build_reservation_timeline,
    "database_is_usable": database_is_usable,
    "datetime": datetime,
    "delete_guacamole_temporary_user": delete_guacamole_temporary_user,
    "demo_readiness": demo_readiness,
    "discover_labstation_candidate": discover_labstation_candidate,
    "enqueue_guacamole_token_revocation": enqueue_guacamole_token_revocation,
    "enqueue_session_observation": enqueue_session_observation,
    "fernet_key_is_usable": fernet_key_is_usable,
    "fetch_fmu_runner_status": fetch_fmu_runner_status,
    "fetch_latest_wake_operations": fetch_latest_wake_operations,
    "generate_heartbeat_stream": generate_heartbeat_stream,
    "get_local_mode_flag_path": get_local_mode_flag_path,
    "handle_demo_end": handle_demo_end,
    "handle_demo_event": handle_demo_event,
    "handle_demo_start": handle_demo_start,
    "handle_reservation_end": handle_reservation_end,
    "handle_reservation_start": handle_reservation_start,
    "hmac": hmac,
    "inspect_winrm_trust": inspect_winrm_trust,
    "internal_error_response": internal_error_response,
    "is_missing_winrm_credentials_error": is_missing_winrm_credentials_error,
    "load_guacamole_connections": load_guacamole_connections,
    "logging": logging,
    "normalize_credential_ref": normalize_credential_ref,
    "normalize_winrm_trust_ref": normalize_winrm_trust_ref,
    "parse_bool": parse_bool,
    "poll_heartbeat": poll_heartbeat,
    "power_bp": power_bp,
    "probe_station": probe_station,
    "probe_lab_targets": probe_lab_targets,
    "provision_guacamole_temporary_user": provision_guacamole_temporary_user,
    "read_fmu_runner_health": read_fmu_runner_health,
    "reload_hosts": reload_hosts,
    "record_reservation_connection_event": _record_reservation_connection_event,
    "remove_remote_file": remove_remote_file,
    "require_guacamole_provisioner_auth": require_guacamole_provisioner_auth,
    "resolve_guacamole_connection": resolve_guacamole_connection,
    "resolve_host_by_lab": resolve_host_by_lab,
    "resolve_lab_access_key": resolve_lab_access_key,
    "run_station_command": run_station_command,
    "OPS_INTERNAL_AUTH_TOKEN": OPS_INTERNAL_AUTH_TOKEN,
    "register_camera_with_relay": register_camera_with_relay,
    "requests": requests,
    "RESERVATION_AUTOMATOR": RESERVATION_AUTOMATOR,
    "resolve_lab_associations": resolve_lab_associations,
    "resolve_lab_resources": resolve_lab_resources,
    "resolve_lab_status_targets": resolve_lab_status_targets,
    "run_labstation_command": run_labstation_command,
    "run_remote_powershell": run_remote_powershell,
    "safe_connection_response": safe_connection_response,
    "safe_host_inventory_entry": safe_host_inventory_entry,
    "save_winrm_credentials": save_winrm_credentials,
    "validate_winrm_catalog": validate_winrm_catalog,
    "stream_with_context": stream_with_context,
    "text": text,
    "time": time,
    "timezone": timezone,
    "update_dynamic_host": update_dynamic_host,
    "upsert_dynamic_host": upsert_dynamic_host,
    "winrm_trust_ref_for_host": winrm_trust_ref_for_host,
    "wol_and_wait": wol_and_wait,
    "write_remote_file": write_remote_file,
}


def _worker_runtime_context(values: Mapping[str, Any]) -> RuntimeContext:
    """Resolve current worker bindings with an explicit blueprint provider base."""
    return RuntimeContext(values, fallbacks=_WORKER_BLUEPRINT_PROVIDERS)


compose_worker_app(
    APP,
    globals(),
    context_factory=_worker_runtime_context,
    register_blueprints=register_blueprints,
)

_SCHEDULER_CONTEXT = SchedulerContext(
    get_start_scheduler=lambda: _start_scheduler_impl,
    get_scheduler_factory=lambda: lambda: BackgroundScheduler(daemon=True),
    get_poll_enabled=lambda: os.getenv("OPS_POLL_ENABLED", "false").lower() == "true",
    get_poll_interval_seconds=lambda: int(os.getenv("OPS_POLL_INTERVAL", "60")),
    get_poll_all_hosts=lambda: poll_all_hosts,
    get_register_reservation_jobs=lambda: RESERVATION_AUTOMATOR.register,
    get_cleanup_enabled=lambda: GUACAMOLE_TEMP_USER_CLEANUP_ENABLED,
    get_cleanup_interval_seconds=lambda: GUACAMOLE_TEMP_USER_CLEANUP_INTERVAL_SECONDS,
    get_cleanup_expired_users=lambda: cleanup_expired_guacamole_temp_users,
    get_observation_enabled=lambda: SESSION_OBSERVATION_OUTBOX_ENABLED,
    get_observation_interval_seconds=lambda: SESSION_OBSERVATION_OUTBOX_INTERVAL_SECONDS,
    get_deliver_observations=lambda: deliver_session_observation_outbox,
    get_wake_ops_enabled=lambda: WAKE_OPS_ENABLED,
    get_wake_ops_interval_seconds=lambda: WAKE_OPS_INTERVAL_SECONDS,
    get_run_wake_ops=lambda: run_wake_ops,
    get_revocation_interval_seconds=lambda: GUAC_TOKEN_REVOCATION_INTERVAL_SECONDS,
    get_process_revocations=lambda: process_guacamole_token_revocations,
    get_now=lambda: lambda: datetime.now(timezone.utc),
    get_logger=lambda: logging,
    get_run_shutdown_ops=lambda: run_shutdown_ops,
)
_SCHEDULER_RUNTIME = create_scheduler_runtime(_SCHEDULER_CONTEXT)
start_scheduler = _SCHEDULER_RUNTIME.start_scheduler

_ENTRYPOINT_CONTEXT = EntrypointContext(
    get_configure_logging_impl=lambda: _configure_logging_impl,
    get_log_level=lambda: os.getenv("OPS_LOG_LEVEL", "INFO"),
    get_basic_config=lambda: logging.basicConfig,
    get_run_impl=lambda: _run_entrypoint_impl,
    get_configure_logging=lambda: configure_logging,
    get_refresh_trust_store=lambda: refresh_winrm_trust_store,
    get_hosts=lambda: HOSTS.all_hosts(),
    get_start_scheduler=lambda: start_scheduler,
    get_bind=lambda: os.getenv("OPS_BIND", "0.0.0.0"),
    get_port=lambda: int(os.getenv("OPS_PORT", "8081")),
    get_serve=lambda: serve,
    get_app=lambda: APP,
)
_ENTRYPOINT_RUNTIME = create_entrypoint_runtime(_ENTRYPOINT_CONTEXT)
configure_logging = _ENTRYPOINT_RUNTIME.configure_logging
main = _ENTRYPOINT_RUNTIME.main

if __name__ == "__main__":
    main()
