# Lab Gateway documentation guide

This guide is the navigation entry point for Lab Gateway. Read it before
choosing a deployment or changing environment variables. The current source of
truth is the repository configuration and implementation; this documentation
explains how to use them without duplicating internal implementation details.

The [documentation contract](documentation-contract.md) defines ownership and
the conflict-resolution order for cross-project flows. Use it before editing a
workflow, API reference, installation guide or translation.

| Cross-project concern | Owning document |
| --- | --- |
| Documentation ownership and conflict resolution | [Documentation contract](documentation-contract.md) |

## Audiences and boundaries

The repository has a public documentation path and a local maintainer path:

| Audience | Entry point | What belongs there |
| --- | --- | --- |
| Operators and laboratory providers | [Gateway README](../README.md), this guide and `docs/` | Installation, deployment modes, public workflows, screenshots and safe operational checks. |
| Backend integrators and control-plane operators | [`blockchain-services` index](../blockchain-services/SUMMARY.md) | API, authentication, billing, persistence, security and backend recovery. |
| Maintainers | `dev/` (ignored/local-only) | Test baselines and implementation notes that support maintenance but are not public protocol contracts. |

Private notes may point to implementation details, but the public owning
document remains authoritative. When they disagree, follow the
[documentation contract](documentation-contract.md), then update the private
note or remove the duplicated passage.

## Core concepts

| Term | Meaning |
| --- | --- |
| **Full Gateway** | A gateway with the embedded `blockchain-services` backend running as the credential issuer and provider control plane. |
| **Lite Gateway** | A local access plane that trusts a remote Full or standalone issuer. It still provides Guacamole, Ops Worker, and optional FMU access for its laboratories. |
| **Standalone backend** | A separately deployed `blockchain-services` instance that can be the issuer and provider control plane, but has no local browser-access plane. |
| **Control plane** | Credential issuance, provider administration, on-chain transactions, access-code storage, and session evidence authority. |
| **Access plane** | OpenResty, Guacamole, Ops Worker, and optional FMU services that serve one laboratory network. |
| **Lab Station** | The private operational and execution environment: Windows uses WinRM with Station Contract v3 by default and v2 compatibility; Linux uses Station Contract v3 over SSH. It is not a public API. |

`ISSUER` selects the control plane. The lab's on-chain `accessURI` selects the
access plane. Do not assume that the two URLs are the same.

```mermaid
flowchart TD
    Start{Who issues credentials\nand administers providers?}
    Start -->|This Gateway| Full[Full Gateway\nISSUER empty]
    Start -->|Remote Full or standalone backend| Lite[Lite Gateway\nISSUER=https://issuer.example/auth]
    Full --> Local[Use local accessURI for local labs]
    Lite --> Remote[Configure each local accessURI\nand its explicit remote provisioner route]
    Local --> Optional{Need FMU or AAS?}
    Remote --> Optional
    Optional -->|FMU production| Station[Enable fmu-runner\nand configure Lab Station]
    Optional -->|AAS| AAS[Enable aas profile or configure an external AAS]
    Optional -->|Neither| Ready[Operate base stack]
```

For the complete design and trust requirements, read
[Deployment architectures](deployment-architectures.md).

## Start by task

### Install a new gateway

1. Choose **Full** or **Lite** using the decision above.
2. Choose an installation method:
   - [Setup script — English](install/install-setup-script.md) / [Spanish](install/instalar-setup-script.md)
   - [Manual Docker Compose — English](install/install-manual-compose.md) / [Spanish](install/instalar-compose-manual.md)
   - [NixOS — English](install/install-nixos.md) / [Spanish](install/instalar-nixos.md)
3. Apply the [configuration reference](reference/configuration.md).
4. Verify the base stack using [operations and health](reference/operations-and-health.md).

### Publish and operate a physical laboratory

1. Plan public and private network paths in
   [Laboratory connectivity](workflows/laboratory-connectivity.md).
2. Configure the Lab Station and the operations path in
   [Gateway and Lab Station operations](workflows/gateway-lab-station-operations.md).
3. Register the local power controllers and configure the laboratory policy in
   [Lab Manager energy operations](workflows/lab-manager-energy-operations.md).
4. Create the local Guacamole connection and retain its `guac:id:<connection_id>`
   access key with [Guacamole connections](configuring-lab-connections/guacamole-connections.md).
5. Follow the [first lab session tutorial](tutorials/tutorial-first-lab-session.md)
   or its [Spanish version](tutorials/tutorial-primera-sesion-laboratorio.md).

### Operate Lab Manager

- Start with the [Lab Manager operator guide](workflows/lab-manager-operator-guide.md)
  for tabs, permissions, Full/Lite boundaries, identifiers, and recommended order.
- Use [Labs and Operations](workflows/lab-manager-labs-and-operations.md) for
  publication, Windows WinRM or Linux SSH host provisioning, reservations,
  and timeline diagnosis.
- Use [Notifications](workflows/lab-manager-notifications.md) for Gateway-scoped
  reservation email settings.
- Use [Energy operations](workflows/lab-manager-energy-operations.md) for
  controllers, credentials, outlets, policies, and power tests.
- Use [Physical laboratory cameras](workflows/physical-lab-cameras.md) to
  deliver optional WebRTC video and assign cameras to physical laboratories.

### Integrate an institutional access flow

- [eduGAIN federation](edugain/edugain-federation.md) explains the
  Full/control-plane SAML boundary.
- [Institutional reservation workflow](workflows/institutional-reservation-workflow.md)
  explains reservations and intent authorization.
- [Check-in, access, and session workflow](workflows/institutional-check-in-access-sessions.md)
  explains the opaque-code hand-off and session evidence lifecycle.
- [Guacamole session policy](guacamole-session-policy.md) defines the
  distinct administrator, manual, and reservation-session rules.

### Offer an FMU or AAS resource

- [FMI/FMU support](fmi-fmu-support.md) covers Gateway-facing FMU access,
  proxy delivery, and provider workflows.
- [FMU Executor documentation index](https://github.com/DecentraLabsCom/FMU-Executor/blob/main/README.md)
  links to the authoritative configuration, private API, and runtime/FMI
  guides.
- [AAS support](aas-support.md) covers the architecture, provider workflows,
  generated metadata and variable-access policy.
- [FMU visual assets](aas-fmu-visual-assets.md) describes GLB and Three.js
  assets linked through an FMU's AAS shell.
- [FMI-LS expansion plan](PLAN_fmi-ls-struct-bus-xcp.md) records the proposed
  implementation phases for STRUCT, BUS and XCP.
- Component details live in [FMU Runner](../fmu-runner/README.md),
  [Gateway FMU development data](../fmu-data/README.md), and
  [FMU proxy runtime](../fmu-proxy-runtime/README.md).

### Diagnose or verify a deployment

- [Operations and health](reference/operations-and-health.md) — safe public
  checks, protected diagnostics, log locations, backups, and triage.
- For startup failures, see [setup-script troubleshooting](install/install-setup-script.md#troubleshooting)
  and [first-line deployment triage](reference/operations-and-health.md#first-line-triage).
- [OpenResty tests](../openresty/tests/README.md) and
  [integration tests](../tests/integration/README.md) — test entry points.

## Documentation ownership

| Subject | Primary document |
| --- | --- |
| Deployment topology and remote-Gateway trust | [Deployment architectures](deployment-architectures.md) |
| Environment values and Compose profiles | [Configuration reference](reference/configuration.md) and `.env.example` |
| Browser/session access rules | [Check-in, access, and session workflow](workflows/institutional-check-in-access-sessions.md) |
| Guacamole timeouts and session semantics | [Guacamole session policy](guacamole-session-policy.md) |
| Station networking and lifecycle | [Laboratory connectivity](workflows/laboratory-connectivity.md) and [Gateway and Lab Station operations](workflows/gateway-lab-station-operations.md) |
| Lab Manager operator workflows | [Lab Manager operator guide](workflows/lab-manager-operator-guide.md), [Labs and Operations](workflows/lab-manager-labs-and-operations.md), and [Notifications](workflows/lab-manager-notifications.md) |
| Energy credentials, controllers, outlets, and Lab Manager policies | [Lab Manager energy operations](workflows/lab-manager-energy-operations.md) and [Ops Worker README](../ops-worker/README.md) |
| Backend APIs and security | [`blockchain-services` documentation](../blockchain-services/SUMMARY.md) |

The backend documentation and implementation are under
`blockchain-services/`. Its standalone and Gateway-integrated deployment modes
are described in the backend deployment guide.
