export function cameraStats(report) {
    const stream = [...report.values()].find(item => item.type === 'inbound-rtp' && item.kind === 'video');
    if (!stream) return null;
    const transport = report.get(stream.transportId);
    const pair = report.get(transport?.selectedCandidatePairId);
    return {
        received: stream.packetsReceived || 0,
        lost: stream.packetsLost || 0,
        decoded: stream.framesDecoded || 0,
        dropped: stream.framesDropped || 0,
        freezes: stream.freezeCount || 0,
        rtt: pair?.currentRoundTripTime || 0,
    };
}

export function qualityOf(previous, current) {
    if (!previous || !current) return 'unknown';
    const received = current.received - previous.received;
    const lost = Math.max(0, current.lost - previous.lost);
    const decoded = current.decoded - previous.decoded;
    const dropped = current.dropped - previous.dropped;
    if (decoded <= 0 || current.freezes > previous.freezes || current.rtt > 0.45
        || lost / Math.max(1, received + lost) > 0.04
        || dropped / Math.max(1, decoded + dropped) > 0.12) return 'poor';
    return 'good';
}
