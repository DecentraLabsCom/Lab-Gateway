package.path = table.concat({
    "./openresty/lua/?.lua",
    "./openresty/lua/?/init.lua",
    "./openresty/?.lua",
    "./openresty/?/init.lua"
}, ";") .. ";" .. package.path

local runner = require "tests.helpers.runner"

local specs = {
    "tests.unit.access_handler_spec",
    "tests.unit.access_handler_extended_spec",
    "tests.unit.guacamole_token_handler_spec",
    "tests.unit.header_filter_handler_spec",
    "tests.unit.header_filter_handler_extended_spec",
    "tests.unit.session_guard_spec",
    "tests.unit.session_guard_extended_spec",
    "tests.unit.token_revocation_reporter_spec",
    "tests.unit.fmu_access_handler_spec",
    "tests.unit.fmu_access_store_spec",
    "tests.unit.fmu_session_revoke_handler_spec",
    "tests.unit.log_handler_spec",
    "tests.unit.log_handler_extended_spec",
    "tests.unit.entrypoint_wrappers_spec",
    "tests.unit.init_spec",
    "tests.unit.public_health_spec",
    "tests.unit.gateway_health_spec",
    "tests.unit.gateway_health_values_spec",
    "tests.unit.demo_readiness_spec",
    "tests.unit.demo_station_spec",
    "tests.unit.treasury_access_spec",
    "tests.unit.random_spec",
    "tests.unit.hex_spec",
    "tests.unit.admin_access_spec",
    "tests.unit.lab_manager_access_spec",
    "tests.unit.lab_manager_admin_access_spec",
    "tests.unit.lab_content_config_spec",
    "tests.unit.ops_access_config_spec",
    "tests.unit.lab_station_network_config_spec",
    "tests.unit.demo_guard_spec",
    "tests.unit.demo_handoff_spec",
    "tests.unit.access_code_exchange_spec",
    "tests.unit.camera_relay_spec",
    "tests.unit.reservation_connection_signal_spec"
}

for _, spec in ipairs(specs) do
    require(spec)
end

local ok = runner.run()
if not ok then
    os.exit(1)
end
