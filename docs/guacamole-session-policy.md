# Guacamole Session Policy

Lab Gateway has three Guacamole session classes. They intentionally behave differently.

The policy is local to each access gateway. In Full mode the backend service
owns the reservation credential and observation authority. In Lite mode the
same Guacamole rules apply locally, but the credential issuer, access-code
redemption and session-observation destination are remote; the Lite's gateway
ID and observer credential must remain unique. A Full or standalone backend
must provision the Lite selected by the lab's `accessURI`, never its own local
Guacamole catalog.

```mermaid
stateDiagram-v2
    [*] --> Admin: GUAC_ADMIN_USER
    [*] --> Manual: manual non-admin
    [*] --> Reservation: dlabs-res-* user

    Admin --> AdminActive: login
    AdminActive --> AdminLogin: api-session-timeout expires
    AdminActive --> AdminActive: close desktop or refresh

    Manual --> ManualActive: login
    ManualActive --> ManualLogin: api-session-timeout expires
    ManualActive --> ManualLogin: close desktop when auto logout is enabled
    ManualActive --> ManualActive: refresh before revocation

    Reservation --> ReservationActive: valid reservation JWT
    ReservationActive --> ReservationActive: close desktop or reconnect in reservation window
    ReservationActive --> ReservationExpired: JWT exp or valid_until
    ReservationExpired --> ReservationLogin: refresh or reconnect rejected
```

## Admin User

The Guacamole admin user is `GUAC_ADMIN_USER`.

- Intended for Guacamole administration.
- Governed mainly by Guacamole's `api-session-timeout`.
- Not logged out automatically when a remote desktop tunnel closes.
- Refreshing `/guacamole/` normally keeps the session while the Guacamole auth token is still valid.

## Manual Non-Admin Users

Manual non-admin users are regular Guacamole users created outside the reservation/JWT flow.

- Governed by Guacamole's `api-session-timeout`.
- If `AUTO_LOGOUT_ON_DISCONNECT=true`, closing a remote desktop tunnel marks the session for token revocation.
- After revocation, returning to `/guacamole/` or refreshing requires a new Guacamole login.

This remains the conservative policy because manual non-admin accounts are not reservation-scoped and may be shared, used for demos, tests, or operational access.

## Reservation/JWT Users

Browser hand-off uses an opaque access code with a short-lived redemption lease. OpenResty reserves the code, validates the signed lab-access JWT locally, and commits it only after the local destination and session checks pass; a failed check releases the lease. The JWT is never placed in the Guacamole URL; the browser receives only the Secure, HttpOnly JTI cookie.

Reservation users are temporary users provisioned as `dlabs-res-...`.

- Created by the gateway-local Guacamole provisioner for a specific reservation.
- Granted `READ` on the selected connection and on each organizational group in
  its path, so Guacamole can expose the connection in the tree. A connection in
  `ROOT` needs no group permission. Other connections in those folders remain
  inaccessible because they do not receive a connection permission.
- The browser hand-off opens the selected connection directly from the
  reservation's signed `guac:id:<connection_id>` access key.
- Provisioning fails closed if the path includes a balancing group: `READ` on a
  balancing group would allow opening its load balancer and could select any of
  its child connections.
- Bounded by the JWT `exp` and by the temporary user's `valid_until`.
- May reconnect within the valid reservation window if the remote desktop tunnel closes.
- Are not automatically logged out on tunnel close.
- Active desktop connections are terminated when the JWT/reservation expires.
- Refreshing `/guacamole/` works while the JTI cookie/JWT remains valid; after expiration, OpenResty rejects the session.

The temporary `dlabs-res-...` principal is a Guacamole identity. It receives
permission to use the selected existing connection; it does not create a
reservation-specific Windows account. For a Lab Station connection, the RDP
credentials (including `LABUSER`) and RemoteApp parameters come from that
connection.

RemoteApp parameters and the selected workspace are connection-scoped. The
current reservation provisioner grants each temporary Guacamole user access to
the selected existing connection; it does not create a reservation-specific
RemoteApp configuration or Windows workspace. Therefore, reservations using
the same connection launch the same `AppControl.exe` parameters and workspace
manifest. To assign different applications or a different workspace to each
reservation, the Gateway would need to select or provision a separate
Guacamole connection for each workspace.

Guacamole's `drive-path` is a connection parameter, and Guacamole supports
per-user tokens in connection parameter values. With **Drive path** set to
`/tmp/${GUAC_USERNAME}`, Guacamole resolves a separate path for each
reservation user because the provisioner names those users
`dlabs-res-<sessionId>`. Set **Create drive path** to `true` to create the
directory on first use. This allows per-reservation transfer directories on a
shared RDP connection; a separate temporary connection is not required.

The current provisioner grants `READ` on the selected connection and the
organizational groups required to reveal it. Re-provisioning reconciles these
grants for the managed temporary user. Removing that user also removes its
group grants through the Guacamole schema's entity foreign key cascade. The
provisioner does not set the connection's drive parameters or delete the
resulting transfer directory when the temporary user is removed. Configure the
tokenized path on the Guacamole connection and define cleanup for expired
directories. With the current Gateway Compose configuration, these directories
are under the `128M` temporary `/tmp` mount in `guacd`; all reservations share
that capacity, and container recreation clears the files.

This only describes Guacamole's redirected transfer drive. All these RDP
sessions still use the Windows account configured on the shared connection,
so the Windows profile and any local folders writable by that account are not
isolated by the temporary Guacamole usernames.

## Demo Sessions and Reservation Overlap

Demo access is disabled unless `DEMO_LAB_ID` and `DEMO_CONNECTION_ID` are
configured. The browser handoff must include `labId` and OpenResty requires its
canonical numeric value to match `DEMO_LAB_ID` exactly. When enabled, the
Gateway calls the Marketplace `/api/demo/eligibility` authority, which verifies
the on-chain lab exists, is listed, is physical (`resourceType=0`), has
`demoEnabled=true` in its canonical metadata and is available for the complete
demo window. The one-second offset is required because the on-chain availability
method rejects ranges whose start is at or before `block.timestamp`.

The demo JTI remains isolated from reservation JTIs and the demo gateway slot is
limited to one occupied handoff. A new handoff starts as `pending` with the
short `DEMO_PENDING_LEASE_SECONDS` (30–60 seconds, default 45); it becomes
`active` only after Guacamole issues the token and the physical connection is
audited. Because the calendar read and a later paid
reservation confirmation are separate transactions, OpenResty also polls the
full remaining demo window every two seconds. If a confirmed reservation starts
inside that window, active Guacamole tunnels are closed and their demo token is
revoked. If the availability authority cannot be verified during that poll,
the optional demo session is also closed fail-closed and the condition is
logged for operations; the initial demo handoff always fails closed as well.

The Guacamole principal is platform-managed and marked with
`decentralabs_demo_managed=true` plus the configured `DEMO_LAB_ID`. Startup
rejects an unmarked name collision or a different lab binding, removes all
system/user/group/connection-group/sharing-profile permissions and group
memberships, and leaves only `READ` for `DEMO_CONNECTION_ID`.

For FMU access, OpenResty stores the short-lived `{sessionId, exp, token}`
mapping encrypted with `ACCESS_CODE_ENCRYPTION_KEY` under
`FMU_ACCESS_STATE_PATH` as well as in shared memory. The durable file is
mounted from `fmu-access-state/`, so an OpenResty restart can rehydrate the
mapping while the JWT is still within `exp`; a missing key or unavailable state
directory fails the FMU request closed.

This policy treats a reservation as a time window rather than a single-use connection attempt.

When [physical laboratory cameras](workflows/physical-lab-cameras.md) are
configured, the reserved Guacamole page provides a separate WebRTC viewer.
Its media leases use the signed lab, connection and expiration and the active
reservation projection. The viewer has no role in desktop session observation.

### Reservation concurrency contract

The explicit policy is `MULTI_SESSION` within one reservation. The same authorised
reservation principal may reconnect or open more than one desktop tunnel during
the reservation window. A new access-delivery generation rotates future
credentials but does not claim to terminate a tunnel that Guacamole has already
accepted. The laboratory remains exclusive at the booking layer: this policy
does not permit another reservation or another principal to use the same slot.

Billing and audit still use the reservation as their unit. The first confirmed
runtime connection may create `SessionStarted`; later tunnels and reconnects for
the same `reservationKey` are operational events and cannot create another
on-chain `SessionStarted`.

## Related Settings

```env
AUTO_LOGOUT_ON_DISCONNECT=true
# OpenResty manual-login limit per source IP + username per minute
GUACAMOLE_LOGIN_RATE_LIMIT_PER_MINUTE=10
API_SESSION_TIMEOUT=15
# Guacamole 1.6 anti-brute-force extension (source-IP failed-login bans)
BAN_MAX_INVALID_ATTEMPTS=5
BAN_ADDRESS_DURATION=300
BAN_MAX_ADDRESSES=10485670
JWT_GUAC_IDLE_TIMEOUT_SECONDS=60
LAB_ACCESS_JWT_MAX_TTL_SECONDS=14400
ACCESS_CODE_ENCRYPTION_KEY=CHANGE_ME
FMU_ACCESS_STATE_PATH=/var/lib/openresty/fmu-access
```

- `API_SESSION_TIMEOUT`: Guacamole auth token timeout, in minutes.
- `GUACAMOLE_LOGIN_RATE_LIMIT_PER_MINUTE`: OpenResty manual username/password
  attempt limit per source IP and username in a 60-second window.
- `BAN_MAX_INVALID_ATTEMPTS`, `BAN_ADDRESS_DURATION`, `BAN_MAX_ADDRESSES`:
  limits for the pinned Guacamole anti-brute-force extension; they default to
  five failures, a 300-second ban, and 10,485,670 tracked addresses.
- `JWT_GUAC_IDLE_TIMEOUT_SECONDS`: OpenResty idle timeout for reservation/JWT-backed Guacamole tokens on HTTP requests.
- `LAB_ACCESS_JWT_MAX_TTL_SECONDS`: maximum lifetime of lab-access JWTs issued by `blockchain-services`.

OpenResty enforces JWT expiration even while a remote desktop tunnel is active by starting its check after 10 seconds and repeating it every 10 seconds. At `exp`, it revokes the Guacamole auth token whether or not an active tunnel exists; active tunnels are closed first. Security mappings remain until `exp + API_SESSION_TIMEOUT + 5 minutes`, so OpenResty continues recognizing and rejecting a reservation token for longer than Guacamole can retain it. This retention never extends authorization.

## Session-start Observation

OpenResty's access phase only enforces authorization; it is not economic evidence
that a desktop exists. Ops Worker periodically reads Guacamole's
`activeConnections`, correlates an active temporary username with its encrypted
auth-token record, and verifies that the exact user token is still accepted by
Guacamole before expiry. The durable registration records that pre-revocation
validation. For a `REVOKED` row, a later `guacamole_connection_history` match
for the unique temporary username inside the recorded issuance window uses that
marker together with the reservation key and observer JTI; it never tries to
reuse the revoked bearer token. Only this post-acceptance runtime fact enters
the local MySQL outbox. The worker retries delivery with backoff and marks it
sent only after the backend confirms both audit and signed-attestation
persistence (`recorded=true`). Rejected upgrades, invalid tokens and unavailable
remote desktops therefore do not create `SessionStarted`. Manual and
administrator sessions keep their existing operational behavior and are not
reservation observations.

`SESSION_OBSERVATION_INGEST_TOKEN` protects the durable Guacamole-token
registration endpoint and is generated by setup. A Lite gateway imports
`ACCESS_AUDIT_URL`, `SESSION_OBSERVER_GATEWAY_ID` and
`SESSION_OBSERVER_SIGNING_SECRET` from a Full-issued trust bundle. The observer
ID is the lower-case public host plus a non-default HTTPS port, matching the
`targetGatewayId` derived from `accessURI`. Outbox delivery
uses a short-lived JWT scoped only to session observation; it never reuses
`ADMIN_ACCESS_TOKEN`. Leaving the Full audit URL or observer credential empty
keeps observations pending.

Separately, the browser-facing Guacamole token endpoint is handled in OpenResty's content phase. Before a reservation auth token is returned, Ops Worker must encrypt it and commit it to the database revocation queue. A failed registration returns `503 SECURITY_ERROR`, removes the in-memory mappings and never exposes the token. Ops Worker revokes registered tokens at `exp` even when no active tunnel exists and retries failures. Manual and administrator logins retain their normal Guacamole token lifecycle.
