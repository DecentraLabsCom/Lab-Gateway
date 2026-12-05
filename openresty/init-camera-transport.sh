#!/bin/sh

configure_camera_transport() {
    mkdir -p /tmp/gateway-camera-stream.d || return 1
    case "${CAMERA_RELAY_TRANSPORT:-udp}" in
        udp)
            rm -f /tmp/gateway-camera-stream.d/turn.conf || return 1
            printf 'listen 443 ssl;\n' > /tmp/gateway-https-listen.conf
            return
            ;;
        turn) ;;
        *) echo "CAMERA_RELAY_TRANSPORT must be udp or turn" >&2; return 1 ;;
    esac

    turn_host=$(printf '%s' "${CAMERA_TURN_HOST:-}" | tr '[:upper:]' '[:lower:]')
    web_host=$(printf '%s' "${SERVER_NAME:-}" | tr '[:upper:]' '[:lower:]')
    if [ "${#turn_host}" -gt 253 ] || [ "$turn_host" = "$web_host" ] ||
        ! printf '%s\n' "$turn_host" | grep -Eq '^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'; then
        echo "CAMERA_TURN_HOST must be a DNS hostname distinct from SERVER_NAME" >&2
        return 1
    fi
    if [ "${HTTPS_PORT:-443}" != 443 ] || [ "${OPENRESTY_BIND_HTTPS_PORT:-443}" != 443 ]; then
        echo "Camera TURN requires the Gateway's external HTTPS port to be 443" >&2
        return 1
    fi

    turn_cert="$SSL_DIR/turn/fullchain.pem"
    turn_key="$SSL_DIR/turn/privkey.pem"
    if [ ! -e "$turn_cert" ] && [ ! -e "$turn_key" ]; then
        turn_cert="$CERT_FILE"
        turn_key="$KEY_FILE"
    fi
    if ! (SERVER_NAME="$turn_host"; cert_pair_is_usable "$turn_cert" "$turn_key"); then
        echo "TURN requires a valid TLS certificate for $turn_host in certs/turn/ or in the Gateway TLS pair" >&2
        return 1
    fi

    cat > /tmp/gateway-https-listen.conf <<'EOF' || return 1
listen 127.0.0.1:8443 ssl proxy_protocol;
set_real_ip_from 127.0.0.1;
real_ip_header proxy_protocol;
port_in_redirect off;
EOF

    cat > /tmp/gateway-camera-stream.d/turn.conf <<EOF
stream {
    resolver 127.0.0.11 valid=5s ipv6=off;
    map \$ssl_preread_server_name \$camera_tls_backend {
        $turn_host 127.0.0.1:8444;
        default 127.0.0.1:8443;
    }
    map \$server_port \$camera_turn_backend {
        default camera-relay:3478;
    }
    server {
        listen 443;
        ssl_preread on;
        proxy_protocol on;
        proxy_connect_timeout 3s;
        proxy_timeout 1h;
        proxy_pass \$camera_tls_backend;
    }
    server {
        listen 127.0.0.1:8444 ssl proxy_protocol;
        ssl_certificate $turn_cert;
        ssl_certificate_key $turn_key;
        ssl_protocols TLSv1.2 TLSv1.3;
        proxy_connect_timeout 3s;
        proxy_timeout 1h;
        proxy_pass \$camera_turn_backend;
    }
}
EOF
}
