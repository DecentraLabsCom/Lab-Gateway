# Installation Guide — Setup Script (Recommended)

The setup script is the fastest way to get Lab Gateway running. It handles prerequisites,
configuration files, secrets, and container startup in a single interactive session.

## Prerequisites

Install Docker/Compose, Git, and Python 3. Python 3 is used by the setup script
to migrate the SAML environment configuration before the containers start.

| Requirement | Minimum version |
|---|---|
| Docker Engine (Linux) or Docker Desktop (Windows/macOS) | 20.10+ |
| Docker Compose plugin | 2.14.0+ (`docker compose`; legacy `docker-compose` is not supported) |
| Git | any recent version |
| Python | 3.x |
| 2 CPU cores, 4 GB RAM, 20 GB free disk | — |

When Compose builds the Guacamole image locally, the Docker daemon's Linux
kernel must provide `openat2` (upstream Linux 5.6+). See the [manual Compose
guide](install-manual-compose.md#linux-kernel-for-local-image-builds) for the
scope and details; this is not a general minimum kernel for running
already-built Gateway images.

Verify Docker is working before running the script:

```bash
docker --version
docker compose version
```

The setup script requires Docker Compose plugin 2.14.0 or newer. The current
gateway has been tested with the v2.35.1 plugin. Run the setup script before
starting Compose so it can generate the local files used by the Compose
secrets.

The script creates the ignored `secrets/` directory from the credentials in
`.env`, protects the directory with mode `0750`, and assigns the files to
`HOST_UID:HOST_GID`. The files use mode `0644` because file-backed Compose
secrets are direct mounts and several services run as image-specific non-root
users whose UID may differ from `HOST_UID`; the directory still prevents
unauthorized local users from reaching the files. Keep that directory on the
host while the gateway is deployed; it must not be committed or deleted
independently of the environment file.

## Step 1 — Clone the repository

```bash
git clone https://github.com/DecentraLabsCom/Lab-Gateway.git Lab-Gateway
cd Lab-Gateway
```

On Windows, clone to a path without spaces, for example `C:\lab-gateway`.

## Step 2 - Optional: add production TLS certificates

If you already have a certificate for the gateway domain, copy it into `certs/`
before running setup:

```bash
mkdir -p certs
cp /path/to/fullchain.pem certs/fullchain.pem
cp /path/to/privkey.pem certs/privkey.pem
chmod 700 certs
chmod 600 certs/privkey.pem
chmod 644 certs/fullchain.pem
```

The setup script detects `certs/fullchain.pem` and `certs/privkey.pem`.
If you skip this step, OpenResty generates self-signed certificates for
development/local testing.

If you add or replace these files after the stack is running, restart OpenResty:

```bash
docker compose restart openresty
```

## Step 3 - Run the setup script

**Linux / macOS:**

```bash
chmod +x setup.sh
./setup.sh
```

**Windows:**

```cmd
setup.bat
```

## Step 4 - Answer the interactive prompts

The script guides you through the following steps automatically:

1. **Checks prerequisites and initialises submodules** — including the embedded
   `blockchain-services` repository.
2. **Creates and protects `.env` and `blockchain-services/.env`** — then
   generates distinct database, operator, redemption, observation, and Ops
   Worker secrets where needed.
3. **Configures the public edge** — domain, direct versus router/NAT ports,
   administrator access scope, Guacamole administration, and Lab Manager
   access.
4. **Selects Full or Lite mode** — an empty `ISSUER` creates a Full Gateway;
   an external `ISSUER` selects Lite mode. Lite setup requires a matching
   trust bundle issued by the remote Full control plane.
5. **Configures Lab Station operations and optional capabilities** — it asks for
   `STATION_MANAGEMENT_CIDRS`, the private destination networks containing the
   Station addresses Ops Worker may manage. This can differ from the Gateway's
   source/macvlan subnet and cannot be safely derived from routes. Existing
   `WINRM_MANAGEMENT_CIDRS` values are migrated as a fallback. The script then
   asks whether to activate the physical Station LAN WoL overlay on Linux.
   When enabled, it asks for the parent NIC, Station subnet, whether the VLAN
   has a router, the optional gateway address, and the reserved macvlan range.
   It asks for fixed IPv4 addresses for `guacd` and `ops-worker`, then suggests
   the address after the larger one for `camera-relay` when that is a usable
   host address inside the reserved range and not the VLAN gateway. Exclude the
   range from DHCP before accepting the suggestion. You can enter another
   address; if no safe next address is
   available, the field remains required. Existing values are preserved. It writes `COMPOSE_FILE`,
   `WOL_LAN_PARENT`, `WOL_LAN_SUBNET`, `WOL_LAN_IP_RANGE`,
   `WOL_LAN_GUACD_IPV4`, `WOL_LAN_OPS_WORKER_IPV4`, and
   `WOL_LAN_CAMERA_RELAY_IPV4` to `.env`; routed mode also writes
   `WOL_LAN_GATEWAY`. Exclude `WOL_LAN_IP_RANGE` from the actual DHCP server's dynamic
   pool; that may be the router or dnsmasq on the Gateway host. The wizard only
   configures Compose and does not edit host/router DHCP. Check existing leases
   before changing a pool. Leave `WOL_LAN_GATEWAY` empty for an isolated VLAN.
   The Gateway publishes a Station network document over HTTPS when the overlay
   is active. Set `STATION_NETWORK_CONFIG_AUTHORITATIVE=false` if NAT changes
   the source addresses seen by Stations; Windows and Linux then keep their
   manual source-address prompts. The published camera-relay source is used by
   camera configuration on both Station platforms. On Windows,
   `setup.bat` leaves this Linux-only overlay disabled. The script then
   configures FMU access and, for Full Gateways, bundled, external, or disabled
   AAS support. It also asks whether to enable camera support. If enabled, it
    creates the private MediaMTX config only when absent, asks for the primary
    camera transport (UDP or TURN/TLS) and its network settings, and saves the
    `cameras` profile so future plain `docker compose up -d` commands include
    the relay. If WebRTC cannot connect, the panel switches directly to LL-HLS
    over HTTPS using the same profile. A connected high profile with poor
    quality downgrades to WebRTC `low`. **Retry** restarts with WebRTC `low`
    over the selected transport. For UDP mode,
    allow or forward UDP 8189 through the host/network firewall separately.
    Leave the CIDR empty only when no Ops hosts are configured yet.
6. **Offers a Cloudflare Tunnel** and starts the selected Compose services.

The script is interactive by design. For a repeatable non-interactive change,
use the [manual Compose guide](install-manual-compose.md) together with the
[configuration reference](../reference/configuration.md).

On Linux/macOS, the script also repairs permissions on the public Station
Contract v3 schema bind mount: directories are set to `0755` and schema JSON
files to `0644`, so the non-root Ops Worker can validate station heartbeats,
including after an older checkout is carried forward.

## Step 5 - Verify the stack is running

```bash
docker compose ps
```

Core containers should show `Up`; optional profiles such as `cameras`,
`fmu-runner`, `aas`, `certbot` or Cloudflare may be intentionally absent. If
camera support was enabled, verify `camera-relay` is running. Check the gateway
health endpoint:

```bash
curl -k https://localhost/health
```

Compose-managed services, including `guacamole`, are configured with automatic
restart policies. If the `fmu-local-dev` profile was enabled, its runner is
also restarted after a Docker daemon or host restart. On Linux, also verify
that Docker starts with the system:

```bash
sudo systemctl enable --now docker
```

On Windows, enable **Start Docker Desktop when you sign in** in Docker Desktop
settings.

The public response is deliberately aggregate and safe for load balancers. A
healthy edge reports `status: "UP"`; use `/gateway/health` for aggregate local
access-plane readiness. After opening a Lab Manager session, use
`/health/details` or `/gateway/health/details` for dependency diagnostics.

```json
{"status":"UP","service":"lab-gateway","mode":"full","public":true}
```

## Step 6 - Set up the institutional wallet

1. Open `https://your-domain/wallet-dashboard` in a browser.
2. Enter your `ADMIN_ACCESS_TOKEN` (set in `.env`) when prompted.
3. Click **Create wallet** (new institution) or **Import wallet** (existing key).
4. The encrypted wallet is stored in `blockchain-data/wallets.json` and loaded automatically on every restart.

![Wallet and billing dashboard](../images/wallet-dashboard.png)

## Step 7 - Add your blockchain configuration

Edit `blockchain-services/.env` and set:

```env
CONTRACT_ADDRESS=0xYourDeployedContractAddress
ETHEREUM_SEPOLIA_RPC_URL=https://your-rpc-node
INSTITUTIONAL_WALLET_ADDRESS=  # leave empty — auto-filled after wallet creation
INSTITUTIONAL_WALLET_PASSWORD= # leave empty — auto-filled after wallet creation
ALLOWED_ORIGINS=https://your-domain.com
```

The setup script also asks for Gateway/OpenResty browser CORS origins. Leave
that value empty to allow `MARKETPLACE_URL` and the Gateway's own origin. If you
set a comma-separated list, include every Marketplace domain that should access
the Gateway; this setting is separate from the backend `ALLOWED_ORIGINS` above.

Restart `blockchain-services` to apply the backend settings above:

```bash
docker compose restart blockchain-services
```

If you edit `CORS_ALLOWED_ORIGINS` in the root `.env` later, recreate OpenResty
to apply it:

```bash
docker compose up -d --no-deps --force-recreate openresty
```

## Step 8 - Configure a lab connection in Guacamole

See [Guacamole Connections](../configuring-lab-connections/guacamole-connections.md) for the
full step-by-step guide on adding RDP/VNC connections to your physical lab computers.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Container exits immediately | Run `docker compose logs <service>` to see the error. |
| MySQL fails to start | Check that passwords in `.env` are not set to default placeholder values (`CHANGE_ME`). |
| `curl /health` returns TLS error | Add `-k` for self-signed certs in development. In production, verify certificates in `certs/`. |
| Wallet dashboard asks for token repeatedly | Ensure `ADMIN_ACCESS_TOKEN` in `.env` is set and the browser is not blocking cookies. |

## Next steps

- [Configure lab connections](../configuring-lab-connections/guacamole-connections.md)
- [Manual Docker Compose installation](install-manual-compose.md)
- [End-to-end operator tutorial](../tutorials/tutorial-first-lab-session.md)
- [Operations and health](../reference/operations-and-health.md)
