local cjson = require "cjson.safe"

local function ipv4_number(value)
    if type(value) ~= "string" then
        return nil
    end
    local a, b, c, d = value:match("^(%d+)%.(%d+)%.(%d+)%.(%d+)$")
    if not a then
        return nil
    end
    a, b, c, d = tonumber(a), tonumber(b), tonumber(c), tonumber(d)
    if not a or not b or not c or not d
        or a > 255 or b > 255 or c > 255 or d > 255 then
        return nil
    end
    return ((a * 256 + b) * 256 + c) * 256 + d
end

local function in_subnet(address, cidr, require_host)
    local address_number = ipv4_number(address)
    local network_text, prefix_text = (cidr or ""):match("^([^/]+)/(%d+)$")
    local network_number = ipv4_number(network_text)
    local prefix = tonumber(prefix_text)
    if not address_number or not network_number or not prefix or prefix < 0 or prefix > 32 then
        return false
    end
    local block_size = 2 ^ (32 - prefix)
    local network_start = math.floor(network_number / block_size) * block_size
    local address_start = math.floor(address_number / block_size) * block_size
    if address_start ~= network_start then
        return false
    end
    if require_host and block_size > 1 then
        local broadcast = network_start + block_size - 1
        if address_number == network_start or address_number == broadcast then
            return false
        end
    end
    return true
end

local function private_subnet(cidr)
    local network_text, prefix_text = (cidr or ""):match("^([^/]+)/(%d+)$")
    local network_number = ipv4_number(network_text)
    local prefix = tonumber(prefix_text)
    if not network_number or not prefix or prefix < 1 or prefix > 32 then
        return false
    end
    local block_size = 2 ^ (32 - prefix)
    local network_start = math.floor(network_number / block_size) * block_size
    local network_end = network_start + block_size - 1
    local ranges = {
        {167772160, 184549375},   -- 10.0.0.0/8
        {2886729728, 2887778303}, -- 172.16.0.0/12
        {3232235520, 3232301055}, -- 192.168.0.0/16
    }
    for _, range in ipairs(ranges) do
        if network_start >= range[1] and network_end <= range[2] then
            return true
        end
    end
    return false
end

local subnet = os.getenv("STATION_NETWORK_CONFIG_SUBNET") or ""
if ngx.req.get_method() ~= "GET" or not private_subnet(subnet)
    or not in_subnet(ngx.var.remote_addr, subnet, true) then
    return ngx.exit(404)
end

local enabled = os.getenv("STATION_NETWORK_CONFIG_MODE") == "macvlan"
local authoritative = (os.getenv("STATION_NETWORK_CONFIG_AUTHORITATIVE") or ""):lower() == "true"
local rdp_source = os.getenv("STATION_RDP_SOURCE_IPV4") or ""
local winrm_source = os.getenv("STATION_WINRM_SOURCE_IPV4") or ""
local camera_source = os.getenv("STATION_CAMERA_SOURCE_IPV4") or ""

local sources_valid = enabled and authoritative
    and in_subnet(rdp_source, subnet, true)
    and in_subnet(winrm_source, subnet, true)
    and rdp_source ~= winrm_source

local document = {
    schemaVersion = 1,
    networkMode = enabled and "macvlan" or "unknown",
    available = sources_valid,
    sourceAddressesAuthoritative = sources_valid,
    windows = {
        rdpFirewallSources = {},
        winrmFirewallSources = {},
    },
    cameraGatewaySourceIp = cjson.null,
    observedStationIp = cjson.null,
    guacdSourceIp = cjson.null,
    opsWorkerSourceIp = cjson.null,
}

if sources_valid then
    document.windows.rdpFirewallSources = {rdp_source .. "/32"}
    document.windows.winrmFirewallSources = {winrm_source .. "/32"}
    if in_subnet(camera_source, subnet, true) and camera_source ~= rdp_source and camera_source ~= winrm_source then
        document.cameraGatewaySourceIp = camera_source
    end
    document.observedStationIp = ngx.var.remote_addr
    document.guacdSourceIp = rdp_source
    document.opsWorkerSourceIp = winrm_source
end

local encoded, err = cjson.encode(document)
if not encoded then
    ngx.log(ngx.ERR, "could not encode Station network configuration: ", err or "unknown error")
    return ngx.exit(500)
end
ngx.say(encoded)
