"""Read the TLS peer certificate for a configured Windows Station."""

import socket
import ssl
from collections.abc import Mapping
from typing import Any

from errors import WINRM_TRUST_ERROR_MESSAGES, WinRMTrustError
from station_wake import management_port, management_transport


CONNECT_TIMEOUT_SECONDS = 5
MAX_CERTIFICATE_BYTES = 64 * 1024


def fetch_winrm_peer_certificate(host: Mapping[str, Any]) -> bytes:
    """Fetch one peer certificate for preview; never use this connection as trusted TLS.

    The TLS handshake deliberately skips CA and hostname verification so the
    self-signed certificate can be displayed during bootstrap. Callers must
    validate its host identity and require an out-of-band SHA-256 confirmation
    before saving it as trust.
    """
    address = str(host.get("address") or "").strip()
    port = management_port(host, "winrm")
    if (
        management_transport(host) != "winrm"
        or not address
        or port is None
        or not 1 <= port <= 65535
    ):
        raise WinRMTrustError(
            "WINRM_CERTIFICATE_FETCH_UNSUPPORTED",
            WINRM_TRUST_ERROR_MESSAGES["WINRM_CERTIFICATE_FETCH_UNSUPPORTED"],
        )

    connection = None
    try:
        connection = socket.create_connection(
            (address, port),
            timeout=CONNECT_TIMEOUT_SECONDS,
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with context.wrap_socket(connection, server_hostname=address) as peer:
            certificate = peer.getpeercert(binary_form=True)
    except Exception as exc:
        raise WinRMTrustError(
            "WINRM_CERTIFICATE_FETCH_FAILED",
            WINRM_TRUST_ERROR_MESSAGES["WINRM_CERTIFICATE_FETCH_FAILED"],
        ) from exc
    finally:
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass

    if not certificate or len(certificate) > MAX_CERTIFICATE_BYTES:
        raise WinRMTrustError(
            "WINRM_CERTIFICATE_INVALID",
            WINRM_TRUST_ERROR_MESSAGES["WINRM_CERTIFICATE_INVALID"],
        )
    return certificate


__all__ = ["fetch_winrm_peer_certificate"]
