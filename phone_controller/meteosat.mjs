const endpoint = 'https://view.eumetsat.int/geoserver/msg_rss/wms';
const layer = 'ir039_nrt';
const refreshInterval = 60_000;

function mapRequest(params) {
    return `${endpoint}?${new URLSearchParams({SERVICE: 'WMS', ...params})}`;
}

async function get(url) {
    const response = await fetch(url, {
        credentials: 'omit', referrerPolicy: 'no-referrer', signal: AbortSignal.timeout(12_000),
    });
    if (!response.ok) throw new Error('EUMETView request failed.');
    return response;
}

async function latestScan() {
    const response = await get(mapRequest({VERSION: '1.3.0', REQUEST: 'GetCapabilities'}));
    const document = new DOMParser().parseFromString(await response.text(), 'application/xml');
    const layers = document.getElementsByTagNameNS('*', 'Layer');
    for (const entry of layers) {
        const fields = [...entry.children];
        const name = fields.find(child => child.localName === 'Name')?.textContent.trim();
        if (name !== layer && name !== `msg_rss:${layer}`) continue;
        const time = fields.find(child => child.localName === 'Dimension' &&
            child.getAttribute('name') === 'time')?.getAttribute('default');
        const stamp = Date.parse(time);
        if (Number.isFinite(stamp)) return stamp;
    }
    throw new Error('EUMETView did not publish a scan time.');
}

async function frameUrl(stamp) {
    const response = await get(mapRequest({
        VERSION: '1.1.1', REQUEST: 'GetMap', LAYERS: `msg_rss:${layer}`, STYLES: '',
        SRS: 'EPSG:4326', BBOX: '-25,34,42,70', WIDTH: 720, HEIGHT: 480,
        FORMAT: 'image/png', TIME: new Date(stamp).toISOString(),
    }));
    const frame = await response.blob();
    if (frame.type !== 'image/png') throw new Error('EUMETView did not return an image.');
    const url = URL.createObjectURL(frame);
    try {
        const preview = new Image();
        preview.src = url;
        await preview.decode();
        return url;
    } catch (error) {
        URL.revokeObjectURL(url);
        throw error;
    }
}

export function meteosat(panel) {
    const image = panel.querySelector('img');
    const time = panel.querySelector('time');
    const status = panel.querySelector('[role=status]');
    let displayed = null;
    let nextCheck = 0;
    let loading = false;

    async function refresh() {
        if (!panel.open || document.hidden || loading || Date.now() < nextCheck) return;
        loading = true;
        nextCheck = Date.now() + refreshInterval;
        if (displayed === null) status.textContent = 'Loading latest scan…';
        try {
            const stamp = await latestScan();
            if (displayed === null || stamp > displayed) {
                const url = await frameUrl(stamp);
                if (displayed !== null) URL.revokeObjectURL(image.src);
                image.src = url;
                image.hidden = false;
                displayed = stamp;
                time.dateTime = new Date(stamp).toISOString();
                time.textContent = `${time.dateTime.slice(0, 16).replace('T', ' ')} UTC`;
                time.hidden = false;
            }
            const minutes = Math.max(0, Math.round((Date.now() - displayed) / 60_000));
            status.textContent = `Scan age ${minutes} min${minutes >= 30 ? ' · No recent frame' : ''}`;
        } catch {
            status.textContent = displayed === null ? 'Latest scan unavailable.' : 'Update unavailable · Showing last scan.';
        } finally {
            loading = false;
        }
    }

    panel.addEventListener('toggle', refresh);
    document.addEventListener('visibilitychange', refresh);
    window.setInterval(refresh, refreshInterval);
}
