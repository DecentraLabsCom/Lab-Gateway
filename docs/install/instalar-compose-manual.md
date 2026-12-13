# Guía de instalación — Docker Compose manual

Usa esta guía si quieres control total sobre cada paso de configuración sin ejecutar
el script interactivo de configuración.

Antes de editar los ficheros de entorno, elige la topología del plano de
control en [Arquitecturas de despliegue](../deployment-architectures.md). La
referencia completa de variables y perfiles opcionales está en
[Configuration reference](../reference/configuration.md).

## Prerequisitos

| Requisito | Versión mínima |
|---|---|
| Docker Engine (Linux) o Docker Desktop (Windows/macOS) | 20.10+ |
| Plugin de Docker Compose | 2.14.0+ (`docker compose`; no se admite el legacy `docker-compose`) |
| Git | cualquier versión reciente |
| 2 núcleos CPU, 4 GB RAM, 20 GB de disco libre | — |

### Kernel de Linux para construir imágenes localmente

La compilación de Guacamole usa GNU tar de la imagen base de Tomcat para
extraer el archivo verificado `guacamole-auth-ban`. Versiones recientes de esa
imagen base incluyen GNU tar 1.35 con glibc 2.43; esta combinación usa
`openat2`, disponible en Linux upstream 5.6 y versiones posteriores. Cuando
la imagen base tenga esa combinación, el kernel Linux del daemon de Docker
debe ofrecer `openat2`; de lo contrario, la extracción puede fallar con
`Function not implemented`, incluso dentro de un contenedor. Es un requisito
de compatibilidad del host de build para esa versión de la imagen base de
Guacamole, no un requisito general para ejecutar imágenes de Gateway ya
construidas. Revisa esta nota si cambia la imagen base de Tomcat en
`guacamole/Dockerfile`.

## Paso 1 — Clonar el repositorio

```bash
git clone --recurse-submodules https://github.com/DecentraLabsCom/Lab-Gateway.git /srv/lab-gateway
cd /srv/lab-gateway
```

Si ya clonaste sin `--recurse-submodules`, inicializa el submódulo manualmente:

```bash
git submodule update --init --recursive
```

## Paso 2 — Crear los ficheros de entorno

```bash
cp .env.example .env
cp blockchain-services/.env.example blockchain-services/.env
```

## Paso 3 — Configurar `.env` (Gateway)

Abre `.env` y establece como mínimo:

```env
# Tu dominio público
SERVER_NAME=lab.tu-institucion.edu

# Contraseñas fuertes — no dejes los valores por defecto
MYSQL_ROOT_PASSWORD=cambia_a_contraseña_segura
GUACAMOLE_MYSQL_USER=guacamole_app
GUACAMOLE_MYSQL_PASSWORD=cambia_a_contraseña_segura
BLOCKCHAIN_MYSQL_USER=blockchain_app
BLOCKCHAIN_MYSQL_PASSWORD=cambia_a_contraseña_segura
OPS_BACKEND_MYSQL_USER=ops_backend
OPS_BACKEND_MYSQL_PASSWORD=cambia_a_contraseña_segura
OPS_GUACAMOLE_MYSQL_USER=ops_guac
OPS_GUACAMOLE_MYSQL_PASSWORD=cambia_a_contraseña_segura
OPS_SECRETS_KEY=<clave-fernet-estable>
STATION_MANAGEMENT_CIDRS=10.192.38.0/24
OPS_WINRM_TRUST_PATH=/app/data/winrm-certificates

# Administrador de Guacamole (no uses 'guacadmin' en producción)
GUAC_ADMIN_USER=admin
GUAC_ADMIN_PASS=cambia_a_contraseña_segura

# Protege las rutas de cartera/facturación frente a redes públicas
ADMIN_ACCESS_TOKEN=cambia_a_token_aleatorio

# Protege los endpoints del gestor de laboratorio y ops
LAB_MANAGER_TOKEN=cambia_a_token_aleatorio

# Orígenes exactos permitidos por CORS en Gateway/OpenResty; si indicas varios,
# incluye todos los orígenes Marketplace necesarios. Vacío usa MARKETPLACE_URL + Gateway.
CORS_ALLOWED_ORIGINS=https://www.decentralabs-marketplace.app

# Obligatorio para la interpolación de Compose; usa el origen FMU público
FMU_JWT_AUDIENCE=https://lab.tu-institucion.edu/fmu
```

`STATION_MANAGEMENT_CIDRS` contiene las redes de destino de las direcciones de
Lab Station que Ops Worker puede gestionar. La dirección configurada de cada
estación debe resolver a una IP dentro de una de esas redes. No es la subred de
origen del Gateway y no tiene por qué coincidir con
`WOL_LAN_SUBNET`: una ruta indica cómo alcanzar una dirección, pero no qué red
debe autorizarse. Configura las subredes reales de las estaciones que gestiona
cada Gateway; pueden variar entre Gateways y se separan con comas. El CIDR es
obligatorio antes de configurar hosts de Ops. Las estaciones Windows usan
WinRM HTTPS en el puerto 5986; Lab Manager configura las nuevas con Station
Contract v3 por defecto y mantiene v2 para estaciones antiguas. Linux v3 usa
SSH en el puerto definido para el host. Si se añade un host directamente al
catálogo estático, declara `contract.major` como `3` para una estación actual
o `2` para una estación antigua. `WINRM_MANAGEMENT_CIDRS` sigue disponible
como alias para despliegues existentes. Es una política de seguridad y no se
deduce de Guacamole: Guacamole también puede contener conexiones de escritorio
exclusivamente administrativas y no proporciona la máscara autorizada.

Usa el CIDR real de la red de Station de este Gateway. Si solo se autoriza una
estación, usa un `/32` específico, por ejemplo:

```env
STATION_MANAGEMENT_CIDRS=10.192.38.82/32
```

Para varias estaciones de la misma `/24`, usa la subred real, por ejemplo
`10.192.38.0/24`. En un gateway Lite, configura el CIDR de las estaciones
locales gestionadas por ese gateway Lite.

### Overlay opcional de LAN física para Stations Linux

Si la interfaz física del Gateway Linux alcanza la VLAN de las estaciones y
`guacd` necesita acceso RDP directo o `ops-worker` necesita WoL/gestión,
activa el overlay macvlan en `.env`:

```env
COMPOSE_FILE=docker-compose.yml:docker-compose.wol.yml
WOL_LAN_PARENT=eno3
WOL_LAN_SUBNET=10.192.38.0/24
WOL_LAN_IP_RANGE=10.192.38.240/28
WOL_LAN_GUACD_IPV4=10.192.38.241
WOL_LAN_OPS_WORKER_IPV4=10.192.38.242
WOL_LAN_CAMERA_RELAY_IPV4=10.192.38.243
# Ponlo en false si NAT cambia las IP de origen que ven las Stations.
STATION_NETWORK_CONFIG_AUTHORITATIVE=true
# WOL_LAN_GATEWAY=10.192.38.1
```

Excluye `WOL_LAN_IP_RANGE` del rango dinámico del servidor DHCP real, ya sea el
router o `dnsmasq` ejecutado en el propio Gateway. Docker IPAM no coordina con
DHCP, y ni Compose ni `setup.sh` modifican ese servicio. Comprueba las leases
antes de cambiar un pool existente. Por ejemplo, con la subred `/24` y
`WOL_LAN_IP_RANGE=10.192.38.240/28`, reserva los hosts `.240–.254` para macvlan
y limita el pool DHCP a `.239` o antes; `.255` es broadcast. Si `dnsmasq` carga
`/etc/dnsmasq.d` mediante `conf-dir`, guarda sus copias de respaldo fuera de
ese directorio. Elige direcciones de host libres dentro del rango reservado
para `guacd` y `ops-worker`. `setup.sh` propone para `camera-relay` la dirección
posterior a la mayor de ambas si sigue dentro del rango reservado y no coincide
con la gateway. Al configurar Compose manualmente, puedes usar esa misma
dirección si está libre; comprueba antes las leases DHCP. Compose las fija para
que las IP de origen RDP/WinRM de Windows y la IP del lector de cámaras de las
Stations Windows o Linux sigan estables al recrear los contenedores.
`WOL_LAN_GATEWAY` es opcional en una VLAN aislada; si se configura,
debe ser el router de esa VLAN. El overlay solo funciona en Linux y conserva
las redes privadas existentes de Compose. Con el overlay activo, OpenResty
publica `/.well-known/lab-station-network.json` sobre el listener HTTPS actual.
El configurador de firewall de Windows y los configuradores de cámaras de ambas
plataformas piden la dirección HTTPS del Gateway cuando aún no se ha guardado,
y construyen esta ruta fija. El endpoint solo responde a clientes cuya IP está en
`WOL_LAN_SUBNET`; usa un hostname con certificado de confianza que resuelva a
un listener HTTPS accesible desde la VLAN Station. Si hay un proxy inverso,
configura `real_ip` de OpenResty solo para las redes confiables de ese proxy.
Si NAT cambia las IP de origen que ve una Station, pon
`STATION_NETWORK_CONFIG_AUTHORITATIVE=false` para que pida los valores manuales.
Valídalo con
`docker compose config --quiet` antes de arrancar el stack.

En un gateway Full, configura tambien las credenciales usadas para el canje de
codigos de acceso opacos y la observacion de sesiones FMU. Los valores JSON
deben ser objetos JSON validos. `SERVER_NAME` sigue siendo solo el hostname para
construir URLs; el ID tecnico es el host publico normalizado mas `:HTTPS_PORT`
cuando el puerto HTTPS no es 443. Asi dos gateways con el mismo hostname no
comparten credenciales:

```env
HTTPS_PORT=8443
AUTH_ACCESS_CODE_REDEEMER_TOKEN=<token-aleatorio-de-canje>
ACCESS_CODE_ENCRYPTION_KEY=<clave-base64url-para-32-bytes>
ACCESS_CODE_REDEEMER_CREDENTIALS_JSON={"lab.tu-institucion.edu:8443":"<token-aleatorio-de-canje>"}
SESSION_OBSERVER_GATEWAY_ID=lab.tu-institucion.edu:8443
SESSION_OBSERVER_SIGNING_SECRET=<secreto-base64url-para-32-bytes>
SESSION_OBSERVER_CREDENTIALS_JSON={"lab.tu-institucion.edu:8443":"<secreto-base64url-para-32-bytes>"}
```

Genera de forma independiente la clave de cifrado y el secreto del observador.
Ambos deben decodificar exactamente a 32 bytes:

```bash
openssl rand -base64 32 | tr '+/' '-_' | tr -d '='
```

Ejecuta el comando dos veces y usa valores distintos. El token de canje puede
ser cualquier secreto aleatorio de alta entropia; por ejemplo:

```bash
openssl rand -hex 32
```

Los gateways Lite deben usar las credenciales y el trust bundle emitidos por el
gateway Full remoto en lugar de inventar mapas locales de modo Full.

## Paso 3a — Generar los ficheros de secretos de Compose

El fichero Compose utiliza secretos respaldados por ficheros del host porque
varios servicios ejecutan con el sistema de ficheros raíz en solo lectura.
Genéralos después de configurar `.env` y `HOST_UID`/`HOST_GID`, antes de
ejecutar `docker compose config` o `docker compose up`.

Linux, macOS o WSL:

```bash
python3 scripts/validate-gateway-env.py --env .env
bash scripts/sync-compose-secrets.sh
```

Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\Validate-GatewayEnv.ps1 -EnvPath .\.env
powershell -ExecutionPolicy Bypass -File .\scripts\Sync-ComposeSecrets.ps1
```

Valida el modelo de Compose renderizado antes de iniciar los servicios:

```bash
docker compose config --quiet
docker compose config --services
docker compose config --profiles
```

El comando crea el directorio ignorado `secrets/` con permisos de directorio
`0750` y ficheros `0644`. El modo de los ficheros debe permitir que los
servicios no root lean los secretos montados por Compose; el directorio sigue
restringiendo el acceso local. Ejecútalo de nuevo cada vez que cambie un
secreto en `.env`. No incluyas ni borres este directorio mientras el
despliegue esté en uso.

En Linux, no ejecutes los comandos anteriores hasta completar el Paso 5:
`HOST_UID`, `HOST_GID` y los directorios persistentes deben estar preparados.
El validador debe terminar sin errores antes de continuar con Compose.

#### Modo del gateway

**Modo Full** (esta institución emite sus propios JWT):

```env
# Deja ISSUER vacío — es el valor por defecto
ISSUER=
```

**Modo Lite** (confía en JWT de una autoridad proveedora remota: un gateway
Full o un backend `blockchain-services` proveedor independiente):

```env
ISSUER=https://auth-gateway.otra-institucion.edu/auth
```

#### Dirección de escucha

```env
# Accesible desde el exterior (producción por defecto)
OPENRESTY_BIND_ADDRESS=0.0.0.0

# Solo local (desarrollo)
OPENRESTY_BIND_ADDRESS=127.0.0.1
```

#### Detrás de un NAT/router con reenvío de puertos

Si tu institución expone el puerto 8043 externamente pero Docker escucha en el 443:

```env
HTTPS_PORT=8043
OPENRESTY_BIND_HTTPS_PORT=443
```

## Paso 4 — Configurar `blockchain-services/.env`

```env
# Dirección del contrato inteligente (obtenida del despliegue de Smart-Contracts)
CONTRACT_ADDRESS=0xTuDireccionDeContrato

# Endpoints RPC (separados por comas para failover)
ETHEREUM_SEPOLIA_RPC_URL=https://ethereum-sepolia-rpc.publicnode.com,https://0xrpc.io/sep

# Funcionalidades de proveedor (obligatorio en modo Lab Gateway completo)
BLOCKCHAIN_SERVICES_MODE=provider-consumer
FEATURES_PROVIDERS_ENABLED=true
FEATURES_PROVIDERS_REGISTRATION_ENABLED=true

# Orígenes permitidos por el servicio de blockchain
ALLOWED_ORIGINS=https://lab.tu-institucion.edu,https://www.decentralabs-marketplace.app
MARKETPLACE_PUBLIC_KEY_URL=https://www.decentralabs-marketplace.app/.well-known/jwks.json
```

Deja `INSTITUTIONAL_WALLET_ADDRESS` e `INSTITUTIONAL_WALLET_PASSWORD` vacíos — se rellenan
automáticamente después de crear o importar una cartera a través de la consola web.

## Paso 5 — Establecer propietario de ficheros (solo Linux/macOS)

Obtén tu UID y GID:

```bash
id -u && id -g
```

Establécelos en `.env`:

```env
HOST_UID=1000
HOST_GID=1000
```

Crea y asigna propietario a los directorios de datos. Tanto
`fmu-access-state` como `fmu-executor-state` deben ser escribibles por el UID
configurado: OpenResty guarda en el primero los mapeos FMU cifrados y
persistentes; `fmu-local-dev` guarda en el segundo el historial y los
resultados. Compose ahora falla si falta `fmu-executor-state` en vez de
crearlo silenciosamente como `root`:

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

No inicies Compose si esta comprobacion falla. Un bind mount creado por Docker
antes de este paso suele quedar como `root:root`, mientras que `ops-worker`
ejecuta con la identidad no root `HOST_UID:HOST_GID`:

```bash
test -w ops-data/winrm-certificates || {
  echo "ops-data/winrm-certificates no es escribible por el usuario de despliegue" >&2
  exit 1
}
test -w fmu-executor-state || {
  echo "fmu-executor-state no es escribible por el usuario de despliegue" >&2
  exit 1
}
```

En una instalacion existente, repite el `chown` despues de actualizar: Git, las
reconstrucciones de imagen y los reinicios de contenedores no cambian la
propiedad de los bind mounts del host. Si el directorio ya pertenece a root,
ejecuta la reparacion con `sudo` antes de ejecutar `docker compose`.

En particular, `fmu-access-state` debe ser escribible por el UID de OpenResty
porque almacena los mapeos FMU cifrados y persistentes. Si ejecutas el stack
mediante `sudo`, conserva el `HOST_UID` y `HOST_GID` de la cuenta de despliegue;
no los sustituyas silenciosamente por los de root.

Ops Worker también necesita leer los esquemas públicos Station Contract v3 de
su bind mount de solo lectura. En Linux/macOS, ajusta los permisos del
repositorio antes de iniciar Compose (y repítelo tras una actualización si el
checkout perdió estos modos):

```bash
chmod 755 contracts contracts/station contracts/station/v3
chmod 644 contracts/station/v3/*.json
```

Si los ficheros del repositorio pertenecen a root, ejecuta estos comandos con
`sudo`. El script de setup repara estos permisos automáticamente. Si los
corriges en un despliegue manual que ya está en marcha, reinicia el worker con
`docker compose restart ops-worker`.

## Paso 6 — Añadir certificados SSL

**Producción** — coloca aquí tus certificados de una CA o de Let's Encrypt:

```
certs/
├── fullchain.pem   # Cadena completa de certificados
└── privkey.pem     # Clave privada
```

**Let's Encrypt (automático)** — establece en `.env` y arranca con el perfil `certbot`:

```env
CERTBOT_DOMAINS=lab.tu-institucion.edu
CERTBOT_EMAIL=admin@tu-institucion.edu
CERTBOT_STAGING=0
```

Estas son las rutas estables que consume OpenResty. Si se habilita Certbot, su
linaje administrado se guarda aparte en `certs/live/<dominio-principal>/`; el
deploy hook valida el par renovado y lo promueve a las rutas estables antes de
que OpenResty lo recargue.

El dominio debe resolver hacia este gateway y el puerto HTTP 80 debe ser
accesible para el desafio HTTP-01. `certbot-renew` comprueba dos veces al dia y
OpenResty recarga automaticamente el par validado (60 segundos por defecto),
sin reinicio manual. Un certificado valido de una CA que ya este en `certs/` se
conserva hasta habilitar deliberadamente el perfil Certbot.

```bash
docker compose --profile certbot up -d certbot-init certbot-renew
```

Para verificar la configuracion sin reemplazar el certificado actual:

```bash
docker compose run --rm --profile certbot certbot renew --dry-run \
  --deploy-hook "sh /usr/local/bin/deploy-hook.sh"
```

**Desarrollo** — los certificados autofirmados se generan automáticamente al primer arranque
si `certs/` está vacío.

## Paso 7 — Arrancar el stack

```bash
docker compose up -d --build
```

Observa los logs mientras los contenedores se inicializan:

```bash
docker compose logs -f
```

Habilita servicios opcionales solo cuando estén configurados y sean necesarios.
Por ejemplo, la fachada FMU de producción es exclusiva para Lab Station y usa
su propio perfil:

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

Para ejecución FMU local exclusiva de desarrollo usa `fmu-local-dev`; nunca
arranques los dos perfiles FMU a la vez. El perfil descarga la imagen fijada por digest del FMU-Executor configurada por `FMU_EXECUTOR_IMAGE` (por defecto, la referencia de `fmu-executor/SOURCE.lock.json`) y delega allí las simulaciones. No hace falta clonar otro repositorio:

`setup.sh` crea `fmu-executor-state/` como directorio privado y persistente
para el historial y los resultados asociados a cada reserva. La instalación
manual lo crea y asigna en el Paso 5. Los lotes, cancelación e historial nuevo
requieren FMU Executor 0.3.4 o posterior.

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

Para vídeo de cámaras de laboratorios físicos, inicializa el archivo privado
de MediaMTX solo si todavía no existe y añade el perfil de cámaras y la red de
vídeo accesible por los clientes a `.env`:

En **Lab Manager → Cameras**, anade las camaras IP que el Gateway alcanza en
la tarjeta **Camera sources**, sin seleccionar un laboratorio. En la tarjeta
**Camera assignments**, asigna una fuente guardada al laboratorio de destino.
La importacion opcional desde Station es para camaras USB o accesibles solo
desde ella. El archivo privado solo se usa para ajustes avanzados de rutas de
MediaMTX; el transporte de vídeo y TURN se configuran aparte en `.env`.

```bash
if [ ! -e camera-relay/mediamtx.local.yml ]; then
  install -m 600 camera-relay/mediamtx.example.yml camera-relay/mediamtx.local.yml
fi
camera_uid="$(sed -n 's/^HOST_UID=//p' .env)"
camera_gid="$(sed -n 's/^HOST_GID=//p' .env)"
sudo chown "${camera_uid}:${camera_gid}" camera-relay/mediamtx.local.yml
sudo chmod 600 camera-relay/mediamtx.local.yml
```

```env
COMPOSE_PROFILES=cameras
CAMERA_RELAY_CONFIG=./camera-relay/mediamtx.local.yml
CAMERA_RELAY_TRANSPORT=udp
CAMERA_RELAY_BIND_ADDRESS=0.0.0.0
CAMERA_RELAY_PUBLIC_HOSTS=lab.tu-institucion.edu
```

`CAMERA_RELAY_TRANSPORT` selecciona el transporte WebRTC principal para todo
el Gateway:

- `udp` (valor predeterminado) usa HTTPS para la señalización y UDP 8189 para
  el vídeo. Mantén los ajustes anteriores y permite o reenvía UDP 8189 en los
  firewalls del host y de la sede.
- `turn` usa el servicio TURN/TLS integrado en el Gateway por el mismo TCP 443
  que HTTPS. No hace falta desplegar un servidor TURN externo. Añade estos
  valores a `.env`:

  ```env
  CAMERA_RELAY_TRANSPORT=turn
  CAMERA_TURN_HOST=turn.lab.tu-institucion.edu
  HTTPS_PORT=443
  OPENRESTY_BIND_HTTPS_PORT=443
  CAMERA_RELAY_BIND_ADDRESS=127.0.0.1
  ```

  Crea un registro DNS A para `CAMERA_TURN_HOST` que apunte directamente a la
  IP pública del Gateway; no pongas un proxy que solo acepte HTTP delante de
  ese nombre. Permite TCP 443 hasta el Gateway. `HTTPS_PORT` y
  `OPENRESTY_BIND_HTTPS_PORT` deben ser `443` para que OpenResty enrute HTTPS y
  TURN mediante TLS SNI.

  TURN necesita un certificado TLS de confianza cuyo SAN incluya
  `CAMERA_TURN_HOST`. Instala un certificado y una clave separados en
  `certs/turn/fullchain.pem` y `certs/turn/privkey.pem`, accesibles por la
  identidad de ejecución del Gateway, o usa el par habitual
  `certs/fullchain.pem` y `certs/privkey.pem` si el certificado cubre tanto
  `SERVER_NAME` como `CAMERA_TURN_HOST`. Para emitir un certificado Let's
  Encrypt compartido en una instalación nueva, incluye ambos nombres en
  `CERTBOT_DOMAINS`, separados por comas. En una instalación existente,
  comprueba o vuelve a emitir el certificado activo para que incluya el nombre
  TURN; cambiar `CERTBOT_DOMAINS` por sí solo no añade nombres a un certificado
  ya emitido. Para el reto HTTP-01, ambos nombres deben resolver a este Gateway
  y el TCP 80 público debe ser accesible. Recarga OpenResty al renovar un
  certificado TURN separado. En este modo los espectadores no necesitan UDP
  8189 público.

Low-Latency HLS siempre está habilitado sobre la conexión HTTPS existente del
Gateway. El navegador cambia a él automáticamente si WebRTC no está disponible
o falla la reproducción; no necesita otro nombre DNS ni un puerto público
adicional y usa el mismo perfil que falló (`high` o `low`). Puede resolver un
bloqueo de UDP/TURN. Si la conexión WebRTC `high` ya funciona pero su calidad
es mala, el panel baja a WebRTC `low`; si WebRTC no logra conectar, cambia
directamente a HLS conservando el perfil. TURN también transporta cualquiera
de los dos perfiles. **Retry** vuelve a empezar por WebRTC `low` con el
transporte UDP o TURN seleccionado. HLS no puede recuperar la imagen si la
cámara o su fuente RTSP no están disponibles.

Si un `.env` existente todavía tiene `CAMERA_RELAY_TRANSPORT=hls`, cámbialo a
`udp` o `turn`. El script de setup sustituye esa selección anterior por `udp`
si aceptas el valor predeterminado que muestra.

Si activas otros perfiles, inclúyelos también en el valor separado por comas
de `COMPOSE_PROFILES`. Arranca las rutas de cámara y el relay con:

```bash
docker compose --profile cameras up -d --build openresty ops-worker camera-relay
```

El script de instalación puede preguntar interactivamente por el transporte
principal y el nombre TURN; no crea registros DNS ni añade automáticamente el
nombre TURN a `CERTBOT_DOMAINS`. Incluye ambos nombres allí para que Certbot emita un
certificado compartido o instala aparte el certificado TURN como se explica
arriba. Consulta [Cámaras de laboratorios físicos](../workflows/physical-lab-cameras.md)
para importar cámaras de Lab Station, configurar fuentes IP directas y ver el
comportamiento de cada transporte.

El runner local necesita `secrets/session_observer_signing_secret`, generado
a partir de `SESSION_OBSERVER_SIGNING_SECRET`, para canjear tickets FMU y
registrar sesiones aceptadas. El Executor y el runner comparten el token FMU
interno de desarrollo generado por el setup, separado del token de Lab
Station. Ninguno necesita credenciales de Lab Station ni de administrador.

Para desarrollo local, copia el FMU de prueba al volumen `fmu-data` del Gateway
siguiendo las [reglas de almacenamiento y `accessKey` del Executor](https://github.com/DecentraLabsCom/FMU-Executor/blob/main/README.md#fmu-provisioning).
Consulta [datos FMU de desarrollo del Gateway](../../fmu-data/README.md) para
sincronizar los ejemplos y [soporte FMI/FMU](../fmi-fmu-support.md) para la
publicación y el acceso con reserva. Los FMU de producción se provisionan en
Lab Station.

`FMU_BACKEND_MODE` controla dónde se ejecuta el FMU; el modo Full/Lite determina
independientemente el origen de JWKS. Consulta la
[referencia de configuración](../reference/configuration.md).

## Paso 8 — Verificar el estado de salud

```bash
# Capa de enrutamiento del gateway
curl -k https://localhost/health

# Servicios de blockchain
curl -k https://localhost/.well-known/openid-configuration
```

Si FMU esta habilitado, verifica tambien el runner seleccionado y el montaje
del estado persistente:

```bash
docker compose ps openresty fmu-runner fmu-runner-local
docker compose exec -T openresty id
stat -c '%u:%g %a %n' fmu-access-state
docker compose exec -T openresty sh -c '
  set -eu
  probe=/var/lib/openresty/fmu-access/.write-test-$$
  printf test > "$probe"
  rm -f "$probe"
  echo "OpenResty puede escribir el estado FMU"
'
```

El UID/GID de OpenResty debe coincidir con el propietario de
`fmu-access-state`. Un health check correcto por si solo no prueba esta ruta de
escritura.

Comprueba tambien el bind mount del Ops Worker:

```bash
docker compose exec -T ops-worker sh -c '
  set -eu
  test -w /app/data/winrm-certificates
  echo "ops-worker puede escribir el estado de confianza WinRM"
'
```

Ambos deben devolver JSON sin errores. La respuesta pública de salud está deliberadamente reducida; los operadores de Lab Manager pueden usar `/health/details` con el `LAB_MANAGER_TOKEN` configurado para obtener el diagnóstico detallado.

## Paso 9 — Crear la cartera institucional

1. Abre `https://lab.tu-institucion.edu/wallet-dashboard`.
2. Introduce el `ADMIN_ACCESS_TOKEN` definido en `.env`.
3. Haz clic en **Create wallet** o **Import wallet**.
4. Reinicia `blockchain-services` para cargar la configuración de la cartera:

```bash
docker compose restart blockchain-services
```

![Dashboard de cartera y facturacion](../images/wallet-dashboard.png)

## Paso 10 — Configurar conexiones de laboratorio en Guacamole

Consulta [Conexiones Guacamole](../configuring-lab-connections/guacamole-connections.md).

## Comandos útiles

```bash
# Detener todo
docker compose down

# Reiniciar un único servicio
docker compose restart openresty

# Seguir los logs de un servicio
docker compose logs -f blockchain-services

# Forzar la reconstrucción tras cambios en el código
docker compose up -d --build blockchain-services
```

## Próximos pasos

- [Instalación en NixOS](instalar-nixos.md)
- [Tutorial de operador de extremo a extremo](../tutorials/tutorial-primera-sesion-laboratorio.md)
- [Operación y salud](../reference/operations-and-health.md)
