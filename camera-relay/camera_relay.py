"""Private signaling and reservation leases for the Gateway camera relay."""

import base64
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import signal
import socket
import sqlite3
import subprocess
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock, Thread
from typing import cast
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4

from flask import Flask, Response, abort, g, jsonify, request
from werkzeug.exceptions import HTTPException as WerkzeugHTTPException


CAMERA_ID = r"[a-z0-9][a-z0-9-]{0,47}"
SOURCE_PATH = re.compile(rf"cam-({CAMERA_ID})-(low|high)")
LAB_ID = re.compile(r"[1-9][0-9]{0,77}")
CONNECTION_ID = re.compile(r"[1-9][0-9]{0,9}")
SESSION_ID = re.compile(r"[a-f0-9]{64}")
LEASE_SECONDS = 24
CAMERA_NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
MAX_CAMERAS_PER_LAB = 6
MAX_PEERS_PER_SESSION = 8
MAX_PEERS = 48
HLS_ASSET = re.compile(r"[a-zA-Z0-9_-]{1,120}\.(?:m3u8|mp4|m4s)")
TURN_HOST = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?)+")
ICE_SERVER = re.compile(
    r'<((?:stun|stuns|turn|turns):[^<>\s]+)>;\s*rel="ice-server"'
    r'(?:;\s*username=("(?:[^"\\]|\\.)*");\s*credential=("(?:[^"\\]|\\.)*")'
    r';\s*credential-type="password")?'
)


def is_station_source(camera, profile, source):
    """Recognize the private URL shape emitted by the Station camera relay."""
    try:
        parsed = urlsplit(source)
        address = ipaddress.ip_address(parsed.hostname or "")
        port = parsed.port
    except (TypeError, ValueError):
        return False
    return (
        parsed.scheme == "rtsp"
        and parsed.username == "gateway"
        and re.fullmatch(r"[a-f0-9]{48}", parsed.password or "") is not None
        and isinstance(address, ipaddress.IPv4Address)
        and str(address) == parsed.hostname
        and any(address in network for network in CAMERA_NETWORKS)
        and port is not None
        and 1024 <= port <= 65535
        and parsed.path == f"/cam-{camera}-{profile}"
        and not parsed.query
        and not parsed.fragment
    )


class MediaError(Exception):
    """The local media server did not complete a signaling operation."""


class MediaMTX:
    def __init__(self, hls_secret=""):
        self.lock = Lock()
        self.catalog = {}
        self.catalog_deadline = 0
        self.hls_secret = hls_secret

    @staticmethod
    def exchange(port, method, path, body=None, headers=None, max_bytes=65536):
        with closing(HTTPConnection("127.0.0.1", port, timeout=8)) as connection:
            try:
                connection.request(method, path, body=body, headers=headers or {})
                response = connection.getresponse()
                content = response.read(max_bytes + 1)
                if len(content) > max_bytes:
                    raise MediaError("Oversized local media response")
                return response.status, response.headers, content
            except (OSError, HTTPException) as exc:
                raise MediaError(
                    f"Local media endpoint on port {port} is unavailable ({type(exc).__name__})"
                ) from exc

    def profiles(self):
        with self.lock:
            if time.monotonic() < self.catalog_deadline:
                return self.catalog
            catalog = {}
            page = 0
            while True:
                status, _, body = self.exchange(9997, "GET", f"/v3/config/paths/list?page={page}", max_bytes=1048576)
                if status != 200:
                    raise MediaError(f"Local media catalog returned status {status}")
                payload = json.loads(body)
                for item in payload["items"] or []:
                    match = SOURCE_PATH.fullmatch(item["name"])
                    if match:
                        camera, profile = match.groups()
                        catalog.setdefault(camera, set()).add(profile)
                page += 1
                if page >= payload["pageCount"]:
                    break
                if page >= 32:
                    raise MediaError("Local media catalog is too large")
            self.catalog = {
                camera: [profile for profile in ("low", "high") if profile in profiles]
                for camera, profiles in catalog.items() if "low" in profiles
            }
            self.catalog_deadline = time.monotonic() + 3
            return self.catalog

    def set_source(self, path, source, *, replace=False):
        action = "replace" if replace else "add"
        config = {
            "source": source,
            "sourceOnDemand": True,
            "sourceOnDemandStartTimeout": "5s",
            "sourceOnDemandCloseAfter": "5s",
            "rtspTransport": "tcp",
        }
        status, _, _ = self.exchange(
            9997,
            "POST",
            f"/v3/config/paths/{action}/{quote(path, safe='')}",
            json.dumps(config).encode(),
            {"Content-Type": "application/json"},
        )
        if status not in (200, 201):
            raise MediaError("Camera source could not be registered")
        self.catalog_deadline = 0

    def delete_source(self, path):
        status, _, _ = self.exchange(9997, "DELETE", f"/v3/config/paths/delete/{quote(path, safe='')}")
        if status not in (200, 204, 404):
            raise MediaError("Camera source could not be removed")
        self.catalog_deadline = 0

    def ice_servers(self, path):
        status, headers, _ = self.exchange(8889, "OPTIONS", f"/{path}/whep")
        if status != 204:
            raise MediaError("ICE configuration could not be read")
        values = []
        for header in headers.get_all("Link", []):
            for url, username, credential in ICE_SERVER.findall(header):
                server = {"urls": url}
                if username:
                    server.update(username=json.loads(username), credential=json.loads(credential))
                values.append(server)
        return values

    def offer(self, path, sdp):
        endpoint = f"/{path}/whep"
        status, headers, answer = self.exchange(8889, "POST", endpoint, sdp, {"Content-Type": "application/sdp"})
        if status != 201:
            raise MediaError(f"MediaMTX rejected WebRTC offer path={path} status={status}")
        location = headers.get("Location", "")
        if not re.fullmatch(re.escape(endpoint) + r"/[a-f0-9-]{36}", location):
            raise MediaError("Local media server returned an invalid session resource")
        return answer, location

    def hls(self, path, asset, parameters):
        resource = f"/{path}/{asset}"
        if parameters:
            resource += "?" + urlencode(parameters)
        # OpenResty and this relay own viewer authorization. MediaMTX's CDN
        # mode serves relative playlists without their separate browser cookies.
        status, headers, body = self.exchange(8888, "GET", resource,
                                              headers={"Authorization": f"Bearer {self.hls_secret}"},
                                              max_bytes=4 * 1024 * 1024)
        if status != 200:
            if status in {400, 404}:
                abort(status)
            raise MediaError(f"Local HLS server returned status {status}")
        return status, headers.get("Content-Type", "application/octet-stream"), body

    def close(self, resource):
        status, _, _ = self.exchange(8889, "DELETE", resource)
        if status not in (200, 204, 404):
            raise MediaError("Local media session could not be closed")


def gateway_under_pressure():
    get_load_average = cast(
        Callable[[], tuple[float, float, float]] | None,
        getattr(os, "getloadavg", None),
    )
    if get_load_average is not None and get_load_average()[0] >= 0.9 * (os.cpu_count() or 1):
        return True
    try:
        pressure = Path("/sys/fs/cgroup/cpu.pressure").read_text(encoding="utf-8")
    except OSError:
        return False
    sample = re.search(r"^some avg10=([0-9.]+)", pressure, re.MULTILINE)
    return bool(sample and float(sample[1]) >= 10)


@dataclass
class Peer:
    session: str
    lab: str
    connection: str
    camera: str
    deadline: float
    resource: str | None = None


class CameraRelay:
    def __init__(self, database, media, clock=time.time, under_pressure=gateway_under_pressure):
        self.database = database
        self.media = media
        self.clock = clock
        self.under_pressure = under_pressure
        self.lock = Lock()
        self.peers = {}
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS assignments (
                    lab TEXT NOT NULL, connection TEXT NOT NULL, camera TEXT NOT NULL, label TEXT NOT NULL,
                    PRIMARY KEY (lab, connection, camera)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS managed_sources (
                    camera TEXT NOT NULL, profile TEXT NOT NULL, source TEXT NOT NULL,
                    origin TEXT NOT NULL DEFAULT 'gateway',
                    PRIMARY KEY (camera, profile)
                )
            """)
            source_columns = {row[1] for row in db.execute("PRAGMA table_info(managed_sources)")}
            if "origin" not in source_columns:
                db.execute("ALTER TABLE managed_sources ADD COLUMN origin TEXT NOT NULL DEFAULT 'gateway'")
                for camera, profile, source in db.execute("SELECT camera, profile, source FROM managed_sources"):
                    if is_station_source(camera, profile, source):
                        db.execute(
                            "UPDATE managed_sources SET origin='station' WHERE camera=? AND profile=?",
                            (camera, profile),
                        )
        try:
            os.chmod(database, 0o600)
        except OSError:
            logging.warning("Could not restrict permissions on camera state database")

    def assignments(self, lab, connection):
        with closing(sqlite3.connect(self.database)) as db:
            rows = db.execute(
                "SELECT camera, label FROM assignments WHERE lab=? AND connection=? ORDER BY label, camera",
                (lab, connection),
            ).fetchall()
            return [{"id": camera, "label": label} for camera, label in rows]

    def set_assignment(self, lab, connection, camera, label):
        with self.lock, closing(sqlite3.connect(self.database)) as db, db:
            if label is None:
                db.execute("DELETE FROM assignments WHERE lab=? AND connection=? AND camera=?", (lab, connection, camera))
                for peer in self.peers.values():
                    if (peer.lab, peer.connection, peer.camera) == (lab, connection, camera):
                        peer.deadline = 0
                return
            existing = self.assignments(lab, connection)
            if len(existing) >= MAX_CAMERAS_PER_LAB and not any(item["id"] == camera for item in existing):
                abort(409, "This laboratory already has six cameras.")
            db.execute("""
                INSERT INTO assignments VALUES (?, ?, ?, ?)
                ON CONFLICT(lab, connection, camera) DO UPDATE SET label=excluded.label
            """, (lab, connection, camera, label))

    def managed_sources(self, camera=None):
        with closing(sqlite3.connect(self.database)) as db:
            if camera is None:
                rows = db.execute("SELECT camera, profile, source FROM managed_sources ORDER BY camera, profile").fetchall()
            else:
                rows = db.execute(
                    "SELECT camera, profile, source FROM managed_sources WHERE camera=? ORDER BY profile", (camera,)
                ).fetchall()
        return rows

    def managed_source_origins(self):
        with closing(sqlite3.connect(self.database)) as db:
            rows = db.execute(
                "SELECT camera, MIN(origin), MAX(origin) FROM managed_sources GROUP BY camera ORDER BY camera"
            ).fetchall()
        return {camera: origin if origin == maximum else "unknown" for camera, origin, maximum in rows}

    def register_managed_source(self, camera, sources, *, origin, merge_profiles=False):
        """Apply relay-owned paths first, then persist their source URLs."""
        if origin not in {"gateway", "station"}:
            raise ValueError("Camera source origin is invalid")
        if merge_profiles and origin != "gateway":
            raise ValueError("Only Gateway-managed sources support profile updates.")
        with self.lock:
            current = {row[1]: row[2] for row in self.managed_sources(camera)}
            is_managed = bool(current)
            if is_managed and self.managed_source_origins().get(camera) != origin:
                abort(409, "Camera source is managed by a different provider.")
            visible = self.media.profiles()
            if merge_profiles and not is_managed:
                if camera in visible:
                    abort(409, "Only Gateway-managed network camera sources can be edited here.")
                abort(404, "Gateway camera source was not found.")
            if camera in visible and not is_managed:
                abort(409, "Camera path is already configured outside Lab Manager.")

            persisted_sources = {**current, **sources} if merge_profiles else sources
            changed = []
            try:
                for profile, source in sources.items():
                    self.media.set_source(f"cam-{camera}-{profile}", source, replace=profile in current)
                    changed.append(profile)
                for profile in set(current) - set(persisted_sources):
                    self.media.delete_source(f"cam-{camera}-{profile}")

                with closing(sqlite3.connect(self.database)) as db, db:
                    db.execute("DELETE FROM managed_sources WHERE camera=?", (camera,))
                    db.executemany(
                        "INSERT INTO managed_sources (camera, profile, source, origin) VALUES (?, ?, ?, ?)",
                        [(camera, profile, source, origin) for profile, source in persisted_sources.items()],
                    )
                return {"id": camera, "profiles": [profile for profile in ("low", "high") if profile in persisted_sources]}
            except Exception as error:
                # Restore the previous relay-owned configuration if either the
                # media API or SQLite fails part way through the import.
                for profile in changed:
                    try:
                        if profile in current:
                            self.media.set_source(f"cam-{camera}-{profile}", current[profile], replace=True)
                        else:
                            self.media.delete_source(f"cam-{camera}-{profile}")
                    except Exception:
                        logging.error("Could not roll back a camera source update")
                for profile in set(current) - set(persisted_sources):
                    try:
                        self.media.set_source(f"cam-{camera}-{profile}", current[profile])
                    except Exception:
                        logging.error("Could not restore a removed camera profile")
                if not isinstance(error, MediaError):
                    logging.error("Could not persist imported camera configuration")
                    raise MediaError("Camera configuration could not be saved") from None
                raise

    def delete_gateway_source(self, camera):
        """Delete a direct Gateway source, its lab links, and its active leases."""
        with self.lock:
            with closing(sqlite3.connect(self.database)) as db:
                rows = db.execute(
                    "SELECT profile, source, origin FROM managed_sources WHERE camera=? ORDER BY profile",
                    (camera,),
                ).fetchall()
            if not rows:
                if camera in self.media.profiles():
                    abort(409, "Only Gateway-managed network camera sources can be deleted here.")
                abort(404)
            if {origin for _, _, origin in rows} != {"gateway"}:
                abort(409, "Only Gateway-managed network camera sources can be deleted here.")

            removed_paths = []
            try:
                for profile, source, _ in rows:
                    path = f"cam-{camera}-{profile}"
                    self.media.delete_source(path)
                    removed_paths.append((path, source))
                with closing(sqlite3.connect(self.database)) as db, db:
                    assignments = db.execute(
                        "SELECT COUNT(*) FROM assignments WHERE camera=?", (camera,)
                    ).fetchone()[0]
                    db.execute("DELETE FROM assignments WHERE camera=?", (camera,))
                    db.execute("DELETE FROM managed_sources WHERE camera=?", (camera,))
            except Exception as error:
                for path, source in removed_paths:
                    try:
                        self.media.set_source(path, source)
                    except Exception:
                        logging.error("Could not restore a camera source after a failed deletion")
                if isinstance(error, MediaError):
                    raise
                logging.error("Could not delete camera source and assignments")
                raise MediaError("Camera source could not be deleted") from None

            for peer in self.peers.values():
                if peer.camera == camera:
                    peer.deadline = 0
            return assignments

    def restore_managed_sources(self):
        profiles = self.media.profiles()
        for camera, profile, source in self.managed_sources():
            self.media.set_source(f"cam-{camera}-{profile}", source,
                                  replace=profile in profiles.get(camera, ()))

    def permitted_path(self, lab, connection, camera, profile):
        if profile not in self.media.profiles().get(camera, ()):
            abort(404)
        if not any(item["id"] == camera for item in self.assignments(lab, connection)):
            abort(404)
        return f"cam-{camera}-{profile}"

    def quality_cap(self):
        return "low" if self.under_pressure() else "high"

    def open(self, session, lab, connection, expires, camera, profile, body):
        path = self.permitted_path(lab, connection, camera, profile)
        if profile == "high" and self.quality_cap() == "low":
            abort(409)
        peer_id = uuid4().hex
        peer = Peer(session, lab, connection, camera, min(expires, self.clock() + LEASE_SECONDS))
        with self.lock:
            if len(self.peers) >= MAX_PEERS or sum(p.session == session for p in self.peers.values()) >= MAX_PEERS_PER_SESSION:
                abort(429)
            # Recheck the assignment under the same lock used for its removal.
            if not any(item["id"] == camera for item in self.assignments(lab, connection)):
                abort(404)
            if expires <= self.clock():
                abort(403)
            self.peers[peer_id] = peer
        try:
            answer, resource = self.media.offer(path, body)
        except Exception:
            with self.lock:
                self.peers.pop(peer_id, None)
            raise
        with self.lock:
            peer.resource = resource
            if peer.deadline <= self.clock():
                abort(403)
        return answer, peer_id

    def update_peer(self, peer_id, session, lab, connection, expires, *, close):
        with self.lock:
            peer = self.peers.get(peer_id)
            now = self.clock()
            if (not peer or (peer.session, peer.lab, peer.connection) != (session, lab, connection)
                    or peer.deadline <= now):
                abort(404)
            peer.deadline = 0 if close else min(expires, now + LEASE_SECONDS)

    def reap(self):
        with self.lock:
            expired = {key: peer.resource for key, peer in self.peers.items()
                       if peer.deadline <= self.clock() and peer.resource is not None}
        for peer_id, resource in expired.items():
            self.media.close(resource)
            with self.lock:
                self.peers.pop(peer_id, None)


def valid_target(lab, connection):
    return LAB_ID.fullmatch(lab) and CONNECTION_ID.fullmatch(connection) and int(connection) <= 2147483647


def station_camera_sources(payload):
    """Validate the service-to-service Station export without echoing secrets."""
    if not isinstance(payload, dict) or set(payload) != {"camera", "stationAddress", "profiles"}:
        abort(400)
    camera = payload["camera"]
    address = payload["stationAddress"]
    profiles = payload["profiles"]
    if (not isinstance(camera, str) or not re.fullmatch(CAMERA_ID, camera)
            or not isinstance(address, str)):
        abort(400)
    try:
        parsed_address = ipaddress.ip_address(address)
    except (ValueError, TypeError):
        abort(400)
    if parsed_address.version != 4 or not parsed_address.is_private or str(parsed_address) != address:
        abort(400)
    if not isinstance(profiles, dict) or "low" not in profiles or not set(profiles) <= {"low", "high"}:
        abort(400)

    expected = {"low": f"/cam-{camera}-low", "high": f"/cam-{camera}-high"}
    sources = {}
    for profile, source in profiles.items():
        if not isinstance(source, str) or len(source) > 1024:
            abort(400)
        try:
            parsed = urlsplit(source)
            port = parsed.port
        except ValueError:
            abort(400)
        if (parsed.scheme != "rtsp" or parsed.username != "gateway"
                or not re.fullmatch(r"[a-f0-9]{48}", parsed.password or "")
                or parsed.hostname != address or port is None or not 1024 <= port <= 65535
                or parsed.path != expected[profile] or parsed.query or parsed.fragment):
            abort(400)
        sources[profile] = source
    return camera, sources


def network_camera_source(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 1024 or re.search(r"[\s\x00-\x1f\x7f\\#]", value):
        raise ValueError("Enter a valid RTSP URL for a private IPv4 camera.")
    try:
        parsed = urlsplit(value)
        address = ipaddress.ip_address(parsed.hostname or "")
        port = parsed.port
    except (ValueError, TypeError) as error:
        raise ValueError("Enter a valid RTSP URL for a private IPv4 camera.") from error
    if (
        parsed.scheme not in {"rtsp", "rtsps"}
        or not isinstance(address, ipaddress.IPv4Address)
        or str(address) != parsed.hostname
        or not any(address in network for network in CAMERA_NETWORKS)
        or (port is not None and not 1 <= port <= 65535)
        or not parsed.path.startswith("/")
        or parsed.fragment
    ):
        raise ValueError("Use an RTSP or RTSPS URL with a private IPv4 address and stream path.")
    return value


def network_camera_profiles(profiles, *, require_low):
    if not isinstance(profiles, dict) or not profiles or not set(profiles) <= {"low", "high"}:
        raise ValueError("At least one valid RTSP profile is required.")
    if require_low and "low" not in profiles:
        raise ValueError("A low RTSP profile is required; high is optional.")
    return {profile: network_camera_source(source) for profile, source in profiles.items()}


def network_camera_payload(payload):
    if not isinstance(payload, dict) or set(payload) != {"camera", "profiles"}:
        raise ValueError("Camera ID and RTSP profiles are required.")
    camera = payload["camera"]
    if not isinstance(camera, str) or not re.fullmatch(CAMERA_ID, camera):
        raise ValueError("Camera ID must use lowercase letters, digits and hyphens.")
    return camera, network_camera_profiles(payload["profiles"], require_low=True)


def network_camera_update_payload(payload):
    if not isinstance(payload, dict) or set(payload) != {"profiles"}:
        raise ValueError("RTSP profiles are required.")
    return network_camera_profiles(payload["profiles"], require_low=False)


def hls_parameters(asset, args):
    if not HLS_ASSET.fullmatch(asset) or (args and not asset.endswith(".m3u8")):
        abort(400)
    parameters = {}
    for key, values in args.lists():
        if len(values) != 1:
            abort(400)
        value = values[0]
        if key in {"_HLS_msn", "_HLS_part"}:
            if not re.fullmatch(r"[0-9]{1,15}", value):
                abort(400)
        elif key != "_HLS_skip" or value not in {"YES", "v2"}:
            abort(400)
        parameters[key] = value
    return parameters


def create_app(relay, internal_key, *, transport="udp", turn_host="", turn_secret=""):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 48 * 1024

    @app.before_request
    def authenticate():
        key = request.headers.get("X-Camera-Key", "").encode()
        if not internal_key or not hmac.compare_digest(key, internal_key.encode()):
            abort(401)
        if request.path.startswith("/viewer/"):
            session = request.headers.get("X-Camera-Session", "")
            lab = request.headers.get("X-Camera-Lab", "")
            connection = request.headers.get("X-Camera-Connection", "")
            expires = request.headers.get("X-Camera-Expires", "")
            if (not SESSION_ID.fullmatch(session) or not valid_target(lab, connection)
                    or not re.fullmatch(r"[0-9]{1,12}", expires) or int(expires) <= relay.clock()):
                abort(403)
            g.viewer = (session, lab, connection, int(expires))

    @app.after_request
    def no_cache(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(MediaError)
    def media_unavailable(error):
        logging.warning("Camera media request failed: %s", error)
        return jsonify(error="Camera relay or source is unavailable."), 503

    @app.get("/admin/sources")
    def sources():
        origins = relay.managed_source_origins()
        return jsonify(sources=[{"id": camera, "profiles": profiles, "origin": origins.get(camera, "static")}
                                for camera, profiles in sorted(relay.media.profiles().items())])

    @app.get("/admin/sources/<camera>")
    def source_for_edit(camera):
        if not re.fullmatch(CAMERA_ID, camera):
            abort(400)
        sources = relay.managed_sources(camera)
        if not sources:
            if camera in relay.media.profiles():
                return jsonify(error="Only Gateway-managed network camera sources can be edited.",
                               code="CAMERA_SOURCE_NOT_GATEWAY_MANAGED"), 409
            abort(404)
        if relay.managed_source_origins().get(camera) != "gateway":
            return jsonify(error="Only Gateway-managed network camera sources can be edited.",
                           code="CAMERA_SOURCE_NOT_GATEWAY_MANAGED"), 409
        return jsonify(camera=camera, profiles={profile: source for _, profile, source in sources})

    @app.delete("/admin/sources/<camera>")
    def delete_source(camera):
        if not re.fullmatch(CAMERA_ID, camera):
            abort(400)
        try:
            removed_assignments = relay.delete_gateway_source(camera)
        except WerkzeugHTTPException as error:
            code = "CAMERA_SOURCE_NOT_FOUND" if error.code == 404 else "CAMERA_SOURCE_NOT_GATEWAY_MANAGED"
            return jsonify(error=error.description, code=code), error.code or 400
        return jsonify(camera=camera, removedAssignments=removed_assignments)

    @app.post("/admin/import")
    def save_station_camera_source():
        camera, sources = station_camera_sources(request.get_json(silent=True))
        return jsonify(camera=relay.register_managed_source(camera, sources, origin="station")), 201

    @app.post("/admin/network")
    def add_network_camera():
        try:
            camera, sources = network_camera_payload(request.get_json(silent=True))
        except ValueError as error:
            return jsonify(error=str(error), code="CAMERA_SOURCE_INVALID"), 400
        try:
            registered = relay.register_managed_source(camera, sources, origin="gateway")
        except WerkzeugHTTPException as error:
            code = "CAMERA_SOURCE_CONFLICT" if error.code == 409 else "CAMERA_SOURCE_INVALID"
            return jsonify(error=error.description, code=code), error.code or 400
        return jsonify(camera=registered), 201

    @app.patch("/admin/network/<camera>")
    def update_network_camera(camera):
        if not re.fullmatch(CAMERA_ID, camera):
            abort(400)
        try:
            sources = network_camera_update_payload(request.get_json(silent=True))
        except ValueError as error:
            return jsonify(error=str(error), code="CAMERA_SOURCE_INVALID"), 400
        try:
            registered = relay.register_managed_source(
                camera, sources, origin="gateway", merge_profiles=True,
            )
        except WerkzeugHTTPException as error:
            code = "CAMERA_SOURCE_CONFLICT" if error.code == 409 else "CAMERA_SOURCE_NOT_FOUND"
            return jsonify(error=error.description, code=code), error.code or 400
        return jsonify(camera=registered), 200

    @app.get("/admin/labs/<lab>/<connection>")
    def assignments(lab, connection):
        if not valid_target(lab, connection):
            abort(400)
        return jsonify(cameras=relay.assignments(lab, connection))

    @app.route("/admin/labs/<lab>/<connection>/<camera>", methods=["PUT", "DELETE"])
    def update_assignment(lab, connection, camera):
        if not valid_target(lab, connection) or not re.fullmatch(CAMERA_ID, camera):
            abort(400)
        label = None
        if request.method == "PUT":
            payload = request.get_json(silent=True)
            label = payload.get("label") if isinstance(payload, dict) else None
            if not isinstance(label, str) or not 1 <= len(label.strip()) <= 80:
                abort(400)
            if camera not in relay.media.profiles():
                abort(404)
            label = label.strip()
        relay.set_assignment(lab, connection, camera, label)
        return "", 204

    @app.get("/viewer/")
    def viewer_cameras():
        _, lab, connection, _ = g.viewer
        cameras = relay.assignments(lab, connection)
        profiles = relay.media.profiles() if cameras else {}
        catalog = {"connectionId": connection,
                   "cameras": [{**camera, "profiles": profiles.get(camera["id"], [])} for camera in cameras],
                   "maxProfile": relay.quality_cap(), "transport": transport, "fallbacks": ["hls"]}
        return jsonify(catalog)

    @app.get("/viewer/feeds/<camera>/<profile>")
    def viewer_ice_servers(camera, profile):
        _, lab, connection, expires = g.viewer
        path = relay.permitted_path(lab, connection, camera, profile)
        if transport == "turn":
            username = f"{expires}:{uuid4().hex}"
            credential = base64.b64encode(hmac.digest(turn_secret.encode(), username.encode(), "sha1")).decode()
            return jsonify(iceTransportPolicy="relay", iceServers=[{
                "urls": f"turns:{turn_host}:443?transport=tcp", "username": username, "credential": credential,
            }])
        return jsonify(iceServers=relay.media.ice_servers(path))

    @app.post("/viewer/feeds/<camera>/<profile>")
    def viewer_offer(camera, profile):
        if request.mimetype != "application/sdp":
            abort(415)
        body = request.get_data()
        media_sections = [line for line in body.splitlines() if line.startswith(b"m=")]
        if len(media_sections) != 1 or not media_sections[0].startswith(b"m=video "):
            abort(400)
        answer, peer_id = relay.open(*g.viewer, camera, profile, body)
        response = Response(answer, 201, mimetype="application/sdp")
        response.headers["Location"] = f"/guacamole/cameras/peers/{peer_id}"
        return response

    @app.route("/viewer/peers/<peer_id>", methods=["POST", "DELETE"])
    def peer_lease(peer_id):
        close = request.method == "DELETE"
        relay.update_peer(peer_id, *g.viewer, close=close)
        return ("", 204) if close else jsonify(maxProfile=relay.quality_cap())

    @app.get("/viewer/hls/<camera>/<profile>/<asset>")
    def viewer_hls(camera, profile, asset):
        parameters = hls_parameters(asset, request.args)
        _, lab, connection, expires = g.viewer
        if expires <= relay.clock():
            abort(403)
        path = relay.permitted_path(lab, connection, camera, profile)
        status, content_type, body = relay.media.hls(path, asset, parameters)
        return Response(body, status, content_type=content_type)

    return app


def media_environment(transport, turn_ip="", hls_secret=""):
    env = os.environ.copy()
    env.update(MTX_WEBRTC="true", MTX_HLS="true", MTX_HLSADDRESS="127.0.0.1:8888",
               MTX_HLSVARIANT="lowLatency", MTX_HLSALWAYSREMUX="false", MTX_HLSSEGMENTMAXSIZE="4M",
               MTX_HLSCDNSECRET=hls_secret)
    if transport == "turn":
        env.update(MTX_WEBRTCLOCALUDPADDRESS=f"{turn_ip}:8190", MTX_WEBRTCLOCALTCPADDRESS="",
                   MTX_WEBRTCIPSFROMINTERFACES="false", MTX_WEBRTCADDITIONALHOSTS=turn_ip)
    return env


def turn_config(address, host, secret):
    return f"""listening-port=3478
listening-ip=0.0.0.0
relay-ip={address}
realm={host}
fingerprint
use-auth-secret
static-auth-secret={secret}
allowed-peer-ip={address}
denied-peer-ip=0.0.0.0-255.255.255.255
no-udp
no-tls
no-dtls
no-tcp-relay
no-multicast-peers
no-cli
stale-nonce=600
min-port=49152
max-port=49407
total-quota=192
user-quota=2
relay-threads=1
pidfile=/tmp/camera-turn.pid
userdb=/tmp/camera-turn.db
log-file=stdout
"""


def main():
    from waitress.server import create_server

    secret = Path("/run/secrets/ops_internal_auth_token").read_text(encoding="utf-8").strip()
    if not secret:
        raise RuntimeError("The Gateway internal credential is empty")
    transport = os.getenv("CAMERA_RELAY_TRANSPORT", "udp")
    if transport not in {"udp", "turn"}:
        raise RuntimeError("CAMERA_RELAY_TRANSPORT must be udp or turn; LL-HLS is always enabled as fallback")
    turn_host = os.getenv("CAMERA_TURN_HOST", "").lower()
    turn_secret = ""
    turn_ip = ""
    if transport == "turn":
        if not TURN_HOST.fullmatch(turn_host) or len(turn_host) > 253:
            raise RuntimeError("CAMERA_TURN_HOST must be a DNS hostname")
        turn_ip = socket.gethostbyname(socket.gethostname())
        address = ipaddress.IPv4Address(turn_ip)
        if not address.is_private or address.is_loopback:
            raise RuntimeError("TURN requires a private container address")
        turn_secret = secrets.token_hex(32)
    hls_secret = secrets.token_hex(32)
    relay = CameraRelay("/state/assignments.db", MediaMTX(hls_secret))
    app = create_app(relay, secret, transport=transport, turn_host=turn_host, turn_secret=turn_secret)
    media = subprocess.Popen(["/mediamtx", "/etc/cameras/mediamtx.yml"],
                             env=media_environment(transport, turn_ip, hls_secret))
    turn = None
    server = None

    def shutdown(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    try:
        if transport == "turn":
            turn_file = Path("/tmp/camera-turn.conf")
            with NamedTemporaryFile(mode="w", dir="/tmp", delete=False) as config_file:
                config_file.write(turn_config(turn_ip, turn_host, turn_secret))
            os.replace(config_file.name, turn_file)
            turn = subprocess.Popen(["/usr/bin/turnserver", "-c", str(turn_file)])
        if relay.managed_sources():
            deadline = time.monotonic() + 30
            while True:
                if media.poll() is not None:
                    raise RuntimeError("Camera media server exited during source restore")
                try:
                    relay.restore_managed_sources()
                    break
                except MediaError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.5)
        server = create_server(app, host="0.0.0.0", port=8080, threads=64,
                               max_request_header_size=8192, max_request_body_size=48 * 1024)
        # A failure to revoke an expired peer stops MediaMTX, so leases cannot
        # outlive the process that owns them.
        signaling = Thread(target=server.run, daemon=True)
        signaling.start()
        while media.poll() is None and (turn is None or turn.poll() is None) and signaling.is_alive():
            relay.reap()
            time.sleep(0.5)
        raise RuntimeError("Camera service exited")
    except MediaError:
        logging.error("Unable to revoke an expired camera peer; stopping the camera relay")
        raise
    finally:
        children = [media] if turn is None else [media, turn]
        for child in children:
            child.terminate()
        for child in children:
            try:
                child.wait(timeout=2 if turn is not None else 3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if server:
            server.close()


if __name__ == "__main__":
    main()
