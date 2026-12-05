local runner = require "tests.helpers.runner"
local ngx_factory = require "tests.helpers.ngx_stub"

local function signal(options)
    local calls = {}
    local ngx = ngx_factory.new({ method = options.method or "GET" })
    ngx.var.uri = options.uri or "/guacamole/cameras/feeds/workbench/low"
    ngx.var.http_host = "gateway.example"
    ngx.var.http_origin = options.origin
    ngx.var.http_x_camera_request = options.header
    ngx.var.args = options.args
    ngx.var.content_type = options.content_type or "application/sdp"
    ngx.shared.cache:set("camera_connection:reserved", "5")
    ngx.shared.config:set("gateway_id", options.gateway_id or "gateway.example")
    ngx.shared.camera_reservations = ngx_factory.new_shared_dict()
    if options.cached then ngx.shared.camera_reservations:set("12:booking", true) end
    if options.ops_api_url then ngx.shared.config:set("ops_api_url", options.ops_api_url) end
    ngx.req.get_body_data = function() return options.body end

    local modules = {
        ["modules.access_handler"] = {
            run = function()
                if options.reserved then
                    ngx.ctx.jwt_authenticated = true
                    ngx.ctx.jwt_jti = "reserved"
                    ngx.ctx.jwt_lab_id = "12"
                    ngx.ctx.jwt_reservation_key = "booking"
                    ngx.ctx.jwt_exp = 2000
                end
                if options.missing_binding then ngx.ctx[options.missing_binding] = nil end
            end,
        },
        ["resty.http"] = {
            new = function()
                return {
                    set_timeouts = function() end,
                    request_uri = function(_, url, args)
                        calls[#calls + 1] = { url = url, args = args }
                        if url:find("/api/camera-reservation", 1, true) then
                            if options.booking_unavailable then return nil, options.booking_error end
                            return { status = options.booking_status or 204 }
                        end
                        if options.relay_unavailable then return nil, options.relay_error end
                        return options.relay_response or {
                            status = 200, body = "{}", headers = { ["Content-Type"] = "application/json" }
                        }
                    end,
                }
            end,
        },
        ["resty.sha256"] = {
            new = function()
                return { update = function() end, final = function() return string.rep("\0", 32) end }
            end,
        },
    }
    local chunk = assert(loadfile("openresty/lua/camera_relay.lua"))
    setfenv(chunk, setmetatable({
        ngx = ngx,
        os = { getenv = function(name)
            if name == "OPS_INTERNAL_AUTH_TOKEN" then return options.key_missing and "" or "internal" end
            if name == "OPS_INTERNAL_AUTH_HEADER" then return options.internal_header end
            return nil
        end },
        require = function(name) return modules[name] or require(name) end,
    }, { __index = _G }))
    chunk()
    return ngx, calls, ngx.shared.camera_reservations, ngx._print_output
end

runner.describe("Camera relay signaling", function()
    runner.it("does not reach media without a reservation binding", function()
        local ngx, calls = signal({})
        runner.assert.equals(403, ngx._exit_code)
        runner.assert.equals(0, #calls)
    end)

    runner.it("checks the projection and uses only trusted reservation headers", function()
        local ngx, calls = signal({ reserved = true })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals("booking", calls[1].args.query.reservation)
        runner.assert.equals("12", calls[1].args.query.lab)
        runner.assert.equals("http://camera-relay:8080/viewer/feeds/workbench/low", calls[2].url)
        runner.assert.equals("5", calls[2].args.headers["X-Camera-Connection"])
        runner.assert.equals("2000", calls[2].args.headers["X-Camera-Expires"])
        runner.assert.equals(nil, calls[2].args.headers.Cookie)
    end)

    runner.it("blocks a renewal after cancellation", function()
        local ngx, calls = signal({
            reserved = true, booking_status = 403, method = "POST",
            uri = "/guacamole/cameras/peers/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            origin = "https://gateway.example", header = "1",
        })
        runner.assert.equals(403, ngx._exit_code)
        runner.assert.equals(1, #calls)
    end)

    runner.it("rejects a cross-origin camera mutation", function()
        local ngx, calls = signal({
            method = "PUT", uri = "/ops/cameras/labs/12/5/workbench",
            origin = "https://external.example", header = "1",
        })
        runner.assert.equals(403, ngx._exit_code)
        runner.assert.equals(0, #calls)
    end)

    runner.it("uses a positive reservation cache without calling Ops Worker", function()
        local ngx, calls = signal({ reserved = true, cached = true })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals(1, #calls)
        runner.assert.equals("http://camera-relay:8080/viewer/feeds/workbench/low", calls[1].url)
    end)

    runner.it("caches positive reservation checks and honors configured Ops headers", function()
        local _, calls, cache = signal({
            reserved = true,
            ops_api_url = "http://private-ops:8081/",
            internal_header = "X-Site-Internal",
        })
        runner.assert.equals("http://private-ops:8081/api/camera-reservation", calls[1].url)
        runner.assert.equals("internal", calls[1].args.headers["X-Site-Internal"])
        runner.assert.equals(true, cache:get("12:booking"))
        runner.assert.equals(5, cache._ttls["12:booking"])
    end)

    runner.it("returns service unavailable when Ops reservation lookup is unavailable", function()
        local ngx, calls = signal({ reserved = true, booking_status = 500, method = "POST", header = "1",
            uri = "/guacamole/cameras/peers/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" })
        runner.assert.equals(503, ngx._exit_code)
        runner.assert.equals(1, #calls)
        runner.assert.equals(true, ngx._logs[1].message:find(
            "camera signaling 503 reason=reservation-check status=500 target=ops-worker route=peer-lease method=POST", 1, true) ~= nil)
        runner.assert.equals(false, ngx._logs[1].message:find("aaaaaaaa", 1, true) ~= nil)
    end)

    runner.it("returns service unavailable when the Ops Worker request has no response", function()
        local ngx = signal({ reserved = true, booking_unavailable = true, method = "POST", header = "1",
            uri = "/guacamole/cameras/peers/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" })
        runner.assert.equals(503, ngx._exit_code)
        runner.assert.equals(true, ngx._logs[1].message:find(
            "camera signaling 503 reason=reservation-check status=no-response target=ops-worker transport=unknown transport_detail=unspecified route=peer-lease method=POST", 1, true) ~= nil)
    end)

    runner.it("requires the internal service key before proxying", function()
        local ngx, calls = signal({ key_missing = true, uri = "/ops/cameras/sources" })
        runner.assert.equals(503, ngx._exit_code)
        runner.assert.equals(0, #calls)
        runner.assert.equals(true, ngx._logs[1].message:find(
            "camera signaling 503 reason=internal-key-missing route=admin method=GET", 1, true) ~= nil)
    end)

    runner.it("returns service unavailable when the camera relay has no response", function()
        local ngx, calls = signal({ reserved = true, cached = true, relay_unavailable = true, method = "POST", header = "1",
            uri = "/guacamole/cameras/peers/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" })
        runner.assert.equals(503, ngx._exit_code)
        runner.assert.equals(1, #calls)
        runner.assert.equals(true, ngx._logs[1].message:find(
            "camera signaling 503 reason=upstream-no-response target=camera-relay transport=unknown transport_detail=unspecified route=peer-lease method=POST", 1, true) ~= nil)
    end)

    runner.it("classifies transport failures without logging raw client error details", function()
        for _, case in ipairs({
            { error = "connection refused for http://camera-relay:8080/private-path",
                category = "connection-refused", detail = "connection refused for <upstream>" },
            { error = "read timed out for upstream socket", category = "timeout",
                detail = "read timed out for upstream socket" },
            { error = "host not found: camera-relay", category = "dns-resolution",
                detail = "host not found: camera-relay" },
            { error = "connection reset by peer while requesting http://camera-relay:8080/viewer/peers/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa?token=private",
                category = "connection-reset", detail = "connection reset by peer while requesting <upstream>" },
            { error = "unexpected socket failure", category = "transport-error", detail = "unexpected socket failure" },
        }) do
            local ngx = signal({ reserved = true, cached = true, relay_unavailable = true,
                relay_error = case.error, method = "POST", header = "1",
                uri = "/guacamole/cameras/peers/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa" })
            runner.assert.equals(503, ngx._exit_code)
            runner.assert.equals(true, ngx._logs[1].message:find(
                "camera signaling 503 reason=upstream-no-response target=camera-relay transport=" .. case.category,
                1, true) ~= nil)
            runner.assert.equals(true, ngx._logs[1].message:find("transport_detail=" .. case.detail, 1, true) ~= nil)
            runner.assert.equals(false, ngx._logs[1].message:find("aaaaaaaa", 1, true) ~= nil)
            runner.assert.equals(false, ngx._logs[1].message:find("private", 1, true) ~= nil)
            runner.assert.equals(false, ngx._logs[1].message:find("http://", 1, true) ~= nil)
        end
    end)

    runner.it("logs an upstream service error without exposing the response body", function()
        local ngx = signal({ reserved = true, cached = true, method = "POST", header = "1",
            uri = "/guacamole/cameras/peers/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            relay_response = { status = 503, body = "sensitive-upstream-detail", headers = {} } })
        runner.assert.equals(503, ngx.status)
        runner.assert.equals(true, ngx._logs[1].message:find(
            "camera signaling 503 reason=upstream-status status=503 target=camera-relay route=peer-lease method=POST", 1, true) ~= nil)
        runner.assert.equals(false, ngx._logs[1].message:find("sensitive-upstream-detail", 1, true) ~= nil)
    end)

    runner.it("rejects malformed camera signaling paths before network access", function()
        for _, options in ipairs({
            { args = "reservation=forged" },
            { uri = "/guacamole/cameras/feeds/name!" },
            { uri = "/guacamole/cameras/" .. string.rep("a", 181) },
        }) do
            local ngx, calls = signal(options)
            runner.assert.equals(400, ngx._exit_code)
            runner.assert.equals(0, #calls)
        end
    end)

    runner.it("requires the camera mutation marker and accepts a trusted same-origin PUT", function()
        local blocked, blocked_calls = signal({ method = "PUT", uri = "/ops/cameras/labs/12/5/workbench" })
        runner.assert.equals(403, blocked._exit_code)
        runner.assert.equals(0, #blocked_calls)

        local ngx, calls = signal({
            method = "PUT", uri = "/ops/cameras/labs/12/5/workbench", origin = "https://gateway.example",
            header = "1", content_type = "application/json", body = '{"label":"Workbench"}',
            relay_response = { status = 204, body = "", headers = {} },
        })
        runner.assert.equals(204, ngx.status)
        runner.assert.equals("application/json", calls[1].args.headers["Content-Type"])
        runner.assert.equals('{"label":"Workbench"}', calls[1].args.body)

        local host_origin, host_calls = signal({
            method = "PUT", uri = "/ops/cameras/labs/12/5/workbench", origin = "https://gateway.example",
            gateway_id = "camera.gateway.example", header = "1", relay_response = { status = 204, body = "", headers = {} },
        })
        runner.assert.equals(204, host_origin.status)
        runner.assert.equals(1, #host_calls)

        local no_origin, no_origin_calls = signal({
            method = "PUT", uri = "/ops/cameras/labs/12/5/workbench", header = "1",
            relay_response = { status = 204, body = "", headers = {} },
        })
        runner.assert.equals(204, no_origin.status)
        runner.assert.equals(1, #no_origin_calls)
    end)

    runner.it("adds gateway identity to admin source responses", function()
        local ngx, calls, _, printed = signal({
            uri = "/ops/cameras/sources",
            relay_response = { status = 200, body = "[]", headers = { ["Content-Type"] = "application/json" } },
        })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals("gateway.example", ngx.header["X-Camera-Gateway-ID"])
        runner.assert.equals("no-store", ngx.header["Cache-Control"])
        runner.assert.equals("nosniff", ngx.header["X-Content-Type-Options"])
        runner.assert.equals("http://camera-relay:8080/admin/sources", calls[1].url)
        runner.assert.equals("[]", printed[1])
    end)

    runner.it("proxies the selected Gateway source details without caching RTSP credentials", function()
        local body = [[{"camera":"pump-room","profiles":{"low":"rtsp://operator:secret@192.168.20.44/live"}}]]
        local ngx, calls, _, printed = signal({
            uri = "/ops/cameras/sources/pump-room",
            relay_response = { status = 200, body = body, headers = { ["Content-Type"] = "application/json" } },
        })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals("no-store", ngx.header["Cache-Control"])
        runner.assert.equals("http://camera-relay:8080/admin/sources/pump-room", calls[1].url)
        runner.assert.equals("internal", calls[1].args.headers["X-Camera-Key"])
        runner.assert.equals(body, printed[1])
    end)

    runner.it("sends direct network camera registration only to the private relay", function()
        local ngx, calls, _, printed = signal({
            uri = "/ops/cameras/network",
            method = "POST",
            origin = "https://gateway.example",
            header = "1",
            content_type = "application/json",
            body = '{"camera":"pump-room"}',
            relay_response = { status = 201, body = '{"camera":{"id":"pump-room"}}', headers = {
                ["Content-Type"] = "application/json",
            } },
        })
        runner.assert.equals(201, ngx.status)
        runner.assert.equals("http://camera-relay:8080/admin/network", calls[1].url)
        runner.assert.equals("internal", calls[1].args.headers["X-Camera-Key"])
        runner.assert.equals(nil, calls[1].args.headers["X-Site-Internal"])
        runner.assert.equals('{"camera":{"id":"pump-room"}}', printed[1])
    end)

    runner.it("sends profile-only Gateway source edits through the protected relay", function()
        local ngx, calls, _, printed = signal({
            uri = "/ops/cameras/network/pump-room",
            method = "PATCH",
            origin = "https://gateway.example",
            header = "1",
            content_type = "application/json",
            body = '{"profiles":{"high":"rtsps://operator:secret@192.168.20.45:322/live/main"}}',
            relay_response = { status = 200, body = '{"camera":{"id":"pump-room","profiles":["low","high"]}}', headers = {
                ["Content-Type"] = "application/json",
            } },
        })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals("http://camera-relay:8080/admin/network/pump-room", calls[1].url)
        runner.assert.equals("internal", calls[1].args.headers["X-Camera-Key"])
        runner.assert.equals('{"profiles":{"high":"rtsps://operator:secret@192.168.20.45:322/live/main"}}', calls[1].args.body)
        runner.assert.equals('{"camera":{"id":"pump-room","profiles":["low","high"]}}', printed[1])
    end)

    runner.it("deletes a Gateway camera source through the private relay", function()
        local ngx, calls, _, printed = signal({
            uri = "/ops/cameras/sources/pump-room",
            method = "DELETE",
            origin = "https://gateway.example",
            header = "1",
            relay_response = { status = 200, body = '{"camera":"pump-room"}', headers = {
                ["Content-Type"] = "application/json",
            } },
        })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals("http://camera-relay:8080/admin/sources/pump-room", calls[1].url)
        runner.assert.equals("internal", calls[1].args.headers["X-Camera-Key"])
        runner.assert.equals('{"camera":"pump-room"}', printed[1])
    end)

    runner.it("proxies Station camera inventory to the authenticated Ops Worker", function()
        local ngx, calls = signal({
            uri = "/ops/cameras/stations/labs/12/5/sources",
            ops_api_url = "http://private-ops:8081/",
            internal_header = "X-Site-Internal",
        })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals("http://private-ops:8081/api/camera-station/labs/12/5/sources", calls[1].url)
        runner.assert.equals("internal", calls[1].args.headers["X-Site-Internal"])
        runner.assert.equals(nil, calls[1].args.headers["X-Camera-Key"])
    end)

    runner.it("proxies a same-origin Station camera import without exposing its service token", function()
        local ngx, calls, _, printed = signal({
            uri = "/ops/cameras/stations/labs/12/5/cameras/workbench/import",
            method = "POST",
            origin = "https://gateway.example",
            header = "1",
            content_type = "application/json",
            body = '{"label":"Workbench"}',
            ops_api_url = "http://private-ops:8081",
            internal_header = "X-Site-Internal",
            relay_response = { status = 201, body = '{"camera":{"id":"workbench"}}', headers = {
                ["Content-Type"] = "application/json",
            } },
        })
        runner.assert.equals(201, ngx.status)
        runner.assert.equals("http://private-ops:8081/api/camera-station/labs/12/5/cameras/workbench/import", calls[1].url)
        runner.assert.equals("internal", calls[1].args.headers["X-Site-Internal"])
        runner.assert.equals(nil, calls[1].args.headers["X-Camera-Key"])
        runner.assert.equals('{"label":"Workbench"}', calls[1].args.body)
        runner.assert.equals('{"camera":{"id":"workbench"}}', printed[1])
    end)

    runner.it("forwards WebRTC offers and only exposes a peer location for created sessions", function()
        local ngx, calls, _, printed = signal({
            reserved = true,
            cached = true,
            method = "POST",
            header = "1",
            body = "v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n",
            relay_response = { status = 201, body = "answer", headers = {
                ["Content-Type"] = "application/sdp", Location = "/viewer/peers/peer-id",
            } },
        })
        runner.assert.equals(201, ngx.status)
        runner.assert.equals("application/sdp", ngx.header["Content-Type"])
        runner.assert.equals("/viewer/peers/peer-id", ngx.header.Location)
        runner.assert.equals("answer", printed[1])
        runner.assert.equals("application/sdp", calls[1].args.headers["Content-Type"])
        runner.assert.equals(string.rep("0", 64), calls[1].args.headers["X-Camera-Session"])
        runner.assert.equals("12", calls[1].args.headers["X-Camera-Lab"])
        runner.assert.equals("5", calls[1].args.headers["X-Camera-Connection"])
    end)

    runner.it("forwards bodyless peer renewals with an explicit empty POST body", function()
        local ngx, calls = signal({
            reserved = true,
            cached = true,
            method = "POST",
            header = "1",
            uri = "/guacamole/cameras/peers/peer-id",
            relay_response = { status = 200, body = '{"maxProfile":"high"}', headers = {
                ["Content-Type"] = "application/json",
            } },
        })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals(1, #calls)
        runner.assert.equals("POST", calls[1].args.method)
        runner.assert.equals("", calls[1].args.body)
        runner.assert.equals(nil, calls[1].args.headers["Content-Type"])
    end)

    runner.it("does not return a response body for no-content relay responses", function()
        local ngx, _, _, printed = signal({
            uri = "/ops/cameras/labs/12/5/workbench",
            relay_response = { status = 204, body = "", headers = {} },
        })
        runner.assert.equals(204, ngx.status)
        runner.assert.equals(0, #printed)
    end)

    runner.it("forwards the empty viewer catalog path without reservation projection", function()
        local ngx, calls = signal({ reserved = true, uri = "/guacamole/cameras/" })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals(1, #calls)
        runner.assert.equals("http://camera-relay:8080/viewer/", calls[1].url)
    end)

    runner.it("authorizes HLS parts before forwarding the playlist query", function()
        local uri = "/guacamole/cameras/hls/workbench/low/index.m3u8"
        local query = "_HLS_msn=41&_HLS_part=2"
        local denied, denied_calls = signal({ reserved = true, booking_status = 403, uri = uri, args = query })
        runner.assert.equals(403, denied._exit_code)
        runner.assert.equals(1, #denied_calls)

        local ngx, calls = signal({ reserved = true, cached = true, uri = uri, args = query })
        runner.assert.equals(200, ngx.status)
        runner.assert.equals(1, #calls)
        runner.assert.equals("http://camera-relay:8080/viewer/hls/workbench/low/index.m3u8", calls[1].url)
        runner.assert.equals(query, calls[1].args.query)
        runner.assert.equals("12", calls[1].args.headers["X-Camera-Lab"])
    end)

    runner.it("requires a complete signed viewer binding after JWT authentication", function()
        local ngx, calls = signal({ reserved = true, missing_binding = "jwt_reservation_key" })
        runner.assert.equals(403, ngx._exit_code)
        runner.assert.equals(0, #calls)
    end)

    runner.it("lets a bound viewer close a peer without a fresh reservation lookup", function()
        local ngx, calls = signal({
            reserved = true,
            method = "DELETE",
            header = "1",
            booking_status = 403,
            uri = "/guacamole/cameras/peers/peer-id",
            relay_response = { status = 204, body = "", headers = {} },
        })
        runner.assert.equals(204, ngx.status)
        runner.assert.equals(1, #calls)
        runner.assert.equals("http://camera-relay:8080/viewer/peers/peer-id", calls[1].url)
    end)
end)
