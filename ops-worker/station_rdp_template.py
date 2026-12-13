"""Preview and apply the Guacamole RDP settings for a registered Station."""

from flask import Blueprint, jsonify, request
from sqlalchemy import bindparam, text

from labstation_paths import resolve_labstation_paths, root_from_executable
from station_wake import management_port, management_transport


_TINY_DESK = {
    "security": "any",
    "disable-gfx": "true",
    "disable-audio": "true",
    "disable-copy": "true",
    "disable-paste": "true",
    "enable-drive": "false",
    "enable-printing": "false",
    "enable-audio-input": "false",
    "color-depth": "24",
    "resize-method": None,
    "initial-program": None,
    "remote-app": None,
}


def _template(host):
    transport = management_transport(host)
    platform = host.get("platform") or ("linux" if transport == "ssh" else "windows")
    if host.get("profile") == "fmu-only":
        return None, {}
    if platform == "linux" and transport == "ssh" and host.get("profile") != "fmu-only":
        return "Linux Tiny Desk / XRDP", _TINY_DESK.copy()
    if platform == "windows" and transport == "winrm" and management_port(host, transport) == 5986:
        install_root = root_from_executable(resolve_labstation_paths(host)["labstation_exe"])
        if install_root and install_root.is_absolute():
            directory = install_root / "remote-app"
            return "Windows AppControl RemoteApp", {
                "security": "any",
                "remote-app": str(directory / "AppControl.exe"),
                "remote-app-dir": str(directory),
                "initial-program": None,
            }
    return None, {}


def create_station_rdp_template_blueprint(*, find_host, get_engine):
    bp = Blueprint("station_rdp_template", __name__)

    @bp.route("/api/station/hosts/<host_name>/connections/<int:connection_id>/rdp-template", methods=["GET", "POST"])
    def rdp_template(host_name, connection_id):
        host = find_host(host_name)
        name, desired = _template(host) if host else (None, {})
        if not name or not host.get("address"):
            return jsonify(error="No RDP template is available for this Station."), 404
        engine = get_engine()
        if engine is None:
            return jsonify(error="Guacamole connection inventory is unavailable."), 503
        apply = request.method == "POST"
        with engine.begin() as conn:
            lock_clause = " FOR UPDATE" if apply and engine.dialect.name in {"mysql", "mariadb"} else ""
            row = conn.execute(text(
                "SELECT connection_name, protocol FROM guacamole_connection WHERE connection_id = :id" + lock_clause
            ), {"id": connection_id}).mappings().one_or_none()
            if not row or row["protocol"] != "rdp":
                return jsonify(error="Select an RDP connection for this Station."), 404
            current_query = text(
                "SELECT parameter_name, parameter_value FROM guacamole_connection_parameter "
                "WHERE connection_id = :id AND parameter_name IN :names" + lock_clause
            ).bindparams(bindparam("names", expanding=True))
            current = dict(conn.execute(current_query, {
                "id": connection_id, "names": ["hostname", *desired],
            }).all())
            if str(current.get("hostname", "")).casefold() != str(host["address"]).casefold():
                return jsonify(error="This connection does not target the registered Station address."), 409
            if current.get("security"):
                desired.pop("security", None)
            changes = [
                {"parameter": key, "before": current.get(key), "after": value}
                for key, value in desired.items() if current.get(key) != value
            ]
            if apply:
                body = request.get_json(silent=True)
                if not isinstance(body, dict) or body.get("changes") != changes:
                    return jsonify(error="Connection settings changed. Preview the template again."), 409
                for change in changes:
                    params = {"id": connection_id, "name": change["parameter"], "value": change["after"]}
                    conn.execute(text(
                        "DELETE FROM guacamole_connection_parameter WHERE connection_id = :id AND parameter_name = :name"
                    ), params)
                    if change["after"] is not None:
                        conn.execute(text(
                            "INSERT INTO guacamole_connection_parameter (connection_id, parameter_name, parameter_value) "
                            "VALUES (:id, :name, :value)"
                        ), params)
        return jsonify(template=name, connection=row["connection_name"], changes=changes, applied=apply)

    return bp
