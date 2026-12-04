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
        for (const child of this.children) {
            if (child.parentElement === this) child.parentElement = null;
        }
        this.children = [];
        const isSelect = ['lmCameraLab', 'lmCameraStationLab', 'lmCameraSource'].includes(this.id);
        if (isSelect) this.options = [];
        for (const child of children) {
            if (child.parentElement && child.parentElement !== this) child.parentElement.removeChild(child);
            child.parentElement = this;
            this.children.push(child);
        }
        if (isSelect) this.options = this.children;
    }
    removeChild(child) {
        this.children = this.children.filter(item => item !== child);
        this.options = this.options.filter(item => item !== child);
        child.parentElement = null;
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

const elementNames = [
    'SourceStatus', 'Sources', 'SourceRows', 'SourceRefresh',
    'NetworkForm', 'NetworkId', 'NetworkLow', 'NetworkHigh', 'NetworkAdd', 'NetworkCancel',
    'StationLab', 'StationStatus', 'StationSources', 'StationRows',
    'AssignmentStatus', 'AssignmentRefresh', 'Lab', 'Assignments', 'Rows',
    'Form', 'Source', 'Label', 'Assign',
];

async function start(fetch, confirm = () => true) {
    const source = await readFile(new URL('../../web/assets/js/lab-manager-cameras.js', import.meta.url), 'utf8');
    const elements = new Map(elementNames.map(name => [`lmCamera${name}`, new Element(`lmCamera${name}`)]));
    const documentListeners = {};
    const document = {
        getElementById: id => elements.get(id) || null,
        createElement: name => new Element(name),
        addEventListener: (name, callback) => { documentListeners[name] = callback; },
    };
    vm.runInNewContext(source, {
        document,
        fetch,
        URL,
        window: { location: { host: 'gateway.example' }, confirm },
        Option: class {
            constructor(text, value) { this.text = text; this.value = value; this.parentElement = null; }
        },
        console,
    });
    documentListeners.DOMContentLoaded();
    await elements.get('lmCameraSourceRefresh').listeners.click();
    return elements;
}

function labs() {
    return { labs: [{
        labId: '12', resourceType: 0, accessKey: 'guac:id:5',
        accessURI: 'https://gateway.example/lab', title: 'Physics lab',
    }] };
}

test('a Gateway IP camera is saved without selecting a lab and can be assigned separately', async () => {
    const calls = [];
    let sourceSaved = false;
    let assignmentSaved = false;
    const elements = await start(async (url, options = {}) => {
        calls.push({ url, options });
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') {
            return response({ sources: sourceSaved ? [{ id: 'overhead', profiles: ['low', 'high'] }] : [] }, 200, 'gateway.example');
        }
        if (url === '/ops/cameras/network') {
            assert.equal(options.method, 'POST');
            sourceSaved = true;
            return response({ camera: { id: 'overhead', profiles: ['low', 'high'] } }, 201);
        }
        if (url === '/ops/cameras/labs/12/5') return response({ cameras: assignmentSaved
            ? [{ id: 'overhead', label: 'Overhead view' }] : [] });
        if (url === '/ops/cameras/labs/12/5/overhead') {
            assert.equal(options.method, 'PUT');
            assignmentSaved = true;
            return response(null, 204);
        }
        throw new Error(`Unexpected fetch ${url}`);
    });

    const form = elements.get('lmCameraNetworkForm');
    elements.get('lmCameraNetworkId').value = 'overhead';
    elements.get('lmCameraNetworkLow').value = 'rtsp://operator:secret@192.168.10.44/live/sub';
    elements.get('lmCameraNetworkHigh').value = 'rtsp://operator:secret@192.168.10.44/live/main';
    await form.listeners.submit({ preventDefault() {} });

    const saveCall = calls.find(call => call.url === '/ops/cameras/network');
    assert.ok(saveCall, 'the source form works before any target laboratory is selected');
    assert.deepEqual(JSON.parse(saveCall.options.body), {
        camera: 'overhead',
        profiles: {
            low: 'rtsp://operator:secret@192.168.10.44/live/sub',
            high: 'rtsp://operator:secret@192.168.10.44/live/main',
        },
    });
    assert.equal(elements.get('lmCameraSourceRows').children.length, 1);
    assert.equal(elements.get('lmCameraLab').value, '');
    assert.equal(calls.some(call => call.url.startsWith('/ops/cameras/stations/')), false);
    assert.equal(calls.some(call => call.url === '/ops/cameras/labs/12/5'), false);

    const lab = elements.get('lmCameraLab');
    lab.value = '12/5';
    await lab.listeners.change();
    elements.get('lmCameraSource').value = 'overhead';
    elements.get('lmCameraLabel').value = 'Overhead view';
    await elements.get('lmCameraForm').listeners.submit({ preventDefault() {} });

    const assignmentCall = calls.find(call => call.url === '/ops/cameras/labs/12/5/overhead');
    assert.ok(assignmentCall);
    assert.deepEqual(JSON.parse(assignmentCall.options.body), { label: 'Overhead view' });
    assert.equal(elements.get('lmCameraRows').children.length, 1);
});

test('the assignment form offers another source while cameras are already assigned', async () => {
    const elements = await start(async url => {
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [
            { id: 'drone-view', profiles: ['low'], origin: 'gateway' },
            { id: 'pump-room', profiles: ['low', 'high'], origin: 'gateway' },
        ] }, 200, 'gateway.example');
        if (url === '/ops/cameras/labs/12/5') return response({ cameras: [
            { id: 'drone-view', label: 'Lab View' },
        ] });
        throw new Error(`Unexpected fetch ${url}`);
    });

    const lab = elements.get('lmCameraLab');
    lab.value = '12/5';
    await lab.listeners.change();

    const form = elements.get('lmCameraForm');
    const source = elements.get('lmCameraSource');
    assert.equal(form.hidden, false);
    assert.deepEqual(source.options.map(option => option.value), ['', 'pump-room']);
    assert.equal(source.disabled, false);
    assert.equal(elements.get('lmCameraAssign').disabled, false);
    assert.equal(elements.get('lmCameraRows').children[0].cells[0].textContent, 'Lab View');
});

test('the assignment form stays visible when all saved sources are already linked', async () => {
    const elements = await start(async url => {
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [
            { id: 'drone-view', profiles: ['low'], origin: 'gateway' },
        ] }, 200, 'gateway.example');
        if (url === '/ops/cameras/labs/12/5') return response({ cameras: [
            { id: 'drone-view', label: 'Lab View' },
        ] });
        throw new Error(`Unexpected fetch ${url}`);
    });

    const lab = elements.get('lmCameraLab');
    lab.value = '12/5';
    await lab.listeners.change();

    assert.equal(elements.get('lmCameraForm').hidden, false);
    assert.equal(elements.get('lmCameraSource').disabled, true);
    assert.equal(elements.get('lmCameraSource').options[0].text, 'All saved sources are already assigned');
    assert.equal(elements.get('lmCameraAssign').disabled, true);
    assert.match(elements.get('lmCameraAssignmentStatus').textContent, /Add another source above/);
});

test('a Station camera is saved as a source without assigning it to the Station laboratory', async () => {
    const calls = [];
    let sourceSaved = false;
    const elements = await start(async (url, options = {}) => {
        calls.push({ url, options });
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') {
            return response({ sources: sourceSaved ? [{ id: 'workbench', profiles: ['low'] }] : [] }, 200, 'gateway.example');
        }
        if (url === '/ops/cameras/stations/labs/12/5/sources') {
            return response({ cameras: [{ id: 'workbench', profiles: ['low'] }] });
        }
        if (url === '/ops/cameras/stations/labs/12/5/cameras/workbench/import') {
            assert.equal(options.method, 'POST');
            assert.equal(options.body, undefined);
            sourceSaved = true;
            return response({ camera: { id: 'workbench', profiles: ['low'] } }, 201);
        }
        throw new Error(`Unexpected fetch ${url}`);
    });

    const stationLab = elements.get('lmCameraStationLab');
    stationLab.value = '12/5';
    await stationLab.listeners.change();
    const row = elements.get('lmCameraStationRows').children[0];
    const saveButton = row.cells[2].children[0];
    assert.equal(saveButton.textContent, 'Save source to Gateway');
    await saveButton.listeners.click();

    assert.ok(calls.some(call => call.url === '/ops/cameras/stations/labs/12/5/cameras/workbench/import'));
    assert.equal(elements.get('lmCameraLab').value, '', 'the destination lab remains unselected');
    assert.equal(elements.get('lmCameraSourceRows').children.length, 1);
    assert.equal(calls.some(call => call.url === '/ops/cameras/labs/12/5'), false);
});

test('the Station source box shows the exact inventory error while IP source configuration remains available', async () => {
    const elements = await start(async url => {
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [] }, 200, 'gateway.example');
        if (url === '/ops/cameras/stations/labs/12/5/sources') {
            return response({ error: 'Station camera command failed (exit code 2): inventory command is missing.',
                code: 'STATION_CAMERA_COMMAND_FAILED', transport: 'ssh' }, 503);
        }
        throw new Error(`Unexpected fetch ${url}`);
    });

    const stationLab = elements.get('lmCameraStationLab');
    stationLab.value = '12/5';
    await stationLab.listeners.change();

    assert.match(elements.get('lmCameraStationStatus').textContent, /inventory command is missing/);
    assert.match(elements.get('lmCameraSourceStatus').textContent, /No camera sources configured/);
    assert.equal(elements.get('lmCameraNetworkForm').hidden, false);
});

test('Lab Manager reports a failed relay separately from an empty source catalog and keeps both lab selectors', async () => {
    const elements = await start(async url => {
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({}, 503);
        throw new Error(`Unexpected fetch ${url}`);
    });

    assert.equal(elements.get('lmCameraLab').options.length, 2);
    assert.equal(elements.get('lmCameraStationLab').options.length, 2);
    assert.match(elements.get('lmCameraSourceStatus').textContent, /Gateway camera relay is unavailable/);
    assert.match(elements.get('lmCameraSourceStatus').textContent, /HTTP 503/);
    assert.doesNotMatch(elements.get('lmCameraSourceStatus').textContent, /No camera sources configured/);
    assert.equal(elements.get('lmCameraNetworkForm').hidden, false);
});

test('destination and Station selectors each retain the full physical lab catalog', async () => {
    const elements = await start(async url => {
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [] }, 200, 'gateway.example');
        throw new Error(`Unexpected fetch ${url}`);
    });

    const destinationOptions = elements.get('lmCameraLab').options;
    const stationOptions = elements.get('lmCameraStationLab').options;
    assert.deepEqual(destinationOptions.map(option => option.value), ['', '12/5']);
    assert.deepEqual(stationOptions.map(option => option.value), ['', '12/5']);
    assert.notEqual(destinationOptions[1], stationOptions[1], 'each select must own its option nodes');
});

test('camera source setup remains independent when the physical laboratory catalog is unavailable', async () => {
    const elements = await start(async url => {
        if (url === '/lab-admin/labs') return response({}, 503);
        if (url === '/ops/cameras/sources') return response({ sources: [{ id: 'scope', profiles: ['low'] }] }, 200, 'gateway.example');
        throw new Error(`Unexpected fetch ${url}`);
    });

    assert.match(elements.get('lmCameraAssignmentStatus').textContent, /Physical laboratory catalog is unavailable/);
    assert.equal(elements.get('lmCameraLab').disabled, true);
    assert.equal(elements.get('lmCameraSourceRows').children.length, 1);
    assert.equal(elements.get('lmCameraNetworkForm').hidden, false);
});

test('an empty Station inventory is successful and is separate from the Gateway camera sources', async () => {
    const elements = await start(async url => {
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [] }, 200, 'gateway.example');
        if (url === '/ops/cameras/stations/labs/12/5/sources') return response({ cameras: [] });
        throw new Error(`Unexpected fetch ${url}`);
    });

    const stationLab = elements.get('lmCameraStationLab');
    stationLab.value = '12/5';
    await stationLab.listeners.change();

    assert.match(elements.get('lmCameraStationStatus').textContent, /No cameras are configured on this Station/);
    assert.match(elements.get('lmCameraSourceStatus').textContent, /No camera sources configured/);
});

test('the Gateway editor loads URLs on demand and updates only changed profiles', async () => {
    const calls = [];
    const elements = await start(async (url, options = {}) => {
        calls.push({ url, options });
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [
            { id: 'pump-room', profiles: ['low', 'high'], origin: 'gateway' },
            { id: 'workbench', profiles: ['low'], origin: 'station' },
        ] }, 200, 'gateway.example');
        if (url === '/ops/cameras/sources/pump-room' && !options.method) return response({
            camera: 'pump-room',
            profiles: {
                low: 'rtsp://operator:original-secret@192.168.20.44:554/live/sub',
                high: 'rtsps://operator:original-secret@192.168.20.44:554/live/main',
            },
        });
        if (url === '/ops/cameras/network/pump-room' && options.method === 'PATCH') {
            return response({ camera: { id: 'pump-room', profiles: ['low', 'high'] } });
        }
        throw new Error(`Unexpected fetch ${url}`);
    });

    const sourceRows = elements.get('lmCameraSourceRows').children;
    assert.equal(elements.get('lmCameraSourceStatus').textContent, '', 'the saved-source count banner is omitted');
    const gatewayActions = sourceRows[0].cells[3].children;
    assert.deepEqual(gatewayActions.map(button => button.textContent), ['Edit', 'Delete']);
    assert.equal(sourceRows[1].cells[3].children.length, 0, 'Station sources cannot be edited from this form');

    await gatewayActions[0].listeners.click();
    const detailRequest = calls.find(call => call.url === '/ops/cameras/sources/pump-room');
    assert.equal(detailRequest.options.cache, 'no-store');
    assert.equal(elements.get('lmCameraNetworkId').value, 'pump-room');
    assert.equal(elements.get('lmCameraNetworkId').readOnly, true);
    assert.equal(elements.get('lmCameraNetworkLow').value,
        'rtsp://operator:original-secret@192.168.20.44:554/live/sub');
    assert.equal(elements.get('lmCameraNetworkHigh').value,
        'rtsps://operator:original-secret@192.168.20.44:554/live/main');
    assert.equal(elements.get('lmCameraNetworkLow').required, false);
    assert.equal(elements.get('lmCameraNetworkHigh').required, false);
    assert.equal(elements.get('lmCameraNetworkCancel').hidden, false);
    assert.equal(elements.get('lmCameraNetworkAdd').textContent, 'Update camera source');

    elements.get('lmCameraNetworkHigh').value = 'rtsps://operator:new-secret@192.168.20.45:322/live/main';
    await elements.get('lmCameraNetworkForm').listeners.submit({ preventDefault() {} });

    const update = calls.find(call => call.options.method === 'PATCH');
    assert.equal(update.url, '/ops/cameras/network/pump-room');
    assert.equal(update.options.headers['X-Camera-Request'], '1');
    assert.deepEqual(JSON.parse(update.options.body), {
        profiles: { high: 'rtsps://operator:new-secret@192.168.20.45:322/live/main' },
    });
    assert.equal(elements.get('lmCameraNetworkId').readOnly, false);
    assert.equal(elements.get('lmCameraNetworkCancel').hidden, true);
    assert.match(elements.get('lmCameraSourceStatus').textContent, /source updated/i);
});

test('only Gateway-managed IP sources can be deleted, and deletion removes their inventory entry', async () => {
    const calls = [];
    let gatewaySourceExists = true;
    const confirmations = [];
    const elements = await start(async (url, options = {}) => {
        calls.push({ url, options });
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [
            ...(gatewaySourceExists ? [{ id: 'pump-room', profiles: ['low', 'high'], origin: 'gateway' }] : []),
            { id: 'workbench', profiles: ['low'], origin: 'station' },
            { id: 'legacy-bench', profiles: ['low'], origin: 'static' },
        ] }, 200, 'gateway.example');
        if (url === '/ops/cameras/sources/pump-room' && options.method === 'DELETE') {
            gatewaySourceExists = false;
            return response({ camera: 'pump-room', removedAssignments: 1 });
        }
        throw new Error(`Unexpected fetch ${url}`);
    }, message => { confirmations.push(message); return true; });

    const rows = elements.get('lmCameraSourceRows').children;
    assert.equal(rows.length, 3);
    assert.deepEqual(rows[0].cells[3].children.map(button => button.textContent), ['Edit', 'Delete']);
    assert.equal(rows[1].cells[3].children.length, 0, 'Station-managed source has no delete action');
    assert.equal(rows[2].cells[3].children.length, 0, 'static source has no delete action');

    await rows[0].cells[3].children[1].listeners.click();

    const deletion = calls.find(call => call.url === '/ops/cameras/sources/pump-room');
    assert.equal(deletion.options.method, 'DELETE');
    assert.equal(deletion.options.headers['X-Camera-Request'], '1');
    assert.match(confirmations[0], /all laboratories/i);
    assert.equal(elements.get('lmCameraSourceRows').children.length, 2);
    assert.match(elements.get('lmCameraSourceStatus').textContent, /deleted/i);
});

test('canceling a source deletion leaves it configured', async () => {
    const calls = [];
    const elements = await start(async (url, options = {}) => {
        calls.push({ url, options });
        if (url === '/lab-admin/labs') return response(labs());
        if (url === '/ops/cameras/sources') return response({ sources: [
            { id: 'pump-room', profiles: ['low'], origin: 'gateway' },
        ] }, 200, 'gateway.example');
        throw new Error(`Unexpected fetch ${url}`);
    }, () => false);

    const deleteButton = elements.get('lmCameraSourceRows').children[0].cells[3].children
        .find(button => button.textContent === 'Delete');
    await deleteButton.listeners.click();

    assert.equal(calls.some(call => call.options.method === 'DELETE'), false);
    assert.equal(elements.get('lmCameraSourceRows').children.length, 1);
});
