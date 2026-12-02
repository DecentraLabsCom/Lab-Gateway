local cjson = require "cjson.safe"
local http = require "resty.http"
local jwt = require "resty.jwt"
local fmu_access_store = require "modules.fmu_access_store"
local access_session_mapping = require "modules.access_session_mapping"

local function fail(status, message)
    ngx.status = status
    ngx.header["Content-Type"] = "text/plain"
    ngx.header["Referrer-Policy"] = "no-referrer"
    ngx.say(message)
    return ngx.exit(status)
end

if ngx.req.get_method() ~= "POST" then
    return fail(405, "Method not allowed")
end

ngx.req.read_body()
---@diagnostic disable-next-line: redundant-parameter
local args, err = ngx.req.get_post_args(4)
if not args or err then
    return fail(400, "Invalid request")
end
local access_code = args.access_code
if type(access_code) ~= "string" or access_code == "" or #access_code > 256 then
    return fail(400, "Missing access code")
end

local configured_redeem_url = os.getenv("AUTH_ACCESS_CODE_REDEEM_URL")
local redeem_url = configured_redeem_url and configured_redeem_url ~= "" and configured_redeem_url or nil
if not redeem_url then
    local config = ngx.shared.config
    local issuer = (config and config:get("issuer")) or ""
    local port = (config and config:get("https_port")) or "443"
    local local_issuer = "https://" .. ((config and config:get("server_name")) or "localhost")
    if port ~= "443" then local_issuer = local_issuer .. ":" .. port end
    local_issuer = local_issuer .. "/auth"
    if issuer ~= "" and issuer:gsub("/+$", "") ~= local_issuer:gsub("/+$", "") then
        redeem_url = issuer:gsub("/+$", "") .. "/access-code/redeem"
    else
        redeem_url = "http://blockchain-services:8080/auth/access-code/redeem"
    end
end
local redeem_base = redeem_url:gsub("/+$", "")
local commit_url = redeem_base .. "/commit"
local release_url = redeem_base .. "/release"
local httpc = http.new()
httpc:set_timeout(5000)
local redeemer_token = os.getenv("AUTH_ACCESS_CODE_REDEEMER_TOKEN")
if not redeemer_token or redeemer_token == "" or string.upper(redeemer_token) == "CHANGE_ME" then
    return fail(503, "Access-code redemption is not configured")
end
local gateway_id = tostring(
    ngx.shared.config:get("gateway_id") or ngx.shared.config:get("server_name") or ""
)
local response, request_err = httpc:request_uri(redeem_url, {
    method = "POST",
    body = cjson.encode({ accessCode = access_code }),
    headers = {
        ["Content-Type"] = "application/json",
        ["X-Access-Code-Redeemer-Token"] = redeemer_token,
        ["X-Gateway-ID"] = gateway_id,
    },
    ssl_verify = true,
})
if not response then
    ngx.log(ngx.ERR, "Access-code redemption unavailable: ", tostring(request_err))
    return fail(502, "Access service unavailable")
end
if response.status ~= 200 then
    return fail(response.status == 401 and 401 or 502, "Invalid or expired access code")
end

local payload = cjson.decode(response.body or "")
local token = payload and payload.token
local lab_url = payload and payload.labURL
local redemption_handle = payload and payload.redemptionHandle
if type(token) ~= "string" or token == "" or type(lab_url) ~= "string" or lab_url == ""
    or type(redemption_handle) ~= "string" or redemption_handle == "" then
    return fail(502, "Invalid access service response")
end

local committed = false
local function release_prepared()
    if committed then
        return true
    end
    local release_client = http.new()
    release_client:set_timeout(5000)
    local release_response, release_err = release_client:request_uri(release_url, {
        method = "POST",
        body = cjson.encode({ accessCode = access_code, redemptionHandle = redemption_handle }),
        headers = {
            ["Content-Type"] = "application/json",
            ["X-Access-Code-Redeemer-Token"] = redeemer_token,
            ["X-Gateway-ID"] = gateway_id,
        },
        ssl_verify = true,
    })
    if not release_response or release_response.status < 200 or release_response.status >= 300 then
        ngx.log(ngx.WARN, "Unable to release prepared access code: ", tostring(release_err or release_response and release_response.status))
        return false
    end
    return true
end

local function local_fail(status, message)
    release_prepared()
    return fail(status, message)
end

local function commit_prepared()
    local commit_client = http.new()
    commit_client:set_timeout(5000)
    local commit_response, commit_err = commit_client:request_uri(commit_url, {
        method = "POST",
        body = cjson.encode({ accessCode = access_code, redemptionHandle = redemption_handle }),
        headers = {
            ["Content-Type"] = "application/json",
            ["X-Access-Code-Redeemer-Token"] = redeemer_token,
            ["X-Gateway-ID"] = gateway_id,
        },
        ssl_verify = true,
    })
    if not commit_response or commit_response.status < 200 or commit_response.status >= 300 then
        ngx.log(ngx.ERR, "Access-code commit unavailable: ", tostring(commit_err or commit_response and commit_response.status))
        return false
    end
    committed = true
    return true
end

local cache = ngx.shared.cache
local public_key = cache:get("public_key")
if not public_key then
    return local_fail(503, "Authentication key unavailable")
end
local parsed = jwt:load_jwt(token)
if not parsed.valid then
    return local_fail(401, "Invalid access credential")
end
-- Key rotation keeps the previous public key available for the maximum JWT
-- lifetime.  Verify against the active key first, then the overlap key so a
-- token issued immediately before rotation remains redeemable.
local verified
for _, candidate in ipairs({ public_key, cache:get("public_key_previous") }) do
    if candidate then
        local result = jwt:verify_jwt_obj(candidate, parsed)
        if result and result.verified then
            verified = result
            break
        end
    end
end
if not verified then
    return local_fail(401, "Invalid access credential")
end
local claims = verified.payload or {}
local jti = claims.jti
local username = claims.sub
local exp = tonumber(claims.exp)
if type(jti) ~= "string" or jti == "" or type(username) ~= "string" or username == ""
    or not exp or exp <= ngx.time() then
    return local_fail(401, "Expired access credential")
end
if type(jti) ~= "string" or #jti < 16 or #jti > 512 or not jti:match("^[A-Za-z0-9_-]+$") then
    return local_fail(401, "Invalid access credential")
end
local config = ngx.shared.config
local expected_issuer = config:get("issuer")
if not claims.iss or claims.iss:gsub("/+$", "") ~= tostring(expected_issuer):gsub("/+$", "") then
    return local_fail(401, "Invalid access credential issuer")
end
local nbf = tonumber(claims.nbf)
if nbf and ngx.time() < nbf then
    return local_fail(401, "Access credential not yet valid")
end
local port = config:get("https_port") or "443"
local port_suffix = port == "443" and "" or (":" .. port)
local gateway_origin = "https://" .. (config:get("server_name") or "localhost") .. port_suffix
local resource_type = tostring(claims.resourceType or "")
local expected_audience = resource_type == "fmu" and lab_url or (gateway_origin .. "/guacamole")
local function normalize_url(value)
    return value and tostring(value):gsub("/+$", "") or value
end
if normalize_url(claims.aud) ~= normalize_url(expected_audience) then
    return local_fail(401, "Invalid access credential audience")
end

-- Only redirect within this gateway; validate this before setting any session cookie.
local scheme, host, path = lab_url:match("^(https?)://([^/]+)(/[^?#]*)")
local current_host = ngx.var.http_host or ngx.var.host
if not scheme or not host or (host ~= ngx.var.host and host ~= current_host) then
    return local_fail(400, "Invalid lab redirect")
end
if resource_type == "fmu" and not path:match("^/fmu[/]?") then
    return local_fail(400, "Invalid FMU destination")
elseif resource_type ~= "fmu" and resource_type ~= "lab" then
    return local_fail(400, "Unsupported access resource")
end
if resource_type == "lab"
    and (type(claims.reservationKey) ~= "string" or claims.reservationKey == ""
        or claims.labId == nil or tostring(claims.labId) == "") then
    return local_fail(401, "Invalid access credential reservation")
end

-- A physical reservation carries its Guacamole selector in the signed JWT.
-- Preserve the existing clean URL hand-off while opening that exact connection
-- directly in Guacamole instead of landing on the connection list.
local redirect_path = path
local camera_connection_id
if resource_type == "lab" and type(claims.accessKey) == "string" then
    local connection_id = claims.accessKey:match("^guac:id:([1-9]%d*)$")
    local numeric_connection_id = connection_id and tonumber(connection_id)
    if connection_id and #connection_id <= 10 and numeric_connection_id
        and numeric_connection_id <= 2147483647 then
        local base_path = (path or ""):gsub("/+$", "")
        if base_path == "" then
            base_path = "/guacamole"
        end
        if base_path == "/guacamole" then
            camera_connection_id = connection_id
            local client_identifier = ngx.encode_base64(connection_id .. "\0c\0mysql")
                :gsub("%+", "-")
                :gsub("/", "_")
                :gsub("=", "")
            redirect_path = base_path .. "/#/client/" .. client_identifier
        end
    end
end

-- Keep the signed expiry visible to the Guacamole page so the browser can
-- return to Marketplace as soon as the reservation ends. This is a timestamp,
-- not an access credential; the JWT remains server-side.
if resource_type == "lab" then
    local fragment_start = redirect_path:find("#", 1, true)
    local redirect_base = fragment_start and redirect_path:sub(1, fragment_start - 1) or redirect_path
    if redirect_base == "/guacamole" or redirect_base == "/guacamole/" then
        local fragment = fragment_start and redirect_path:sub(fragment_start) or ""
        redirect_base = "/guacamole/"
        redirect_path = redirect_base .. "?dlabs_session_exp=" .. tostring(exp) .. fragment
    end
end

local username_lower = string.lower(username)
local remaining_lifetime = math.max(1, exp - ngx.time())
local token_security_retention = tonumber(config:get("guac_token_security_retention_seconds")) or 1200
local enforcement_lifetime = remaining_lifetime + math.max(1, token_security_retention)
if resource_type == "fmu" then
    local persisted, persistence_err = fmu_access_store.default:save(jti, token, exp, ngx.time())
    if not persisted then
        ngx.log(ngx.ERR, "FMU access state persistence failed: ", tostring(persistence_err))
        return local_fail(503, "FMU access session unavailable")
    end
    if not commit_prepared() then
        fmu_access_store.default:remove(jti)
        cache:delete("fmu_access_token:" .. jti)
        cache:delete("fmu_access_exp:" .. jti)
        return local_fail(503, "FMU access session unavailable")
    end
    local cached_token, cache_token_err = cache:set("fmu_access_token:" .. jti, token, remaining_lifetime)
    local cached_exp, cache_exp_err = cache:set("fmu_access_exp:" .. jti, exp, remaining_lifetime)
    if not cached_token or not cached_exp then
        ngx.log(ngx.WARN, "FMU access cache warm-up failed; durable state remains authoritative: ",
            tostring(cache_token_err or cache_exp_err))
    end
    ngx.header["Set-Cookie"] = "FMU_SESSION=" .. jti
        .. "; Max-Age=" .. remaining_lifetime
        .. "; Path=/fmu; Secure; HttpOnly; SameSite=Lax"
    ngx.header["Referrer-Policy"] = "no-referrer"
    ngx.status = 204
    return ngx.exit(204)
end
local mapping_entries = {
    { key = "username:" .. jti, value = username_lower, ttl = remaining_lifetime },
    { key = "exp:" .. username_lower, value = exp, ttl = remaining_lifetime },
    { key = "guac_enforcement_exp:" .. username_lower, value = exp, ttl = enforcement_lifetime },
    { key = "reservation:" .. jti, value = claims.reservationKey, ttl = remaining_lifetime },
    { key = "lab:" .. jti, value = tostring(claims.labId), ttl = remaining_lifetime }
}
if camera_connection_id then
    mapping_entries[#mapping_entries + 1] = {
        key = "camera_connection:" .. jti,
        value = camera_connection_id,
        ttl = remaining_lifetime,
    }
end
local mapping_state, mapping_error = access_session_mapping.persist(ngx, cache, mapping_entries)
if not mapping_state then
    ngx.log(ngx.ERR, "Guacamole access mapping failed: " .. tostring(mapping_error))
    return local_fail(503, "Access session unavailable")
end
if not commit_prepared() then
    access_session_mapping.rollback(ngx, cache, mapping_state)
    return local_fail(503, "Access session unavailable")
end

ngx.header["Set-Cookie"] = "JTI=" .. jti .. "; Max-Age=" .. remaining_lifetime .. "; Path=/guacamole; Secure; HttpOnly; SameSite=Lax"
ngx.header["Referrer-Policy"] = "no-referrer"

ngx.status = 303
ngx.header["Location"] = redirect_path and redirect_path ~= "" and redirect_path or "/guacamole/"
return ngx.exit(303)
