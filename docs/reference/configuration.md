# Configuration reference

This reference explains the configuration contract for the Compose-managed Lab
Gateway. It complements `.env.example`, which is the primary list of root
gateway variables and defaults; component-specific variables are called out in
their service documentation. Do not copy deployment secrets into documentation
or commit either `.env` file.

## Configuration files and responsibilities

| File | Owns | Do not place here |
| --- | --- | --- |
| `.env` | Gateway origin, edge ports, Compose services, MySQL credentials, operator tokens, Lite trust settings, camera relay network/configuration, FMU, Ops Worker, AAS, and CORS at the edge. | Contract RPC/wallet configuration owned by the `blockchain-services` backend. |
| `blockchain-services/.env` | Smart-contract/RPC settings, backend wallet behavior, provider features, and backend CORS/security configuration. | Gateway-only OpenResty and Compose orchestration values. |
| `ops-worker/hosts.json` or configured host catalog | Non-secret Station addresses, telemetry settings, and a `credential_ref`. | Lab ownership/mappings, WinRM or SSH private credentials, or tokens. |
| `camera-relay/mediamtx.local.yml` | Advanced MediaMTX and WebRTC settings plus optional static camera paths. Choose UDP or TURN as the primary viewer transport in `.env`; LL-HLS remains enabled as fallback. | Camera assignments and relay-managed camera source credentials, which are stored in the protected `camera-assignments` volume. |

The setup scripts protect environment files and state directories. On manual
installations, restrict access to the deployment operator, keep a secure backup
of `OPS_SECRETS_KEY`, and retain durable data according to your institutional
backup policy.

```mermaid
flowchart LR
    Env[.env] --> Edge[OpenResty and Compose]
    Env --> Ops[Ops Worker]
    Env --> Optional[Camera / FMU / AAS profiles]
    BackendEnv[blockchain-services/.env] --> Backend[blockchain-services backend]
    Hosts[Host catalog + credential references] --> Ops
    Edge --> Backend
```

## Minimum Full configuration

Use Full mode when this Gateway is the institution's issuer and provider
control plane.

```env
# .env
SERVER_NAME=lab.example.edu
ISSUER=
BLOCKCHAIN_SERVICES_ENABLED=auto
MYSQL_ROOT_PASSWORD=<unique-strong-secret>
GUACAMOLE_MYSQL_PASSWORD=<unique-strong-secret>
BLOCKCHAIN_MYSQL_PASSWORD=<unique-strong-secret>
OPS_BACKEND_MYSQL_PASSWORD=<unique-strong-secret>
OPS_GUACAMOLE_MYSQL_PASSWORD=<unique-strong-secret>
GUAC_ADMIN_PASS=<unique-strong-secret>
ADMIN_ACCESS_TOKEN=<random-token>
LAB_MANAGER_TOKEN=<random-token>
OPS_SECRETS_KEY=<stable-fernet-key>
CORS_ALLOWED_ORIGINS=https://marketplace.example.edu
```

```env
# blockchain-services/.env
CONTRACT_ADDRESS=0x...
ETHEREUM_SEPOLIA_RPC_URL=https://rpc.example.edu
BLOCKCHAIN_SERVICES_MODE=provider-consumer
FEATURES_PROVIDERS_ENABLED=true
FEATURES_PROVIDERS_REGISTRATION_ENABLED=true
ALLOWED_ORIGINS=https://lab.example.edu,https://marketplace.example.edu
MARKETPLACE_PUBLIC_KEY_URL=https://marketplace.example.edu/.well-known/jwks.json
```

`GUACAMOLE_MYSQL_USER`, `BLOCKCHAIN_MYSQL_USER`, `OPS_BACKEND_MYSQL_USER`,
and `OPS_GUACAMOLE_MYSQL_USER` use the safe defaults from `.env.example` unless
your database policy requires different names. Each password must remain
distinct. Empty or placeholder passwords cause the stack to fail closed.

## Marketplace production and Preview environments

Do not add a single `MARKETPLACE_ENV` switch and let the services derive trust
from it. Run each environment with its own configuration bundle:

| Environment | Root Gateway `.env` | Backend `.env` |
| --- | --- | --- |
| Production | `MARKETPLACE_URL=https://www.decentralabs-marketplace.app` and `CORS_ALLOWED_ORIGINS=https://www.decentralabs-marketplace.app` | `MARKETPLACE_URL`/`MARKETPLACE_BASE_URL` set to the production origin, `MARKETPLACE_PUBLIC_KEY_URL=https://www.decentralabs-marketplace.app/.well-known/jwks.json`, and `ALLOWED_ORIGINS` containing that origin |
| Preview (configured branch) | `MARKETPLACE_URL=https://marketplace-decentralabs.vercel.app` and `CORS_ALLOWED_ORIGINS=https://marketplace-decentralabs.vercel.app` | The same Preview origin for `MARKETPLACE_URL`/`MARKETPLACE_BASE_URL` and JWKS, with `ALLOWED_ORIGINS` containing only the Preview origin plus deliberate local origins |

The backend currently trusts one Marketplace origin and one JWKS URL per
deployment. Keep the production and Preview backend/Gateway instances
separate, and use separate Marketplace JWT keys. `SERVER_NAME`, `ISSUER`,
`BASE_DOMAIN`, `PUBLIC_BASE_URL` and WebAuthn RP settings continue to describe
the Gateway origin; they must not be changed to the Vercel Marketplace origin.
Set `PUBLIC_BASE_URL` and `AUTH_MARKETPLACE_ENDPOINTS_AUDIENCE` to that same
public Gateway/backend origin (for example, `https://gateway.example.edu`),
not to either Marketplace URL. If `AUTH_MARKETPLACE_ENDPOINTS_AUDIENCE` is
empty, it derives from `PUBLIC_BASE_URL`; leaving both empty is only suitable
when the local Gateway origin can be derived unambiguously from
`SERVER_NAME` and `HTTPS_PORT`.

## Minimum Lite configuration

Use Lite mode only when a remote Full Gateway or standalone backend is the
issuer. A Lite is not a partial Full deployment: it serves its own access plane
and forwards protected control-plane operations to the configured authority.

```env
# .env on the Lite Gateway
SERVER_NAME=lite-lab.example.edu
ISSUER=https://control.example.edu/auth
BLOCKCHAIN_SERVICES_ENABLED=auto
LAB_MANAGER_TOKEN=<unique-lite-operator-token>
AUTH_ACCESS_CODE_REDEEM_URL=https://control.example.edu/auth/access-code/redeem
AUTH_SESSION_TICKET_ISSUE_URL=https://control.example.edu/auth/fmu/session-ticket/issue
AUTH_SESSION_TICKET_REDEEM_URL=https://control.example.edu/auth/fmu/session-ticket/redeem
OPS_SESSION_OBSERVATION_INGEST_URL=https://control.example.edu/access-audit/internal/session-observed
RESERVATION_PROJECTION_URL=https://control.example.edu/reservations/projection
RESERVATION_PROJECTION_GATEWAY_ID=lite-lab.example.edu
RESERVATION_PROJECTION_TOKEN=<control-plane-issued-reservation-feed-token>
```

Set only the remote URLs and credentials that the selected capabilities require;
the Full-issued trust bundle is the preferred source for Full deployments. For
a standalone provider backend, configure the equivalent per-Lite redeemer,
session-observer, FMU, and Guacamole-provisioner credentials in the backend and
Lite environments. Set
`BLOCKCHAIN_SERVICES_ENABLED=false` if you want to state the dormant backend
explicitly; `auto` makes the same decision when `ISSUER` is external.
The reservation projection URL, gateway ID and token are also supplied by the
trust bundle when reservation automation is enabled on Lite.

To delegate laboratory publishing or updates, configure all of:

```env
LAB_ADMIN_BACKEND_URL=https://control.example.edu
LAB_ADMIN_BACKEND_TOKEN=<unique-token-generated-by-trust-bundle>
LAB_ADMIN_BACKEND_TOKEN_HEADER=X-Lab-Manager-Token
```

Without `LAB_ADMIN_BACKEND_URL`, Lite `/lab-admin/**` is intentionally blocked.
On the remote control plane, configure an explicit
`GUACAMOLE_PROVISIONER_ROUTES_JSON` entry for every Lite `accessURI`. Never
derive an endpoint or credential from laboratory metadata.

The gateway identity used by access-code redemption, FMU tickets and session
observation is the lower-case public host plus `:port` whenever the public HTTPS
port is not 443. `SERVER_NAME` remains hostname-only; therefore
`https://lab.example:8443/guacamole` targets `lab.example:8443`, not merely
`lab.example`. Full and Lite trust-bundle maps, `targetGatewayId` and observer
JWT `iss`/`sub` must use that same canonical value.

## Configuration groups

| Group | Important variables | Operational rule |
| --- | --- | --- |
| Public edge | `SERVER_NAME`, `HTTPS_PORT`, `HTTP_PORT`, `TZ`, `OPENRESTY_BIND_*` | `SERVER_NAME` and `HTTPS_PORT` form the local issuer in Full mode. `TZ` is the single Gateway timezone used by container-local operational schedules and by embedded backend notifications. On NixOS, the Gateway service derives it from `time.timeZone`. The technical gateway ID is normalized `SERVER_NAME` plus `:HTTPS_PORT` for a non-default HTTPS port. Bind to `127.0.0.1` only behind a trusted reverse proxy. |
| Mode and trust | `ISSUER`, `JWT_ISSUER`, `BLOCKCHAIN_SERVICES_ENABLED` | `ISSUER` must exactly match JWT `iss`. An external issuer selects Lite mode. |
| Database | `MYSQL_*`, `GUACAMOLE_MYSQL_*`, `BLOCKCHAIN_MYSQL_*`, `OPS_*_MYSQL_*` | Maintain separate MySQL principals and passwords for Guacamole, backend, and operations. |
| Operator access | `ADMIN_ACCESS_TOKEN`, `LAB_MANAGER_TOKEN`, `ADMIN_*`, `SECURITY_ALLOW_PRIVATE_NETWORKS` | Use independent random tokens. Prefer explicit CIDRs/VPNs; never pass tokens in query strings. |
| Physical lab LAN / WoL | `WOL_LAN_PARENT`, `WOL_LAN_SUBNET`, `WOL_LAN_IP_RANGE`, `WOL_LAN_GUACD_IPV4`, `WOL_LAN_OPS_WORKER_IPV4`, `WOL_LAN_CAMERA_RELAY_IPV4`, optional `WOL_LAN_GATEWAY`, `STATION_NETWORK_CONFIG_AUTHORITATIVE`, `COMPOSE_FILE` | Linux deployments that need direct Station traffic activate `docker-compose.wol.yml`. It pins `guacd`, `ops-worker`, and `camera-relay` to separate macvlan IPv4 addresses while preserving their existing Compose networks. `GET /.well-known/lab-station-network.json` publishes those addresses only to RFC1918 clients whose source address is inside `WOL_LAN_SUBNET`. Set `STATION_NETWORK_CONFIG_AUTHORITATIVE=false` when NAT or another translation changes the addresses Stations see; Station setup then asks for the firewall or camera source values. Leave `WOL_LAN_GATEWAY` empty for an isolated VLAN; set the actual VLAN router when off-subnet Station targets must be reached. Reserve the IP range outside DHCP and set each host's directed `broadcast` address in the catalog. |
| Lab catalog and notification delivery | `LAB_ADMIN_BACKEND_URL`, `LAB_ADMIN_BACKEND_TOKEN`, `LAB_ADMIN_BACKEND_TOKEN_HEADER`, `LAB_ADMIN_BACKEND_ALLOW_INSECURE`, `LAB_ADMIN_BACKEND_TIMEOUT_SECONDS`, `LAB_CATALOG_CACHE_SECONDS`, `NOTIFICATION_SERVICE_*` | Ops Worker resolves labs and sends operational notifications through the provider backend. Full defaults to the embedded backend and `LAB_MANAGER_TOKEN`; Lite uses its unique backend token registered in `LAB_ADMIN_GATEWAY_CREDENTIALS_JSON`. The worker sends the normalized Gateway ID with notification requests, and the backend selects that Gateway's settings. HTTP is allowed only for the private Compose backend or with explicit insecure opt-in. |
| Backend and contracts | `CONTRACT_ADDRESS`, `ETHEREUM_*_RPC_URL`, `FEATURES_PROVIDERS_*`, `NOTIFICATIONS_MAIL_TIMEZONE`, `ALLOWED_ORIGINS` | These live in `blockchain-services/.env` for standalone backend deployments. Full injects the root `TZ` and intentionally blanks the backend notification override; an explicit notification timezone can still be selected in Lab Manager. A Full provider deployment needs provider features enabled; only the current lab owner/authorized backend may automatically confirm or deny external requests. |
| Lab metadata | `LAB_METADATA_MAX_BYTES`, `LAB_METADATA_HTTP_*`, `LAB_METADATA_MAX_CONCURRENT_FETCHES`, `LAB_METADATA_LOCAL_*` | The backend treats on-chain metadata as untrusted: only exact registered provider HTTPS origins are fetched. Keep local fixtures disabled in production. |
| Marketplace and demo laboratory | `MARKETPLACE_URL`, `DEMO_USER`, `DEMO_LAB_ID`, `DEMO_CONNECTION_ID`, `DEMO_HEARTBEAT_MAX_AGE_SECONDS`, `DEMO_SESSION_TTL_SECONDS`, `DEMO_RATE_LIMIT_PER_MINUTE`, `DEMO_STATION_TIMEOUT_SECONDS`, `DEMO_PENDING_LEASE_SECONDS` | Set `MARKETPLACE_URL` to the Marketplace origin for browser returns after Guacamole session expiry and demo availability checks. Configure the lab and Guacamole connection together. OpenResty exposes the protected readiness result in `/gateway/health/details`; the demo hand-off stays fail-closed until it is `ready` and the physical lifecycle call completes. The pending lease is bounded to 30–60 seconds so an abandoned browser handoff cannot hold the demo slot for the full session TTL. |
| Public lab-status projection | `LAB_STATUS_HEARTBEAT_MAX_AGE_SECONDS`, `LAB_STATUS_TARGET_PROBE_TIMEOUT_SECONDS`, `LAB_STATUS_TARGET_PROBE_CACHE_SECONDS`, `FMU_STATUS_*` | The public projection prefers a fresh Lab Station heartbeat. When that is missing or stale, Ops Worker may open the Guacamole catalog's configured RDP/VNC/SSH port with the bounded timeout and cache. A successful TCP connection is `reachable`, not `ready`; target host and port are never returned publicly. FMU resources use the private `fmu-runner` health and capacity signal in both `local` and `station` mode. In station mode that signal verifies the Lab Station executor through its internal health and protected capacity endpoints; FMU status does not depend on Guacamole, WoL or the physical-lab heartbeat. `FMU_STATUS_STATION_HOST` and `FMU_STATUS_STATION_BASE_URL` remain for Station enrollment and management configuration. |
| Guacamole | `GUAC_ADMIN_*`, `API_SESSION_TIMEOUT`, `JWT_GUAC_IDLE_TIMEOUT_SECONDS`, `BAN_*` | Manual administrator login is an operations path, not the end-user hand-off. Keep anti-brute-force controls enabled. |
| FMU | `FMU_RUNNER_ENABLED`, `FMU_BACKEND_MODE`, `FMU_LOCAL_DEV_MODE`, `FMU_EXECUTOR_IMAGE`, `FMU_LOCAL_EXECUTOR_BASE_URL`, `FMU_JWT_AUDIENCE`, `AUTH_JWKS_URL`, `FMU_STATION_BASE_URL`, `FMU_STATION_INTERNAL_TOKEN`, `FMU_STATUS_STATION_HOST`, `FMU_GATEWAY_ID`, `FMU_MAX_BATCH_CASES`, `FMU_MAX_SCENARIOS_PER_RESERVATION_PER_DAY`, `FMU_MAX_SIMULATION_STEPS`, `FMU_MAX_INPUT_UPDATES_PER_WINDOW`, `FMU_MAX_INPUT_UPDATES_PER_DAY`, `FMU_MAX_INPUT_UPDATE_BYTES_PER_DAY`, `FMU_MAX_OUTPUT_SUBSCRIPTION_HZ`, `FMU_MAX_INPUT_SCHEDULE_EVENTS`, `FMU_MAX_INPUT_SCHEDULE_BYTES`, `FMU_HISTORY_RETENTION_DAYS`, `FMU_MAX_HISTORY_RECORDS`, `FMU_MAX_RESULT_BYTES`, `FMU_MAX_HISTORY_BYTES` | The audience must be the exact public FMU `accessURI`. `FMU_GATEWAY_ID` uses the same host-plus-non-default-port identity as observer credentials. `FMU_BACKEND_MODE` selects the local shared Executor image or Lab Station execution; Full/Lite selects the JWKS source. Daily scenario and input-update quotas are unlimited by default in both Station and local Executor runtimes. Positive values enable explicit local Executor quotas. A provider can impose a per-lab input-update limit through `FMU_SESSION_TICKET_MAX_INPUT_UPDATES_PER_WINDOW_BY_LAB_JSON` in `blockchain-services/.env`; the signed ticket carries that server-owned limit into the Executor policy. Request payload, per-advance, simulation-step, worker-resource and output-rate bounds remain configured independently. Compose bounds scheduled variable-change payloads at 120,000 events/16 MiB by default. The Gateway owns one Station endpoint/token pair; `FMU_STATUS_STATION_HOST` optionally pins that endpoint to one registered host for Lab Manager enrollment. `AUTH_JWKS_URL` is an optional explicit override and must use HTTPS, except for loopback/private hosts used by local Compose networking. |
| Ops / Lab Station / Energy | `OPS_SECRETS_KEY`, `OPS_WINRM_TRUST_PATH`, `OPS_STATION_CREDENTIALS_PATH`, `OPS_STATION_TRUST_PATH`, `STATION_MANAGEMENT_CIDRS` (`WINRM_MANAGEMENT_CIDRS` compatibility alias), `OPS_STATION_ALLOWED_COMMANDS` (`OPS_ALLOWED_COMMANDS` alias), `OPS_SSH_*`, `OPS_RESERVATION_*`, `OPS_DISCOVERY_*`, `WAKE_OPS_ENABLED`, `WAKE_OPS_INTERVAL_SECONDS`, `OPS_POWER_CONFIG`, `OPS_POWER_CREDENTIALS_PATH`, `OPS_POWER_STATUS_CACHE_SECONDS`, `NOTIFICATION_SERVICE_*` | Windows Stations use TLS WinRM on 5986; new hosts default to Station Contract v3 while explicit v2 compatibility remains available. Linux v3 stations use pinned SSH with an Ed25519 service key. `STATION_MANAGEMENT_CIDRS` contains the destination CIDRs of the Stations managed by this Gateway; these can differ by Gateway and from its source/macvlan subnet. Losing the stable Fernet key makes encrypted WinRM, SSH, and energy credentials unreadable. Keep management traffic on private allowlisted Station networks. The scheduler uses the Gateway `TZ` timezone by default; manual and scheduled Wake use the configured management port and require an authenticated Station status over WinRM or pinned SSH before reporting success. Both transports use the same conservative power-state classification, and ambiguous states skip commands. Online shutdowns on either platform require local mode off and a complete inactive user-session inventory before dispatch and on the Station before power-off. Any nonzero delay is followed by a second Station check. Shutdown Ops and Wake Ops pass zero delay; Wake Ops also requires persistent WoL readiness. Timeline, discovery, notification controls, per-host trust stores, provider-local power catalog, encrypted power credentials and live-status cache are forwarded to `ops-worker` from the root `.env`. |
| AAS | `BASYX_AAS_URL`, `AAS_ALLOWED_HOSTS`, `AAS_SERVICE_TOKEN` | Use `https://` and exact host allow-listing for an external AAS. Caller JWTs are not forwarded. |
| CORS and proxies | `CORS_ALLOWED_ORIGINS`, `ADMIN_TRUST_FORWARDED_IP` | Keep origins explicit. An empty `CORS_ALLOWED_ORIGINS` allows `MARKETPLACE_URL` plus the Gateway's same-origin; a non-empty comma-separated list replaces the `MARKETPLACE_URL` fallback, so include every required Marketplace origin (production, Preview, or a custom domain). Match the browser's exact `Origin` value, including scheme and non-default port, without a path. This is Gateway/OpenResty edge CORS; `ALLOWED_ORIGINS` in `blockchain-services/.env` is separate and applies to direct browser access to that backend. Marketplace-generated GLB batch streams and interactive sessions connect to Gateway from the browser, so the exact Marketplace origin must be allowed here. Set `ADMIN_TRUST_FORWARDED_IP=true` only when forwarded client-IP headers come from a controlled upstream proxy; set it false when OpenResty is the public edge. The template default `true` assumes a private upstream proxy and must be changed for direct public exposure. |

The Compose-managed Ops Worker exposes the following optional tuning controls
from the root `.env`: `OPS_ALLOWED_COMMANDS`, `OPS_POLL_ENABLED`,
`OPS_POLL_INTERVAL`, `OPS_RESERVATION_AUTOMATION`,
`OPS_RESERVATION_SCAN_INTERVAL`, `OPS_RESERVATION_START_LEAD`,
`OPS_RESERVATION_LOOKBACK`,
`OPS_RESERVATION_RETRY_COOLDOWN`, `OPS_RESERVATION_MAX_BATCH`,
`OPS_RESERVATION_DISCONNECT_GRACE_SECONDS`,
`OPS_RESERVATION_DISCONNECT_CLOSE_FALLBACK_SECONDS`,
`OPS_TIMELINE_MAX_OPS`, `OPS_TIMELINE_DEFAULT_LIMIT`,
`OPS_TIMELINE_PHASE_LOOKBACK`, `NOTIFICATION_SERVICE_ENABLED`,
`NOTIFICATION_SERVICE_URL`, `NOTIFICATION_SERVICE_RECIPIENTS`,
`NOTIFICATION_SERVICE_RETRY_ATTEMPTS`,
`NOTIFICATION_SERVICE_RETRY_BACKOFF_SECONDS`,
`OPS_DISCOVERY_TIMEOUT_SECONDS`, `OPS_DISCOVERY_LABSTATION_PORTS` and
`OPS_DISCOVERY_LABSTATION_PATHS`, `OPS_WINRM_TRUST_PATH`, and
`OPS_POWER_STATUS_CACHE_SECONDS`. Defaults are kept in `.env.example` and in
the Compose interpolation expressions so the service documentation and the
deployed container use the same contract.

The disconnect grace defaults to 120 seconds. Reservation-bound Guacamole and
public FMU connections are tracked; reconnecting during the grace keeps the
current session. For physical Guacamole sessions, Lab Station reports that its
managed applications have closed after this grace; the Gateway normally waits
for that result, or for a fresh successful Station session query showing no
remote LABUSER session, before running `pre_end`, `release-session`, and
`post_end`. If that close result is missing, the Gateway starts an intermediate
disconnect cleanup cycle after 180 seconds total from the latest disconnect
(configurable with `OPS_RESERVATION_DISCONNECT_CLOSE_FALLBACK_SECONDS`, up to
3600 seconds). It requires a Station status no older than 30 seconds and
timestamped after the latest disconnect, a successful session query, known
remote-client state with no connected remote client, no active local session,
local mode off, and no tracked active reservation connection when Ops Worker
claims the cycle. The Gateway runs `pre_end`, the matching `release-session`
with a disconnected-RDP guard, and then `post_end`. Station attempts an orderly
application close and ends the disconnected desktop session through that
release command. This early cleanup releases the current session lifecycle but
leaves the reservation active; a later reconnect can start a new session cycle.
Only the scheduled end marks the reservation completed. A reconnect resets the
fallback deadline. If any safety state is unknown or active, disconnect cleanup
waits for the scheduled end, which remains the final fallback. Windows RDP
retains a 240-second disconnected-session limit, leaving time for the Gateway
retry at 180 seconds. On Linux, any host-wide XRDP timeout is a host setting. FMU-only
lifecycles do not need a Station close result. A reconnect after the grace
expires that remains connected before Ops Worker claims `ENDING` starts a new
`pre_start`, `start`, `prepare-session`, and `post_start` cycle. If a reconnect races an
already claimed early release, the Station guard refuses to log off the active
RDP client; disconnect cleanup remains pending until the session disconnects
again or the scheduled end performs final cleanup. No-show reservations
continue to use the scheduled end path.

Power controller definitions, Gateway safety metadata and encrypted device
credentials are provider-local files under the persistent `ops-data` mount.
`GET /ops/api/power/controllers` reads the local definitions without
contacting hardware. `GET /ops/api/power/controllers/status` reads the live
physical output IDs, names, supported configuration and state; the default
five-second cache can be bypassed with `?refresh=true`. A controller being
unreachable is a device or private-network condition, not by itself a failure
of the public `/ops/health` endpoint.

`OPS_WINRM_TRUST_PATH` defaults to `/app/data/winrm-certificates`, which is
inside the persistent `ops-data` bind mount. Each host certificate is placed
under `<lower-case-winrm-trust-ref>/server.cer`; the worker creates the host
directories at startup/reload, materializes a PEM copy for Requests/OpenSSL
and applies it as a per-host Requests/pywinrm trust path. This is an
application trust store, not a global container CA installation.

### Physical LAN WoL overlay

Docker bridge networks cannot deliver a directed broadcast to the physical
Station VLAN. On a Linux gateway whose `eno3` (or equivalent) is connected to
that VLAN, configure the overlay in the deployment `.env`:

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
# Optional: omit or leave empty when the Station VLAN has no router.
# WOL_LAN_GATEWAY=10.192.38.1
```

Exclude `WOL_LAN_IP_RANGE` from the dynamic pool of the actual DHCP server,
whether it runs on the router or as `dnsmasq` on the Gateway host. Docker IPAM
does not coordinate with DHCP, and Compose/setup.sh do not change the DHCP
service. Check leases before changing an existing pool. For the example `/24`
and `.240/28` range, reserve hosts `.240–.254` for macvlan, end DHCP at `.239`
or earlier, and keep `.255` as broadcast. Choose unused host addresses inside
the reserved range for `WOL_LAN_GUACD_IPV4` and `WOL_LAN_OPS_WORKER_IPV4`.
`setup.sh` suggests the address after the larger of those two for
`WOL_LAN_CAMERA_RELAY_IPV4` when it is still a usable address in the reserved
range and does not equal the VLAN gateway. For manual Compose configuration,
check that suggested address is free before using it. Compose keeps the three
service addresses stable when the containers are recreated. The overlay
always gives WoL broadcasts and
Station management (WinRM/SSH) or RDP targets in
`WOL_LAN_SUBNET` a directly connected route. If `WOL_LAN_GATEWAY` is set, it also provides the route for
destinations outside that subnet; it must be the actual router for the Station
VLAN, not the public `eno2` gateway. The existing bridge networks retain the
services' other routes. Validate and apply it with:

```bash
docker compose config --quiet
docker compose up -d --build
docker network ls | grep wol_lan
```

The overlay attaches `ops-worker`, `guacd`, and `camera-relay` to a Linux
`macvlan` network. Their existing private networks remain in place for database,
OpenResty, Guacamole and internal service traffic. `network_mode: host` is not
required and must not be used as a substitute because it removes those
boundaries.

With the overlay enabled, OpenResty serves
`/.well-known/lab-station-network.json` over the Gateway HTTPS listener.
Windows firewall setup and camera configuration on both Station platforms ask
for the Gateway HTTPS address when one has not already been saved, then build
this fixed path. The endpoint only responds to clients in an RFC1918 subnet inside
`WOL_LAN_SUBNET`; other ranges fall back to manual entry. Use a hostname with a
trusted certificate that resolves to a listener reachable from the Station
VLAN. If a reverse proxy is used, configure OpenResty's trusted `real_ip`
settings for that proxy so it can verify the Station source; never trust
arbitrary forwarded headers. Set
`STATION_NETWORK_CONFIG_AUTHORITATIVE=false` if NAT changes the source addresses
a Station sees; clients then ask for the manual source values.
The document places `rdpFirewallSources` and `winrmFirewallSources` under
`windows`; local camera configuration on both platforms uses
`cameraGatewaySourceIp`. It can also use `observedStationIp`, the source of the
HTTPS request, for the RTSP endpoint after checking that the address belongs
to the Station. Supply the intended Station address if the endpoint should use
a different interface or the Gateway sees a NAT or proxy address.
`guacdSourceIp` and `opsWorkerSourceIp` give Linux Stations the published
XRDP and management SSH sources for `labstationctl network check`.

For each Station host, persist the directed broadcast in the host catalog:

```json
{
  "name": "lab-ws-01",
  "address": "10.192.38.82",
  "mac": "64:00:6A:35:28:5D",
  "broadcast": "10.192.38.255"
}
```

In Guacamole, enable `wol-send-packet`, set `wol-mac-addr` to the target MAC,
set `wol-broadcast-addr` to `10.192.38.255`, and leave `wol-udp-port` at `9`
unless the station network requires another port. The connection's normal
hostname/address remains the Windows target; the broadcast address is only the
destination for the magic packet.

Lab Manager and reservation startup use three WoL attempts by default, with a
30-second wait/probe window for each attempt. If the station remains offline,
the complete operation can take approximately 180 seconds before it is marked
failed. If the management port opens before the authenticated Station service
is ready, the operation retries the Station probe briefly before reporting
failure.

## Optional Compose profiles

| Profile | Enables | Requirements and boundary |
| --- | --- | --- |
| `fmu-runner` | Station-only production FMU facade | Set `FMU_RUNNER_ENABLED=true`, `FMU_JWT_AUDIENCE`, `FMU_STATION_BASE_URL`, and `FMU_STATION_INTERNAL_TOKEN`. Enroll the matching registered host once from Lab Manager; a Gateway cannot associate a second FMU Station. |
| `fmu-local-dev` | Gateway development facade plus shared local FMU Executor, with optional bundled AAS sync | Development/test only. It is isolated from the Station and control-plane networks, shares `fmu_auth` only for Full-mode JWKS retrieval, and uses the internal `fmu_aas` network for the optional bundled BaSyx server. It pulls the digest-pinned reference from `FMU_EXECUTOR_IMAGE`, recorded in `fmu-executor/SOURCE.lock.json`; no second repository checkout is needed. This image includes the job, batch, cancellation, reservation-scoped history, result APIs, and unlimited-by-default usage quotas. Setup creates the persistent, private `fmu-executor-state` directory for job and result retention. |
| `aas` | Bundled BaSyx and MongoDB | Set non-default BaSyx Mongo secrets. Omit it when using a valid configured external AAS. |
| `certbot` | ACME certificate services | Set `CERTBOT_DOMAINS`, `CERTBOT_EMAIL`, and optionally `CERTBOT_STAGING`. The first domain must match `SERVER_NAME`; HTTP-01 requires public port 80. The deploy hook promotes the managed lineage to `certs/fullchain.pem` and `certs/privkey.pem`, and OpenResty reloads the validated pair automatically. |
| `cloudflare` / `cloudflare-token` | Cloudflare Tunnel | Choose the profile described by the setup script; do not expose internal services through the tunnel. |
| `cameras` | Physical laboratory video | Setup can create the private `CAMERA_RELAY_CONFIG`, set `CAMERA_RELAY_BIND_ADDRESS` and `CAMERA_RELAY_PUBLIC_HOSTS`, and persist the profile. Select UDP 8189 or TURN/TLS on TCP 443 as the primary WebRTC transport; LL-HLS over HTTPS is always enabled as browser fallback. See [Physical laboratory cameras](../workflows/physical-lab-cameras.md) for private sources, ICE and Lab Manager setup. |

The two FMU profiles use the same internal `fmu-runner` alias. Never run them
together. To test FMU AAS synchronization locally, run `fmu-local-dev` and
`aas` together; the local runner uses the bundled `http://basyx-aas-server:8081`
endpoint and does not receive external AAS credentials.

## Change procedure

1. Back up the existing `.env`, backend environment file, `blockchain-data`,
   and the `OPS_SECRETS_KEY` through the approved secret-management process.
2. Edit only the file that owns the value.
3. Validate the Compose model without starting it:

   ```bash
   docker compose config --services
   docker compose config --profiles
   ```

4. Restart only the affected service when possible, for example:

   ```bash
   docker compose up -d --build openresty
   docker compose restart blockchain-services
   ```

5. Check public readiness and, as an operator, the protected detailed health
   endpoints described in [Operations and health](operations-and-health.md).

For a demo deployment, configure `DEMO_LAB_ID` and `DEMO_CONNECTION_ID` only
after the on-chain lab and Guacamole connection have been created. Set
`DEMO_USER` to the platform-managed principal (the recommended form is
`demo-lab-<DEMO_LAB_ID>`). The MySQL startup reconciler records ownership in
`decentralabs_demo_managed=true` and binds that principal to
`decentralabs_demo_lab_id`; it fails closed on a name collision, a different
lab binding, a missing connection, or any permission/group row outside the
single allowed `READ` grant.
The protected `services.demo.status` diagnostic then reports `disabled`,
`misconfigured`, `unready`, `busy`, or `ready` and includes the local checks
for the principal, connection, Station heartbeat, Marketplace authority and
gateway access plane. Do not treat a configured binding as active until both
`/gateway/health` is `UP` and this status is `ready`.

After the hand-off reserves its local demo slot, OpenResty calls the internal
Ops Worker demo contract. The worker resolves the Station host from the
configured lab binding, performs Wake-on-LAN when the persisted heartbeat is
not ready, runs `prepare-session`, and records the operation under
`demo:<jti>`. Guacamole token issuance records the connection event. Expiry,
failed preparation, or tunnel closure calls the matching `/api/demo/end`
operation, which runs `release-session` without rebooting. These operations are local
audit records only; they never create an on-chain reservation or consume
service credits.

## Related documents

- [Deployment architectures](../deployment-architectures.md)
- [Laboratory connectivity](../workflows/laboratory-connectivity.md)
- [Gateway and Lab Station operations](../workflows/gateway-lab-station-operations.md)
- [FMI/FMU support](../fmi-fmu-support.md)
- [AAS support](../aas-support.md)
- [Backend deployment guide](../../blockchain-services/docs/configuration/DEPLOYMENT.md)
