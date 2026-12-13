(function (root) {
    'use strict';

    const DEFAULT_LABSTATION_PATH = '';

    function deriveLabstationPath(source = {}) {
        const direct = source.labstationPath || source.labstation_path;
        if (direct) return String(direct).trim();

        const executable = source.labstationExe || source.labstation_exe;
        const executableMatch = String(executable || '').trim().match(/^(.*?)[\\/]LabStation\.exe$/i);
        if (executableMatch) return executableMatch[1];

        const heartbeat = source.heartbeatPath || source.heartbeat_path;
        const heartbeatMatch = String(heartbeat || '').trim().match(
            /^(.*?)[\\/]labstation[\\/]data[\\/]telemetry[\\/]heartbeat\.json$/i,
        );
        return heartbeatMatch ? heartbeatMatch[1] : DEFAULT_LABSTATION_PATH;
    }

    function createController({
        fields = {},
        hostMetadata = {},
        hostState = {},
        candidateState = {},
        getStation = () => null,
        fetchImpl,
        provisioningController,
        credentialsController,
        callbacks = {},
        documentImpl = root.document,
        promptImpl = (message, defaultValue = '') => root.prompt?.(message, defaultValue),
        confirmImpl = message => root.confirm?.(message),
        logger = console,
    } = {}) {
        if (typeof fetchImpl !== 'function') {
            throw new Error('LabManagerHostModals requires fetchImpl');
        }
        if (!provisioningController || typeof provisioningController.save !== 'function') {
            throw new Error('LabManagerHostModals requires provisioningController');
        }
        if (!credentialsController || typeof credentialsController.save !== 'function') {
            throw new Error('LabManagerHostModals requires credentialsController');
        }
        if (!documentImpl || typeof documentImpl.createElement !== 'function') {
            throw new Error('LabManagerHostModals requires documentImpl');
        }

        const {
            showToast = () => {},
            loadHostInventory = async () => {},
            stopHeartbeatStream = () => {},
        } = callbacks;
        let provisionStationKey = '';
        let pendingEnrollment = false;
        function renderProvisionNameCandidates(candidates) {
            const target = fields.provisionHostNameCandidates;
            if (!target) return;
            target.innerHTML = '';
            const seen = new Set();
            (Array.isArray(candidates) ? candidates : []).forEach(candidate => {
                const value = (candidate || '').toString().trim();
                if (!value || seen.has(value)) return;
                seen.add(value);
                const option = documentImpl.createElement('option');
                option.value = value;
                target.appendChild(option);
            });
        }

        function openProvision(stationKey, pendingWinrmEnrollment = false) {
            const station = getStation(stationKey);
            const provision = fields;
            if (
                !station ||
                !provision.provisionModal ||
                !provision.provisionConnectionId ||
                !provision.provisionHostName ||
                !provision.provisionHostAddress ||
                !provision.provisionHostMac ||
                !provision.provisionHostBroadcast
            ) {
                showToast('Host provisioning modal is unavailable', 'error');
                return;
            }
            const representative = pendingWinrmEnrollment
                ? station.connections.find(connection => connection.protocol === 'rdp')
                : station.connections[0];
            if (!representative) return;
            const state = candidateState[stationKey] || {};
            const draft = state.opsHostDraft || {};
            const host = station.address || station.nameCandidates[0] || '';
            provisionStationKey = stationKey;
            pendingEnrollment = pendingWinrmEnrollment;
            provision.provisionConnectionId.value = String((pendingEnrollment ? representative.id : state.connectionId || representative.id) || '');
            provision.provisionHostName.value = draft.name || host;
            renderProvisionNameCandidates(draft.nameCandidates || station.nameCandidates);
            provision.provisionHostAddress.value = pendingEnrollment ? representative.hostname || station.address : draft.address || station.address || '';
            provision.provisionHostAddress.readOnly = pendingEnrollment;
            provision.provisionHostMac.value = draft.mac || '';
            provision.provisionHostBroadcast.value = draft.broadcast || '';
            if (provision.provisionHostPlatform) {
                provision.provisionHostPlatform.value = pendingEnrollment ? 'windows' : draft.platform || 'windows';
                provision.provisionHostPlatform.disabled = pendingEnrollment;
            }
            if (provision.provisionContractMajor) provision.provisionContractMajor.value = String(draft.contract?.major || 3);
            if (provision.provisionManagementPort) provision.provisionManagementPort.value = draft.management?.port || draft.management_port || (draft.platform === 'linux' ? 22 : 5986);
            if (provision.provisionProfile) provision.provisionProfile.value = draft.profile || 'dedicated';
            if (provision.provisionStationCommand) provision.provisionStationCommand.value = draft.station?.command || '/usr/bin/labstationctl';
            if (provision.provisionLabstationPath) {
                provision.provisionLabstationPath.value = deriveLabstationPath(draft) || (pendingEnrollment ? 'C:\\Lab Station' : '');
            }
            updateProvisionFields();
            provision.provisionModal.classList.add('show');
        }

        function updateProvisionFields() {
            const isLinux = fields.provisionHostPlatform?.value === 'linux';
            if (fields.provisionLabstationPath?.closest('.field')) fields.provisionLabstationPath.closest('.field').hidden = isLinux;
            if (fields.provisionContractMajor?.closest('.field')) fields.provisionContractMajor.closest('.field').hidden = isLinux;
            const profile = fields.provisionProfile;
            const fmuOnly = profile?.querySelector?.('option[value="fmu-only"]');
            if (fmuOnly) fmuOnly.disabled = !isLinux;
            if (!isLinux && profile?.value === 'fmu-only') profile.value = 'dedicated';
            if (profile?.closest('.field')) profile.closest('.field').hidden = false;
            ['provisionManagementPort', 'provisionStationCommand'].forEach(key => {
                const input = fields[key];
                if (input?.closest('.field')) input.closest('.field').hidden = !isLinux;
            });
        }

        function closeProvision() {
            if (fields.provisionModal) fields.provisionModal.classList.remove('show');
        }

        async function saveProvision() {
            const provision = fields;
            if (
                !provision.provisionConnectionId ||
                !provision.provisionHostName ||
                !provision.provisionHostAddress ||
                !provision.provisionHostMac ||
                !provision.provisionHostBroadcast
            ) {
                showToast('Host provisioning modal is unavailable', 'error');
                return;
            }
            const payload = {
                connectionId: provision.provisionConnectionId.value,
                name: provision.provisionHostName.value.trim(),
                address: provision.provisionHostAddress.value.trim(),
                mac: provision.provisionHostMac.value.trim(),
                broadcast: provision.provisionHostBroadcast.value.trim(),
                credentialRef: provision.provisionHostAddress.value.trim(),
                platform: provision.provisionHostPlatform?.value || 'windows',
                managementTransport: provision.provisionHostPlatform?.value === 'linux' ? 'ssh' : 'winrm',
                managementPort: Number(provision.provisionManagementPort?.value || (provision.provisionHostPlatform?.value === 'linux' ? 22 : 5986)),
                profile: provision.provisionProfile?.value || 'dedicated',
                stationCommand: provision.provisionStationCommand?.value.trim() || '/usr/bin/labstationctl',
                labstationPath: provision.provisionLabstationPath?.value.trim() || '',
            };
            if (payload.platform === 'windows' && provision.provisionContractMajor) {
                payload.contractMajor = Number(provision.provisionContractMajor.value || 3);
            }
            if (pendingEnrollment) {
                payload.pendingWinrmEnrollment = true;
                payload.contractMajor = 3;
            }
            if (payload.platform === 'windows' && !payload.labstationPath) {
                showToast('Lab Station path is required', 'error');
                return;
            }
            if (await provisioningController.save(payload, provision.provisionSaveButton) && pendingEnrollment) {
                await openWinrmEnrollment(payload.name);
            }
        }

        function openEdit(host) {
            const meta = hostMetadata[host] || {};
            const edit = fields;
            if (
                !meta.editable ||
                !edit.editModal ||
                !edit.editOriginalName ||
                !edit.editName ||
                !edit.editAddress ||
                !edit.editMac ||
                !edit.editBroadcast
            ) {
                showToast('Only dynamically configured hosts can be edited', 'error');
                return;
            }
            edit.editOriginalName.value = host;
            edit.editName.value = meta.name || host;
            edit.editAddress.value = meta.address || host;
            edit.editMac.value = meta.mac || '';
            edit.editBroadcast.value = meta.broadcast || '';
            if (edit.editLabstationPath) edit.editLabstationPath.value = deriveLabstationPath(meta);
            const isLinux = meta.managementTransport === 'ssh' || meta.platform === 'linux';
            if (edit.editLabstationPath?.closest('.field')) edit.editLabstationPath.closest('.field').hidden = isLinux;
            if (edit.editManagementPort) edit.editManagementPort.value = meta.managementPort || (isLinux ? 22 : 5986);
            if (edit.editProfile) {
                edit.editProfile.value = meta.profile === 'server' ? 'dedicated' : meta.profile || 'dedicated';
                const fmuOnly = edit.editProfile.querySelector?.('option[value="fmu-only"]');
                if (fmuOnly) fmuOnly.disabled = !isLinux;
                if (edit.editProfile.closest('.field')) edit.editProfile.closest('.field').hidden = false;
            }
            if (edit.editStationCommand) edit.editStationCommand.value = meta.stationCommand || '/usr/bin/labstationctl';
            ['editManagementPort', 'editStationCommand'].forEach(key => {
                if (edit[key]?.closest('.field')) edit[key].closest('.field').hidden = !isLinux;
            });
            edit.editModal.classList.add('show');
        }

        function closeEdit() {
            if (fields.editModal) fields.editModal.classList.remove('show');
        }

        async function saveEdit() {
            const edit = fields;
            if (!edit.editOriginalName || !edit.editName || !edit.editMac || !edit.editBroadcast) {
                showToast('Host edit modal is unavailable', 'error');
                return;
            }
            const originalName = edit.editOriginalName.value.trim();
            const meta = hostMetadata[originalName] || {};
            const payload = {
                name: edit.editName.value.trim(),
                mac: edit.editMac.value.trim(),
                broadcast: edit.editBroadcast.value.trim(),
                platform: meta.platform || 'windows',
                managementPort: Number(edit.editManagementPort?.value || meta.managementPort
                    || (meta.managementTransport === 'ssh' || meta.platform === 'linux' ? 22 : 5986)),
                profile: edit.editProfile?.value || meta.profile || 'dedicated',
                stationCommand: edit.editStationCommand?.value.trim() || meta.stationCommand || '/usr/bin/labstationctl',
                labstationPath: edit.editLabstationPath?.value.trim() || '',
            };
            if (!originalName || !payload.name) {
                showToast('Name is required', 'error');
                return;
            }
            if (!/^[A-Za-z0-9._-]+$/.test(payload.name)) {
                showToast('Name must contain only letters, numbers, dots, underscores, and hyphens', 'error');
                return;
            }
            if (payload.mac && !/^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$/.test(payload.mac)) {
                showToast('MAC must use format 00:11:22:33:44:55 or 00-11-22-33-44-55', 'error');
                return;
            }
            if (payload.platform === 'windows' && !payload.labstationPath) {
                showToast('Lab Station path is required', 'error');
                return;
            }
            if (edit.editSaveButton) edit.editSaveButton.disabled = true;
            try {
                const res = await fetchImpl(`/ops/api/hosts/${encodeURIComponent(originalName)}`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });
                const body = await res.json().catch(() => ({}));
                if (!res.ok) {
                    const requestSuffix = body.requestId ? ` (request ID ${body.requestId})` : '';
                    throw new Error(`${body.error || `HTTP ${res.status}`}${requestSuffix}`);
                }
                stopHeartbeatStream(originalName);
                delete hostState[originalName];
                closeEdit();
                showToast(`Ops host ${body.host?.name || payload.name} updated`, 'success');
                await loadHostInventory({ skipAuthPrompt: true });
            } catch (err) {
                logger.error(err);
                showToast(`Edit host failed: ${err.message}`, 'error');
            } finally {
                if (edit.editSaveButton) edit.editSaveButton.disabled = false;
            }
        }

        function openCredentials(host) {
            const meta = hostMetadata[host] || {};
            const credentialRef = meta.credentialRef || meta.address || host;
            if ((meta.managementTransport || 'winrm') === 'ssh') {
                void manageSshCredential(host, credentialRef);
                return;
            }
            const credentials = fields;
            if (
                !credentials.credentialsModal ||
                !credentials.credentialRef ||
                !credentials.credentialAddress ||
                !credentials.credentialUser ||
                !credentials.credentialPassword
            ) {
                showToast('WinRM credentials modal is unavailable', 'error');
                return;
            }
            credentials.credentialRef.value = credentialRef;
            credentials.credentialAddress.value = meta.address || credentialRef;
            credentials.credentialUser.value = '.\\LabGatewaySvc';
            credentials.credentialPassword.value = '';
            credentials.credentialsModal.classList.add('show');
        }

        function quotePosixArgument(value) {
            return "'" + String(value).replace(/'/g, "'\\''") + "'";
        }

        function buildSshSetupCommands(profile, port, publicKey) {
            const profileArg = ' --profile ' + quotePosixArgument(profile);
            const connectionArgs = ' --management-public-key ' + quotePosixArgument(publicKey)
                + (root.location?.protocol === 'https:'
                    ? ' --gateway-address ' + quotePosixArgument(root.location.origin)
                    : '');
            return {
                portable: 'sudo sh ./install.sh' + profileArg + connectionArgs,
                existing: 'sudo labstationctl setup' + profileArg + ' --ssh-port ' + port + connectionArgs,
            };
        }

        function buildSshCredentialPrompt(host, username, commands) {
            return [
                'Install this public key for ' + username + ' on ' + host + '. The public key is prefilled below.',
                'Portable bundle (first installation): run from the extracted bundle directory:',
                commands.portable,
                'The installer detects the SSH port automatically; do not add --ssh-port.',
                'Existing installation (for example, installed from a .deb/.rpm package):',
                commands.existing,
                'If included, the Gateway address must be reachable over trusted HTTPS from the Station. Change it to the address used on the Station network if needed.',
                'The private key remains encrypted in Lab Gateway.',
            ].join('\n\n');
        }

        function showSshCredentialInstructions(host, credential, meta) {
            const username = credential.username || 'labstation-ops';
            const publicKey = String(credential.publicKey || '').trim();
            const profile = meta.profile || 'dedicated';
            const port = Number(meta.managementPort) || 22;
            const commands = buildSshSetupCommands(profile, port, publicKey);
            const dialog = fields.sshCredentialSetupDialog;
            const hostLabel = fields.sshCredentialSetupHost;
            const userLabel = fields.sshCredentialSetupUser;
            const publicKeyCode = fields.sshCredentialPublicKey;
            const portableCommandCode = fields.sshCredentialPortableCommand;
            const existingCommandCode = fields.sshCredentialExistingCommand;

            if (!dialog || typeof dialog.showModal !== 'function'
                || !hostLabel || !userLabel || !publicKeyCode
                || !portableCommandCode || !existingCommandCode) {
                if (typeof promptImpl === 'function') {
                    promptImpl(buildSshCredentialPrompt(host, username, commands), publicKey);
                }
                return;
            }

            hostLabel.textContent = host;
            userLabel.textContent = username;
            publicKeyCode.textContent = publicKey;
            portableCommandCode.textContent = commands.portable;
            existingCommandCode.textContent = commands.existing;
            if (dialog.open) dialog.close();
            dialog.showModal();
        }

        async function copyTextToClipboard(value) {
            const clipboard = root.navigator?.clipboard;
            if (clipboard && typeof clipboard.writeText === 'function') {
                try {
                    await clipboard.writeText(value);
                    return;
                } catch (_error) {
                    // Fall back to the selection-based copy path below.
                }
            }

            const textarea = documentImpl.createElement('textarea');
            textarea.value = value;
            textarea.setAttribute('readonly', '');
            textarea.style.position = 'fixed';
            textarea.style.left = '-10000px';
            documentImpl.body.appendChild(textarea);
            textarea.select();
            let copied = false;
            try {
                copied = Boolean(documentImpl.execCommand?.('copy'));
            } finally {
                textarea.remove();
            }
            if (!copied) throw new Error('Clipboard access is unavailable');
        }

        function bindCredentialCopyButton(button, valueElement, label) {
            if (!button || !valueElement) return;
            const originalButtonLabel = button.textContent;
            button.addEventListener('click', async () => {
                const value = valueElement.textContent || '';
                if (!value) return;
                try {
                    await copyTextToClipboard(value);
                    button.textContent = 'Copied';
                    showToast(label + ' copied to clipboard', 'success');
                    if (typeof root.setTimeout === 'function') {
                        root.setTimeout(() => { button.textContent = originalButtonLabel; }, 1400);
                    }
                } catch (err) {
                    logger.warn('SSH setup text could not be copied', err);
                    showToast('Copy failed. Select the visible text and copy it manually.', 'error');
                }
            });
        }

        async function openWinrmEnrollment(host) {
            if (root.location?.protocol !== 'https:') {
                showToast('Open Lab Manager over the HTTPS address reachable from the Station.', 'error');
                return;
            }
            try {
                const response = await fetchImpl(
                    `/ops/api/station/hosts/${encodeURIComponent(host)}/winrm-enrollment`,
                    { method: 'POST' },
                );
                const data = await response.json();
                if (!response.ok || !data.code) throw new Error(data.error || `HTTP ${response.status}`);
                promptImpl(
                    `Copy this single-use code into Lab Station Setup on ${host}. It expires in 15 minutes. Confirm the WinRM certificate in Lab Manager after setup.`,
                    root.location.origin + '|' + data.code,
                );
            } catch (error) {
                showToast('WinRM enrollment failed: ' + error.message, 'error');
            }
        }

        async function openRdpTemplate(host, connectionId) {
            const endpoint = `/ops/api/station/hosts/${encodeURIComponent(host)}/connections/${encodeURIComponent(connectionId)}/rdp-template`;
            try {
                const previewResponse = await fetchImpl(endpoint);
                const preview = await previewResponse.json();
                if (!previewResponse.ok) throw new Error(preview.error || `HTTP ${previewResponse.status}`);
                if (!preview.changes.length) {
                    showToast('This connection already matches the Station template.', 'success');
                    return;
                }
                const changes = preview.changes.map(({ parameter, before, after }) =>
                    `${parameter}: ${before ?? '(unset)'} → ${after ?? '(unset)'}`);
                if (!confirmImpl([`Apply ${preview.template} to ${preview.connection}?`, '', ...changes].join('\n'))) return;
                const response = await fetchImpl(endpoint, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ changes: preview.changes }),
                });
                if (!response.ok) {
                    const data = await response.json().catch(() => ({}));
                    throw new Error(data.error || `HTTP ${response.status}`);
                }
                showToast('RDP settings applied to ' + preview.connection + '.', 'success');
            } catch (error) {
                showToast('RDP template failed: ' + error.message, 'error');
            }
        }

        async function manageSshCredential(host, credentialRef) {
            try {
                let response = await fetchImpl(`/ops/api/station/credentials/${encodeURIComponent(credentialRef)}`);
                let credential = await response.json().catch(() => ({}));
                if (response.status === 404) {
                    if (!confirmImpl(`Generate a new encrypted Ed25519 management key for ${host}? The private key stays in Lab Gateway.`)) return;
                    response = await fetchImpl(`/ops/api/station/credentials/${encodeURIComponent(credentialRef)}`, {
                        method: 'POST', headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ username: 'labstation-ops' }),
                    });
                    credential = await response.json().catch(() => ({}));
                }
                if (!response.ok) throw new Error(credential.error || `HTTP ${response.status}`);
                if (credential.publicKey) {
                    showSshCredentialInstructions(host, credential, hostMetadata[host] || {});
                }
                showToast(`SSH management key ready for ${host}`, 'success');
                await loadHostInventory({ skipAuthPrompt: true });
            } catch (err) {
                logger.error(err);
                showToast(`SSH credential setup failed for ${host}: ${err.message}`, 'error');
            }
        }

        bindCredentialCopyButton(
            fields.copySshCredentialPublicKey,
            fields.sshCredentialPublicKey,
            'Public key',
        );
        bindCredentialCopyButton(
            fields.copySshCredentialPortableCommand,
            fields.sshCredentialPortableCommand,
            'Portable install command',
        );
        bindCredentialCopyButton(
            fields.copySshCredentialExistingCommand,
            fields.sshCredentialExistingCommand,
            'Setup command',
        );

        function requestSshTrustConfirmation(host, preview) {
            const message = [
                'On the target Linux lab station\'s local console, run this command to display its SSH host-key fingerprint (not on Gateway):',
                'ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256',
                'Compare the SHA256:... value printed by the command with the fingerprint below. Continue only if every character matches exactly.',
                `Host: ${host}`,
                `Key algorithm: ${preview.algorithm}`,
                `SHA-256 fingerprint: ${preview.fingerprint}`,
                'Trust this SSH host key and verify the Station Contract v3 identity?',
            ].join('\n\n');
            const dialog = fields.sshTrustConfirmDialog;
            const hostLabel = fields.sshTrustConfirmHost;
            const algorithmLabel = fields.sshTrustConfirmAlgorithm;
            const fingerprintLabel = fields.sshTrustConfirmFingerprint;

            if (!dialog || typeof dialog.showModal !== 'function'
                || !hostLabel || !algorithmLabel || !fingerprintLabel) {
                return Promise.resolve(Boolean(confirmImpl(message)));
            }
            if (dialog.open) return Promise.resolve(false);

            hostLabel.textContent = host;
            algorithmLabel.textContent = preview.algorithm;
            fingerprintLabel.textContent = preview.fingerprint;
            dialog.returnValue = '';

            return new Promise((resolve, reject) => {
                const onClose = () => resolve(dialog.returnValue === 'trust');
                dialog.addEventListener('close', onClose, { once: true });
                try {
                    dialog.showModal();
                } catch (err) {
                    dialog.removeEventListener('close', onClose);
                    reject(err);
                }
            });
        }

        async function manageSshTrust(host) {
            try {
                const previewResponse = await fetchImpl(`/ops/api/station/hosts/${encodeURIComponent(host)}/trust/preview`, { method: 'POST' });
                const preview = await previewResponse.json().catch(() => ({}));
                if (!previewResponse.ok) throw new Error(preview.error || `HTTP ${previewResponse.status}`);
                const confirmed = await requestSshTrustConfirmation(host, preview);
                if (!confirmed) {
                    showToast(`SSH host-key confirmation cancelled for ${host}`, 'warning');
                    return;
                }
                const response = await fetchImpl(`/ops/api/station/hosts/${encodeURIComponent(host)}/trust/confirm`, {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ fingerprint: preview.fingerprint }),
                });
                const body = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
                const verifyResponse = await fetchImpl(`/ops/api/station/hosts/${encodeURIComponent(host)}/verify`, { method: 'POST' });
                const verified = await verifyResponse.json().catch(() => ({}));
                if (!verifyResponse.ok || verified.reachable !== true
                    || verified.identity?.contractVersion !== '3.0.0'
                    || verified.identity?.platform?.os !== 'linux') {
                    throw new Error('Host key pinned, but authenticated Station Contract v3 identity was not verified');
                }
                showToast(`SSH host key confirmed and Station v3 identity verified for ${host}`, 'success');
                await loadHostInventory({ skipAuthPrompt: true });
            } catch (err) {
                logger.error(err);
                showToast(`SSH trust setup failed for ${host}: ${err.message}`, 'error');
            }
        }

        function closeCredentials() {
            if (fields.credentialsModal) fields.credentialsModal.classList.remove('show');
        }

        async function saveCredentials() {
            const credentials = fields;
            if (!credentials.credentialRef || !credentials.credentialUser || !credentials.credentialPassword) {
                showToast('WinRM credentials modal is unavailable', 'error');
                return;
            }
            const payload = {
                credentialRef: credentials.credentialRef.value.trim(),
                user: credentials.credentialUser.value.trim(),
                password: credentials.credentialPassword.value,
            };
            await credentialsController.save(payload, credentials.credentialSaveButton);
        }

        function getState() {
            return { provisionStationKey };
        }

        return Object.freeze({
            closeCredentials,
            closeEdit,
            closeProvision,
            getState,
            openCredentials,
            openWinrmEnrollment,
            openRdpTemplate,
            openTrust(host) {
                if ((hostMetadata[host]?.managementTransport || 'winrm') === 'ssh') {
                    void manageSshTrust(host);
                }
            },
            openEdit,
            openProvision,
            updateProvisionFields,
            saveCredentials,
            saveEdit,
            saveProvision,
        });
    }

    root.LabManagerHostModals = Object.freeze({ createController });
})(window);
