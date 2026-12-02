import assert from 'node:assert/strict';
import test from 'node:test';
import { cameraStats, qualityOf } from '../../web/assets/js/guacamole-camera-quality.js';

const previous = { received: 300, lost: 5, decoded: 100, dropped: 0, freezes: 1, rtt: 0.1 };
const healthy = { received: 600, lost: 5, decoded: 150, dropped: 0, freezes: 1, rtt: 0.1 };

test('evaluates deltas and detects congestion, missed frames and freezes', () => {
    assert.equal(qualityOf(null, healthy), 'unknown');
    assert.equal(qualityOf(previous, healthy), 'good');
    for (const change of [{ lost: 30 }, { dropped: 25 }, { freezes: 2 }, { decoded: 100 }, { rtt: 0.6 }]) {
        assert.equal(qualityOf(previous, { ...healthy, ...change }), 'poor');
    }
});

test('reads the selected ICE pair and tolerates optional receiver metrics', () => {
    const report = new Map([
        ['audio', { type: 'inbound-rtp', kind: 'audio' }],
        ['video', { type: 'inbound-rtp', kind: 'video', transportId: 'transport', packetsReceived: 47, framesDecoded: 15 }],
        ['transport', { selectedCandidatePairId: 'pair' }],
        ['pair', { currentRoundTripTime: 0.15 }],
    ]);
    assert.deepEqual(cameraStats(report), { received: 47, lost: 0, decoded: 15, dropped: 0, freezes: 0, rtt: 0.15 });
    assert.equal(cameraStats(new Map()), null);
});
