(function (global) {
    'use strict';

    const storageKeys = {
        session: 'decentralabs.gateway.status-notice.ack.v1',
        reorg: 'decentralabs.gateway.status-notice.reorg.ack.v1',
        gas: 'decentralabs.gateway.status-notice.gas.ack.v1'
    };
    const countFields = {
        session: 'session_started_failed',
        reorg: 'contract_events_orphaned',
        gas: 'institutional_transactions_gas_funding_required'
    };
    const acknowledgements = new Map();
    const RPC_RETRY_DELAY_MS = 5000;

    function count(value) {
        return Number.isSafeInteger(value) && value >= 0 ? value : null;
    }

    function assess(data) {
        const result = { notices: [], rpcOnly: false, preservesDegraded: false };
        if (data?.public || data?.lite || data?.mode === 'lite' || !['UP', 'PARTIAL'].includes(data?.status)) {
            return result;
        }
        const services = data.services || {};
        const blockchain = services.blockchain || {};
        const details = blockchain.details || {};
        if (blockchain.reachable !== true) return result;
        if (data.status === 'PARTIAL' && (blockchain.ok !== false || details.status !== 'DEGRADED')) return result;

        const operatingMode = details.operating_mode;
        if (operatingMode !== 'provider-consumer' && operatingMode !== 'consumer-only') return result;
        const requiredBackendChecks = [
            details.marketplace_key_cached,
            details.database_up,
            details.wallet_configured,
            details.billing_configured ?? details.treasury_configured,
            operatingMode === 'provider-consumer' ? details.provider_registered : details.consumer_registered
        ];
        if (operatingMode === 'provider-consumer') {
            requiredBackendChecks.push(details.private_key_present, details.reservation_capacity_lock?.get_lock_available);
        }
        if (requiredBackendChecks.some(value => value !== true)) return result;

        const stuckTransactions = count(details.institutional_transactions_stuck);
        const gasFundingRequired = count(details.institutional_transactions_gas_funding_required);
        if (data.status === 'PARTIAL' && details.status === 'DEGRADED'
            && stuckTransactions !== null && gasFundingRequired !== null
            && gasFundingRequired > 0 && gasFundingRequired <= stuckTransactions) {
            const label = gasFundingRequired === 1
                ? 'One blocked transaction'
                : `${gasFundingRequired} blocked transactions`;
            result.preservesDegraded = true;
            result.notices.push({
                type: 'gas',
                id: `transaction-gas-funding:${gasFundingRequired}`,
                title: 'Signing wallet needs gas',
                message: `The last broadcast error for ${label.toLowerCase()} reports insufficient native funds for gas. Fund the signing wallet on the network recorded for those transactions. If an entry is STUCK_UNKNOWN, follow the durable transaction recovery procedure. Gateway readiness remains degraded until the blocker is resolved.`,
                preservesDegraded: true
            });
        }

        const queueCounters = [
            'nonce_backlog', 'access_deliveries_stuck', 'session_started_unknown',
            'institutional_transactions_stuck', 'contract_events_dead_letter'
        ];
        if (queueCounters.some(key => count(details[key]) !== 0)) return result;
        const orphaned = count(details.contract_events_orphaned);
        const failedSessions = count(details.session_started_failed);
        if (orphaned === null || failedSessions === null || count(details.reservation_confirmations_pending) === null) {
            return result;
        }
        // A nonzero total requires explicit proof of replay from the backend.
        const pending = details.contract_events_reorg_pending;
        if (pending !== 0 && (pending !== undefined || orphaned !== 0)) return result;
        const queueErrors = details.queue_health_errors;
        if (!queueErrors || typeof queueErrors !== 'object' || Object.keys(queueErrors).length > 0) return result;

        const requiredServices = ['guacamole', 'guacamole_api', 'guacd', 'ops', 'guacamole_schema', 'mysql'];
        if (requiredServices.some(key => services[key]?.ok !== true)) return result;
        if (['fmu_runner', 'aas'].some(key => services[key]?.enabled === true && services[key].ok !== true)) return result;

        if (details.rpc_up !== true) {
            result.rpcOnly = details.rpc_up === false && data.status === 'PARTIAL' && details.status === 'DEGRADED';
            return result;
        }
        if (data.status === 'PARTIAL' && failedSessions === 0) return result;
        if (failedSessions > 0) {
            const label = failedSessions === 1 ? 'One session-start record' : `${failedSessions} session-start records`;
            result.notices.push({
                type: 'session',
                id: `session-started-failed:${failedSessions}`,
                title: 'Session recording notice',
                message: `${label} could not be published on-chain. Lab access remains available. Marketplace may show the affected reservation as not recorded.`
            });
        }
        if (orphaned > 0) {
            const label = orphaned === 1 ? 'One contract event was' : `${orphaned} contract events were`;
            result.notices.push({
                type: 'reorg',
                id: `contract-event-reorg:${orphaned}`,
                title: 'Blockchain reorganization recovered',
                message: `${label} invalidated by a blockchain reorganization. The Gateway reprocessed the affected blocks. No action is needed.`
            });
        }
        return result;
    }

    function visibleNotice(notices) {
        return notices.find(({ type, id }) => {
            try {
                return (acknowledgements.get(type) ?? global.localStorage.getItem(storageKeys[type])) !== id;
            } catch (_error) {
                return acknowledgements.get(type) !== id;
            }
        }) || null;
    }

    function acknowledge(notice) {
        if (!notice) return;
        try {
            global.localStorage.setItem(storageKeys[notice.type], notice.id);
            acknowledgements.delete(notice.type);
        } catch (_error) {
            acknowledgements.set(notice.type, notice.id);
        }
    }

    function clearIfResolved(data) {
        const details = data?.services?.blockchain?.details;
        for (const [type, field] of Object.entries(countFields)) {
            if (count(details?.[field]) !== 0) continue;
            acknowledgements.delete(type);
            try {
                if (global.localStorage.getItem(storageKeys[type]) !== null) {
                    global.localStorage.removeItem(storageKeys[type]);
                }
            } catch (_error) {
                // The in-memory acknowledgement has already been cleared.
            }
        }
    }

    async function readDetails(publicData, signal) {
        try {
            const response = await global.fetch('/gateway/health/details', {
                credentials: 'same-origin', cache: 'no-store', skipAuthPrompt: true, signal
            });
            if (response.status === 401 || response.status === 403) return publicData;
            const details = await response.json();
            if (!details?.status) throw new Error('Invalid gateway health details');
            return details;
        } catch (error) {
            if (signal) throw error;
            return publicData;
        }
    }

    function createHealthLoader() {
        let rpcAlarmActive = false;
        let inFlight;

        async function load(onRpcRetry) {
            const response = await global.fetch('/gateway/health', { cache: 'no-store' });
            const body = await response.text();
            let data;
            try {
                data = JSON.parse(body);
            } catch (_error) {
                data = {};
            }
            const publicData = data;
            if (publicData?.public === true) data = await readDetails(publicData);

            if (assess(data).rpcOnly && !rpcAlarmActive) {
                onRpcRetry();
                await new Promise(resolve => global.setTimeout(resolve, RPC_RETRY_DELAY_MS));
                const controller = new AbortController();
                const timeout = global.setTimeout(() => controller.abort(), RPC_RETRY_DELAY_MS);
                try {
                    const retry = await readDetails({ status: data.status, mode: data.mode, public: true }, controller.signal);
                    if (retry?.status) data = retry;
                } catch (_error) {
                    // The initial RPC failure remains the last confirmed result.
                } finally {
                    global.clearTimeout(timeout);
                }
            }
            const rpcUp = data?.services?.blockchain?.details?.rpc_up;
            if (typeof rpcUp === 'boolean') rpcAlarmActive = !rpcUp;
            return data || {};
        }

        return onRpcRetry => {
            if (!inFlight) inFlight = load(onRpcRetry).finally(() => { inFlight = null; });
            return inFlight;
        };
    }

    global.GatewayStatusNotices = Object.freeze({
        assess,
        visibleNotice,
        acknowledge,
        clearIfResolved,
        createHealthLoader,
        isStorageKey: key => Object.values(storageKeys).includes(key)
    });
})(window);
