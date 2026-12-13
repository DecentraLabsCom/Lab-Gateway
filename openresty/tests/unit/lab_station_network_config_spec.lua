local cjson = require "cjson.safe"
local runner = require "tests.helpers.runner"

local function resolve_config_path()
    local source = debug.getinfo(1, "S").source
    if source:sub(1, 1) == "@" then source = source:sub(2) end
    source = source:gsub("\\", "/")
    local dir = source:match("^(.*)/[^/]+$") or "."
    for _, path in ipairs({
        dir .. "/../../lua/lab_station_network_config.lua",
        "openresty/lua/lab_station_network_config.lua",
    }) do
        local file = io.open(path, "r")
        if file then file:close(); return path end
    end
    error("Cannot locate lab_station_network_config.lua")
end

local function run_document(config, method, peer)
    local previous_ngx, previous_getenv = _G.ngx, os.getenv
    local output = {}
    local ngx
    ngx = {
        ERR = "ERR",
        req = { get_method = function() return method or "GET" end },
        var = { remote_addr = peer or "10.192.38.20" },
        say = function(value) table.insert(output, value) end,
        exit = function(status) ngx.status = status; return status end,
        log = function() end,
        status = 200,
    }
    _G.ngx = ngx
    os.getenv = function(key) return config[key] end
    local ok, result = xpcall(function() return dofile(resolve_config_path()) end, debug.traceback)
    os.getenv = previous_getenv
    _G.ngx = previous_ngx
    if not ok then error(result, 0) end
    return ngx, output, result
end

local defaults = {
    STATION_NETWORK_CONFIG_MODE = "macvlan",
    STATION_NETWORK_CONFIG_SUBNET = "10.192.38.0/24",
    STATION_NETWORK_CONFIG_AUTHORITATIVE = "true",
    STATION_RDP_SOURCE_IPV4 = "10.192.38.241",
    STATION_WINRM_SOURCE_IPV4 = "10.192.38.242",
    STATION_CAMERA_SOURCE_IPV4 = "10.192.38.243",
}

runner.describe("Lab Gateway Station network document", function()
    runner.it("publishes authoritative service sources only to a private Station peer", function()
        local ngx, output = run_document(defaults)
        local document = cjson.decode(output[1])

        runner.assert.equals(200, ngx.status)
        runner.assert.equals(true, document.available)
        runner.assert.equals(true, document.sourceAddressesAuthoritative)
        runner.assert.equals("10.192.38.241", document.guacdSourceIp)
        runner.assert.equals("10.192.38.242", document.opsWorkerSourceIp)
        runner.assert.equals("10.192.38.243", document.cameraGatewaySourceIp)
        runner.assert.equals("10.192.38.20", document.observedStationIp)
        runner.assert.equals("10.192.38.241/32", document.windows.rdpFirewallSources[1])
        runner.assert.equals("10.192.38.242/32", document.windows.winrmFirewallSources[1])
    end)

    runner.it("rejects non-GET requests and peers outside the configured private subnet", function()
        local ngx, output, result = run_document(defaults, "POST")
        runner.assert.equals(404, result)
        runner.assert.equals(0, #output)

        ngx, output, result = run_document(defaults, "GET", "10.192.39.20")
        runner.assert.equals(404, result)
        runner.assert.equals(0, #output)

        local mixed_private_and_public = {}
        for key, value in pairs(defaults) do mixed_private_and_public[key] = value end
        mixed_private_and_public.STATION_NETWORK_CONFIG_SUBNET = "10.0.0.0/7"
        ngx, output, result = run_document(mixed_private_and_public, "GET", "10.0.0.5")
        runner.assert.equals(404, result)
        runner.assert.equals(0, #output)
    end)

    runner.it("withholds firewall and camera addresses when Gateway sources are non-authoritative", function()
        local config = {}
        for key, value in pairs(defaults) do config[key] = value end
        config.STATION_NETWORK_CONFIG_AUTHORITATIVE = "false"
        local _ngx, output = run_document(config)
        local document = cjson.decode(output[1])

        runner.assert.equals(false, document.available)
        runner.assert.equals(false, document.sourceAddressesAuthoritative)
        runner.assert.equals(0, #document.windows.rdpFirewallSources)
        runner.assert.equals(cjson.null, document.cameraGatewaySourceIp)
        runner.assert.equals(cjson.null, document.observedStationIp)
    end)

    runner.it("keeps valid RDP and WinRM sources when the optional camera source is invalid", function()
        local config = {}
        for key, value in pairs(defaults) do config[key] = value end
        config.STATION_CAMERA_SOURCE_IPV4 = "10.192.39.3"
        local _ngx, output = run_document(config)
        local document = cjson.decode(output[1])

        runner.assert.equals(true, document.available)
        runner.assert.equals(cjson.null, document.cameraGatewaySourceIp)
        runner.assert.equals("10.192.38.241", document.guacdSourceIp)
    end)
end)

return runner
