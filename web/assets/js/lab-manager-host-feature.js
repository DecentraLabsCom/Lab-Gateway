(function (root) {
    'use strict';

    function requireModule(module, name) {
        if (!module) throw new Error(`${name} must load before the host feature`);
        return module;
    }

    function createController({
        documentImpl = root.document,
        windowImpl = root,
        fetchImpl,
        formDataCtor = root.FormData,
        formatDate,
        formatBool,
        escapeHtml,
        formatHeartbeatError,
        isHeartbeatConfigurationError,
        loadActivityFeed,
        updateOpsHint,
        showOpsWarning,
        showLoadingToast = () => {},
        showToast,
        getFmuStationState = () => ({}),
        onFmuStation = () => {},
        confirmImpl = message => windowImpl.confirm?.(message),
        logger = console,
    }) {
        const hostsModule = requireModule(root.LabManagerHosts, 'LabManagerHosts');
        const hostRenderersModule = requireModule(root.LabManagerHostRenderers, 'LabManagerHostRenderers');
        const hostDiscoveryModule = requireModule(root.LabManagerHostDiscovery, 'LabManagerHostDiscovery');
        const winrmCredentialsModule = requireModule(root.LabManagerWinrmCredentials, 'LabManagerWinrmCredentials');
        const winrmTrustModule = requireModule(root.LabManagerWinrmTrust, 'LabManagerWinrmTrust');
        const winrmTrustModalModule = requireModule(root.LabManagerWinrmTrustModal, 'LabManagerWinrmTrustModal');
        const hostProvisioningModule = requireModule(root.LabManagerHostProvisioning, 'LabManagerHostProvisioning');
        const hostModalsModule = requireModule(root.LabManagerHostModals, 'LabManagerHostModals');
        const hostViewModule = requireModule(root.LabManagerHostView, 'LabManagerHostView');
        const hostActionBindingsModule = requireModule(root.LabManagerHostActionBindings, 'LabManagerHostActionBindings');
        const hostActionsModule = requireModule(root.LabManagerHostActions, 'LabManagerHostActions');
        const wakeOpsModule = root.LabManagerWakeOps || {
            createController: () => Object.freeze({
                close: () => {},
                manualWake: () => {},
                open: () => {},
                save: () => {},
            }),
        };
        const shutdownOpsModule = root.LabManagerShutdownOps || {
            createController: () => Object.freeze({
                close: () => {},
                manualShutdown: () => {},
                open: () => {},
                save: () => {},
            }),
        };
        const modalBindingsModule = requireModule(root.LabManagerModalBindings, 'LabManagerModalBindings');
        const $ = selector => documentImpl?.querySelector?.(selector) || null;

        const refreshHostsButton = $('#refreshHostsBtn');
        const hostListElement = $('#hostList');
        const opsHintElement = $('#opsHint');
        const candidateListElement = $('#guacamoleCandidateList');
        const provisionHostModal = $('#provisionHostModal');
        const closeProvisionHostModalButton = $('#closeProvisionHostModal');
        const cancelProvisionHostButton = $('#cancelProvisionHost');
        const saveProvisionHostButton = $('#saveProvisionHost');
        const winrmCredentialsModal = $('#winrmCredentialsModal');
        const closeWinrmCredentialsModalButton = $('#closeWinrmCredentialsModal');
        const cancelWinrmCredentialsButton = $('#cancelWinrmCredentials');
        const saveWinrmCredentialsButton = $('#saveWinrmCredentials');
        const winrmTrustModal = $('#winrmTrustModal');
        const closeWinrmTrustModalButton = $('#closeWinrmTrustModal');
        const cancelWinrmTrustButton = $('#cancelWinrmTrust');
        const previewWinrmTrustButton = $('#previewWinrmTrust');
        const fetchWinrmTrustFromStationButton = $('#fetchWinrmTrustFromStation');
        const saveWinrmTrustButton = $('#saveWinrmTrust');
        const verifyWinrmTrustButton = $('#verifyWinrmTrust');
        const deleteWinrmTrustButton = $('#deleteWinrmTrust');
        const winrmTrustModalHost = $('#winrmTrustModalHost');
        const winrmTrustCurrent = $('#winrmTrustCurrent');
        const winrmTrustCertificate = $('#winrmTrustCertificate');
        const winrmTrustCertificateName = $('#winrmTrustCertificateName');
        const winrmTrustPreview = $('#winrmTrustPreview');
        const winrmTrustPreviewDetails = $('#winrmTrustPreviewDetails');
        const winrmTrustFingerprintConfirmed = $('#winrmTrustFingerprintConfirmed');
        const sshHostTrustConfirmDialog = $('#sshHostTrustConfirmDialog');
        const sshHostTrustConfirmHost = $('#sshHostTrustConfirmHost');
        const sshHostTrustConfirmAlgorithm = $('#sshHostTrustConfirmAlgorithm');
        const sshHostTrustConfirmFingerprint = $('#sshHostTrustConfirmFingerprint');
        const sshCredentialSetupDialog = $('#sshCredentialSetupDialog');
        const sshCredentialSetupHost = $('#sshCredentialSetupHost');
        const sshCredentialSetupUser = $('#sshCredentialSetupUser');
        const sshCredentialPublicKey = $('#sshCredentialPublicKey');
        const sshCredentialPortableCommand = $('#sshCredentialPortableCommand');
        const sshCredentialExistingCommand = $('#sshCredentialExistingCommand');
        const copySshCredentialPublicKey = $('#copySshCredentialPublicKey');
        const copySshCredentialPortableCommand = $('#copySshCredentialPortableCommand');
        const copySshCredentialExistingCommand = $('#copySshCredentialExistingCommand');
        const editHostModal = $('#editHostModal');
        const closeEditHostModalButton = $('#closeEditHostModal');
        const cancelEditHostButton = $('#cancelEditHost');
        const saveEditHostButton = $('#saveEditHost');
        const winrmCredentialRef = $('#winrmCredentialRef');
        const winrmCredentialAddress = $('#winrmCredentialAddress');
        const winrmCredentialUser = $('#winrmCredentialUser');
        const winrmCredentialPassword = $('#winrmCredentialPassword');
        const provisionConnectionId = $('#provisionConnectionId');
        const provisionHostName = $('#provisionHostName');
        const provisionHostNameCandidates = $('#provisionHostNameCandidates');
        const provisionHostAddress = $('#provisionHostAddress');
        const provisionHostMac = $('#provisionHostMac');
        const provisionHostBroadcast = $('#provisionHostBroadcast');
        const provisionLabstationPath = $('#provisionLabstationPath');
        const provisionHostPlatform = $('#provisionHostPlatform');
        const provisionContractMajor = $('#provisionContractMajor');
        const provisionManagementPort = $('#provisionManagementPort');
        const provisionProfile = $('#provisionProfile');
        const provisionStationCommand = $('#provisionStationCommand');
        const editHostOriginalName = $('#editHostOriginalName');
        const editHostName = $('#editHostName');
        const editHostAddress = $('#editHostAddress');
        const editHostMac = $('#editHostMac');
        const editHostBroadcast = $('#editHostBroadcast');
        const editLabstationPath = $('#editLabstationPath');
        const editManagementPort = $('#editManagementPort');
        const editProfile = $('#editProfile');
        const editStationCommand = $('#editStationCommand');
        const wakeOpsModal = $('#wakeOpsModal');
        const closeWakeOpsModalButton = $('#closeWakeOpsModal');
        const cancelWakeOpsButton = $('#cancelWakeOps');
        const saveWakeOpsButton = $('#saveWakeOps');
        const wakeOpsManualWakeButton = $('#wakeOpsManualWake');
        const wakeOpsModalHost = $('#wakeOpsModalHost');
        const wakeOpsEnabled = $('#wakeOpsEnabled');
        const wakeOpsDay = $('#wakeOpsDay');
        const wakeOpsTime = $('#wakeOpsTime');
        const wakeOpsTimezone = $('#wakeOpsTimezone');
        const wakeOpsStatus = $('#wakeOpsStatus');
        const shutdownOpsModal = $('#shutdownOpsModal');
        const closeShutdownOpsModalButton = $('#closeShutdownOpsModal');
        const cancelShutdownOpsButton = $('#cancelShutdownOps');
        const saveShutdownOpsButton = $('#saveShutdownOps');
        const shutdownOpsManualButton = $('#shutdownOpsManualShutdown');
        const shutdownOpsModalHost = $('#shutdownOpsModalHost');
        const shutdownOpsAfterReservationEnd = $('#shutdownOpsAfterReservationEnd');
        const shutdownOpsWeeklyEnabled = $('#shutdownOpsWeeklyEnabled');
        const shutdownOpsDay = $('#shutdownOpsDay');
        const shutdownOpsTime = $('#shutdownOpsTime');
        const shutdownOpsTimezone = $('#shutdownOpsTimezone');
        const shutdownOpsStatus = $('#shutdownOpsStatus');

        const hostState = {};
        const hostMetadata = {};
        const candidateState = {};
        const heartbeatSources = {};
        const heartbeatStreamErrorShown = {};
        let hostNames = [];
        let hostModalsController;
        let hostViewController;
        let winrmTrustModalController;
        let wakeOpsController;
        let shutdownOpsController;

        function openProvisionHostModal(stationKey, pendingWinrmEnrollment) {
            return hostModalsController?.openProvision(stationKey, pendingWinrmEnrollment);
        }

        function closeProvisionHostModal() {
            return hostModalsController?.closeProvision();
        }

        async function saveProvisionedHost() {
            return hostModalsController?.saveProvision();
        }

        function openEditHostModal(host) {
            return hostModalsController?.openEdit(host);
        }

        function closeEditHostModal() {
            return hostModalsController?.closeEdit();
        }

        async function saveEditedHost() {
            return hostModalsController?.saveEdit();
        }

        function openWinrmCredentialsModal(host) {
            return hostModalsController?.openCredentials(host);
        }

        function closeWinrmCredentialsModal() {
            return hostModalsController?.closeCredentials();
        }

        async function saveWinrmCredentials() {
            return hostModalsController?.saveCredentials();
        }

        function winrmTrustErrorMessage(body, status) {
            const code = String(body?.code || '').trim();
            const requestSuffix = body?.requestId ? ` (request ID ${body.requestId})` : '';
            return `${body?.error || `HTTP ${status}`}${code ? ` [${code}]` : ''}${requestSuffix}`;
        }

        function renderWinrmTrustState(trust) {
            return winrmTrustModalController?.renderState(trust);
        }

        function renderWinrmTrustPreview(preview) {
            return winrmTrustModalController?.renderPreview(preview);
        }

        function updateWinrmTrustVerifyState() {
            return winrmTrustModalController?.updateVerifyState();
        }

        function updateWinrmTrustSaveState() {
            return winrmTrustModalController?.updateSaveState();
        }

        function handleWinrmTrustCertificateSelected() {
            return winrmTrustModalController?.handleCertificateSelected();
        }

        async function openWinrmTrustModal(host) {
            if ((hostMetadata[host]?.managementTransport || 'winrm') === 'ssh') {
                return hostModalsController?.openTrust(host);
            }
            return winrmTrustModalController?.open(host);
        }

        async function loadWinrmTrustState(host) {
            return winrmTrustModalController?.load(host);
        }

        function closeWinrmTrustModal() {
            return winrmTrustModalController?.close();
        }

        async function previewWinrmTrust() {
            return winrmTrustModalController?.preview();
        }

        async function fetchWinrmTrustFromStation() {
            return winrmTrustModalController?.fetchFromStation();
        }

        async function saveWinrmTrust() {
            return winrmTrustModalController?.save();
        }

        async function verifyWinrmTrust() {
            return winrmTrustModalController?.verify();
        }

        async function deleteWinrmTrust() {
            return winrmTrustModalController?.delete();
        }

        function openWakeOpsModal(host) {
            return wakeOpsController?.open(host);
        }

        function closeWakeOpsModal() {
            return wakeOpsController?.close();
        }

        async function saveWakeOps() {
            return wakeOpsController?.save();
        }

        async function manualWakeOps() {
            return wakeOpsController?.manualWake();
        }

        function openShutdownOpsModal(host) {
            return shutdownOpsController?.open(host);
        }

        function closeShutdownOpsModal() {
            return shutdownOpsController?.close();
        }

        async function saveShutdownOps() {
            return shutdownOpsController?.save();
        }

        async function manualShutdownOps() {
            return shutdownOpsController?.manualShutdown();
        }

        const hostRenderersController = hostRenderersModule.createController({
            documentCtor: documentImpl,
            escapeHtml,
            formatDate,
            formatBool,
        });
        const hostsController = hostsModule.createController({
            fetchImpl,
            getEventSource: () => windowImpl.EventSource,
            getOrigin: () => windowImpl.location.origin,
            state: {
                hostState,
                hostMetadata,
                heartbeatSources,
                heartbeatStreamErrorShown,
                getHostNames: () => hostNames,
                setHostNames: nextHostNames => { hostNames = nextHostNames; },
            },
            callbacks: {
                renderHosts: (...args) => hostViewController?.renderHosts(...args),
                loadActivityFeed,
                setGuacamoleCandidates: candidates => hostViewController?.setCandidates(candidates),
                renderGuacamoleCandidates: candidates => hostViewController?.renderCandidates(candidates),
                rememberGuacamoleCandidate: candidate => hostViewController?.rememberCandidate(candidate),
                groupGuacamoleCandidates: candidates => hostViewController?.groupCandidates(candidates) || [],
                updateOpsHint,
                showOpsWarning,
                showLoadingToast,
                showToast,
                formatHeartbeatError,
                isHeartbeatConfigurationError,
            },
            logger,
        });
        const loadHostInventory = hostsController.loadInventory;
        const startHeartbeatStream = hostsController.startHeartbeatStream;
        const stopHeartbeatStream = hostsController.stopHeartbeatStream;
        const refreshAllHosts = hostsController.refreshAllHosts;
        const pollHeartbeat = hostsController.pollHeartbeat;
        const updateLocalModeState = hostsController.updateLocalModeState;
        const hostActionsController = hostActionsModule.createController({
            fetchImpl,
            callbacks: {
                pollHeartbeat,
                updateLocalModeState,
                showLoadingToast,
                showToast,
            },
            logger,
        });
        wakeOpsController = wakeOpsModule.createController({
            fields: {
                modal: wakeOpsModal,
                host: wakeOpsModalHost,
                enabled: wakeOpsEnabled,
                day: wakeOpsDay,
                time: wakeOpsTime,
                timezone: wakeOpsTimezone,
                status: wakeOpsStatus,
                saveButton: saveWakeOpsButton,
                wakeButton: wakeOpsManualWakeButton,
            },
            fetchImpl,
            callbacks: { showToast },
            documentImpl,
            promptImpl: (message, defaultValue) => windowImpl.prompt?.(message, defaultValue),
            confirmImpl: message => windowImpl.confirm?.(message),
            logger,
        });
        shutdownOpsController = shutdownOpsModule.createController({
            fields: {
                modal: shutdownOpsModal,
                host: shutdownOpsModalHost,
                afterReservationEnd: shutdownOpsAfterReservationEnd,
                weeklyEnabled: shutdownOpsWeeklyEnabled,
                day: shutdownOpsDay,
                time: shutdownOpsTime,
                timezone: shutdownOpsTimezone,
                status: shutdownOpsStatus,
                saveButton: saveShutdownOpsButton,
                shutdownButton: shutdownOpsManualButton,
            },
            fetchImpl,
            callbacks: { showToast },
            documentImpl,
            confirmImpl: message => windowImpl.confirm?.(message),
            logger,
        });
        const hostActionBindingsController = hostActionBindingsModule.createController({
            hostListEl: hostListElement,
            hostState,
            callbacks: {
                onEditHost: openEditHostModal,
                onPoll: pollHeartbeat,
                onWakeOps: openWakeOpsModal,
                onShutdownOps: openShutdownOpsModal,
                onWinrm: (...args) => hostActionsController.triggerWinrm(...args),
                onToggleLocalMode: (...args) => hostActionsController.toggleLocalMode(...args),
                onCredentials: openWinrmCredentialsModal,
                onWinrmEnrollment: host => hostModalsController?.openWinrmEnrollment(host),
                onRdpTemplate: (host, id) => hostModalsController?.openRdpTemplate(host, id),
                onTrust: openWinrmTrustModal,
                onFmuStation,
            },
        });
        const hostDiscoveryController = hostDiscoveryModule.createController({
            fetchImpl,
            candidateState,
            callbacks: {
                renderCandidates: () => hostViewController?.renderCandidates(),
                loadHostInventory,
                showLoadingToast,
                showToast,
            },
            logger,
        });
        const winrmCredentialsController = winrmCredentialsModule.createController({
            fetchImpl,
            callbacks: {
                closeModal: closeWinrmCredentialsModal,
                loadHostInventory,
                showLoadingToast,
                showToast,
            },
            logger,
        });
        const winrmTrustController = winrmTrustModule.createController({
            fetchImpl,
            formDataCtor,
            formatErrorMessage: winrmTrustErrorMessage,
            callbacks: {
                onLoaded: (host, trust) => {
                    if (winrmTrustModalController?.getState().activeHost === host) renderWinrmTrustState(trust);
                },
                onLoadError: (host, err) => {
                    if (winrmTrustModalController?.getState().activeHost !== host) return;
                    winrmTrustModalController.markUnavailable();
                    updateWinrmTrustVerifyState();
                    if (winrmTrustCurrent) winrmTrustCurrent.textContent = `Unable to load trust: ${err.message}`;
                    showToast(`WinRM trust status failed: ${err.message}`, 'error');
                },
                onPreview: preview => renderWinrmTrustPreview(preview),
                onReady: preview => {
                    renderWinrmTrustPreview(preview);
                    showToast('Certificate preview ready; verify the SHA-256 fingerprint', 'success');
                },
                onPreviewError: err => showToast(`Certificate preview failed: ${err.message}`, 'error'),
                onPreviewFinished: updateWinrmTrustSaveState,
                onSaved: async host => {
                    const savedHost = host;
                    closeWinrmTrustModal();
                    showToast(`WinRM TLS trust saved for ${savedHost}`, 'success');
                    await loadHostInventory({ skipAuthPrompt: true });
                    await pollHeartbeat(savedHost);
                },
                onSaveError: err => showToast(`WinRM trust save failed: ${err.message}`, 'error'),
                onSaveFinished: updateWinrmTrustSaveState,
                onRemoved: async host => {
                    closeWinrmTrustModal();
                    showToast(`WinRM TLS trust removed for ${host}`, 'success');
                    await loadHostInventory({ skipAuthPrompt: true });
                },
                onRemoveError: (host, err) => showToast(`WinRM trust removal failed: ${err.message}`, 'error'),
                onRemoveFinished: () => {
                    if (deleteWinrmTrustButton) deleteWinrmTrustButton.disabled = false;
                },
            },
        });
        const hostProvisioningController = hostProvisioningModule.createController({
            fetchImpl,
            callbacks: {
                closeModal: closeProvisionHostModal,
                loadHostInventory,
                showLoadingToast,
                showToast,
            },
            logger,
        });
        hostModalsController = hostModalsModule.createController({
            fields: {
                provisionModal: provisionHostModal,
                provisionSaveButton: saveProvisionHostButton,
                provisionConnectionId,
                provisionHostName,
                provisionHostNameCandidates,
                provisionHostAddress,
                provisionHostMac,
                provisionHostBroadcast,
                provisionLabstationPath,
                provisionHostPlatform,
                provisionContractMajor,
                provisionManagementPort,
                provisionProfile,
                provisionStationCommand,
                editModal: editHostModal,
                editOriginalName: editHostOriginalName,
                editName: editHostName,
                editAddress: editHostAddress,
                editMac: editHostMac,
                editBroadcast: editHostBroadcast,
                editLabstationPath,
                editManagementPort,
                editProfile,
                editStationCommand,
                editSaveButton: saveEditHostButton,
                credentialsModal: winrmCredentialsModal,
                credentialRef: winrmCredentialRef,
                credentialAddress: winrmCredentialAddress,
                credentialUser: winrmCredentialUser,
                credentialPassword: winrmCredentialPassword,
                credentialSaveButton: saveWinrmCredentialsButton,
                sshTrustConfirmDialog: sshHostTrustConfirmDialog,
                sshTrustConfirmHost: sshHostTrustConfirmHost,
                sshTrustConfirmAlgorithm: sshHostTrustConfirmAlgorithm,
                sshTrustConfirmFingerprint: sshHostTrustConfirmFingerprint,
                sshCredentialSetupDialog,
                sshCredentialSetupHost,
                sshCredentialSetupUser,
                sshCredentialPublicKey,
                sshCredentialPortableCommand,
                sshCredentialExistingCommand,
                copySshCredentialPublicKey,
                copySshCredentialPortableCommand,
                copySshCredentialExistingCommand,
            },
            hostMetadata,
            hostState,
            candidateState,
            getStation: stationKey => hostViewController?.findStationCandidate(stationKey),
            fetchImpl,
            provisioningController: hostProvisioningController,
            credentialsController: winrmCredentialsController,
            callbacks: {
                showToast,
                loadHostInventory,
                stopHeartbeatStream,
            },
            documentImpl,
            logger,
        });
        hostViewController = hostViewModule.createController({
            hostListEl: hostListElement,
            candidateListEl: candidateListElement,
            getHostNames: () => hostNames,
            hostState,
            hostMetadata,
            candidateState,
            hostRenderersController,
            documentImpl,
            windowImpl,
            callbacks: {
                onConfigureCandidate: openProvisionHostModal,
                onProbeCandidate: (...args) => hostDiscoveryController.probe(...args),
                getFmuStationState,
            },
        });
        winrmTrustModalController = winrmTrustModalModule.createController({
            fields: {
                modal: winrmTrustModal,
                modalHost: winrmTrustModalHost,
                current: winrmTrustCurrent,
                certificate: winrmTrustCertificate,
                certificateName: winrmTrustCertificateName,
                preview: winrmTrustPreview,
                previewDetails: winrmTrustPreviewDetails,
                fingerprintConfirmed: winrmTrustFingerprintConfirmed,
                previewButton: previewWinrmTrustButton,
                fetchButton: fetchWinrmTrustFromStationButton,
                saveButton: saveWinrmTrustButton,
                verifyButton: verifyWinrmTrustButton,
                deleteButton: deleteWinrmTrustButton,
            },
            hostMetadata,
            trustController: winrmTrustController,
            pollHeartbeat,
            formatDate,
            showToast,
            confirmImpl,
            documentImpl,
        });
        const modalBindingsController = modalBindingsModule.createController({
            fields: {
                closeProvision: closeProvisionHostModalButton,
                cancelProvision: cancelProvisionHostButton,
                saveProvision: saveProvisionHostButton,
                closeCredentials: closeWinrmCredentialsModalButton,
                cancelCredentials: cancelWinrmCredentialsButton,
                saveCredentials: saveWinrmCredentialsButton,
                closeTrust: closeWinrmTrustModalButton,
                cancelTrust: cancelWinrmTrustButton,
                previewTrust: previewWinrmTrustButton,
                fetchTrustFromStation: fetchWinrmTrustFromStationButton,
                saveTrust: saveWinrmTrustButton,
                verifyTrust: verifyWinrmTrustButton,
                deleteTrust: deleteWinrmTrustButton,
                trustCertificate: winrmTrustCertificate,
                trustFingerprint: winrmTrustFingerprintConfirmed,
                closeEdit: closeEditHostModalButton,
                cancelEdit: cancelEditHostButton,
                saveEdit: saveEditHostButton,
                closeWakeOps: closeWakeOpsModalButton,
                cancelWakeOps: cancelWakeOpsButton,
                saveWakeOps: saveWakeOpsButton,
                manualWakeOps: wakeOpsManualWakeButton,
                closeShutdownOps: closeShutdownOpsModalButton,
                cancelShutdownOps: cancelShutdownOpsButton,
                saveShutdownOps: saveShutdownOpsButton,
                manualShutdownOps: shutdownOpsManualButton,
            },
            callbacks: {
                closeProvision: closeProvisionHostModal,
                saveProvision: saveProvisionedHost,
                closeCredentials: closeWinrmCredentialsModal,
                saveCredentials: saveWinrmCredentials,
                closeTrust: closeWinrmTrustModal,
                previewTrust: previewWinrmTrust,
                fetchTrustFromStation: fetchWinrmTrustFromStation,
                saveTrust: saveWinrmTrust,
                verifyTrust: verifyWinrmTrust,
                deleteTrust: deleteWinrmTrust,
                trustCertificateSelected: handleWinrmTrustCertificateSelected,
                trustFingerprintChanged: updateWinrmTrustSaveState,
                closeEdit: closeEditHostModal,
                saveEdit: saveEditedHost,
                closeWakeOps: closeWakeOpsModal,
                saveWakeOps,
                manualWakeOps,
                closeShutdownOps: closeShutdownOpsModal,
                saveShutdownOps,
                manualShutdownOps,
            },
        });

        function initialize() {
            modalBindingsController.bind();
        }

        function bind() {
            if (refreshHostsButton) refreshHostsButton.addEventListener('click', refreshAllHosts);
            if (provisionHostPlatform) provisionHostPlatform.addEventListener('change', () => hostModalsController?.updateProvisionFields());
            hostActionBindingsController.bind();
            if (hostListElement) hostViewController?.renderHosts();
            hostViewController?.bind();
        }

        return Object.freeze({
            groupCandidates: candidates => hostViewController?.groupCandidates(candidates) || [],
            hasHostList: () => Boolean(hostListElement),
            initialize,
            bind,
            loadHostInventory,
            pollHeartbeat,
            refreshAllHosts,
            refreshHostsButton,
            startHeartbeatStream,
            stopHeartbeatStream,
            hostListElement,
            opsHintElement,
            openWinrmTrustModal,
            loadWinrmTrustState,
            openWakeOpsModal,
            renderHosts: () => hostViewController?.renderHosts(),
        });
    }

    root.LabManagerHostFeature = Object.freeze({ createController });
})(window);
