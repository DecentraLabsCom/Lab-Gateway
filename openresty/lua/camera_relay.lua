local access_handler = require "modules.access_handler"
local hex = require "modules.hex"
local http = require "resty.http"
local sha256 = require "resty.sha256"

ngx.header["Cache-Control"] = "no-store"
ngx.header["X-Content-Type-Options"] = "nosniff"

local uri = ngx.var.uri
local admin_prefix = "/ops/cameras/"
local viewer_prefix = "/guacamole/cameras/"
local admin = uri:sub(1, #admin_prefix) == admin_prefix
local method = ngx.req.get_method()
local suffix = uri:sub(#(admin and admin_prefix or viewer_prefix) + 1)
local hls = not admin and suffix:sub(1, 4) == "hls/"
local route = admin and "admin" or suffix:match("^peers/") and "peer-lease"
    or hls and "hls" or suffix:match("^feeds/") and "feed" or "catalog"
local config = ngx.shared.config
local gateway_id = config:get("gateway_id") or ""
local origin = ngx.var.http_origin

local function classify_transport_error(err)
    local detail = tostring(err or ""):lower()
    if detail == "" then
        return "unknown"
    elseif detail:find("timeout", 1, true) or detail:find("timed out", 1, true) then
        return "timeout"
    elseif detail:find("refused", 1, true) then
        return "connection-refused"
    elseif detail:find("reset", 1, true) then
        return "connection-reset"
    elseif detail:find("host not found", 1, true) or detail:find("name resolution", 1, true)
        or detail:find("no resolver", 1, true) then
        return "dns-resolution"
    elseif detail:find("network unreachable", 1, true) or detail:find("no route to host", 1, true) then
        return "network-unreachable"
    elseif detail:find("failed to connect", 1, true) or detail:find("connect() failed", 1, true) then
        return "connect-failed"
    elseif detail:find("closed", 1, true) then
        return "connection-closed"
    end
    return "transport-error"
end

local function safe_transport_detail(err)
    local detail = tostring(err or "unspecified")
    detail = detail:gsub("https?://[^%s]+", "<upstream>")
    detail = detail:gsub("[a-fA-F0-9][a-fA-F0-9][a-fA-F0-9][a-fA-F0-9]+", function(value)
        return #value >= 24 and "<id>" or value
    end)
    detail = detail:gsub("%c", " "):gsub("%s+", " ")
    detail = detail:sub(1, 120)
    return detail
end

local function log_unavailable(reason, target, status, transport, transport_detail)
    local message = "camera signaling 503 reason=" .. reason
    if status ~= nil then
        message = message .. " status=" .. tostring(status)
    end
    if target then
        message = message .. " target=" .. target
    end
    if transport then
        message = message .. " transport=" .. transport
    end
    if transport_detail then
        message = message .. " transport_detail=" .. transport_detail
    end
    ngx.log(ngx.ERR, message .. " route=" .. route .. " method=" .. method)
end

local query = ngx.var.args
if hls then
    if method ~= "GET" then return ngx.exit(405) end
    if not suffix:match("^hls/[a-z0-9%-]+/[a-z]+/[%w_%-]+%.[a-z0-9]+$") or #suffix > 180
        or (query and (#query > 128 or not query:match("^[%w_=&]+$"))) then
        return ngx.exit(400)
    end
elseif query or #suffix > 180 or not suffix:match("^[a-z0-9/%-]*$") then
    return ngx.exit(400)
end
if method ~= "GET" and (ngx.var.http_x_camera_request ~= "1"
    or (origin and origin ~= "https://" .. gateway_id and origin ~= "https://" .. (ngx.var.http_host or ""))) then
    return ngx.exit(403)
end

local key = os.getenv("OPS_INTERNAL_AUTH_TOKEN") or ""
if key == "" then
    log_unavailable("internal-key-missing")
    return ngx.exit(503)
end
local function authorize_reservation(ctx)
    local cache = ngx.shared.camera_reservations
    local cache_key = ctx.jwt_lab_id .. ":" .. ctx.jwt_reservation_key
    if cache:get(cache_key) == true then
        return 204
    end
    local ops_url = config:get("ops_api_url") or "http://ops-worker:8081"
    local internal_header = os.getenv("OPS_INTERNAL_AUTH_HEADER") or "X-Ops-Internal-Token"
    local ops = http.new()
    ops:set_timeouts(1000, 1000, 4000)
    local response, err = ops:request_uri(ops_url:gsub("/+$", "") .. "/api/camera-reservation", {
        method = "GET",
        query = { reservation = ctx.jwt_reservation_key, lab = ctx.jwt_lab_id },
        headers = { [internal_header] = key },
        keepalive_timeout = 10000,
        keepalive_pool = 8,
    })
    if response and response.status == 204 then
        cache:set(cache_key, true, 5)
        return 204
    end
    if response and response.status == 403 then
        return 403
    end
    local transport
    local transport_detail
    if not response then
        transport = classify_transport_error(err)
        transport_detail = safe_transport_detail(err)
    end
    log_unavailable("reservation-check", "ops-worker", response and response.status or "no-response",
        transport, transport_detail)
    return 503
end

local station_route = admin and suffix:sub(1, 9) == "stations/"
local headers = {}
local upstream_url
if station_route then
    local ops_url = config:get("ops_api_url") or "http://ops-worker:8081"
    local internal_header = os.getenv("OPS_INTERNAL_AUTH_HEADER") or "X-Ops-Internal-Token"
    headers[internal_header] = key
    upstream_url = ops_url:gsub("/+$", "") .. "/api/camera-station/" .. suffix:sub(10)
else
    headers["X-Camera-Key"] = key
    upstream_url = "http://camera-relay:8080" .. (admin and "/admin/" or "/viewer/") .. suffix
end
if not admin then
    access_handler.run(ngx)
    local ctx = ngx.ctx
    local connection = ctx.jwt_jti and ngx.shared.cache:get("camera_connection:" .. ctx.jwt_jti)
    if not ctx.jwt_authenticated or not ctx.jwt_reservation_key or not ctx.jwt_lab_id or not connection then
        return ngx.exit(403)
    end
    if suffix ~= "" and method ~= "DELETE" then
        local status = authorize_reservation(ctx)
        if status ~= 204 then
            return ngx.exit(status)
        end
    end
    local digest = sha256:new()
    digest:update(ctx.jwt_jti)
    headers["X-Camera-Session"] = hex.encode(digest:final())
    headers["X-Camera-Lab"] = ctx.jwt_lab_id
    headers["X-Camera-Connection"] = connection
    headers["X-Camera-Expires"] = tostring(ctx.jwt_exp)
end

ngx.req.read_body()
local body = ngx.req.get_body_data()
if body ~= nil then
    headers["Content-Type"] = ngx.var.content_type
elseif method == "POST" then
    -- lua-resty-http rejects POST requests whose body is nil. Peer lease
    -- renewals intentionally have no payload, so proxy them as an empty body.
    body = ""
end
local client = http.new()
client:set_timeouts(1000, 1000, 10000)
local response, err = client:request_uri(upstream_url, {
    method = method,
    headers = headers,
    body = body,
    query = query,
    keepalive_timeout = 10000,
    keepalive_pool = 8,
})
if not response then
    log_unavailable("upstream-no-response", station_route and "ops-worker" or "camera-relay", nil,
        classify_transport_error(err), safe_transport_detail(err))
    return ngx.exit(503)
end
if response.status >= 500 then
    log_unavailable("upstream-status", station_route and "ops-worker" or "camera-relay", response.status)
end

ngx.status = response.status
ngx.header["Content-Type"] = response.headers["Content-Type"]
if admin and suffix == "sources" then
    ngx.header["X-Camera-Gateway-ID"] = gateway_id
end
if response.status == 201 then
    ngx.header["Location"] = response.headers["Location"]
end
if response.status ~= 204 then
    ngx.print(response.body)
end
