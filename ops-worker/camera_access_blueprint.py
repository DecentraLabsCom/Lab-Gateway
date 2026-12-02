"""Private authorization lookup for camera signaling and peer renewals."""

import re

from flask import Blueprint, request


def create_camera_access_blueprint(*, has_active_reservation):
    blueprint = Blueprint("camera_access", __name__)

    @blueprint.get("/api/camera-reservation")
    def camera_reservation():
        reservation = request.args.get("reservation", "").lower()
        lab = request.args.get("lab", "")
        if not re.fullmatch(r"0x[0-9a-f]{64}", reservation) or not re.fullmatch(r"[1-9][0-9]{0,77}", lab):
            return "", 400
        return "", 204 if has_active_reservation(reservation, lab) else 403

    return blueprint
