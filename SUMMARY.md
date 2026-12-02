# Lab Gateway documentation index

Begin with [Lab Gateway](README.md) and the [documentation guide](docs/README.md).
The guide routes every task to one primary document; use this file as a compact
table of contents.

## Getting started and deployment

- [Documentation guide](docs/README.md)
- [Deployment architectures](docs/deployment-architectures.md)
- [Configuration reference](docs/reference/configuration.md)
- [Trusted proxy real-IP configuration](openresty/real_ip.d/README.md)
- Installation
  - [Setup script (EN)](docs/install/install-setup-script.md)
  - [Setup script (ES)](docs/install/instalar-setup-script.md)
  - [Manual Docker Compose (EN)](docs/install/install-manual-compose.md)
  - [Manual Docker Compose (ES)](docs/install/instalar-compose-manual.md)
  - [NixOS (EN)](docs/install/install-nixos.md)
  - [NixOS (ES)](docs/install/instalar-nixos.md)
  - [Certbot / ACME](certbot/README.md)

## Architecture and connectivity

- [Laboratory connectivity](docs/workflows/laboratory-connectivity.md)
- [Gateway and Lab Station operations](docs/workflows/gateway-lab-station-operations.md)
- [Lab Manager operator guide](docs/workflows/lab-manager-operator-guide.md)
- [Lab Manager: Labs and Operations](docs/workflows/lab-manager-labs-and-operations.md)
- [Lab Manager: Notifications](docs/workflows/lab-manager-notifications.md)
- [Lab Manager: Energy operations](docs/workflows/lab-manager-energy-operations.md)
- [Physical laboratory cameras](docs/workflows/physical-lab-cameras.md)
- [Guacamole connections](docs/configuring-lab-connections/guacamole-connections.md)
- [Guacamole session policy](docs/guacamole-session-policy.md)
- [Logging configuration](LOGGING.md)

## Institutional workflows

- [Institutional reservation workflow](docs/workflows/institutional-reservation-workflow.md)
- [Check-in, lab access, and session workflow](docs/workflows/institutional-check-in-access-sessions.md)
- [eduGAIN federation (EN)](docs/edugain/edugain-federation.md)
- [eduGAIN federation (ES)](docs/edugain/edugain-federacion.md)
- [First lab session tutorial (EN)](docs/tutorials/tutorial-first-lab-session.md)
- [First lab session tutorial (ES)](docs/tutorials/tutorial-primera-sesion-laboratorio.md)

## Digital twins

- [FMI/FMU support](docs/fmi-fmu-support.md)
- [AAS support](docs/aas-support.md)
- [FMU visual assets](docs/aas-fmu-visual-assets.md)
- [FMU Runner](fmu-runner/README.md)
- [FMU Executor documentation index](https://github.com/DecentraLabsCom/FMU-Executor/blob/main/README.md)
- [Gateway FMU development data](fmu-data/README.md)
- [FMU proxy runtime](fmu-proxy-runtime/README.md)
- [FMU proxy runtime source](fmu-proxy-runtime-src/README.md)
- [FMU proxy runtime architecture](fmu-proxy-runtime-src/ARCHITECTURE.md)

## Operations and verification

- [Operations and health](docs/reference/operations-and-health.md)
- [Lab Station session policy matrix](docs/workflows/lab-station-session-policy-matrix.md)
- [Ops Worker](ops-worker/README.md)
- [OpenResty Lua unit tests](openresty/tests/README.md)
- [Integration tests](tests/integration/README.md)

## Backend service

The `blockchain-services/` backend has detailed API, security, wallet,
deployment and operations documentation. Start at the
[backend documentation index](blockchain-services/SUMMARY.md).
