#!/usr/bin/env python3
"""Suggest the next reserved macvlan address after guacd and ops-worker."""

import ipaddress
import sys


def suggest_camera_relay_ipv4(subnet_value, reserved_value, gateway_value, guacd_value, ops_worker_value):
    try:
        subnet = ipaddress.ip_network(subnet_value, strict=True)
        reserved = ipaddress.ip_network(reserved_value, strict=True)
        gateway = ipaddress.ip_address(gateway_value) if gateway_value else None
        guacd = ipaddress.ip_address(guacd_value)
        ops_worker = ipaddress.ip_address(ops_worker_value)
        if not isinstance(subnet, ipaddress.IPv4Network) or not isinstance(reserved, ipaddress.IPv4Network):
            return ""
        if any(address.version != 4 for address in (subnet.network_address, reserved.network_address, guacd, ops_worker)):
            return ""
        if gateway is not None and gateway.version != 4:
            return ""
        if not reserved.subnet_of(subnet) or guacd == ops_worker:
            return ""
        if gateway is not None and (
            gateway not in subnet
            or gateway in (subnet.network_address, subnet.broadcast_address)
            or gateway in reserved
        ):
            return ""
        for address in (guacd, ops_worker):
            if (
                address not in subnet
                or address in (subnet.network_address, subnet.broadcast_address)
                or address not in reserved
                or address in (reserved.network_address, reserved.broadcast_address)
                or address == gateway
            ):
                return ""
        candidate = ipaddress.IPv4Address(max(int(guacd), int(ops_worker)) + 1)
        if (
            candidate not in subnet
            or candidate in (subnet.network_address, subnet.broadcast_address)
            or candidate not in reserved
            or candidate in (reserved.network_address, reserved.broadcast_address)
            or candidate in (guacd, ops_worker, gateway)
        ):
            return ""
        return str(candidate)
    except (TypeError, ValueError):
        return ""


def main(argv):
    if len(argv) != 5:
        return 2
    print(suggest_camera_relay_ipv4(*argv))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
