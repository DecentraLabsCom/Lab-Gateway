document.addEventListener('DOMContentLoaded', () => {
    const root = '/ops/cameras/';
    const maximumCamerasPerLab = 6;
    const get = id => document.getElementById(`lmCamera${id}`);
    const sourceStatus = get('SourceStatus');
    const sourceTable = get('Sources');
    const sourceRows = get('SourceRows');
    const sourceRefresh = get('SourceRefresh');
    const networkForm = get('NetworkForm');
    const networkId = get('NetworkId');
    const networkLow = get('NetworkLow');
    const networkHigh = get('NetworkHigh');
    const networkAdd = get('NetworkAdd');
    const networkCancel = get('NetworkCancel');
    const stationLab = get('StationLab');
    const stationStatus = get('StationStatus');
    const stationTable = get('StationSources');
    const stationRows = get('StationRows');
    const assignmentStatus = get('AssignmentStatus');
    const assignmentRefresh = get('AssignmentRefresh');
    const lab = get('Lab');
    const assignmentsTable = get('Assignments');
    const rows = get('Rows');
    const form = get('Form');
    const source = get('Source');
    const label = get('Label');
    const assign = get('Assign');
    if (!lab || !stationLab || !sourceStatus) return;

    let sources = [];
    let assignments = [];
    let sourceError = '';
    let catalogError = '';
    let generation = 0;
    let stationGeneration = 0;
    let assignmentGeneration = 0;
    let busy = false;
    let editingSource = '';
    let editingProfileValues = null;

    function setRefreshDisabled(disabled) {
        sourceRefresh.disabled = disabled;
        assignmentRefresh.disabled = disabled;
    }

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
        if (error.status === 409 && error.url && error.url.startsWith(`${root}labs/`)) {
            return 'This laboratory already has six cameras.';
        }
        if (error.status === 409) return 'The camera source conflicts with an existing source.';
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

    function renderSources() {
        sourceRows.replaceChildren();
        for (const camera of sources) {
            const row = sourceRows.insertRow();
            row.insertCell().textContent = camera.id;
            row.insertCell().textContent = camera.profiles.join(', ');
            row.insertCell().textContent = camera.origin === 'gateway' ? 'Gateway'
                : camera.origin === 'station' ? 'Lab Station'
                    : camera.origin === 'static' ? 'Static MediaMTX' : 'Unknown';
            const actions = row.insertCell();
            if (camera.origin === 'gateway') {
                const edit = document.createElement('button');
                edit.type = 'button';
                edit.className = 'ghost-btn';
                edit.textContent = 'Edit';
                edit.setAttribute('aria-label', `Edit Gateway camera source ${camera.id}`);
                edit.addEventListener('click', () => editNetworkSource(camera.id));
                actions.append(edit);

                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'ghost-btn';
                remove.textContent = 'Delete';
                remove.setAttribute('aria-label', `Delete Gateway camera source ${camera.id}`);
                remove.addEventListener('click', () => deleteSource(camera.id));
                actions.append(remove);
            }
        }
        sourceTable.hidden = !sources.length;
        if (sourceError) {
            sourceStatus.textContent = sourceError;
        } else if (!sources.length) {
            sourceStatus.textContent = 'No camera sources configured in this Gateway yet. Define an IP camera above or import one from a Lab Station below.';
        } else {
            sourceStatus.textContent = '';
        }
        updateAssignableSources();
    }

    function resetNetworkEditor() {
        editingSource = '';
        editingProfileValues = null;
        networkForm.reset();
        networkId.value = '';
        networkId.readOnly = false;
        networkLow.value = '';
        networkLow.required = true;
        networkHigh.value = '';
        networkHigh.required = false;
        networkAdd.textContent = 'Save camera source';
        if (networkCancel) networkCancel.hidden = true;
    }

    async function editNetworkSource(camera) {
        if (busy) return;
        busy = true;
        setRefreshDisabled(true);
        networkAdd.disabled = true;
        if (networkCancel) networkCancel.disabled = true;
        sourceStatus.textContent = `Loading ${camera} source details...`;
        try {
            const result = await request(`${root}sources/${encodeURIComponent(camera)}`);
            if (result.camera !== camera || !result.profiles || typeof result.profiles.low !== 'string'
                || (result.profiles.high !== undefined && typeof result.profiles.high !== 'string')) {
                throw new Error('Camera source details could not be loaded.');
            }
            editingSource = camera;
            editingProfileValues = { low: result.profiles.low, high: result.profiles.high || '' };
            networkForm.reset();
            networkId.value = camera;
            networkId.readOnly = true;
            networkLow.value = result.profiles.low;
            networkLow.required = false;
            networkHigh.value = result.profiles.high || '';
            networkHigh.required = false;
            networkAdd.textContent = 'Update camera source';
            if (networkCancel) networkCancel.hidden = false;
            sourceStatus.textContent = `Editing ${camera}. Change the RTSP profile URLs and save the source.`;
            networkForm.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
            networkLow.focus();
        } catch (error) {
            sourceStatus.textContent = errorMessage(error);
        } finally {
            setRefreshDisabled(false);
            networkAdd.disabled = false;
            if (networkCancel) networkCancel.disabled = false;
            busy = false;
        }
    }

    async function deleteSource(camera) {
        if (busy || !camera || !window.confirm(
            `Delete Gateway camera source ${camera}? This also removes it from all laboratories and closes its active streams.`,
        )) return;
        busy = true;
        setRefreshDisabled(true);
        sourceStatus.textContent = `Deleting ${camera}...`;
        try {
            const result = await request(`${root}sources/${encodeURIComponent(camera)}`, {
                method: 'DELETE',
                headers: { 'X-Camera-Request': '1' },
            });
            await loadSources();
            if (lab.value) await loadAssignments();
            const count = Number(result.removedAssignments) || 0;
            sourceStatus.textContent = `${camera} source deleted and removed from ${count} laboratory assignment${count === 1 ? '' : 's'}.`;
        } catch (error) {
            sourceStatus.textContent = errorMessage(error);
        } finally {
            setRefreshDisabled(false);
            busy = false;
        }
    }

    function updateAssignableSources() {
        const available = sources.filter(item => !assignments.some(camera => camera.id === item.id));
        const selected = source.value;
        const prompt = !lab.value ? 'Select a destination laboratory'
            : assignments.length >= maximumCamerasPerLab ? 'Laboratory camera limit reached'
                : !sources.length ? 'No saved camera sources'
                    : !available.length ? 'All saved sources are already assigned'
                        : 'Select an unassigned camera source';
        source.replaceChildren(new Option(prompt, ''), ...available.map(item => new Option(item.id, item.id)));
        source.value = available.some(item => item.id === selected) ? selected : '';
        const canAssign = Boolean(lab.value) && available.length > 0
            && assignments.length < maximumCamerasPerLab && !busy;
        source.disabled = !canAssign;
        label.disabled = !canAssign;
        assign.disabled = !canAssign;
        form.hidden = !lab.value;
        return available;
    }

    function renderAssignments() {
        rows.replaceChildren();
        for (const camera of assignments) {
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
        assignmentsTable.hidden = !assignments.length;
        const available = updateAssignableSources();
        if (sourceError) assignmentStatus.textContent = sourceError;
        else if (assignments.length >= maximumCamerasPerLab) {
            assignmentStatus.textContent = 'This laboratory has reached the six-camera limit.';
        } else if (assignments.length && sources.length && !available.length) {
            assignmentStatus.textContent = 'All saved camera sources are already assigned here. Add another source above to assign an additional camera.';
        } else if (assignments.length) assignmentStatus.textContent = '';
        else if (!sources.length) assignmentStatus.textContent = 'No saved camera sources are available to assign yet.';
        else assignmentStatus.textContent = 'No cameras are assigned to this laboratory.';
    }

    function renderStationSources(cameras) {
        stationRows.replaceChildren();
        for (const camera of cameras) {
            const row = stationRows.insertRow();
            row.insertCell().textContent = camera.id;
            row.insertCell().textContent = camera.profiles.join(', ');
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'primary-btn';
            button.textContent = 'Save source to Gateway';
            button.addEventListener('click', () => saveStationSource(camera, button));
            row.insertCell().append(button);
        }
        stationTable.hidden = !cameras.length;
        stationStatus.textContent = cameras.length
            ? 'Configured cameras found. Save a source to the Gateway; assign it to a destination laboratory in the second card.'
            : 'No cameras are configured on this Station. Configure USB or Station-only cameras there first.';
    }

    function makeLabOptions(catalog, gatewayId) {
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
        return options;
    }

    function fillLabSelector(select, options, selected) {
        const ownedOptions = options.map(option => new Option(option.text, option.value));
        select.replaceChildren(...ownedOptions);
        select.value = ownedOptions.some(option => option.value === selected) ? selected : '';
        select.disabled = ownedOptions.length <= 1;
    }

    async function load() {
        const current = ++generation;
        const selectedStation = stationLab.value;
        const selectedLab = lab.value;
        setRefreshDisabled(true);
        sourceStatus.textContent = 'Loading saved camera sources...';
        assignmentStatus.textContent = 'Loading physical laboratories...';
        const [catalogResult, inventoryResult] = await Promise.allSettled([
            request('/lab-admin/labs'), request(`${root}sources`),
        ]);
        if (current !== generation) return;

        sourceError = '';
        sources = [];
        if (inventoryResult.status === 'fulfilled') {
            sources = inventoryResult.value.sources;
        } else {
            sourceError = errorMessage(inventoryResult.reason);
        }
        renderSources();

        if (catalogResult.status === 'fulfilled') {
            catalogError = '';
            const gatewayId = inventoryResult.status === 'fulfilled'
                ? inventoryResult.value.gatewayId
                : window.location.host;
            const options = makeLabOptions(catalogResult.value, gatewayId);
            fillLabSelector(lab, options, selectedLab);
            fillLabSelector(stationLab, options, selectedStation);
            assignmentStatus.textContent = lab.value ? 'Loading camera assignments...' : 'Select a destination laboratory to manage its assignments.';
        } else {
            catalogError = errorMessage(catalogResult.reason);
            fillLabSelector(lab, [new Option('Physical laboratory catalog unavailable', '')], '');
            fillLabSelector(stationLab, [new Option('Physical laboratory catalog unavailable', '')], '');
            assignmentStatus.textContent = catalogError;
            stationStatus.textContent = 'Select a source Station to import its configured cameras.';
        }

        setRefreshDisabled(false);
        if (stationLab.value) await loadStationSources();
        else {
            stationTable.hidden = true;
            stationStatus.textContent = 'Select a source Station only if you need to import USB or Station-only cameras.';
        }
        if (lab.value) await loadAssignments();
        else {
            assignments = [];
            rows.replaceChildren();
            assignmentsTable.hidden = true;
            updateAssignableSources();
            if (catalogError) assignmentStatus.textContent = catalogError;
            else assignmentStatus.textContent = 'Select a destination laboratory to manage its assignments.';
        }
    }

    async function loadStationSources() {
        const current = ++stationGeneration;
        if (!stationLab.value) {
            stationTable.hidden = true;
            stationStatus.textContent = 'Select a source Station only if you need to import USB or Station-only cameras.';
            return;
        }
        const [labId, connectionId] = stationLab.value.split('/');
        stationTable.hidden = true;
        stationStatus.textContent = 'Checking the selected Station camera inventory...';
        try {
            const result = await request(`${root}stations/labs/${labId}/${connectionId}/sources`);
            if (current !== stationGeneration) return;
            renderStationSources(result.cameras);
        } catch (error) {
            if (current !== stationGeneration) return;
            stationStatus.textContent = stationErrorMessage(error);
        }
    }

    async function loadAssignments() {
        const current = ++assignmentGeneration;
        if (!lab.value) {
            assignments = [];
            rows.replaceChildren();
            assignmentsTable.hidden = true;
            updateAssignableSources();
            assignmentStatus.textContent = catalogError || 'Select a destination laboratory to manage its assignments.';
            return;
        }
        assignmentStatus.textContent = 'Loading camera assignments...';
        form.hidden = true;
        const [labId, connectionId] = lab.value.split('/');
        try {
            const result = await request(`${root}labs/${labId}/${connectionId}`);
            if (current !== assignmentGeneration) return;
            assignments = result.cameras;
            renderAssignments();
        } catch (error) {
            if (current !== assignmentGeneration) return;
            assignments = [];
            rows.replaceChildren();
            assignmentsTable.hidden = true;
            source.disabled = true;
            label.disabled = true;
            assign.disabled = true;
            assignmentStatus.textContent = errorMessage(error);
        }
    }

    async function changeAssignment(camera, method, data) {
        if (busy || !lab.value || !camera) return;
        busy = true;
        lab.disabled = true;
        assign.disabled = true;
        setRefreshDisabled(true);
        try {
            const [labId, connectionId] = lab.value.split('/');
            await request(`${root}labs/${labId}/${connectionId}/${camera}`, {
                method,
                headers: { 'X-Camera-Request': '1', 'Content-Type': 'application/json' },
                ...(data ? { body: JSON.stringify(data) } : {}),
            });
            label.value = '';
            await loadAssignments();
        } catch (error) {
            assignmentStatus.textContent = errorMessage(error);
        } finally {
            lab.disabled = false;
            setRefreshDisabled(false);
            busy = false;
            updateAssignableSources();
        }
    }

    async function saveStationSource(camera, button) {
        if (busy || !stationLab.value || !camera) return;
        const [labId, connectionId] = stationLab.value.split('/');
        busy = true;
        stationLab.disabled = true;
        button.disabled = true;
        setRefreshDisabled(true);
        stationStatus.textContent = `Saving ${camera.id} as a Gateway source...`;
        try {
            await request(`${root}stations/labs/${labId}/${connectionId}/cameras/${camera.id}/import`, {
                method: 'POST',
                headers: { 'X-Camera-Request': '1' },
            });
            await loadSources();
            stationStatus.textContent = `${camera.id} is saved as a Gateway source. Assign it to a destination laboratory in the second card.`;
        } catch (error) {
            stationStatus.textContent = stationErrorMessage(error);
        } finally {
            stationLab.disabled = false;
            button.disabled = false;
            setRefreshDisabled(false);
            busy = false;
        }
    }

    async function loadSources() {
        sourceStatus.textContent = 'Loading saved camera sources...';
        try {
            const result = await request(`${root}sources`);
            sourceError = '';
            sources = result.sources;
        } catch (error) {
            sourceError = errorMessage(error);
            sources = [];
        }
        renderSources();
    }

    async function saveNetworkSource(event) {
        event.preventDefault();
        if (busy) return;
        const updating = Boolean(editingSource);
        const camera = editingSource || networkId.value.trim();
        const low = networkLow.value.trim();
        const high = networkHigh.value.trim();
        const profiles = {};
        if (updating) {
            if (low && low !== editingProfileValues?.low) profiles.low = low;
            if (high && high !== editingProfileValues?.high) profiles.high = high;
        } else {
            if (low) profiles.low = low;
            if (high) profiles.high = high;
        }
        if (!camera || (updating ? !Object.keys(profiles).length : !profiles.low)) {
            sourceStatus.textContent = updating
                ? 'Change at least one RTSP profile URL before saving.'
                : 'Enter a camera ID and low-profile RTSP URL.';
            return;
        }
        busy = true;
        setRefreshDisabled(true);
        networkAdd.disabled = true;
        if (networkCancel) networkCancel.disabled = true;
        sourceStatus.textContent = updating ? `Updating ${camera}...` : `Saving ${camera} as a Gateway source...`;
        try {
            await request(updating ? `${root}network/${encodeURIComponent(camera)}` : `${root}network`, {
                method: updating ? 'PATCH' : 'POST',
                headers: { 'X-Camera-Request': '1', 'Content-Type': 'application/json' },
                body: JSON.stringify(updating ? { profiles } : { camera, profiles }),
            });
            resetNetworkEditor();
            await loadSources();
            sourceStatus.textContent = updating
                ? `${camera} source updated. Unedited profiles were kept.`
                : `${camera} source saved.`;
        } catch (error) {
            sourceStatus.textContent = errorMessage(error);
        } finally {
            setRefreshDisabled(false);
            networkAdd.disabled = false;
            if (networkCancel) networkCancel.disabled = false;
            busy = false;
        }
    }

    form.addEventListener('submit', event => {
        event.preventDefault();
        if (label.value.trim()) return changeAssignment(source.value, 'PUT', { label: label.value.trim() });
    });
    networkForm.addEventListener('submit', saveNetworkSource);
    if (networkCancel) networkCancel.addEventListener('click', () => {
        if (busy) return;
        resetNetworkEditor();
        sourceStatus.textContent = 'Source edit canceled. The saved source was not changed.';
    });
    lab.addEventListener('change', loadAssignments);
    stationLab.addEventListener('change', loadStationSources);
    sourceRefresh.addEventListener('click', load);
    assignmentRefresh.addEventListener('click', load);
    document.addEventListener('lab-manager:tab-activated', event => {
        if (event.detail.tab === 'cameras' && event.detail.firstActivation) void load();
    });
});
