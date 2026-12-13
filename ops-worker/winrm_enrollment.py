"""Short-lived, host-bound WinRM enrollment issued by Lab Manager."""

import hashlib
import re
import secrets
import threading
import time
from dataclasses import dataclass

from flask import Blueprint, jsonify, request

from station_wake import management_port, management_transport


_TTL_SECONDS = 900
_CODE = re.compile(r"[A-Za-z0-9_-]{43}")
_FINGERPRINT = re.compile(r"[a-fA-F0-9]{64}")


@dataclass(frozen=True)
class Enrollment:
    host_name: str
    address: str
    credential_ref: str
    profile: str
    expires_at: float


def create_winrm_enrollment_blueprint(*, find_host, project_host, fetch_certificate, save_credentials, reload_hosts):
    bp = Blueprint("winrm_enrollment", __name__)
    tickets = {}
    lock = threading.Lock()

    def target(host_name):
        host = find_host(host_name)
        if not host or management_transport(host) != "winrm" or management_port(host) != 5986:
            return None, None
        meta = project_host(host)
        if meta.get("platform") != "windows" or not meta.get("address") or not meta.get("credentialRef"):
            return None, None
        return host, meta

    @bp.post("/api/station/hosts/<host_name>/winrm-enrollment")
    def issue(host_name):
        _host, meta = target(host_name)
        if not meta:
            return jsonify(error="Select a registered Windows Station with WinRM HTTPS on port 5986."), 404
        if meta["managementCredentials"]["configured"]:
            return jsonify(error="This Station already has a Windows management credential."), 409
        code = secrets.token_urlsafe(32)
        now = time.monotonic()
        with lock:
            for key, ticket in list(tickets.items()):
                if ticket.expires_at <= now or ticket.credential_ref == meta["credentialRef"]:
                    del tickets[key]
            if len(tickets) >= 256:
                return jsonify(error="Too many active Station enrollments."), 429
            tickets[hashlib.sha256(code.encode("ascii")).digest()] = Enrollment(
                host_name, meta["address"], meta["credentialRef"], meta.get("profile") or "",
                now + _TTL_SECONDS,
            )
        return jsonify(code=code, expiresInSeconds=_TTL_SECONDS), 201, {"Cache-Control": "no-store"}

    @bp.route("/api/station/winrm-enrollment/redeem", methods=["GET", "POST"])
    def redeem():
        code = request.headers.get("X-Station-Enrollment-Code", "")
        if not _CODE.fullmatch(code):
            return jsonify(error="Invalid or expired Station enrollment code."), 401
        key = hashlib.sha256(code.encode("ascii")).digest()
        with lock:
            ticket = tickets.get(key)
        if ticket is None or ticket.expires_at <= time.monotonic():
            return jsonify(error="Invalid or expired Station enrollment code."), 401
        host, meta = target(ticket.host_name)
        if not meta or (
            meta["address"], meta["credentialRef"], meta.get("profile") or ""
        ) != (ticket.address, ticket.credential_ref, ticket.profile):
            return jsonify(error="The registered Station changed. Create a new code."), 409
        if meta["managementCredentials"]["configured"]:
            return jsonify(error="This Station already has a Windows management credential."), 409
        if request.method == "GET":
            return jsonify(host=ticket.host_name, address=ticket.address, profile=ticket.profile, port=5986), 200, {
                "Cache-Control": "no-store",
            }

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Invalid enrollment data."), 400
        password, fingerprint = payload.get("password"), payload.get("fingerprint")
        if (not isinstance(password, str) or not re.fullmatch(r"W![a-f0-9]{64}", password) or
                not isinstance(fingerprint, str) or not _FINGERPRINT.fullmatch(fingerprint)):
            return jsonify(error="Invalid enrollment data."), 400
        try:
            peer_sha256 = hashlib.sha256(fetch_certificate(host)).hexdigest()
        except Exception:
            return jsonify(error="Gateway could not reach WinRM HTTPS on this Station."), 409
        if not secrets.compare_digest(peer_sha256, fingerprint.lower()):
            return jsonify(error="The configured WinRM address presented a different certificate."), 409
        with lock:
            if tickets.get(key) is not ticket or ticket.expires_at <= time.monotonic():
                return jsonify(error="Invalid or expired Station enrollment code."), 401
            _host, latest = target(ticket.host_name)
            if not latest or (latest["address"], latest["credentialRef"], latest.get("profile") or "") != (
                ticket.address, ticket.credential_ref, ticket.profile
            ) or latest["managementCredentials"]["configured"]:
                return jsonify(error="The Station registration or credential changed."), 409
            try:
                save_credentials(ticket.credential_ref, r".\LabGatewaySvc", password)
            except FileExistsError:
                return jsonify(error="This Station already has a Windows management credential."), 409
            del tickets[key]
        _count, error = reload_hosts()
        if error:
            return jsonify(saved=True, reloadRequired=True), 202
        return jsonify(saved=True), 200

    return bp
