# Installation Guide — Manual Docker Compose

Use this guide if you want full control over every configuration step without running
the interactive setup script.

Before editing environment files, choose the control-plane topology in
[Deployment architectures](../deployment-architectures.md). The complete
variable ownership and optional-profile reference is
[Configuration reference](../reference/configuration.md).

## Prerequisites

| Requirement | Minimum version |
|---|---|
| Docker Engine (Linux) or Docker Desktop (Windows/macOS) | 20.10+ |
| Docker Compose plugin | 2.14.0+ (`docker compose`; legacy `docker-compose` is not supported) |
| Git | any recent version |
| 2 CPU cores, 4 GB RAM, 20 GB free disk | — |

### Linux kernel for local image builds

The Guacamole build uses GNU tar from its Tomcat base image to unpack the
verified `guacamole-auth-ban` archive. Recent builds of that base image contain
GNU tar 1.35 with glibc 2.43; this combination uses `openat2`, available in
upstream Linux 5.6 and newer. When the base image has this combination, the
Docker daemon's Linux kernel must provide `openat2`; otherwise extraction can
fail with `Function not implemented`, even from inside a container. This is a
build-host compatibility requirement for that Guacamole base-image revision,
not a general minimum kernel for running already-built Gateway images. Recheck
it when changing the Tomcat base image in `guacamole/Dockerfile`.

## Step 1 — Clone the repository

```bash
git clone --recurse-submodules https://github.com/DecentraLabsCom/Lab-Gateway.git /srv/lab-gateway
cd /srv/lab-gateway
```

If you already cloned without `--recurse-submodules`, initialise the submodule manually:

```bash
git submodule update --init --recursive
```

## Step 2 — Create environment files

```bash
cp .env.example .env
cp blockchain-services/.env.example blockchain-services/.env
```

## Step 3 — Configure `.env` (Gateway)

Open `.env` and set at minimum:

```env
# Your public domain
SERVER_NAME=lab.your-institution.edu

# Strong passwords — do not leave defaults
MYSQL_ROOT_PASSWORD=change_to_strong_password
GUACAMOLE_MYSQL_PASSWORD=change_to_strong_password
BLOCKCHAIN_MYSQL_PASSWORD=change_to_strong_password
OPS_BACKEND_MYSQL_PASSWORD=change_to_strong_password
OPS_GUACAMOLE_MYSQL_PASSWORD=change_to_strong_password
GUACAMOLE_MYSQL_USER=guacamole_app
BLOCKCHAIN_MYSQL_USER=blockchain_app
OPS_BACKEND_MYSQL_USER=ops_backend
OPS_GUACAMOLE_MYSQL_USER=ops_guac
OPS_SECRETS_KEY=<stable-fernet-key>
STATION_MANAGEMENT_CIDRS=10.192.38.0/24
OPS_WINRM_TRUST_PATH=/app/data/winrm-certificates

# Guacamole admin (do not use 'guacadmin' in production)
GUAC_ADMIN_USER=admin
GUAC_ADMIN_PASS=change_to_strong_password

# Protect wallet/billing routes from public networks
ADMIN_ACCESS_TOKEN=change_to_random_token

# Protect lab manager and ops endpoints
LAB_MANAGER_TOKEN=change_to_random_token

# Exact browser origins allowed by Gateway/OpenResty; when listing multiple,
# include every required Marketplace origin. Empty uses MARKETPLACE_URL + Gateway origin.
CORS_ALLOWED_ORIGINS=https://www.decentralabs-marketplace.app

# Required by Compose interpolation; use the public FMU origin when FMU is enabled
FMU_JWT_AUDIENCE=https://lab.your-institution.edu/fmu
```

`STATION_MANAGEMENT_CIDRS` contains the destination networks of the Lab Station
addresses that Ops Worker is allowed to manage. Every configured Station
address must resolve within one of these networks. This is not the Gateway's
source subnet and is not necessarily the
same as `WOL_LAN_SUBNET`; a route only shows how to reach an address, not which
network should be authorized. Set the actual Station network(s) for each
Gateway; they may differ between Gateways and several CIDRs can be comma
separated. This allowlist is required before configuring any Ops host. Windows Stations use
WinRM HTTPS on port 5986; Lab Manager provisions new Windows hosts with Station
Contract v3 by default and keeps v2 available for legacy Stations. Linux v3
uses SSH on the host's configured port. If a host is entered directly in the
static catalog, set
`contract.major` to `3` for a current Station or `2` for a legacy Station.
`WINRM_MANAGEMENT_CIDRS` remains a compatibility alias for existing deployments.
This value is a security policy, not a value inferred from Guacamole:
Guacamole may also contain administration-only desktop connections and does
not provide the authorized network mask.

Use the actual Station network CIDR(s) for this Gateway. If only one Station
is authorized, use a host-specific `/32`, for example:

```env
STATION_MANAGEMENT_CIDRS=10.192.38.82/32
```

For several Stations on the same `/24`, use that actual subnet instead, for
example `10.192.38.0/24`. On a Lite gateway, configure the CIDR of the local
Stations managed by that Lite gateway.

### Optional Linux physical Station LAN overlay

If the Linux Gateway's physical NIC reaches the Station VLAN and `guacd` needs
direct RDP access or `ops-worker` needs WoL/management access, enable the
macvlan overlay in `.env`:

```env
COMPOSE_FILE=docker-compose.yml:docker-compose.wol.yml
WOL_LAN_PARENT=eno3
WOL_LAN_SUBNET=10.192.38.0/24
WOL_LAN_IP_RANGE=10.192.38.240/28
WOL_LAN_GUACD_IPV4=10.192.38.241
WOL_LAN_OPS_WORKER_IPV4=10.192.38.242
WOL_LAN_CAMERA_RELAY_IPV4=10.192.38.243
# Set false if NAT changes the source addresses seen by Stations.
STATION_NETWORK_CONFIG_AUTHORITATIVE=true
# WOL_LAN_GATEWAY=10.192.38.1
```

Exclude `WOL_LAN_IP_RANGE` from the dynamic pool of the actual DHCP server,
whether that is the router or `dnsmasq` running on the Gateway host. Docker IPAM
does not coordinate with DHCP, and neither Compose nor `setup.sh` modifies that
service. Check leases before changing an existing pool. For example, with a
`/24` subnet and `WOL_LAN_IP_RANGE=10.192.38.240/28`, reserve hosts `.240–.254`
for macvlan and end the DHCP pool at `.239` or earlier; `.255` is broadcast. If
`dnsmasq` loads `/etc/dnsmasq.d` through `conf-dir`, keep backup files outside
that directory. Choose unused host addresses inside the reserved range for
`guacd` and `ops-worker`. `setup.sh` suggests the address after the larger of
those two for `camera-relay` when it remains inside the reserved range and is
not the VLAN gateway. For manual Compose configuration, use that same address
when it is free; check DHCP leases first. Compose pins the three addresses so the
Windows RDP/WinRM sources and the camera reader source used by Windows or Linux
Stations remain stable after container recreation. `WOL_LAN_GATEWAY` is
optional for an isolated VLAN; if configured,
it must be the Station VLAN router. The overlay is Linux-only and preserves
the services' existing private Compose networks. With the overlay enabled,
OpenResty serves `/.well-known/lab-station-network.json` over the existing
Gateway HTTPS listener. Windows firewall setup and camera configuration on
both Station platforms ask for the Gateway HTTPS address when it has not
already been saved, then build this fixed path. The endpoint only responds to
clients whose source is inside `WOL_LAN_SUBNET`; use a hostname with a trusted
certificate that resolves to an HTTPS listener reachable from the Station
VLAN. If a reverse proxy is used, configure OpenResty's trusted `real_ip`
settings for that proxy so it can verify the Station source; never trust
arbitrary forwarded headers.
Set `STATION_NETWORK_CONFIG_AUTHORITATIVE=false` if NAT changes the addresses a
Station sees; clients then ask for the manual source values.
Validate it with `docker compose config --quiet` before starting the stack.

For a Full gateway, configure the credentials used by opaque access-code
redemption and FMU session observation. The JSON values must be valid JSON
objects. `SERVER_NAME` remains hostname-only for URL construction; the
technical gateway ID is the normalized public host plus `:HTTPS_PORT` when the
HTTPS port is not 443. This prevents two gateways on the same hostname from
sharing credentials:

```env
HTTPS_PORT=8443
AUTH_ACCESS_CODE_REDEEMER_TOKEN=<random-redeemer-token>
ACCESS_CODE_ENCRYPTION_KEY=<url-safe-base64-key-for-32-bytes>
ACCESS_CODE_REDEEMER_CREDENTIALS_JSON={"lab.your-institution.edu:8443":"<random-redeemer-token>"}
SESSION_OBSERVER_GATEWAY_ID=lab.your-institution.edu:8443
SESSION_OBSERVER_SIGNING_SECRET=<url-safe-base64-secret-for-32-bytes>
SESSION_OBSERVER_CREDENTIALS_JSON={"lab.your-institution.edu:8443":"<url-safe-base64-secret-for-32-bytes>"}
```

Generate the encryption key and observer secret independently. Both must decode
to exactly 32 bytes:

```bash
openssl rand -base64 32 | tr '+/' '-_' | tr -d '='
```

Run the command twice and use separate values. The redeemer token can be any
unique high-entropy secret; for example:

```bash
openssl rand -hex 32
```

Lite gateways must use the credentials and trust bundle issued by the remote
Full gateway instead of inventing local Full-mode maps.

## Step 3a — Generate Compose secret files

The Compose file uses host-backed secret files because several services run
with a read-only root filesystem. On Linux, do not run the commands below until
Step 5 is complete: `HOST_UID`, `HOST_GID` and the persistent directories must
be ready first. Then run the validator and generate the files before running
`docker compose config` or `docker compose up`.

Linux, macOS, or WSL:

```bash
python3 scripts/validate-gateway-env.py --env .env
bash scripts/sync-compose-secrets.sh
```

Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Validate-GatewayEnv.ps1 -EnvPath .\.env
powershell -ExecutionPolicy Bypass -File .\scripts\Sync-ComposeSecrets.ps1
```

Validate the rendered Compose model before starting services:

```bash
docker compose config --quiet
docker compose config --services
docker compose config --profiles
```

The command creates the ignored `secrets/` directory with mode `0750` and
`0644` files. The file mode must allow non-root services to read Compose's
mounted secrets; the directory still restricts local host access. Run it again
whenever a secret value in `.env` changes. Never commit or delete this
directory while the deployment is in use.

#### Gateway mode

**Full mode** (this institution issues its own JWTs):

```env
# Leave ISSUER empty — this is the default
ISSUER=
```

**Lite mode** (trust JWTs from a remote provider authority, either a Full
gateway or standalone `blockchain-services` provider backend):

```env
ISSUER=https://auth-gateway.other-institution.edu/auth
BLOCKCHAIN_SERVICES_ENABLED=false
```

Lite is an access-plane mode, not a second issuer. The root Compose file keeps
the embedded `blockchain-services` container dormant
(`BLOCKCHAIN_SERVICES_ENABLED=false`) and OpenResty uses the remote issuer for
access-code, FMU and observation calls. For Full + N Lite or standalone `blockchain-services` + N
Lite, configure the Full-issued trust bundle or equivalent per-Lite values,
gateway ID and explicit provisioner route; see [Deployment Architectures](../deployment-architectures.md).

#### Bind address

```env
# Accessible from outside (production default)
OPENRESTY_BIND_ADDRESS=0.0.0.0

# Local only (development)
OPENRESTY_BIND_ADDRESS=127.0.0.1
```

#### Behind a NAT/router with port forwarding

If your institution exposes port 8043 externally but Docker listens on 443:

```env
HTTPS_PORT=8043
OPENRESTY_BIND_HTTPS_PORT=443
```

## Step 4 — Configure `blockchain-services/.env`

```env
# Smart contract address (from Smart-Contracts deployment)
CONTRACT_ADDRESS=0xYourContractAddress

# RPC endpoints (comma-separated for failover)
ETHEREUM_SEPOLIA_RPC_URL=https://ethereum-sepolia-rpc.publicnode.com,https://0xrpc.io/sep

# Provider features (required for full Lab Gateway mode)
BLOCKCHAIN_SERVICES_MODE=provider-consumer
FEATURES_PROVIDERS_ENABLED=true
FEATURES_PROVIDERS_REGISTRATION_ENABLED=true

# Origins allowed by the blockchain service
ALLOWED_ORIGINS=https://lab.your-institution.edu,https://www.decentralabs-marketplace.app
MARKETPLACE_PUBLIC_KEY_URL=https://www.decentralabs-marketplace.app/.well-known/jwks.json
```

Leave `INSTITUTIONAL_WALLET_ADDRESS` and `INSTITUTIONAL_WALLET_PASSWORD` empty — they
are populated automatically after you create or import a wallet through the web console.

## Step 5 — Set file ownership (Linux/macOS only)

Use the UID and GID of the non-root account that owns the deployment and runs
Docker commands. Do not leave the example values unless they are your actual
IDs:

```bash
id -u && id -g
```

Set the resulting values in `.env`:

```env
HOST_UID=1000
HOST_GID=1000
```

Create the bind-mounted directories before starting Compose. Both
`fmu-access-state` and `fmu-executor-state` must be writable by the configured
service UID: OpenResty stores encrypted, durable FMU session mappings in the
first, while `fmu-local-dev` stores job history and results in the second.
Compose now fails if `fmu-executor-state` is missing instead of silently
creating a root-owned directory:

```bash
gateway_uid="$(id -u)"
gateway_gid="$(id -g)"

mkdir -p blockchain-data certs fmu-access-state fmu-executor-state lab-content fmu-data \
  fmu-proxy-runtime/binaries/linux64 \
  fmu-proxy-runtime/binaries/win64 \
  fmu-proxy-runtime/binaries/darwin64 \
  ops-data/guac-revocation-spool \
  ops-data/winrm-certificates

sudo chown -R "${gateway_uid}:${gateway_gid}" \
  blockchain-data certs fmu-access-state fmu-executor-state lab-content ops-data
chmod 700 fmu-access-state fmu-executor-state
chmod 755 lab-content fmu-data fmu-proxy-runtime \
  fmu-proxy-runtime/binaries fmu-proxy-runtime/binaries/linux64 \
  fmu-proxy-runtime/binaries/win64 fmu-proxy-runtime/binaries/darwin64
chmod 700 ops-data ops-data/guac-revocation-spool ops-data/winrm-certificates
```

Do not start Compose if this preflight fails. A bind mount created by Docker
before this step is commonly owned by `root:root`, while `ops-worker` runs as
the non-root `HOST_UID:HOST_GID` identity:

```bash
test -w ops-data/winrm-certificates || {
  echo "ops-data/winrm-certificates is not writable by the deployment user" >&2
  exit 1
}
test -w fmu-executor-state || {
  echo "fmu-executor-state is not writable by the deployment user" >&2
  exit 1
}
```

On an existing installation, repeat the `chown` command after an upgrade: Git,
image rebuilds and container restarts do not change ownership of host bind
mounts. If the directory is already owned by root, run the repair with `sudo`
before running `docker compose`.

If you run the stack through `sudo`, preserve the deployment account's
`HOST_UID` and `HOST_GID`; do not silently replace them with root's IDs.

Ops Worker also needs to read the public Station Contract v3 schemas from its
read-only bind mount. On Linux/macOS, set the repository permissions before
starting Compose (repeat after an update if the checkout no longer has these
modes):

```bash
chmod 755 contracts contracts/station contracts/station/v3
chmod 644 contracts/station/v3/*.json
```

If the repository files are owned by root, run these commands with `sudo`.
The setup script repairs these permissions automatically. If you change them
on a running manual deployment, restart the worker with
`docker compose restart ops-worker`.

## Step 6 — Add SSL certificates

**Production** — place your CA-issued or Let's Encrypt certificates here:

```
certs/
├── fullchain.pem   # Full certificate chain
└── privkey.pem     # Private key
```

These are the stable paths consumed by OpenResty. If Certbot is enabled, its
managed lineage is stored separately under
`certs/live/<primary-domain>/`; the deploy hook validates a renewed pair and
promotes it to the stable paths before OpenResty reloads it.

**Let's Encrypt (automated)** — set in `.env` and start with the `certbot` profile:

```env
CERTBOT_DOMAINS=lab.your-institution.edu
CERTBOT_EMAIL=admin@your-institution.edu
CERTBOT_STAGING=0
```

```bash
docker compose --profile certbot up -d certbot-init certbot-renew
```

The domain must resolve to this gateway and HTTP port 80 must be reachable for
the HTTP-01 challenge.

`certbot-renew` checks twice daily. On renewal, OpenResty validates the matching
certificate/key pair and reloads automatically (60 seconds by default), so no
manual restart is required. A valid CA certificate already present in the
stable `certs/` paths is preserved until the Certbot profile is deliberately
enabled; enabling it performs the migration to Let's Encrypt after the first
successful issuance.

To verify the renewal configuration without replacing the live certificate:

```bash
docker compose run --rm --profile certbot certbot renew --dry-run \
  --deploy-hook "sh /usr/local/bin/deploy-hook.sh"
```

**Development** — self-signed certificates are generated automatically on first start
if `certs/` is empty.

## Step 7 — Start the stack

```bash
docker compose up -d --build
```

Watch the logs while containers initialise:

```bash
docker compose logs -f
```

Enable optional services only when they are configured and required. For
example, the production FMU facade is Station-only and uses its own profile:

```env
FMU_RUNNER_ENABLED=true
FMU_BACKEND_MODE=station
FMU_LOCAL_DEV_MODE=false
FMU_STATION_BASE_URL=https://station.internal.example
FMU_STATION_INTERNAL_TOKEN=<station-internal-token>
```

```bash
docker compose --profile fmu-runner up -d --build
```

For physical-laboratory camera video, initialize the private MediaMTX file if
it does not already exist, then add the camera profile and viewer network
settings to `.env`:

In **Lab Manager → Cameras**, add Gateway-reachable IP cameras in the **Camera
sources** card without selecting a laboratory; assign saved sources to a
destination lab in the separate **Camera assignments** card. The optional
Station import in the sources card is for USB cameras and cameras reachable
only from a Station. The private file is only for advanced MediaMTX path
settings; select the viewer transport and configure TURN separately in `.env`.

```bash
if [ ! -e camera-relay/mediamtx.local.yml ]; then
  install -m 600 camera-relay/mediamtx.example.yml camera-relay/mediamtx.local.yml
fi
camera_uid="$(sed -n 's/^HOST_UID=//p' .env)"
camera_gid="$(sed -n 's/^HOST_GID=//p' .env)"
sudo chown "${camera_uid}:${camera_gid}" camera-relay/mediamtx.local.yml
sudo chmod 600 camera-relay/mediamtx.local.yml
```

On Windows PowerShell, create it only when missing and restrict its ACL:

```powershell
if (-not (Test-Path -LiteralPath .\camera-relay\mediamtx.local.yml)) {
  Copy-Item -LiteralPath .\camera-relay\mediamtx.example.yml -Destination .\camera-relay\mediamtx.local.yml
}
icacls .\camera-relay\mediamtx.local.yml /inheritance:r /grant:r "$($env:USERNAME):F" '*S-1-5-18:F' '*S-1-5-32-544:F'
```

```env
COMPOSE_PROFILES=cameras
CAMERA_RELAY_CONFIG=./camera-relay/mediamtx.local.yml
CAMERA_RELAY_TRANSPORT=udp
CAMERA_RELAY_BIND_ADDRESS=0.0.0.0
CAMERA_RELAY_PUBLIC_HOSTS=lab.your-institution.edu
```

`CAMERA_RELAY_TRANSPORT` selects the primary WebRTC transport for the whole
Gateway:

- `udp` (default) uses HTTPS for signaling and UDP 8189 for video. Keep the
  settings above and allow or forward UDP 8189 through the host and site
  firewalls.
- `turn` uses the Gateway's built-in TURN/TLS service over the same public TCP
  443 as HTTPS. No external TURN server is needed. Add these values to `.env`:

  ```env
  CAMERA_RELAY_TRANSPORT=turn
  CAMERA_TURN_HOST=turn.lab.your-institution.edu
  HTTPS_PORT=443
  OPENRESTY_BIND_HTTPS_PORT=443
  CAMERA_RELAY_BIND_ADDRESS=127.0.0.1
  ```

  Create a DNS A record for `CAMERA_TURN_HOST` pointing directly to the
  Gateway's public IP; do not put an HTTP-only proxy in front of this hostname.
  Allow TCP 443 to the Gateway. `HTTPS_PORT` and `OPENRESTY_BIND_HTTPS_PORT`
  must both be `443` so OpenResty can route HTTPS and TURN by TLS SNI.

  TURN needs a trusted TLS certificate whose SAN includes
  `CAMERA_TURN_HOST`. Install a separate certificate and key at
  `certs/turn/fullchain.pem` and `certs/turn/privkey.pem`, readable by the
  Gateway runtime identity, or use the standard `certs/fullchain.pem` and
  `certs/privkey.pem` pair if that certificate covers both `SERVER_NAME` and
  `CAMERA_TURN_HOST`. For a new shared Let's Encrypt certificate, list both
  names in the comma-separated `CERTBOT_DOMAINS`. For an existing installation,
  verify or reissue the active certificate so it includes the TURN name;
  changing `CERTBOT_DOMAINS` alone does not add a name to an already-issued
  certificate. For the HTTP-01 challenge, both names must resolve to this
  Gateway and public TCP 80 must be reachable. OpenResty must be reloaded after
  renewing a separate TURN certificate. Public UDP 8189 is not needed for
  viewers in this mode.

Low-Latency HLS is always enabled over the Gateway's existing HTTPS
connection. The browser switches to it automatically if WebRTC is unavailable
or playback fails; it needs no additional DNS name or viewer-facing port and
uses the same profile that failed (`high` or `low`). This can work around a
blocked UDP/TURN path. If WebRTC `high` is connected but quality is poor, the
panel downgrades to WebRTC `low`; if WebRTC cannot connect, it switches
directly to HLS and keeps the profile. TURN can also carry either profile.
**Retry** starts again with WebRTC `low` over the selected UDP or TURN
transport. HLS cannot restore a camera whose RTSP source is unavailable.

If an existing `.env` still sets `CAMERA_RELAY_TRANSPORT=hls`, change it to
`udp` or `turn`. The setup script migrates that old selection to `udp` when you
accept the displayed default.

If other optional profiles are enabled, include them in the comma-separated
`COMPOSE_PROFILES` value too. Start the camera routes and relay with:

```bash
docker compose --profile cameras up -d --build openresty ops-worker camera-relay
```

The setup script can collect the primary transport and TURN hostname
interactively; it does not create DNS records or automatically add the TURN
hostname to `CERTBOT_DOMAINS`. Include both names there for Certbot to issue a shared
certificate, or install a separate TURN certificate as described above. See
[Physical laboratory cameras](../workflows/physical-lab-cameras.md) for Station
imports, direct IP-camera sources, and the transport behavior.

For development-only FMU execution, use `fmu-local-dev` instead; never start
both FMU profiles. The profile pulls the shared FMU Executor image configured
by `FMU_EXECUTOR_IMAGE` (default the digest-pinned reference in
`fmu-executor/SOURCE.lock.json`)
and delegates execution to it. No additional repository clone is needed. Set
the local mode explicitly in `.env`:

`setup.sh` creates `fmu-executor-state/` as a private bind-mounted directory
for reservation-scoped history and results. The manual install creates and
assigns it in Step 5. Use FMU Executor 0.3.4 or newer for batch jobs,
cancellation, and the new history routes.

```env
FMU_RUNNER_ENABLED=true
FMU_BACKEND_MODE=local
FMU_LOCAL_DEV_MODE=true
AAS_ENABLED=true
COMPOSE_PROFILES=fmu-local-dev,aas
```

```bash
docker compose --profile fmu-local-dev --profile aas up -d --build openresty fmu-runner-local
```

The local runner needs `secrets/session_observer_signing_secret`, generated
from `SESSION_OBSERVER_SIGNING_SECRET`, to redeem FMU tickets and record
accepted sessions. The local Executor and facade share the generated internal
development FMU token. It is separate from the Lab Station token. Neither
needs Station or administrator credentials.

For local development, copy the FMU fixture into the Gateway's `fmu-data`
mount using the [Executor's storage layout and access-key rules](https://github.com/DecentraLabsCom/FMU-Executor/blob/main/README.md#fmu-provisioning).
See [Gateway FMU development data](../../fmu-data/README.md) for the local
example sync and [FMI/FMU support](../fmi-fmu-support.md) for publication and
reservation access. Production FMUs are provisioned on Lab Station.

`FMU_BACKEND_MODE` controls FMU execution location; Full/Lite authentication
controls the JWKS source independently. See the
[configuration reference](../reference/configuration.md).

## Step 8 — Verify health

```bash
# Gateway routing layer
curl -k https://localhost/health

# Blockchain services
curl -k https://localhost/.well-known/openid-configuration
```

Both should return JSON without errors. The public health response is intentionally redacted; Lab Manager operators can use `/health/details` with the configured `LAB_MANAGER_TOKEN` for backend diagnostics.

When FMU is enabled, verify the selected runner and the durable state mount:

```bash
docker compose ps openresty fmu-runner fmu-runner-local
docker compose exec -T openresty id
stat -c '%u:%g %a %n' fmu-access-state
docker compose exec -T openresty sh -c '
  set -eu
  probe=/var/lib/openresty/fmu-access/.write-test-$$
  printf test > "$probe"
  rm -f "$probe"
  echo "OpenResty can write FMU access state"
'
```

The OpenResty UID/GID must match the owner of `fmu-access-state`. A successful
health check alone does not test this write path.

Verify the Ops Worker bind mount as well:

```bash
docker compose exec -T ops-worker sh -c '
  set -eu
  test -w /app/data/winrm-certificates
  echo "ops-worker can write WinRM trust state"
'
```

## Step 9 — Create the institutional wallet

1. Open `https://lab.your-institution.edu/wallet-dashboard`.
2. Enter the `ADMIN_ACCESS_TOKEN` from `.env`.
3. Click **Create wallet** or **Import wallet**.
4. Restart `blockchain-services` to load the wallet configuration:

```bash
docker compose restart blockchain-services
```

![Wallet and billing dashboard](../images/wallet-dashboard.png)

## Step 10 — Configure lab connections in Guacamole

See [Guacamole Connections](../configuring-lab-connections/guacamole-connections.md).

## Useful commands

```bash
# Stop everything
docker compose down

# Restart a single service
docker compose restart openresty

# Follow logs for one service
docker compose logs -f blockchain-services

# Force rebuild after code changes
docker compose up -d --build blockchain-services
```

## Next steps

- [NixOS installation](install-nixos.md)
- [End-to-end operator tutorial](../tutorials/tutorial-first-lab-session.md)
- [Operations and health](../reference/operations-and-health.md)
