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
        'StationSection', 'StationStatus', 'StationSources', 'StationRows'];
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
});
