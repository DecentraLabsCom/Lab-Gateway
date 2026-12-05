local cjson = require "cjson.safe"

local config = ngx.shared.config
local marketplace_url = config and config:get("marketplace_url") or ""
marketplace_url = marketplace_url:gsub("/+$", "")

ngx.header["Content-Type"] = "application/javascript; charset=utf-8"
ngx.header["Cache-Control"] = "no-store"

local marketplace_literal = cjson.encode(marketplace_url)
local gateway_time_literal = cjson.encode(ngx.time())
if not marketplace_literal or not marketplace_url:match("^https?://") then
    ngx.say("void 0;")
    return
end

ngx.print([[
(function () {
    "use strict";

    const expiryStorageKey = "decentralabs.guacamoleSessionExpiry";
    const requestedExpiry = new URLSearchParams(window.location.search).get("dlabs_session_exp");
    const isValidExpiry = function (value) {
        return typeof value === "string"
            && /^\d+(?:\.\d+)?$/.test(value)
            && Number.isFinite(Number(value));
    };

    let expiresAt = requestedExpiry;
    try {
        if (requestedExpiry !== null) {
            if (!isValidExpiry(requestedExpiry)) {
                sessionStorage.removeItem(expiryStorageKey);
                return;
            }
            sessionStorage.setItem(expiryStorageKey, requestedExpiry);
        } else {
            expiresAt = sessionStorage.getItem(expiryStorageKey);
        }
    } catch (error) {
        // The original URL still supports expiry handling if tab storage is unavailable.
        expiresAt = requestedExpiry;
    }

    if (!isValidExpiry(expiresAt)) {
        return;
    }

    const expiresAtMs = Number(expiresAt) * 1000;
    if (!Number.isFinite(expiresAtMs)) {
        return;
    }

    // Use Gateway time rather than the browser wall clock, and leave before
    // the 10-second session-revocation sweep can show Guacamole's logout UI.
    const gatewayNowMs = ]] .. gateway_time_literal .. [[ * 1000;
    if (!Number.isFinite(gatewayNowMs)) {
        return;
    }
    const returnAtMs = Date.now() + Math.max(0, expiresAtMs - gatewayNowMs - 12000);

    const marketplaceUrl = ]] .. marketplace_literal .. [[;
    const returnToMarketplace = function () {
        const remainingMs = returnAtMs - Date.now();
        if (remainingMs <= 0) {
            try {
                sessionStorage.removeItem(expiryStorageKey);
            } catch (error) {
                // Continue with the return even if storage cleanup is unavailable.
            }
            window.location.replace(marketplaceUrl);
            return;
        }
        window.setTimeout(returnToMarketplace, Math.min(remainingMs, 2147483647));
    };

    returnToMarketplace();
})();
]])
