import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';

class Element {
    constructor(id) {
        this.id = id;
        this.hidden = false;
        this.disabled = false;
        this.value = '';
        this.textContent = '';
        this.children = [];
        this.options = [];
        this.listeners = {};
    }

    addEventListener(name, callback) { this.listeners[name] = callback; }
    setAttribute(name, value) { this.attributes ||= {}; this.attributes[name] = value; }
    replaceChildren(...children) {
        this.children = children;
        if (this.id === 'lmCameraLab') this.options = children;
    }
    append(...children) { this.children.push(...children); }
    reset() { this.resetCalled = true; }
    focus() { this.focused = true; }
    insertRow() {
        const row = new Row();
        this.children.push(row);
        return row;
    }
}

class Row {
    constructor() { this.cells = []; }
    insertCell() {
        const cell = new Element(`cell-${this.cells.length}`);
        this.cells.push(cell);
        return cell;
    }
}

function response(payload, status = 200, gatewayId = null) {
    return {
        ok: status >= 200 && status < 300,
        status,
        headers: { get: name => name === 'X-Camera-Gateway-ID' ? gatewayId : null },
        json: async () => payload,
    };
}

test('Lab Manager imports and assigns a Station camera using its selected lab connection', async () => {
    const source = await readFile(new URL('../../web/assets/js/lab-manager-cameras.js', import.meta.url), 'utf8');
    const names = ['Lab', 'Status', 'Form', 'Rows', 'Source', 'Label', 'Assign', 'Refresh', 'Assignments',
        'StationSection', 'StationStatus', 'StationSources', 'StationRows', 'NetworkSection', 'NetworkForm',
        'NetworkId', 'NetworkLabel', 'NetworkLow', 'NetworkHigh', 'NetworkAdd'];
    const elements = new Map(names.map(name => [`lmCamera${name}`, new Element(`lmCamera${name}`)]));
    const documentListeners = {};
    const calls = [];
    const document = {
        getElementById: id => elements.get(id) || null,
        createElement: name => new Element(name),
        addEventListener: (name, callback) => { documentListeners[name] = callback; },
    };

    async function fetch(url, options = {}) {
        calls.push({ url, options });
        if (url === '/lab-admin/labs') {
            return response({ labs: [{
                labId: '12', resourceType: 0, accessKey: 'guac:id:5',
                accessURI: 'https://gateway.example/lab', title: 'Physics lab',
            }] });
        }
        if (url === '/ops/cameras/sources') {
            return response({ sources: [{ id: 'workbench', profiles: ['low'] }] }, 200, 'gateway.example');
        }
        if (url === '/ops/cameras/network') {
            assert.equal(options.method, 'POST');
            return response({ camera: { id: 'overhead', profiles: ['low', 'high'] } }, 201);
        }
        if (url === '/ops/cameras/labs/12/5') return response({ cameras: [] });
        if (url === '/ops/cameras/stations/labs/12/5/sources') {
            return response({ cameras: [{ id: 'workbench', profiles: ['low', 'high'] }] });
        }
        if (url.endsWith('/cameras/workbench/import')) {
            assert.equal(options.method, 'POST');
            assert.equal(options.headers['X-Camera-Request'], '1');
            return response({ camera: { id: 'workbench', profiles: ['low', 'high'] } }, 201);
        }
        throw new Error(`Unexpected fetch ${url}`);
    }

    vm.runInNewContext(source, {
        document,
        fetch,
        URL,
        Option: class {
            constructor(text, value) { this.text = text; this.value = value; }
        },
        console,
    });
    documentListeners.DOMContentLoaded();
    await elements.get('lmCameraRefresh').listeners.click();

    const lab = elements.get('lmCameraLab');
    lab.value = '12/5';
    await lab.listeners.change();
    const row = elements.get('lmCameraStationRows').children[0];
    const controls = row.cells[2].children[0];
    const [label, button] = controls.children;
    label.value = 'Optics bench';
    await button.listeners.click();

    const importCall = calls.find(call => call.url.endsWith('/cameras/workbench/import'));
    assert.ok(importCall);
    assert.equal(importCall.url, '/ops/cameras/stations/labs/12/5/cameras/workbench/import');
    assert.deepEqual(JSON.parse(importCall.options.body), { label: 'Optics bench' });
    assert.equal(elements.get('lmCameraStationStatus').textContent,
        'Configured cameras found on the Station. Choose a label and import one to this laboratory.');

    const networkForm = elements.get('lmCameraNetworkForm');
    assert.equal(elements.get('lmCameraNetworkSection').hidden, false);
    elements.get('lmCameraNetworkId').value = 'overhead';
    elements.get('lmCameraNetworkLabel').value = 'Overhead view';
    elements.get('lmCameraNetworkLow').value = 'rtsp://operator:secret@192.168.10.44/live/sub';
    elements.get('lmCameraNetworkHigh').value = 'rtsp://operator:secret@192.168.10.44/live/main';
    await networkForm.listeners.submit({ preventDefault() {} });

    const networkCall = calls.find(call => call.url === '/ops/cameras/network');
    assert.ok(networkCall);
    assert.deepEqual(JSON.parse(networkCall.options.body), {
        camera: 'overhead',
        lab: '12',
        connection: '5',
        label: 'Overhead view',
        profiles: {
            low: 'rtsp://operator:secret@192.168.10.44/live/sub',
            high: 'rtsp://operator:secret@192.168.10.44/live/main',
        },
    });
});

test('Lab Manager shows the Station inventory error returned by Operations', async () => {
    const source = await readFile(new URL('../../web/assets/js/lab-manager-cameras.js', import.meta.url), 'utf8');
    const names = ['Lab', 'Status', 'Form', 'Rows', 'Source', 'Label', 'Assign', 'Refresh', 'Assignments',
        'StationSection', 'StationStatus', 'StationSources', 'StationRows', 'NetworkSection', 'NetworkForm'];
    const elements = new Map(names.map(name => [`lmCamera${name}`, new Element(`lmCamera${name}`)]));
    const documentListeners = {};
    const document = {
        getElementById: id => elements.get(id) || null,
        createElement: name => new Element(name),
        addEventListener: (name, callback) => { documentListeners[name] = callback; },
    };
    async function fetch(url) {
        if (url === '/lab-admin/labs') {
            return response({ labs: [{ labId: '12', resourceType: 0, accessKey: 'guac:id:5',
                accessURI: 'https://gateway.example/lab' }] });
        }
        if (url === '/ops/cameras/sources') return response({ sources: [] }, 200, 'gateway.example');
        if (url === '/ops/cameras/labs/12/5') return response({ cameras: [] });
        if (url === '/ops/cameras/stations/labs/12/5/sources') {
            return response({
                error: 'Station camera command failed (exit code 2): Camera command is unavailable on this build.',
                code: 'STATION_CAMERA_COMMAND_FAILED',
                transport: 'ssh',
            }, 503);
        }
        throw new Error(`Unexpected fetch ${url}`);
    }
    vm.runInNewContext(source, {
        document, fetch, URL,
        Option: class { constructor(text, value) { this.text = text; this.value = value; } },
        console,
    });
    documentListeners.DOMContentLoaded();
    await elements.get('lmCameraRefresh').listeners.click();
    const lab = elements.get('lmCameraLab');
    lab.value = '12/5';
    await lab.listeners.change();

    assert.equal(elements.get('lmCameraStationStatus').textContent,
        'Station camera command failed (exit code 2): Camera command is unavailable on this build. (SSH)');
    assert.equal(elements.get('lmCameraNetworkSection').hidden, false);
});

test('an empty Station inventory is distinct from an unavailable inventory and directs IP setup to the Gateway form', async () => {
    const source = await readFile(new URL('../../web/assets/js/lab-manager-cameras.js', import.meta.url), 'utf8');
    const names = ['Lab', 'Status', 'Form', 'Rows', 'Source', 'Label', 'Assign', 'Refresh', 'Assignments',
        'StationSection', 'StationStatus', 'StationSources', 'StationRows', 'NetworkSection', 'NetworkForm'];
    const elements = new Map(names.map(name => [`lmCamera${name}`, new Element(`lmCamera${name}`)]));
    const documentListeners = {};
    const document = {
        getElementById: id => elements.get(id) || null,
        createElement: name => new Element(name),
        addEventListener: (name, callback) => { documentListeners[name] = callback; },
    };
    async function fetch(url) {
        if (url === '/lab-admin/labs') {
            return response({ labs: [{ labId: '12', resourceType: 0, accessKey: 'guac:id:5',
                accessURI: 'https://gateway.example/lab' }] });
        }
        if (url === '/ops/cameras/sources') return response({ sources: [] }, 200, 'gateway.example');
        if (url === '/ops/cameras/labs/12/5') return response({ cameras: [] });
        if (url === '/ops/cameras/stations/labs/12/5/sources') return response({ cameras: [] });
        throw new Error(`Unexpected fetch ${url}`);
    }
    vm.runInNewContext(source, {
        document, fetch, URL,
        Option: class { constructor(text, value) { this.text = text; this.value = value; } },
        console,
    });
    documentListeners.DOMContentLoaded();
    await elements.get('lmCameraRefresh').listeners.click();
    const lab = elements.get('lmCameraLab');
    lab.value = '12/5';
    await lab.listeners.change();

    assert.match(elements.get('lmCameraStationStatus').textContent, /No cameras are configured on the Station/);
    assert.match(elements.get('lmCameraStationStatus').textContent, /Gateway-reachable IP camera/);
    assert.match(elements.get('lmCameraStatus').textContent, /Add a Gateway-reachable IP camera/);
    assert.equal(elements.get('lmCameraNetworkSection').hidden, false);
});

test('Lab Manager identifies a failed camera relay separately from an empty source list', async () => {
    const source = await readFile(new URL('../../web/assets/js/lab-manager-cameras.js', import.meta.url), 'utf8');
    const names = ['Lab', 'Status', 'Form', 'Rows', 'Source', 'Label', 'Assign', 'Refresh', 'Assignments',
        'StationSection', 'StationStatus', 'StationSources', 'StationRows', 'NetworkSection', 'NetworkForm'];
    const elements = new Map(names.map(name => [`lmCamera${name}`, new Element(`lmCamera${name}`)]));
    const documentListeners = {};
    const document = {
        getElementById: id => elements.get(id) || null,
        createElement: name => new Element(name),
        addEventListener: (name, callback) => { documentListeners[name] = callback; },
    };
    async function fetch(url) {
        if (url === '/lab-admin/labs') {
            return response({ labs: [{ labId: '12', resourceType: 0, accessKey: 'guac:id:5',
                accessURI: 'https://gateway.example/lab' }] });
        }
        if (url === '/ops/cameras/sources') return response({}, 503);
        if (url === '/ops/cameras/labs/12/5') return response({}, 503);
        if (url === '/ops/cameras/stations/labs/12/5/sources') return response({ cameras: [] });
        throw new Error(`Unexpected fetch ${url}`);
    }
    vm.runInNewContext(source, {
        document, fetch, URL, window: { location: { host: 'gateway.example' } },
        Option: class { constructor(text, value) { this.text = text; this.value = value; } },
        console,
    });
    documentListeners.DOMContentLoaded();
    await elements.get('lmCameraRefresh').listeners.click();

    const lab = elements.get('lmCameraLab');
    assert.equal(lab.options.length, 2, 'the laboratory list remains available when the relay is down');
    lab.value = '12/5';
    await lab.listeners.change();

    assert.match(elements.get('lmCameraStatus').textContent, /Gateway camera relay is unavailable/);
    assert.match(elements.get('lmCameraStatus').textContent, /HTTP 503/);
    assert.doesNotMatch(elements.get('lmCameraStatus').textContent, /No camera sources configured/);
    assert.match(elements.get('lmCameraStationStatus').textContent, /No cameras are configured on the Station/);
});

test('Lab Manager identifies a physical laboratory catalog failure separately from the camera relay', async () => {
    const source = await readFile(new URL('../../web/assets/js/lab-manager-cameras.js', import.meta.url), 'utf8');
    const names = ['Lab', 'Status', 'Form', 'Rows', 'Source', 'Label', 'Assign', 'Refresh', 'Assignments',
        'StationSection', 'StationStatus', 'StationSources', 'StationRows', 'NetworkSection', 'NetworkForm'];
    const elements = new Map(names.map(name => [`lmCamera${name}`, new Element(`lmCamera${name}`)]));
    const documentListeners = {};
    const document = {
        getElementById: id => elements.get(id) || null,
        createElement: name => new Element(name),
        addEventListener: (name, callback) => { documentListeners[name] = callback; },
    };
    async function fetch(url) {
        if (url === '/lab-admin/labs') return response({}, 503);
        if (url === '/ops/cameras/sources') return response({ sources: [] }, 200, 'gateway.example');
        throw new Error(`Unexpected fetch ${url}`);
    }
    vm.runInNewContext(source, {
        document, fetch, URL,
        Option: class { constructor(text, value) { this.text = text; this.value = value; } },
        console,
    });
    documentListeners.DOMContentLoaded();
    await elements.get('lmCameraRefresh').listeners.click();

    assert.match(elements.get('lmCameraStatus').textContent, /Physical laboratory catalog is unavailable/);
    assert.match(elements.get('lmCameraStatus').textContent, /HTTP 503/);
    assert.equal(elements.get('lmCameraLab').disabled, true);
});
