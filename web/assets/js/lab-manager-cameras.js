document.addEventListener('DOMContentLoaded', () => {
    const root = '/ops/cameras/';
    const get = id => document.getElementById(`lmCamera${id}`);
    const lab = get('Lab');
    if (!lab) return;
    const status = get('Status');
    const form = get('Form');
    const rows = get('Rows');
    const stationSection = get('StationSection');
    const stationStatus = get('StationStatus');
    const stationTable = get('StationSources');
    const stationRows = get('StationRows');
    const source = get('Source');
    const label = get('Label');
    const assign = get('Assign');
    const networkSection = get('NetworkSection');
    const networkForm = get('NetworkForm');
    const networkId = get('NetworkId');
    const networkLabel = get('NetworkLabel');
    const networkLow = get('NetworkLow');
    const networkHigh = get('NetworkHigh');
    const networkAdd = get('NetworkAdd');
    const refresh = get('Refresh');
    let sources = [];
    let stationSources = [];
    let generation = 0;
    let busy = false;
    let relayError = '';

    async function request(url, options) {
        let response;
        try {
            response = await fetch(url, { cache: 'no-store', ...options });
        } catch (error) {
            error.url = url;
            throw error;
        }
        if (!response.ok) {
            let payload = {};
            try { payload = await response.json(); } catch { /* Upstream may return a non-JSON error. */ }
            const error = new Error(payload.error || `Camera request failed (${response.status})`);
            error.status = response.status;
            error.url = url;
            error.code = payload.code;
            error.detail = payload.error;
            error.transport = payload.transport;
            throw error;
        }
        if (response.status === 204) return null;
        const payload = await response.json();
        if (url === `${root}sources`) payload.gatewayId = response.headers.get('X-Camera-Gateway-ID');
        return payload;
    }

    function errorMessage(error) {
        if (error.url === '/lab-admin/labs' && !error.detail) {
            const statusCode = error.status ? ` (HTTP ${error.status})` : '';
            return `Physical laboratory catalog is unavailable${statusCode}.`;
        }
        const relayRequest = error.url && error.url.startsWith(root) && !error.url.startsWith(`${root}stations/`);
        if (relayRequest && (!error.detail || error.detail === 'Camera relay or source is unavailable.')) {
            if (error.status === 503 || error.status === 502 || !error.status) {
                const statusCode = error.status ? ` (HTTP ${error.status})` : '';
                return `Gateway camera relay is unavailable${statusCode}. Check that camera-relay is running and can read its MediaMTX configuration.`;
            }
            if (error.status === 404) {
                return 'Gateway camera relay endpoint not found (HTTP 404). Check that the cameras profile and OpenResty routes are enabled.';
            }
            if (error.status) return `Gateway camera relay request failed (HTTP ${error.status}).`;
        }
        if (error.detail) return error.detail;
        if (error.status === 401 || error.status === 403) return 'Lab Manager access is required.';
        if (error.status === 409) return 'This laboratory already has six cameras.';
        return 'The camera settings could not be loaded or saved.';
    }

    function stationErrorMessage(error) {
        if (error.detail) {
            const transport = error.transport ? ` (${error.transport.toUpperCase()})` : '';
            return `${error.detail}${transport}`;
        }
        if (error.code === 'STATION_NOT_MAPPED') return 'No Lab Station is mapped to this lab in Operations.';
        if (error.code === 'CAMERA_LAB_CHANGED') return 'The lab connection changed. Refresh Lab Manager and try again.';
        if (error.status === 404) return 'No Lab Station is mapped to this lab in Operations.';
        return `Station camera inventory request failed (${error.status || 'network error'}).`;
    }

    function renderAssignments(cameras) {
        rows.replaceChildren();
        for (const camera of cameras) {
            const row = rows.insertRow();
            row.insertCell().textContent = camera.label;
            row.insertCell().textContent = camera.id;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'ghost-btn';
            remove.textContent = 'Remove';
            remove.setAttribute('aria-label', `Remove ${camera.label}`);
            remove.addEventListener('click', () => changeAssignment(camera.id, 'DELETE'));
            row.insertCell().append(remove);
        }
        get('Assignments').hidden = !cameras.length;
        const available = sources.filter(item => !cameras.some(camera => camera.id === item.id));
        source.replaceChildren(...available.map(item => new Option(item.id, item.id)));
        form.hidden = !available.length;
        status.textContent = cameras.length ? '' : 'No cameras assigned to this laboratory.';
        if (relayError) status.textContent = relayError;
        else if (!sources.length) status.textContent = 'No camera sources configured in the relay. Add a Gateway-reachable IP camera below or import one from Lab Station.';
    }

    function renderStationSources(cameras, assignments) {
        stationSources = cameras;
        stationRows.replaceChildren();
        const assigned = new Map(assignments.map(camera => [camera.id, camera.label]));
        for (const camera of cameras) {
            const row = stationRows.insertRow();
            row.insertCell().textContent = camera.id;
            row.insertCell().textContent = camera.profiles.join(', ');
            const controls = document.createElement('div');
            controls.className = 'camera-station-import-controls';
            const cameraLabel = document.createElement('input');
            cameraLabel.type = 'text';
            cameraLabel.maxLength = 80;
            cameraLabel.value = assigned.get(camera.id) || camera.id;
            cameraLabel.setAttribute('aria-label', `Label for ${camera.id}`);
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'primary-btn';
            button.textContent = 'Import and assign';
            button.addEventListener('click', () => importStationCamera(camera, cameraLabel, button));
            controls.append(cameraLabel, button);
            row.insertCell().append(controls);
        }
        stationTable.hidden = !cameras.length;
        stationStatus.textContent = cameras.length
            ? 'Configured cameras found on the Station. Choose a label and import one to this laboratory.'
            : 'No cameras are configured on the Station. Add a Gateway-reachable IP camera above, or configure USB or Station-only cameras on the Station first.';
    }

    async function loadAssignments() {
        const current = ++generation;
        form.hidden = true;
        get('Assignments').hidden = true;
        if (!lab.value) {
            const selectionMessage = lab.options.length > 1 ? 'Select a physical laboratory.' : 'No physical laboratories found.';
            status.textContent = relayError ? `${relayError} ${selectionMessage}` : selectionMessage;
            stationSection.hidden = true;
            networkSection.hidden = true;
            return;
        }
        status.textContent = 'Loading camera assignments…';
        stationSection.hidden = false;
        networkSection.hidden = false;
        stationStatus.textContent = 'Checking the Station camera inventory…';
        const [labId, connectionId] = lab.value.split('/');
        const [assignmentResult, stationResult] = await Promise.allSettled([
            request(`${root}labs/${lab.value}`),
            request(`${root}stations/labs/${labId}/${connectionId}/sources`),
        ]);
        if (current !== generation) return;
        const assignments = assignmentResult.status === 'fulfilled' ? assignmentResult.value.cameras : [];
        if (assignmentResult.status === 'fulfilled') {
            renderAssignments(assignments);
        } else {
            status.textContent = relayError || errorMessage(assignmentResult.reason);
        }
        if (stationResult.status === 'fulfilled') {
            renderStationSources(stationResult.value.cameras, assignments);
        } else {
            stationSources = [];
            stationRows.replaceChildren();
            stationTable.hidden = true;
            stationStatus.textContent = stationErrorMessage(stationResult.reason);
        }
    }

    async function load() {
        ++generation;
        const selected = lab.value;
        relayError = '';
        sources = [];
        refresh.disabled = true;
        lab.disabled = true;
        form.hidden = true;
        get('Assignments').hidden = true;
        networkSection.hidden = true;
        stationSection.hidden = true;
        status.textContent = 'Loading laboratories and camera sources…';
        try {
            const [catalogResult, inventoryResult] = await Promise.allSettled([
                request('/lab-admin/labs'), request(`${root}sources`),
            ]);
            if (catalogResult.status === 'rejected') {
                lab.replaceChildren(new Option('Physical laboratory catalog unavailable', ''));
                lab.disabled = true;
                status.textContent = errorMessage(catalogResult.reason);
                return;
            }
            const catalog = catalogResult.value;
            if (inventoryResult.status === 'fulfilled') {
                sources = inventoryResult.value.sources;
            } else {
                relayError = errorMessage(inventoryResult.reason);
            }
            const gatewayId = inventoryResult.status === 'fulfilled'
                ? inventoryResult.value.gatewayId
                : window.location.host;
            const options = [new Option('Select a physical laboratory', '')];
            for (const item of catalog.labs || []) {
                const id = String(item.labId ?? '');
                const connection = /^guac:id:([1-9][0-9]{0,9})$/.exec(item.accessKey || '');
                if (!/^[1-9][0-9]{0,77}$/.test(id) || Number(item.resourceType) === 1 || !connection
                    || Number(connection[1]) > 2147483647) continue;
                if (!URL.canParse(item.accessURI) || new URL(item.accessURI).host !== gatewayId) continue;
                const name = item.title || item.name || `Lab ${id}`;
                options.push(new Option(`${name} (#${id})`, `${id}/${connection[1]}`));
            }
            lab.replaceChildren(...options);
            lab.value = options.some(option => option.value === selected) ? selected : '';
            lab.disabled = options.length <= 1;
            await loadAssignments();
        } catch (error) {
            status.textContent = errorMessage(error);
        } finally {
            refresh.disabled = false;
        }
    }

    async function changeAssignment(camera, method, data) {
        if (busy || !lab.value || !camera) return;
        busy = true;
        lab.disabled = true;
        assign.disabled = true;
        refresh.disabled = true;
        try {
            await request(`${root}labs/${lab.value}/${camera}`, {
                method,
                headers: { 'X-Camera-Request': '1', 'Content-Type': 'application/json' },
                ...(data ? { body: JSON.stringify(data) } : {}),
            });
            label.value = '';
            await loadAssignments();
        } catch (error) {
            status.textContent = errorMessage(error);
        } finally {
            lab.disabled = false;
            assign.disabled = false;
            refresh.disabled = false;
            busy = false;
        }
    }

    async function importStationCamera(camera, cameraLabel, button) {
        if (busy || !lab.value || !camera) return;
        const [labId, connectionId] = lab.value.split('/');
        if (!cameraLabel.value.trim()) {
            stationStatus.textContent = 'Enter a label for this camera.';
            cameraLabel.focus();
            return;
        }
        busy = true;
        lab.disabled = true;
        refresh.disabled = true;
        button.disabled = true;
        stationStatus.textContent = `Importing ${camera.id} from the Station…`;
        try {
            await request(`${root}stations/labs/${labId}/${connectionId}/cameras/${camera.id}/import`, {
                method: 'POST',
                headers: { 'X-Camera-Request': '1', 'Content-Type': 'application/json' },
                body: JSON.stringify({ label: cameraLabel.value.trim() }),
            });
            await load();
        } catch (error) {
            stationStatus.textContent = error.status === 409
                ? 'The lab connection changed or already has six cameras. Refresh and try again.'
                : error.status === 422
                    ? 'The Station camera source is invalid. Check its camera configuration.'
                    : error.status === 404
                        ? 'This camera is no longer configured on the mapped Station. Refresh the list.'
                        : 'The camera could not be imported. Check the Station connection and Gateway relay.';
        } finally {
            lab.disabled = false;
            refresh.disabled = false;
            button.disabled = false;
            busy = false;
        }
    }

    async function addNetworkCamera(event) {
        event.preventDefault();
        if (busy || !lab.value) return;
        const camera = networkId.value.trim();
        const cameraLabel = networkLabel.value.trim();
        const low = networkLow.value.trim();
        const high = networkHigh.value.trim();
        if (!camera || !cameraLabel || !low) {
            status.textContent = 'Enter a camera ID, label and low-profile RTSP URL.';
            return;
        }
        const [labId, connectionId] = lab.value.split('/');
        const profiles = { low };
        if (high) profiles.high = high;
        busy = true;
        lab.disabled = true;
        refresh.disabled = true;
        networkAdd.disabled = true;
        status.textContent = `Adding ${camera} and assigning it to this laboratory…`;
        try {
            await request(`${root}network`, {
                method: 'POST',
                headers: { 'X-Camera-Request': '1', 'Content-Type': 'application/json' },
                body: JSON.stringify({ camera, lab: labId, connection: connectionId, label: cameraLabel, profiles }),
            });
            networkForm.reset();
            await load();
        } catch (error) {
            status.textContent = errorMessage(error);
        } finally {
            lab.disabled = false;
            refresh.disabled = false;
            networkAdd.disabled = false;
            busy = false;
        }
    }

    form.addEventListener('submit', event => {
        event.preventDefault();
        if (label.value.trim()) void changeAssignment(source.value, 'PUT', { label: label.value.trim() });
    });
    networkForm.addEventListener('submit', addNetworkCamera);
    lab.addEventListener('change', loadAssignments);
    refresh.addEventListener('click', load);
    document.addEventListener('lab-manager:tab-activated', event => {
        if (event.detail.tab === 'cameras' && event.detail.firstActivation) void load();
    });
});
