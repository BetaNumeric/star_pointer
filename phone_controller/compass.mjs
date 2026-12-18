const wrap = angle => ((angle % 360) + 360) % 360;

export function compassHeading(event) {
    const {webkitCompassHeading: heading, webkitCompassAccuracy: accuracy, absolute, alpha} = event;
    if (Number.isFinite(heading)) {
        return heading >= 0 && heading <= 360 && !(accuracy < 0) ? wrap(heading) : null;
    }
    return absolute && Number.isFinite(alpha) && alpha >= 0 && alpha <= 360 ? wrap(-alpha) : null;
}

export function localController(value) {
    if (!value) return null;
    let url;
    try { url = new URL(value); }
    catch { return null; }
    if (url.protocol !== 'http:' || url.username || url.password) return null;
    const host = url.hostname;
    const [first, second] = host.split('.').map(Number);
    const privateIP = /^(\d+\.){3}\d+$/.test(host) &&
        (first === 10 || first === 127 || (first === 192 && second === 168) ||
            (first === 172 && second >= 16 && second <= 31));
    if (!privateIP && !host.endsWith('.local') && host !== 'localhost' && host !== '[::1]') return null;
    return new URL('/', url.origin);
}

export function headingFromHash(hash) {
    const value = new URLSearchParams(hash.slice(1)).get('mount-heading');
    if (value === null || !/^\d{1,3}$/.test(value)) return null;
    return Number(value) < 360 ? Number(value) : null;
}

export function mountCompass(root, useHeading, {buttonLabel = 'Use heading', copy = false, locate} = {}) {
    const compact = Boolean(locate);
    root.innerHTML = `
        ${compact ? '' : '<p>Hold the phone flat. Point its top edge toward the side the mount tilts toward with positive tilt at pan 0°.</p>'}
        <div class="compass-face" aria-hidden="true">
            ${compact ? '' : '<span>N</span><span>E</span><span>S</span><span>W</span>'}<b hidden></b>
        </div>
        <div class="compass-reading" data-reading>—°</div>
        <p class="compass-status" role="status">${compact ? 'Hold phone flat' : 'Tap Enable compass to start.'}</p>
        ${compact ? '' : `<label>Magnetic declination ° <input type="number" step="any" placeholder="0"></label>
        <p class="compass-note">Enter local declination for true north. East is positive.</p>`}
        <div class="compass-actions">
            <button type="button" data-enable>Enable compass</button>
            ${compact ? '<button type="button" data-locate>Use location</button>' : ''}
            <button type="button" data-use disabled></button>
            <button type="button" data-copy hidden disabled>Copy heading</button>
        </div>`;
    const needle = root.querySelector('.compass-face b');
    const reading = root.querySelector('[data-reading]');
    const status = root.querySelector('[role=status]');
    const correction = root.querySelector('input');
    const enable = root.querySelector('[data-enable]');
    const use = root.querySelector('[data-use]');
    const copyButton = root.querySelector('[data-copy]');
    const locationButton = root.querySelector('[data-locate]');
    use.textContent = buttonLabel;
    use.hidden = !useHeading;
    copyButton.hidden = !copy;
    let raw = null, heading = null, timer, session = 0;
    let localDeclination = null, locationStatus = '';

    function display() {
        const declination = compact ? localDeclination ?? 0 :
            correction.value === '' && !correction.validity.badInput ? 0 : correction.valueAsNumber;
        const valid = Number.isFinite(declination) && Math.abs(declination) <= 180;
        heading = raw === null || !valid ? null : wrap(Math.round(raw + declination));
        const label = heading === null ? '—°' : `${heading}°`;
        if (reading.textContent !== label) reading.textContent = label;
        use.disabled = copyButton.disabled = heading === null;
        needle.hidden = heading === null;
        needle.style.transform = heading === null ? '' : `rotate(${compact ? -heading : heading}deg)`;
        const message = compact ? locationStatus || (raw === null ? 'Hold phone flat' :
            localDeclination === null ? 'Magnetic north' : 'True north') :
            !valid ? 'Enter a correction between −180° and 180°.' :
            raw === null ? 'Waiting for a compass reading…' : 'Keep the phone clear of motors and steel.';
        if (status.textContent !== message) status.textContent = message;
    }

    function sample(event) {
        const value = compassHeading(event);
        if (value === null) return;
        const firstReading = raw === null;
        raw = firstReading ? value : wrap(raw + 0.3 * (wrap(value - raw + 180) - 180));
        if (firstReading) clearTimeout(timer);
        display();
    }

    function stop(message = compact ? 'Hold phone flat' : 'Tap Enable compass to start.') {
        session++;
        clearTimeout(timer);
        window.removeEventListener('deviceorientation', sample);
        window.removeEventListener('deviceorientationabsolute', sample);
        raw = null;
        display();
        status.textContent = message;
        enable.disabled = false;
        enable.textContent = 'Enable compass';
    }

    enable.addEventListener('click', async () => {
        if (enable.textContent === 'Stop compass') {
            stop();
            return;
        }
        const Orientation = window.DeviceOrientationEvent;
        if (!window.isSecureContext || !Orientation) {
            status.textContent = 'Compass unavailable in this browser.';
            return;
        }
        const started = ++session;
        enable.disabled = true;
        try {
            if (typeof Orientation.requestPermission === 'function' &&
                await Orientation.requestPermission(true) !== 'granted') {
                if (started === session) stop('Motion & Orientation access was denied.');
                return;
            }
        } catch {
            if (started === session) stop('Could not access Motion & Orientation.');
            return;
        }
        if (started !== session) return;
        window.addEventListener('deviceorientation', sample);
        window.addEventListener('deviceorientationabsolute', sample);
        display();
        enable.disabled = false;
        enable.textContent = 'Stop compass';
        timer = setTimeout(() => stop('No compass reading. Check sensor access and try again.'), 7000);
    });

    locationButton?.addEventListener('click', async () => {
        locationButton.disabled = true;
        locationStatus = 'Getting location…';
        display();
        try {
            localDeclination = await locate();
            locationStatus = '';
            locationButton.hidden = true;
        } catch (error) {
            locationStatus = error.message;
        } finally {
            locationButton.disabled = false;
            display();
        }
    });

    correction?.addEventListener('input', event => {
        event.stopPropagation();
        if (raw !== null) display();
    });
    correction?.addEventListener('keydown', event => {
        if (event.key === 'Enter') event.preventDefault();
    });
    use.addEventListener('click', () => {
        if (heading !== null) useHeading(heading);
    });
    copyButton.addEventListener('click', async () => {
        if (heading === null) return;
        try {
            await navigator.clipboard.writeText(String(heading));
            stop('Heading copied. Paste it into Mount heading.');
        } catch {
            stop(`Enter ${heading}° in Mount heading.`);
        }
    });
    window.addEventListener('pagehide', () => stop());
    return stop;
}
