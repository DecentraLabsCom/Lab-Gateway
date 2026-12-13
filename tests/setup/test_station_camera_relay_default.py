"""Tests for the suggested macvlan address used by the setup wizard."""

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "suggest_station_camera_relay_ip.py"
SPEC = importlib.util.spec_from_file_location("suggest_station_camera_relay_ip", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise ImportError(f"Unable to load the camera relay helper at {SCRIPT}")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_suggests_address_after_the_larger_winrm_and_rdp_sources():
    assert MODULE.suggest_camera_relay_ipv4(
        "10.192.38.0/24",
        "10.192.38.240/28",
        "10.192.38.1",
        "10.192.38.241",
        "10.192.38.242",
    ) == "10.192.38.243"


@pytest.mark.parametrize(
    ("subnet", "reserved", "gateway", "guacd", "ops_worker"),
    [
        ("10.192.38.0/24", "10.192.38.240/30", "", "10.192.38.241", "10.192.38.242"),
        ("10.192.38.0/24", "10.192.38.240/29", "10.192.38.243", "10.192.38.241", "10.192.38.242"),
        ("10.192.38.0/24", "10.192.38.240/28", "", "10.192.38.241", "10.192.38.241"),
        ("10.192.38.0/24", "10.192.38.240/28", "", "10.192.38.241", "10.192.39.242"),
        ("10.192.38.0/24", "10.192.38.240/28", "", "invalid", "10.192.38.242"),
        ("10.192.38.0/24", "10.192.39.0/28", "", "10.192.39.1", "10.192.39.2"),
    ],
)
def test_does_not_suggest_outside_a_safe_reserved_host_slot(subnet, reserved, gateway, guacd, ops_worker):
    assert MODULE.suggest_camera_relay_ipv4(subnet, reserved, gateway, guacd, ops_worker) == ""


def test_setup_uses_the_suggestion_as_an_enter_to_accept_default():
    source = (ROOT / "setup.sh").read_text(encoding="utf-8")

    assert "scripts/suggest_station_camera_relay_ip.py" in source
    assert 'station_camera_relay_ipv4="${station_camera_relay_ipv4:-${current_camera_relay_ipv4:-$station_camera_relay_default}}"' in source
    assert 'update_env_var "$ROOT_ENV_FILE" "WOL_LAN_CAMERA_RELAY_IPV4" "$station_camera_relay_ipv4"' in source
