import { cameraStats, qualityOf } from './guacamole-camera-quality.js';
import { createCameraPanelPosition } from './guacamole-camera-panel-position.js?v=camera-panel-layout-v10';

const root = '/guacamole/cameras/';
const requestHeader = { 'X-Camera-Request': '1' };

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
}

function collectCandidates(peer) {
    if (peer.iceGatheringState === 'complete') return Promise.resolve();
    return new Promise(resolve => {
        const done = () => {
            clearTimeout(timer);
            peer.removeEventListener('icegatheringstatechange', ready);
            resolve();
        };
        const ready = () => {
            if (peer.iceGatheringState === 'complete') done();
        };
        const timer = setTimeout(done, 4000);
        peer.addEventListener('icegatheringstatechange', ready);
    });
}

class CameraFeed {
    constructor(camera, maxProfile, hlsFallback, transportPreference) {
        this.camera = camera;
        this.maxProfile = maxProfile;
        this.hlsFallback = hlsFallback;
        this.transportPreference = transportPreference;
        this.current = null;
        this.upgradeAfter = 0;
        this.details = node('details');
        this.player = node('div', '', 'dlabs-camera-player');
        this.video = node('video');
        this.video.muted = true;
        this.video.autoplay = true;
        this.video.playsInline = true;
        this.video.addEventListener('loadedmetadata', () => this.fitPlayer());
        this.video.addEventListener('resize', () => this.fitPlayer());
        this.status = node('span', '', 'dlabs-camera-status');
        this.status.setAttribute('role', 'status');
        this.player.append(this.video, this.status);
        this.retry = node('button', 'Retry', 'dlabs-camera-retry');
        this.retry.type = 'button';
        this.retry.hidden = true;
        this.retry.addEventListener('click', () => this.start('low'));
        this.details.append(node('summary', camera.label), this.player, this.retry);
        this.details.addEventListener('toggle', () => {
            if (this.details.open && !this.details.closest('[hidden]') && !document.hidden) this.start('low');
            else this.stop();
        });
    }

    fitPlayer() {
        const videoWidth = this.video.videoWidth;
        const videoHeight = this.video.videoHeight;
        if (!videoWidth || !videoHeight) return;

        const detailsStyle = getComputedStyle(this.details);
        const horizontalPadding = parseFloat(detailsStyle.paddingLeft) + parseFloat(detailsStyle.paddingRight);
        const availableWidth = Math.max(0, this.details.clientWidth - horizontalPadding);
        const maxHeight = Math.max(0, window.innerHeight * 0.6);
        if (!availableWidth || !maxHeight) return;

        const ratio = videoWidth / videoHeight;
        const width = Math.min(availableWidth, maxHeight * ratio);
        const currentWidth = parseFloat(this.player.style.width);
        if (!Number.isFinite(currentWidth) || Math.abs(currentWidth - width) > 0.5) {
            this.player.style.width = `${width}px`;
        }
        const aspectRatio = `${videoWidth} / ${videoHeight}`;
        if (this.player.style.aspectRatio !== aspectRatio) {
            this.player.style.aspectRatio = aspectRatio;
        }
    }

    stop() {
        const state = this.current;
        this.current = null;
        if (!state) return;
        clearTimeout(state.timer);
        clearTimeout(state.connectTimer);
        state.mediaEvents?.abort();
        state.hls?.destroy();
        state.peer?.close();
        this.video.srcObject = null;
        if (state.mediaEvents) {
            this.video.removeAttribute('src');
            this.video.load();
        }
        if (state.location) this.release(state.location);
    }

    release(location) {
        fetch(location, { method: 'DELETE', headers: requestHeader, keepalive: true }).catch(() => {});
    }

    async start(profile) {
        this.stop();
        this.retry.hidden = true;
        this.video.hidden = true;
        if (!this.camera.profiles.includes(profile)) {
            this.status.textContent = 'Camera unavailable';
            return;
        }
        this.status.textContent = 'Connecting…';
        const state = {
            profile,
            goodSamples: 0,
            transport: this.hlsFallback && (!window.RTCPeerConnection || this.transportPreference.preferHls)
                ? 'hls'
                : 'webrtc',
        };
        this.current = state;
        const endpoint = `${root}feeds/${this.camera.id}/${profile}`;
        try {
            if (state.transport === 'hls') {
                try {
                    await this.startHls(state);
                } catch {
                    this.failed(state);
                }
                return;
            }
            if (!window.RTCPeerConnection) throw new Error('WebRTC unavailable');
            const options = await fetch(endpoint, { signal: AbortSignal.timeout(10000) });
            if (!options.ok) throw new Error('Camera unavailable');
            const configuration = await options.json();
            if (this.current !== state) return;
            const peer = new RTCPeerConnection(configuration);
            state.peer = peer;
            peer.addTransceiver('video', { direction: 'recvonly' });
            peer.addEventListener('track', event => {
                if (this.current !== state) return;
                this.video.srcObject = new MediaStream([event.track]);
                this.video.hidden = false;
            });
            peer.addEventListener('connectionstatechange', () => {
                if (this.current !== state) return;
                if (peer.connectionState === 'connected') {
                    clearTimeout(state.connectTimer);
                    this.status.textContent = '';
                }
                if (peer.connectionState === 'failed' && state.transport === 'webrtc') this.failed(state);
            });
            await peer.setLocalDescription(await peer.createOffer());
            await collectCandidates(peer);
            if (this.current !== state || state.transport !== 'webrtc') return;
            const response = await fetch(endpoint, {
                method: 'POST',
                headers: { ...requestHeader, 'Content-Type': 'application/sdp' },
                body: peer.localDescription.sdp,
                signal: AbortSignal.timeout(12000),
            });
            const location = response.headers.get('Location');
            if (response.status !== 201 || !/^\/guacamole\/cameras\/peers\/[a-f0-9]{32}$/.test(location || '')) {
                throw new Error('Camera unavailable');
            }
            if (this.current !== state || state.transport !== 'webrtc') {
                this.release(location);
                return;
            }
            state.location = location;
            state.connectTimer = setTimeout(() => {
                if (state.transport === 'webrtc') this.failed(state);
            }, 8000);
            await peer.setRemoteDescription({ type: 'answer', sdp: await response.text() });
            if (this.current !== state || state.transport !== 'webrtc') return;
            this.schedule(state);
        } catch {
            if (state.transport === 'webrtc') this.failed(state);
        }
    }

    async startHls(state) {
        const source = `${root}hls/${this.camera.id}/${state.profile}/index.m3u8`;
        state.mediaEvents = new AbortController();
        const events = { signal: state.mediaEvents.signal };
        this.video.addEventListener('playing', () => {
            if (this.current !== state) return;
            this.transportPreference.preferHls = true;
            clearTimeout(state.connectTimer);
            this.video.hidden = false;
            this.status.textContent = '';
        }, events);
        this.video.addEventListener('error', () => this.failed(state), events);
        state.connectTimer = setTimeout(() => this.failed(state), 15000);
        if ('ManagedMediaSource' in window && this.video.canPlayType('application/vnd.apple.mpegurl')) {
            this.video.src = source;
        } else {
            const { default: Hls } = await import('/assets/vendor/hls-1.7.4.mjs');
            if (this.current !== state) return;
            if (!Hls.isSupported()) throw new Error('HLS unavailable');
            state.hls = new Hls({ lowLatencyMode: true, workerPath: '/assets/vendor/hls-1.7.4.worker.js' });
            state.hls.on(Hls.Events.ERROR, (_event, data) => {
                if (data.fatal) this.failed(state);
            });
            state.hls.loadSource(source);
            state.hls.attachMedia(this.video);
        }
        void this.video.play().catch(() => {});
    }

    failed(state) {
        if (this.current !== state || state.switching) return;
        if (state.transport === 'webrtc' && this.hlsFallback) {
            this.fallbackToHls(state);
            return;
        }
        this.stop();
        this.video.hidden = true;
        this.status.textContent = 'Camera unavailable';
        this.retry.hidden = false;
    }

    fallbackToHls(state) {
        if (this.current !== state || state.transport !== 'webrtc') return;
        state.switching = true;
        state.transport = 'hls';
        clearTimeout(state.timer);
        clearTimeout(state.connectTimer);
        state.mediaEvents?.abort();
        state.hls?.destroy();
        state.peer?.close();
        state.peer = null;
        if (state.location) {
            this.release(state.location);
            state.location = null;
        }
        this.video.srcObject = null;
        this.video.removeAttribute('src');
        this.video.load();
        this.video.hidden = true;
        this.status.textContent = 'Trying HTTPS fallback…';
        state.switching = false;
        void this.startHls(state).catch(() => this.failed(state));
    }

    schedule(state) {
        if (this.current === state) state.timer = setTimeout(() => this.renew(state), 4500);
    }

    async renew(state) {
        let response;
        try {
            response = await fetch(state.location, {
                method: 'POST', headers: requestHeader, signal: AbortSignal.timeout(4500),
            });
            if (this.current !== state) return;
            if (!response.ok) {
                this.stop();
                this.video.hidden = true;
                this.status.textContent = 'Camera unavailable';
                this.retry.hidden = [401, 403, 404].includes(response.status);
                return;
            }
            this.maxProfile = (await response.json()).maxProfile;
        } catch {
            this.schedule(state);
            return;
        }
        let current;
        try {
            current = cameraStats(await state.peer.getStats());
        } catch {
            this.schedule(state);
            return;
        }
        if (this.current !== state) return;
        const quality = qualityOf(state.stats, current);
        state.stats = current;
        if (state.profile === 'high' && (this.maxProfile === 'low' || quality === 'poor')) {
            this.upgradeAfter = Date.now() + 45000;
            void this.start('low');
            return;
        }
        state.goodSamples = quality === 'good' ? state.goodSamples + 1 : 0;
        if (state.profile === 'low' && this.maxProfile === 'high' && this.camera.profiles.includes('high')
            && state.goodSamples >= 4 && Date.now() >= this.upgradeAfter) {
            void this.start('high');
            return;
        }
        this.schedule(state);
    }
}

function cameraPanel(cameras, maxProfile, hlsFallback) {
    const panel = node('aside', '', 'dlabs-camera-panel');
    panel.setAttribute('aria-label', 'Laboratory cameras');
    const header = node('div', '', 'dlabs-camera-header');
    const move = node('button', '⠿', 'dlabs-camera-handle');
    move.type = 'button';
    move.title = 'Move camera panel';
    move.setAttribute('aria-label', move.title);
    const toggle = node('button', 'Cameras', 'dlabs-camera-toggle');
    toggle.type = 'button';
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-controls', 'dlabs-camera-content');
    header.append(move, toggle);

    const content = node('div', '', 'dlabs-camera-content');
    content.id = 'dlabs-camera-content';
    content.hidden = true;
    const transportPreference = { preferHls: false };
    const feeds = cameras.map(camera => new CameraFeed(camera, maxProfile, hlsFallback, transportPreference));
    content.append(...feeds.map(feed => feed.details));
    const resize = node('button', '↘', 'dlabs-camera-handle dlabs-camera-resize');
    resize.type = 'button';
    resize.title = 'Resize camera panel';
    resize.setAttribute('aria-label', resize.title);
    resize.hidden = true;
    const footer = node('div', '', 'dlabs-camera-footer');
    footer.hidden = true;
    footer.append(resize);
    panel.append(header, content, footer);
    const keyboardActions = new Map();
    const cameraKeys = new Set();
    const position = createCameraPanelPosition(panel);

    function clamp() {
        const rectangle = panel.getBoundingClientRect();
        panel.style.left = `${Math.max(0, Math.min(rectangle.left, innerWidth - rectangle.width))}px`;
        panel.style.top = `${Math.max(0, Math.min(rectangle.top, innerHeight - rectangle.height))}px`;
        panel.style.right = 'auto';
    }

    function gesture(handle, apply) {
        let start;
        handle.addEventListener('pointerdown', event => {
            if (event.button !== 0) return;
            start = { x: event.clientX, y: event.clientY, bounds: panel.getBoundingClientRect(), height: content.clientHeight };
            handle.setPointerCapture(event.pointerId);
        });
        handle.addEventListener('pointermove', event => {
            if (start && handle.hasPointerCapture(event.pointerId)) {
                apply(start.bounds, event.clientX - start.x, event.clientY - start.y, start.height);
            }
        });
        handle.addEventListener('lostpointercapture', () => { start = null; });
        keyboardActions.set(handle, event => {
            const delta = { ArrowLeft: [-12, 0], ArrowRight: [12, 0], ArrowUp: [0, -12], ArrowDown: [0, 12] }[event.key];
            if (!delta) return;
            event.preventDefault();
            apply(panel.getBoundingClientRect(), ...delta, content.clientHeight);
        });
    }

    function keepCameraKeysLocal(event) {
        const key = event.code || event.key;
        if (event.type === 'keyup') {
            // Release keys that were pressed in the remote desktop even if
            // the user has since focused the camera controls.
            if (cameraKeys.delete(key)) event.stopPropagation();
            return;
        }
        if (!(event.target instanceof Node) || !panel.contains(event.target)) return;
        if (event.type === 'keydown') {
            if (!event.repeat) cameraKeys.add(key);
            keyboardActions.get(event.target)?.(event);
        }
        event.stopPropagation();
    }

    let movedWhileExpanded = false;
    gesture(move, (rectangle, dx, dy) => {
        if (!content.hidden && (dx !== 0 || dy !== 0)) movedWhileExpanded = true;
        panel.style.left = `${rectangle.left + dx}px`;
        panel.style.top = `${rectangle.top + dy}px`;
        clamp();
    });
    let panelWidth = 340;
    let panelHeight = null;
    function sizePanel() {
        panel.style.width = content.hidden ? '' : `${Math.min(innerWidth, panelWidth)}px`;
        const fixedPanelHeight = header.offsetHeight + (footer.hidden ? 0 : footer.offsetHeight) + 24;
        const maxContentHeight = Math.max(0, innerHeight - fixedPanelHeight);
        content.style.maxHeight = `${maxContentHeight}px`;
        if (panelHeight === null) {
            content.style.height = 'auto';
        } else {
            const previousHeight = content.style.height;
            content.style.height = 'auto';
            const naturalHeight = content.scrollHeight;
            content.style.height = previousHeight;
            const requiredHeight = Math.ceil(naturalHeight) + 1;
            const minimumHeight = Math.min(maxContentHeight, requiredHeight);
            content.style.height = `${Math.min(maxContentHeight, Math.max(minimumHeight, panelHeight))}px`;
        }
        clamp();
    }
    gesture(resize, (rectangle, dx, dy, height) => {
        panelWidth = Math.max(200, Math.min(innerWidth - rectangle.left, rectangle.width + dx));
        panelHeight = Math.max(96, height + dy);
        sizePanel();
    });
    feeds.forEach(feed => feed.details.addEventListener('toggle', () => {
        panelHeight = null;
        sizePanel();
    }));
    toggle.addEventListener('click', () => {
        const opening = content.hidden;
        if (opening) {
            position.rememberCollapsed();
            movedWhileExpanded = false;
        } else if (movedWhileExpanded) {
            position.rememberExpandedCorner(innerWidth, innerHeight);
        }
        content.hidden = !content.hidden;
        resize.hidden = content.hidden;
        footer.hidden = content.hidden;
        toggle.setAttribute('aria-expanded', String(!content.hidden));
        if (content.hidden) {
            panelHeight = null;
            feeds.forEach(feed => { feed.details.open = false; feed.stop(); });
        }
        sizePanel();
        if (!opening && position.restoreCollapsed()) clamp();
    });

    function attach() {
        const target = document.fullscreenElement || document.body;
        target.append(panel);
        clamp();
    }
    function visibility() {
        // Stop hidden-page streams to release bandwidth and relay resources.
        if (document.hidden) feeds.forEach(feed => feed.stop());
        else if (!content.hidden) feeds.filter(feed => feed.details.open).forEach(feed => feed.start('low'));
    }
    function dispose() {
        feeds.forEach(feed => feed.stop());
        panel.remove();
        panelObserver.disconnect();
        window.removeEventListener('resize', sizePanel);
        document.removeEventListener('fullscreenchange', attach);
        document.removeEventListener('visibilitychange', visibility);
        for (const type of ['keydown', 'keypress', 'keyup']) {
            window.removeEventListener(type, keepCameraKeysLocal, true);
        }
    }
    // Guacamole listens in the document's capture phase. Handle panel keys
    // at the window so they do not get forwarded to the remote application.
    for (const type of ['keydown', 'keypress', 'keyup']) {
        window.addEventListener(type, keepCameraKeysLocal, true);
    }
    window.addEventListener('resize', sizePanel);
    document.addEventListener('fullscreenchange', attach);
    document.addEventListener('visibilitychange', visibility);
    const panelObserver = new ResizeObserver(entries => {
        for (const entry of entries) {
            if (entry.target === panel) clamp();
            else {
                feeds.find(feed => feed.details === entry.target)?.fitPlayer();
                if (!content.hidden && panelHeight !== null) sizePanel();
            }
        }
    });
    panelObserver.observe(panel);
    feeds.forEach(feed => panelObserver.observe(feed.details));
    attach();
    return dispose;
}

let dispose;
let generation = 0;
let styles;
function loadStyles() {
    if (!styles) {
        styles = new Promise((resolve, reject) => {
            const stylesheet = node('link');
            stylesheet.rel = 'stylesheet';
            stylesheet.href = '/assets/css/guacamole-cameras.css?v=camera-panel-layout-v11';
            stylesheet.addEventListener('load', resolve, { once: true });
            stylesheet.addEventListener('error', () => {
                stylesheet.remove();
                styles = null;
                reject(new Error('Camera panel styles unavailable'));
            }, { once: true });
            document.head.append(stylesheet);
        });
    }
    return styles;
}

async function updatePanel() {
    const currentGeneration = ++generation;
    dispose?.();
    dispose = null;
    const match = /^#\/client\/([a-zA-Z0-9_-]+)(?:\?|$)/.exec(location.hash);
    if (!match) return;
    try {
        const response = await fetch(root, { signal: AbortSignal.timeout(4000) });
        if (!response.ok) return;
        const { cameras, maxProfile, connectionId, fallbacks = [] } = await response.json();
        const hlsFallback = Array.isArray(fallbacks) && fallbacks.includes('hls');
        if (!window.RTCPeerConnection && !hlsFallback) return;
        const activeConnection = atob(match[1].replace(/-/g, '+').replace(/_/g, '/'));
        if (currentGeneration !== generation || activeConnection !== `${connectionId}\0c\0mysql` || !cameras.length) return;
        await loadStyles();
        if (currentGeneration === generation) dispose = cameraPanel(cameras, maxProfile, hlsFallback);
    } catch {
        // Camera discovery is independent of the desktop connection.
    }
}

window.addEventListener('hashchange', updatePanel);
window.addEventListener('pagehide', () => { ++generation; dispose?.(); });
window.addEventListener('pageshow', event => { if (event.persisted) void updatePanel(); });
void updatePanel();
