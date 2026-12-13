import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const repoRoot = new URL('../../', import.meta.url);
const scriptPath = new URL('web/assets/js/lab-manager-host-modals.js', repoRoot);

function loadModule() {
  const context = vm.createContext({
    console,
    URL,
    window: { location: { origin: 'https://gateway.example', protocol: 'https:' }, confirm: () => true },
  });
  vm.runInContext(fs.readFileSync(scriptPath, 'utf8'), context, {
    filename: 'lab-manager-host-modals.js',
  });
  return context.window.LabManagerHostModals;
}

function element(overrides = {}) {
  return {
    value: '',
    disabled: false,
    innerHTML: '',
    textContent: '',
    classList: { add() {}, remove() {} },
    closest() { return null; },
    appendChild(child) { this.child = child; return child; },
    ...overrides,
  };
}

function modalFields() {
  return {
    provisionModal: element(),
    provisionSaveButton: element(),
    provisionConnectionId: element(),
    provisionHostName: element(),
    provisionHostNameCandidates: element({ options: [] }),
    provisionHostAddress: element(),
    provisionHostMac: element(),
    provisionHostBroadcast: element(),
    provisionLabstationPath: element(),
    editModal: element(),
    editOriginalName: element(),
    editName: element(),
    editAddress: element(),
    editMac: element(),
    editBroadcast: element(),
    editLabstationPath: element(),
    editSaveButton: element(),
    credentialsModal: element(),
    credentialRef: element(),
    credentialAddress: element(),
    credentialUser: element(),
    credentialPassword: element(),
    credentialSaveButton: element(),
  };
}

function response(body, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}

test('creates a Windows enrollment code and applies only confirmed RDP template changes', async () => {
  const module = loadModule();
  const requests = [];
  const prompts = [];
  const changes = [{ parameter: 'disable-gfx', before: null, after: 'true' }];
  let confirmed = false;
  const controller = module.createController({
    fetchImpl: async (url, options) => {
      requests.push({ url, options });
      if (url.endsWith('winrm-enrollment')) return response({ code: 'example-code' }, 201);
      return response({ changes, template: 'Linux Tiny Desk / XRDP', connection: 'Bench' });
    },
    provisioningController: { save: async () => true },
    credentialsController: { save: async () => {} },
    documentImpl: { createElement: () => ({}) },
    promptImpl: (_text, value) => prompts.push(value),
    confirmImpl: text => {
      assert.match(text, /disable-gfx: \(unset\) → true/);
      return confirmed;
    },
  });
  await controller.openWinrmEnrollment('bench');
  assert.deepEqual(prompts, ['https://gateway.example|example-code']);
  await controller.openRdpTemplate('bench', 42);
  assert.equal(requests.length, 2);
  confirmed = true;
  await controller.openRdpTemplate('bench', 42);
  assert.equal(requests[3].url, '/ops/api/station/hosts/bench/connections/42/rdp-template');
  assert.equal(requests[3].options.method, 'POST');
  assert.deepEqual(JSON.parse(requests[3].options.body), { changes });
});

test('pre-registers only the Station RDP target for Windows enrollment', async () => {
  const module = loadModule();
  const fields = modalFields();
  const events = [];
  const prompts = [];
  const station = {
    address: '10.0.0.4',
    nameCandidates: ['station-4'],
    connections: [
      { id: 'ssh-4', protocol: 'ssh', hostname: '10.0.0.4' },
      { id: 'rdp-4', protocol: 'rdp', hostname: '10.0.0.4' },
    ],
  };
  const controller = module.createController({
    fields,
    getStation: () => station,
    candidateState: {},
    hostMetadata: {},
    hostState: {},
    fetchImpl: async (url, options) => {
      events.push(['fetch', url, options]);
      return response({ code: 'example-code' }, 201);
    },
    provisioningController: { save: async payload => events.push(['save', payload]) || true },
    credentialsController: { save: async () => {} },
    documentImpl: { createElement: () => ({ value: '', textContent: '' }) },
    promptImpl: (_text, value) => prompts.push(value),
  });

  controller.openProvision('station-4', true);
  assert.equal(fields.provisionConnectionId.value, 'rdp-4');
  assert.equal(fields.provisionHostAddress.value, '10.0.0.4');
  assert.equal(fields.provisionHostAddress.readOnly, true);
  await controller.saveProvision();

  assert.equal(events[0][0], 'save');
  assert.deepEqual(JSON.parse(JSON.stringify(events[0][1])), {
    connectionId: 'rdp-4', name: '10.0.0.4', address: '10.0.0.4', mac: '', broadcast: '',
    credentialRef: '10.0.0.4', platform: 'windows', managementTransport: 'winrm', managementPort: 5986,
    profile: 'dedicated', stationCommand: '/usr/bin/labstationctl', labstationPath: 'C:\\Lab Station',
    pendingWinrmEnrollment: true, contractMajor: 3,
  });
  assert.equal(events[1][1], '/ops/api/station/hosts/10.0.0.4/winrm-enrollment');
  assert.deepEqual(prompts, ['https://gateway.example|example-code']);
});

test('keeps provision, edit and credential modal payloads inside one host controller', async () => {
  const module = loadModule();
  const fields = modalFields();
  const requests = [];
  const events = [];
  const station = {
    address: '10.0.0.8',
    nameCandidates: ['station-8'],
    connections: [{ id: 'conn-8', hostname: '10.0.0.8', selector: 'guac:conn-8' }],
  };
  const controller = module.createController({
    fields,
    hostMetadata: {
      'station-7': {
        editable: true,
        name: 'station-7',
        address: '10.0.0.7',
        mac: '00:11:22:33:44:55',
        labstationPath: 'C:\\Program Files\\Lab Station',
        heartbeatPath: 'C:\\old\\heartbeat.json',
        credentialRef: 'station-7-credential',
      },
    },
    hostState: { 'station-7': { stale: true } },
    candidateState: {},
    getStation: key => key === 'station-8' ? station : null,
    fetchImpl: async (url, options) => {
      requests.push({ url, options });
      if (url === '/lab-admin/labs') {
        return response({ labs: [{ labId: 'lab-8', resourceType: 0, accessKey: 'guac:conn-8', accessURI: 'https://gateway.example/lab' }] });
      }
      return response({ host: { name: 'station-7-renamed' } });
    },
    provisioningController: { save: async (payload) => events.push(['provision', payload]) },
    credentialsController: { save: async (payload, button) => events.push(['credentials', payload, button]) },
    callbacks: {
      showToast: (...args) => events.push(args),
      loadHostInventory: async options => events.push(['reload', options]),
      stopHeartbeatStream: host => events.push(['stop', host]),
    },
    documentImpl: { createElement: () => ({ value: '', textContent: '' }) },
  });

  await controller.openProvision('station-8');
  fields.provisionLabstationPath.value = 'C:\\Lab Station';
  await new Promise(resolve => setTimeout(resolve, 0));
  await controller.saveProvision();
  controller.openEdit('station-7');
  fields.editName.value = 'station-7-renamed';
  await controller.saveEdit();
  controller.openCredentials('station-7');
  fields.credentialPassword.value = 'secret';
  await controller.saveCredentials();

  assert.equal(fields.provisionConnectionId.value, 'conn-8');
  assert.equal(fields.provisionHostAddress.value, '10.0.0.8');
  assert.equal(controller.getState().provisionStationKey, 'station-8');
  assert.deepEqual(JSON.parse(JSON.stringify(events[0])), ['provision', {
    connectionId: 'conn-8',
    name: '10.0.0.8',
    address: '10.0.0.8',
    mac: '',
    broadcast: '',
    credentialRef: '10.0.0.8',
    platform: 'windows',
    managementTransport: 'winrm',
    managementPort: 5986,
    profile: 'dedicated',
    stationCommand: '/usr/bin/labstationctl',
    labstationPath: 'C:\\Lab Station',
  }]);
  assert.equal(requests.find(request => request.url.includes('/ops/api/hosts/')).options.method, 'PATCH');
  assert.ok(events.some(event => event[0] === 'stop' && event[1] === 'station-7'));
  assert.ok(events.some(event => event[0] === 'credentials'));
  assert.equal(fields.editLabstationPath.value, 'C:\\Program Files\\Lab Station');
});

test('rejects editing a host that is not dynamically configured', () => {
  const module = loadModule();
  const fields = modalFields();
  const events = [];
  const controller = module.createController({
    fields,
    hostMetadata: { static: { editable: false } },
    hostState: {},
    candidateState: {},
    getStation: () => null,
    fetchImpl: async () => response({}),
    provisioningController: { save: async () => {} },
    credentialsController: { save: async () => {} },
    callbacks: { showToast: (...args) => events.push(args) },
    documentImpl: { createElement: () => ({}) },
  });

  controller.openEdit('static');

  assert.equal(fields.editModal.classList.contains?.('show') || false, false);
  assert.deepEqual(events, [['Only dynamically configured hosts can be edited', 'error']]);
});
