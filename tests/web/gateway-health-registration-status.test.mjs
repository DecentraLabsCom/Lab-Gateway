import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const repoRoot = new URL('../../', import.meta.url);
const scriptPath = new URL('web/assets/js/gateway-health.js', repoRoot);
const script = fs.readFileSync(scriptPath, 'utf8');
const noticesScript = fs.readFileSync(new URL('web/assets/js/gateway-status-notices.js', repoRoot), 'utf8');

function createElement() {
  return {
    className: '',
    children: [],
    innerHTML: '',
    textContent: '',
    appendChild(child) {
      this.children.push(child);
      return child;
    },
    querySelector: () => null,
  };
}

function collectElements(element) {
  return [element, ...element.children.flatMap(collectElements)];
}

async function renderHealth(details, retryDetails = details) {
  const statusIndicator = createElement();
  const statusText = createElement();
  statusIndicator.querySelector = () => statusText;
  const noticeBanner = createElement();
  const noticeTitle = createElement();
  const noticeMessage = createElement();
  noticeBanner.querySelector = selector => selector === '.status-notice-title' ? noticeTitle : noticeMessage;
  let acknowledge;
  const elements = new Map([
    ['topGrid', createElement()],
    ['serviceGrid', createElement()],
    ['infraSection', createElement()],
    ['statusNotice', noticeBanner],
    ['statusNoticeAcknowledge', { addEventListener: (_event, handler) => { acknowledge = handler; } }],
  ]);

  const document = {
    addEventListener: (event, handler) => {
      if (event === 'DOMContentLoaded') handler();
    },
    querySelector: () => statusIndicator,
    getElementById: (id) => elements.get(id) || null,
    createElement,
  };
  const fetch = async (url) => {
    assert.equal(url, '/gateway/health');
    return {
      text: async () => JSON.stringify({ status: 'UP', public: true }),
    };
  };

  let detailReads = 0;
  const storage = new Map();
  const window = {
    addEventListener() {},
    setInterval() {},
    setTimeout: (callback) => setTimeout(callback, 0),
    clearTimeout,
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
      removeItem: key => storage.delete(key),
    },
    fetch: async (url) => {
      if (url === '/gateway/health') return fetch(url);
      assert.equal(url, '/gateway/health/details');
      detailReads += 1;
      return { json: async () => detailReads === 1 ? details : retryDetails };
    },
  };
  const context = vm.createContext({
    document,
    window,
    AbortController,
    console: { error: () => {} },
  });
  vm.runInContext(noticesScript, context);
  vm.runInContext(script, context);

  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 25));
  return {
    statusText, serviceGrid: elements.get('serviceGrid'), notices: window.GatewayStatusNotices,
    detailReads, noticeBanner, noticeTitle, noticeMessage, acknowledge,
  };
}

function baseDetails(blockchainDetails) {
  return {
    status: 'UP',
    mode: 'full',
    lite: false,
    services: {
      blockchain: { ok: true, details: blockchainDetails },
      guacamole: { ok: true },
      guacamole_api: { ok: true },
      guacd: { ok: true },
      guacamole_schema: { ok: true },
      ops: { ok: true },
      mysql: { ok: true },
    },
    infra: { cert: { days_remaining: 30 } },
  };
}

test('renders provider institutions as consumers and removes the redundant institution status', async () => {
  const { serviceGrid } = await renderHealth(baseDetails({
    operating_mode: 'provider-consumer',
    provider_registered: true,
    consumer_registered: true,
  }));
  const rendered = collectElements(serviceGrid);

  assert.equal(rendered.some((element) => element.textContent === 'Institution registered'), false);
  assert.equal(rendered.some((element) => element.textContent === 'Consumer registered'), true);
  assert.equal(rendered.some((element) => element.textContent === 'Provider registered'), true);
  assert.equal(rendered.filter((element) => element.textContent === 'OK').length >= 2, true);
});

function healthWithQueues(overrides = {}) {
  const health = baseDetails({
    status: 'UP', operating_mode: 'provider-consumer', provider_registered: true, consumer_registered: true,
    rpc_up: true, private_key_present: true, marketplace_key_cached: true, database_up: true,
    wallet_configured: true, treasury_configured: true, reservation_capacity_lock: { get_lock_available: true },
    nonce_backlog: 0, access_deliveries_stuck: 0, session_started_unknown: 0, session_started_failed: 0,
    institutional_transactions_stuck: 0, institutional_transactions_gas_funding_required: 0,
    contract_events_dead_letter: 0, contract_events_orphaned: 0,
    contract_events_reorg_pending: 0, reservation_confirmations_pending: 18, queue_health_errors: {},
    ...overrides,
  });
  const blockchain = health.services.blockchain;
  blockchain.reachable = true;
  if (blockchain.details.status === 'DEGRADED') {
    blockchain.ok = false;
    health.status = 'PARTIAL';
  }
  return health;
}

test('suppresses an isolated RPC alarm if the retry succeeds and shows it if it persists', async () => {
  const down = healthWithQueues({ status: 'DEGRADED', rpc_up: false });
  const recovered = await renderHealth(down, healthWithQueues());
  assert.equal(recovered.detailReads, 2);
  assert.equal(recovered.statusText.textContent, 'Gateway Online');
  const persistent = await renderHealth(down);
  assert.equal(persistent.detailReads, 2);
  assert.equal(persistent.statusText.textContent, 'Gateway Partially Available');
  assert.ok(collectElements(persistent.serviceGrid).some(element => element.innerHTML.includes('RPC unavailable')));
  const multipleFailures = await renderHealth(healthWithQueues({ status: 'DEGRADED', rpc_up: false, nonce_backlog: 1 }));
  assert.equal(multipleFailures.detailReads, 1);
});

test('recognizes recovered reorgs separately from session failures and never dismisses pending recovery', async () => {
  const data = healthWithQueues({ status: 'DEGRADED', contract_events_orphaned: 1, session_started_failed: 1 });
  const { statusText, noticeBanner, noticeTitle, acknowledge } = await renderHealth(data);
  assert.equal(statusText.textContent, 'Gateway Available · Notice');
  assert.equal(noticeTitle.textContent, 'Session recording notice');
  acknowledge();
  assert.equal(noticeTitle.textContent, 'Blockchain reorganization recovered');
  acknowledge();
  assert.equal(noticeBanner.hidden, true);
  assert.equal(statusText.textContent, 'Gateway Available');
  const pending = await renderHealth(healthWithQueues({
    status: 'DEGRADED', contract_events_orphaned: 1, contract_events_reorg_pending: 1,
  }));
  assert.equal(pending.statusText.textContent, 'Gateway Partially Available');
  assert.equal(pending.noticeBanner.hidden, true);
  const recovered = await renderHealth(healthWithQueues({ contract_events_orphaned: 1 }));
  assert.equal(recovered.statusText.textContent, 'Gateway Available · Notice');
  assert.equal(recovered.noticeBanner.hidden, false);
});

test('shows a gas funding action while keeping degraded health after acknowledgement', async () => {
  const data = healthWithQueues({
    status: 'DEGRADED',
    institutional_transactions_stuck: 2,
    institutional_transactions_gas_funding_required: 2,
  });
  const { statusText, noticeBanner, noticeTitle, noticeMessage, acknowledge } = await renderHealth(data);

  assert.equal(statusText.textContent, 'Gateway Partially Available');
  assert.equal(noticeTitle.textContent, 'Signing wallet needs gas');
  assert.match(noticeMessage.textContent, /native funds for gas/i);
  assert.match(noticeMessage.textContent, /fund.*wallet/i);
  assert.match(noticeMessage.textContent, /network recorded/i);
  assert.match(noticeMessage.textContent, /STUCK_UNKNOWN.*recovery procedure/i);
  acknowledge();
  assert.equal(noticeBanner.hidden, true);
  assert.equal(statusText.textContent, 'Gateway Partially Available');
});

test('does not infer gas shortage from an unrelated institutional transaction blocker', async () => {
  const data = healthWithQueues({ status: 'DEGRADED', institutional_transactions_stuck: 1 });
  const { statusText, noticeBanner } = await renderHealth(data);

  assert.equal(statusText.textContent, 'Gateway Partially Available');
  assert.equal(noticeBanner.hidden, true);
});

test('renders provider as not applicable in consumer-only mode', async () => {
  const { serviceGrid } = await renderHealth(baseDetails({
    operating_mode: 'consumer-only',
    provider_registered: false,
    consumer_registered: true,
  }));
  const rendered = collectElements(serviceGrid);
  const noTag = rendered.find((element) => element.textContent === 'No');

  assert.ok(noTag);
  assert.match(noTag.className, /\binfo\b/);
  assert.equal(rendered.some((element) => element.textContent === 'Issue'), false);
});
