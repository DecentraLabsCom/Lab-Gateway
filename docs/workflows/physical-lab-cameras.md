# Physical laboratory cameras

Lab Gateway can deliver live camera video alongside a reserved Guacamole
desktop. The user opens the same desktop from Marketplace. If the Gateway
has assigned cameras to that laboratory, a collapsed **Cameras** control
appears over the desktop. Open the control and select one or more cameras.
Drag the top handle to move it or the bottom corner to resize it. Both
handles also accept the arrow keys when focused. Collapsing the panel closes
its streams. An unavailable camera leaves the desktop usable.

```mermaid
flowchart LR
    Browser -->|Desktop| Guacamole -->|RDP, VNC or SSH| Station
    Browser -->|HTTPS signaling| OpenResty --> CameraRelay[Camera relay]
    Browser ---|UDP or TURN/TLS| CameraRelay
    Browser -->|LL-HLS over HTTPS| OpenResty
    OpenResty -->|Reservation status| Ops[Ops Worker]
    IP[IP camera] -->|RTSP| CameraRelay
    IsolatedIP[IP camera on a private subnet] -->|RTSP| StationCamera[Camera service on Lab Station]
    USB[USB camera] --> StationCamera
    StationCamera -->|Private RTSP| CameraRelay
```

The optional `cameras` Compose profile belongs to the access Gateway that
serves the lab's `accessURI`. It works in Full or Lite mode. In Lite mode,
Lab Manager needs the Gateway's scoped lab-admin configuration and Ops
Worker needs the reservation projection from the issuer. Configure the
camera assignments on each access Gateway.

## Configure the relay

1. The interactive `setup.sh` / `setup.bat` asks whether to enable camera
   support. If enabled, it adds the `cameras` profile to `COMPOSE_PROFILES`,
   asks which transport to use and prompts for its network settings,
   and creates the configured MediaMTX file from the example only when it does
   not already exist. It restricts the file to the deployment account. For a
   manual installation, copy `camera-relay/mediamtx.example.yml` to the ignored
   `camera-relay/mediamtx.local.yml`, set its owner to `HOST_UID:HOST_GID` and
   its mode to `0600`, and set `CAMERA_RELAY_CONFIG` if you use another path.
   Compose runs the relay as that non-root identity, so a `root:root` file with
   mode `0600` makes MediaMTX fail to start.
2. Manage sources and assignments in separate cards under **Lab Manager →
   Cameras**. In **Camera sources**, add an IP camera on a private IPv4 network
   reachable directly from the Gateway. Enter a lowercase ID, its low RTSP URL
   and an optional high URL. This saves the source without selecting a lab or
   requiring a Station. The URLs and any embedded credentials are sent to the
   Gateway over HTTPS and stored in its protected `camera-assignments` volume.
   Saving an existing relay-managed ID updates its source URLs; static paths
   are protected from replacement. In **Camera assignments**, select the
   destination laboratory, choose a saved source and set the label shown to
   users. Advanced deployments can still add static `cam-<id>-low` /
   `cam-<id>-high` paths to the private MediaMTX file.
3. Use H.264 with 8-bit 4:2:0 and zero B-frames for broad browser support.
   Configure each source for video only. Good starting profiles are
   640 × 360 at 8–12 fps and 250–400 kbit/s for `low`, and 1280 × 720 at
   15–20 fps and 800–1500 kbit/s for `high`. Measure at the site and adjust
   for the detail needed to read the instrument.
4. Choose the primary WebRTC transport in `CAMERA_RELAY_TRANSPORT`. The same
   setting applies to all cameras at this Gateway. LL-HLS over HTTPS is always
   enabled and the browser switches to it automatically when WebRTC playback
   fails.

   | Mode | Public traffic | Configuration |
   | --- | --- | --- |
   | `udp` (default) | HTTPS signaling and UDP 8189 video | Set `CAMERA_RELAY_BIND_ADDRESS` and `CAMERA_RELAY_PUBLIC_HOSTS` as needed, and allow UDP 8189 to reach the Gateway. |
   | `turn` | HTTPS and TURN/TLS on shared TCP 443 | Set a separate `CAMERA_TURN_HOST` DNS name on the Gateway's public IP and provide a trusted certificate for it. OpenResty uses SNI to direct connections to HTTPS or TURN. |

   The panel starts with WebRTC and profile `low`, then may upgrade to `high`
   when quality is good. If an active high-profile WebRTC stream has poor
   quality, it downgrades to WebRTC `low`. If WebRTC cannot connect, the panel
   switches directly to LL-HLS over HTTPS using the same profile (`high` or
   `low`). Once LL-HLS begins playback successfully, it becomes the preferred
   transport for subsequent camera starts in that Guacamole panel session,
   including **Retry** and reconnects after the browser tab becomes visible
   again. A browser without WebRTC starts with LL-HLS `low`. Otherwise, **Retry**
   starts at `low` using WebRTC until LL-HLS has succeeded once.

   When the browser marks the Guacamole tab hidden, the panel closes active
   camera streams to release bandwidth and relay resources. It reconnects
   expanded feeds at `low` when the tab becomes visible again, using the
   preferred transport for that panel session.

   For `turn`, point the TURN hostname directly at the Gateway, without an
   HTTP-only proxy. Both `HTTPS_PORT` and `OPENRESTY_BIND_HTTPS_PORT` must be
   443. Supply `certs/turn/fullchain.pem` and `certs/turn/privkey.pem` readable
   by the Gateway's runtime identity, or use a Gateway certificate that also
   covers the TURN hostname. If using a shared ACME certificate on a new
   deployment, obtain it in `udp` mode before enabling `turn`. Reload
   OpenResty after renewing a separate TURN certificate. The TURN listener uses
   per-viewer credentials that expire with the reservation. Coturn's relay
   sockets and MediaMTX's UDP 8190 stay inside the camera relay container.
   Compose keeps the UDP 8189 mapping for the default mode, but the relay does
   not listen on it in `turn` mode. Setup binds that unused mapping to
   `127.0.0.1` when TURN is selected.
   TURN carries the selected WebRTC profile (`high` or `low`); it changes the
   network transport, not the camera quality. HLS is served through the
   existing HTTPS endpoint in either mode and supports both camera profiles.
   The Gateway checks the reservation and camera assignment for each playlist or
   fragment request; MediaMTX's HLS listener stays on loopback. The fallback
   helps when the viewer's network blocks the selected WebRTC path. It cannot
   restore playback when the camera or its RTSP source is unavailable.
5. For a manual installation, enable the profile and rebuild the Gateway to
   install the signaling routes. The setup scripts do this when camera support
   is enabled and save the profile for future plain `docker compose up -d`
   runs.

   ```sh
   docker compose --profile cameras up -d --build openresty ops-worker camera-relay
   ```

   When switching transports on an existing Gateway, recreate `openresty` and
   `camera-relay` together, then reload the browser session so it discovers the
   selected transport. Camera sources and assignments stay in the same volume.

6. In **Camera sources**, configure Gateway-reachable IP sources without
   selecting a laboratory. For a USB camera or an IP camera reachable only
   from a Station, configure it on the Station first, then select its source
   laboratory in **Import a camera source from Lab Station** and click **Save
   source to Gateway**. This registers the camera source only. In the separate
   **Camera assignments** card, select any destination physical laboratory,
   choose the saved source and set its display label. An empty inventory is
   expected when the source Station has no cameras configured. To unlink a
   camera, select **Remove**. Assignments and relay-managed RTSP URLs are
   stored in the `camera-assignments` Compose volume. Reassign cameras in Lab
   Manager if the Guacamole connection ID changes. To delete a direct Gateway
   source, select **Delete** in **Camera sources** and confirm; this also
   removes its assignments in every lab and expires its active camera leases.
   To change a direct Gateway source, select **Edit** to load its current low
   and high RTSP URLs into the protected form. Change either profile and save;
   unchanged profiles and laboratory assignments are kept. URLs and credentials
   are not shown in the inventory. Station-managed and static MediaMTX sources
   cannot be edited or deleted from Lab Manager.

### Cameras managed by Lab Station

Use `camera devices` and `camera configure` for USB. For an IP camera on a
subnet that the Gateway cannot reach, use `camera configure-ip` on a Station
that can reach the camera. The station pulls the selected RTSP profile on
demand and serves it to the Gateway over the station's Gateway-facing
address. The source URL and credentials for the camera remain on the station.
Keep the station-to-Gateway hop on a private lab network or VPN.

With the Gateway's Linux LAN overlay enabled, `camera-relay` reaches Windows and
Linux Stations from its fixed `WOL_LAN_CAMERA_RELAY_IPV4` address. The Gateway
network document publishes that shared source address for local-camera
configuration on both platforms. Without the overlay, or when NAT changes the
source seen by a Station, provide the observed address manually.

The station generates `gateway-source.yml` with entries for `cam-<id>-low` and,
for IP cameras with two configured profiles, `cam-<id>-high`. Keep the Station
mapped to the physical lab in Operations and establish its WinRM HTTPS or SSH
management connection. In Lab Manager's **Camera sources** card, select the
lab mapped to that source Station; its configured cameras appear automatically.
Click **Save source to Gateway** to read the generated block remotely and
register its on-demand RTSP paths in the relay without assigning it to any lab.
The source credential moves directly from the Station through Ops Worker to
the relay and is never sent to the browser. Re-import after changing Station
profiles to update them. Each profile pair is listed as one camera. Then use
the **Camera assignments** card to choose a destination lab. The station
relays IP profiles without transcoding.
Managed USB capture provides one tunable profile per camera. See the
[Windows setup](https://github.com/DecentraLabsCom/Lab-Station/blob/main/docs/usb-cameras.md)
or [Linux setup](https://github.com/DecentraLabsCom/Lab-Station-Linux/blob/main/docs/usb-cameras.md)
for dependencies and commands.

On an already configured Gateway, recreate the camera relay after updating
its local configuration file.

```sh
docker compose --profile cameras up -d --force-recreate camera-relay
```

Older Station builds can use a separate MediaMTX service with its
[`runOnDemand` hook](https://mediamtx.org/docs/features/on-demand-publishing)
and [FFmpeg webcam input](https://mediamtx.org/docs/publish/generic-webcams).
The Gateway pulls the private RTSP URL in either case. Close an application
preview that transmits through RDP or holds the device exclusively.

## Playback and resource limits

- The browser starts on `low`. If `high` is available, sustained healthy
  reception allows a switch. Packet loss, round-trip time, discarded frames
  and freezes can independently trigger a downgrade. High Gateway load or
  CPU pressure in the relay caps the session at `low`. Profile switches open
  a new WebRTC connection and may briefly interrupt the image.
- The relay forwards the configured profiles without transcoding. The source
  controls frame rate, resolution, bit depth and bitrate. The low and high
  settings can therefore be tuned independently of the Gateway. The relay has
  its own CPU and memory limits. The desktop and video still share the site's
  uplink and the viewer's access link.
- OpenResty authorizes signaling using the same reserved lab session and its
  signed laboratory and Guacamole connection. Each viewer lease is limited
  to 24 seconds without renewal and expires at the signed reservation end.
  Establishing or renewing video checks the current reservation projection,
  with successful checks cached for five seconds. The media process terminates
  expired peers even when the browser disappears. After cancellation appears
  in the projection, the last renewal can keep a peer alive for up to 29 seconds.
  Video creates no additional
  desktop session or billing event.
- The service supports up to six assigned cameras per laboratory, eight
  concurrent video peers per browser reservation session and 48 per Gateway.
  Direct IP and imported Station RTSP URLs are stored in the relay's protected
  `camera-assignments` volume, not returned to the browser. MediaMTX opens the
  RTSP pulls on demand.

## Verify a deployment

Open a test reservation and check the same desktop operation with all cameras
folded, one camera open and multiple cameras open. Confirm playback from a
separate network, including a TURN-only test if your users need it. Apply a
representative bandwidth limit and compare input-to-display latency in
Guacamole and the camera's decoded FPS and freezes. Verify that closing the
panel stops media, the controls stay reachable after moving and resizing,
and the stream ends at reservation expiry, cancellation or unassignment.

- [MediaMTX WebRTC connectivity](https://mediamtx.org/docs/features/webrtc-specific-features)
- [MediaMTX webcam capture](https://mediamtx.org/docs/publish/generic-webcams)
