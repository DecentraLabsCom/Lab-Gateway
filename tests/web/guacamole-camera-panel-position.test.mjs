import assert from 'node:assert/strict';
import test from 'node:test';
import { createCameraPanelPosition } from '../../web/assets/js/guacamole-camera-panel-position.js';

function panelAt(left, top) {
    return {
        style: {},
        getBoundingClientRect: () => ({ left, top }),
    };
}

test('restores the compact launcher position after the expanded panel is moved', () => {
    const panel = panelAt(412, 38);
    const position = createCameraPanelPosition(panel);

    position.rememberCollapsed();
    panel.getBoundingClientRect = () => ({ left: 18, top: 164 });
    assert.equal(position.restoreCollapsed(), true);

    assert.equal(panel.style.left, '412px');
    assert.equal(panel.style.top, '38px');
    assert.equal(panel.style.right, 'auto');
});

test('captures the current compact position again on a later open cycle', () => {
    const panel = panelAt(412, 38);
    const position = createCameraPanelPosition(panel);

    position.rememberCollapsed();
    panel.getBoundingClientRect = () => ({ left: 412, top: 38 });
    position.restoreCollapsed();
    panel.getBoundingClientRect = () => ({ left: 680, top: 92 });
    position.rememberCollapsed();
    panel.getBoundingClientRect = () => ({ left: 10, top: 10 });
    position.restoreCollapsed();

    assert.equal(panel.style.left, '680px');
    assert.equal(panel.style.top, '92px');
});
