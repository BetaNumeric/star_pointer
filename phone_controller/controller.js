import {SkyMap} from './sky.mjs';
import {manualPad} from './manual-pad.mjs';
import {headingFromHash, localController, mountCompass} from './compass.mjs';
import {meteosat} from './meteosat.mjs';

const byId = id => document.getElementById(id);
const fields = byId('settings').elements;
const saveSettings = byId('settings').querySelector('[type=submit]');
const phoneTime = document.querySelector('[data-action="use-phone-time"]');
const feedbackButtons = {
    settings: {element: saveSettings, pending: 'Saving…', done: 'Settings saved.'},
    'use-phone-time': {element: phoneTime, pending: 'Updating time…', done: 'Clock updated from phone.'},
};
const aim = byId('aim');
const catalogChoice = byId('orbit-group');
const missionFilter = byId('mission-filter');
const operationalFilter = byId('operational-filter');
const intensity = byId('intensity');
const joystick = byId('joystick');
const stops = document.querySelectorAll('[data-action="stop"]');
const powerLabels = {
    'restart-controller': 'Restart Star Pointer',
    'reboot-pi': 'Reboot the Pi',
    'shutdown-pi': 'Shut down the Pi',
};
const catalogNames = Object.fromEntries([...catalogChoice.options].map(option => [option.value, option.textContent]));
const keyName = 'star-pointer-key';
function storedKey(storage) {
    try { return window[storage].getItem(keyName) || ''; }
    catch { return ''; }
}
function forgetKeys() {
    for (const storage of ['localStorage', 'sessionStorage']) {
        try { window[storage].removeItem(keyName); }
        catch { /* Storage can be disabled by browser settings. */ }
    }
}
let key = storedKey('localStorage') || storedKey('sessionStorage');
let current = null;
let powerAction = null;
let saving = 0;
let edited = false;
let intensityEdited = false;
let revision = 0;
const sky = new SkyMap(request, updateStartButton);
const meteosatPanel = byId('meteosat');
meteosat(meteosatPanel);
byId('pick-meteosat').addEventListener('click', () => {
    const id = 40732;
    if (![...sky.select.options].some(option => option.value === String(id))) {
        showNotice('Meteosat-11 is not visible in this catalog. Try Weather satellites and clear any filters.');
        return;
    }
    sky.choose({kind: 'satellite', id});
    showNotice();
});
const canJog = () => current?.ready && current.manual && !current.laser_requested && !current.laser_test;
const releaseManual = manualPad(joystick, command, canJog);
byId('manual-controls').addEventListener('toggle', event => { if (!event.target.open) releaseManual(); });

function showNotice(message = '', success = false) {
    byId('notice').textContent = message;
    byId('notice').hidden = !message;
    byId('notice').classList.toggle('success', success);
}

function showLocked() {
    byId('controller').hidden = true;
    byId('unlock').hidden = false;
    byId('connection').textContent = 'Locked';
    sky.clear();
    meteosatPanel.open = false;
    releaseManual();
    byId('mount-compass').open = false;
}

async function request(path, options = {}, binary = false) {
    const requestKey = key;
    const response = await fetch(path, {
        cache: 'no-store', signal: AbortSignal.timeout(binary ? 12000 : 4500), ...options,
        headers: { Authorization: `Bearer ${requestKey}`, ...options.headers },
    });
    const serverVersion = response.headers.get('X-Controller-Version');
    if (serverVersion) {
        byId('version-update').hidden = byId('controller-version').textContent === `v${serverVersion}`;
    }
    if (binary && response.ok) return response.arrayBuffer();
    const body = await response.json();
    if (response.status === 401 && key === requestKey) {
        key = '';
        current = null;
        forgetKeys();
        showLocked();
    }
    if (!response.ok) throw new Error(body.error);
    return body;
}

function render(state) {
    const fillSettings = !edited;
    current = state;
    powerAction = state.power_action;
    byId('unlock').hidden = true;
    byId('controller').hidden = false;
    byId('connection').textContent = state.demo ? 'Demo' : state.ready ? `Uno · ${state.mode}` : 'Uno offline';
    renderTarget();
    if (byId('status').textContent !== state.message) byId('status').textContent = state.message;
    byId('system-controls').hidden = !state.system_controls;
    for (const action of Object.keys(powerLabels)) {
        document.querySelector(`[data-action="${action}"]`).disabled = !!state.power_action;
    }
    byId('target-label').textContent = (state.following || state.intent === 'follow') ?
        ({nearest_distance: 'Following · nearest by distance', nearest_zenith: 'Following · closest to zenith',
          selected: 'Following · selected satellite'})[state.follow_mode] : state.manual ? 'Manual control' : 'Mount';
    byId('clock').textContent = state.clock ? `Clock · ${state.clock_source}` : 'Clock needs synchronization';
    const mission = state.settings.mission_filter ?? 'all', operational = state.settings.operational_filter ?? 'all';
    const filterApplied = mission !== 'all' || operational !== 'all';
    const count = filterApplied ? `${state.orbit_count.toLocaleString()} of ${state.orbit_total.toLocaleString()} match` :
        `${state.orbit_count.toLocaleString()} saved`;
    byId('catalog-count').textContent = count + (state.old_orbits ? ' · over 7 days old' : '');
    byId('catalog').textContent = state.orbit_staged ? 'New orbits ready · apply between targets or when idle' : state.catalog;
    const updated = byId('catalog-updated');
    updated.hidden = !state.orbit_downloaded;
    if (!updated.hidden) {
        updated.dateTime = state.orbit_downloaded;
        updated.textContent = `Orbit data saved ${state.orbit_downloaded.slice(0, 16).replace('T', ' ')} UTC`;
    }
    for (const option of catalogChoice.options) {
        const group = option.value, count = group === 'combined' ? null : state.groups[group];
        const text = catalogNames[group] + (count ? ` · ${count.toLocaleString()}` : '');
        if (option.textContent !== text) option.textContent = text;
        if (group === 'imported' || group === 'historical') option.hidden = !count && group !== state.orbit_group;
    }
    if (catalogChoice.value !== state.orbit_group) catalogChoice.value = state.orbit_group;
    for (const {element} of Object.values(feedbackButtons)) element.disabled = element.hasAttribute('aria-busy');
    const active = state.following || !!state.intent || state.centering || state.jogging || state.laser_test;
    catalogChoice.disabled = active || state.orbit_pending;
    missionFilter.disabled = operationalFilter.disabled = active;
    missionFilter.value = mission;
    operationalFilter.value = operational;
    byId('satellite-filter-note').textContent = filterApplied && !state.orbit_count
        ? 'No matches here. Try All loaded catalogs or Retired and revived examples.'
        : state.characteristics_updated ? `GCAT · J. McDowell · ${state.characteristics_updated}` : 'Mission metadata unavailable.';
    for (const button of stops) button.disabled = !state.ready && !active;
    document.querySelector('[data-action="center"]').disabled = !state.ready || active;
    document.querySelector('[data-action="refresh"]').disabled = !state.can_refresh || state.orbit_pending ||
        !state.clock || state.demo;
    aim.querySelector('[type=submit]').disabled = !state.ready || active || state.laser_requested;
    const guard = byId('guard-status');
    guard.hidden = !state.settings.aircraft_guard;
    if (!guard.hidden) guard.textContent = state.aircraft_guard_status || 'Aircraft blanking enabled';
    const laser = byId('laser');
    const canTest = !active && state.mode === 'HOLD';
    laser.disabled = !state.ready || (!state.laser_requested && !state.laser_test &&
        !(state.following && state.acquired) && !canTest);
    laser.textContent = state.laser_test ? 'Stop laser test' : state.laser_on ? 'Laser on · turn off' :
        state.laser_requested ? 'Laser blanked · turn off' : canTest ? 'Test laser · 2 s' : 'Laser off · turn on';
    laser.setAttribute('aria-pressed', String(state.laser_on));
    const manual = byId('manual-toggle');
    manual.textContent = state.manual ? 'End manual control' : 'Enable manual control';
    manual.disabled = !state.ready || (active && !state.manual);
    joystick.setAttribute('aria-disabled', String(!canJog()));
    byId('intensity-control').hidden = !state.laser_pwm;
    intensity.disabled = !state.ready;
    if (!intensityEdited) showIntensity(state.settings.brightness);
    if (fillSettings) {
        for (const [name, value] of Object.entries(state.settings)) {
            if (!fields[name]) continue;
            if (fields[name].type === 'checkbox') fields[name].checked = value;
            else if (fields[name].value !== String(value)) fields[name].value = value;
        }
    }
    const heading = headingFromHash(location.hash);
    const coordinates = coordinatesFromHash(location.hash);
    if (heading !== null || coordinates) {
        history.replaceState(history.state, '', location.pathname + location.search);
        fields.heading.closest('details').open = true;
        if (coordinates) usePhoneCoordinates(coordinates);
        else useCompassHeading(heading);
        (coordinates ? fields.latitude : fields.heading).scrollIntoView({block: 'center'});
    }
    sky.update(state);
    updateStartButton();
}

function renderTarget() {
    const range = current?.distance_km;
    const distance = byId('show-distance').checked && range !== null && range !== undefined ?
        ` · ${range.toLocaleString()} km` : '';
    byId('target').textContent = current?.target ? current.target + distance : '—';
    const age = current?.target_element_age_days;
    const ageLabel = byId('target-orbit-age');
    ageLabel.hidden = !Number.isFinite(age);
    if (!ageLabel.hidden) {
        const time = Math.abs(age) >= 1 ? `${Math.abs(age).toFixed(1)} d` : `${Math.round(Math.abs(age)*24)} h`;
        ageLabel.textContent = age < 0 ? `Orbit epoch · ${time} ahead` : `Orbit epoch · ${time} old`;
    }
}

function updateStartButton() {
    const active = current?.following || current?.intent || current?.centering || current?.jogging || current?.laser_test;
    const hasSelection = sky.selection?.kind === 'satellite' && sky.orbitVersion === current?.orbit_version;
    document.querySelector('[data-action="start"]').disabled = !current?.ready || active || !current.clock ||
        !current.orbit_count || (byId('follow-mode').value === 'selected' && !hasSelection);
}

function showIntensity(value) {
    intensity.value = value;
    byId('intensity-value').value = `${value}%`;
}

async function poll() {
    const version = revision;
    if (key && !saving && !document.hidden) {
        try {
            const state = await request('api/status');
            if (version === revision) render(state);
        } catch (error) {
            if (version === revision && !byId('controller').hidden) {
                current = null;
                releaseManual();
                joystick.setAttribute('aria-disabled', 'true');
                intensity.disabled = true;
                sky.disconnect();
                byId('connection').textContent = 'Connection lost';
                byId('status').textContent = powerAction === 'shutdown-pi' ?
                    'Pi offline · power it on to reconnect' : 'Waiting for the Pi';
                document.querySelectorAll('.controls button:not(#lock, #phone-location, #mount-compass button)').forEach(button => {
                    button.disabled = true;
                });
                catalogChoice.disabled = true;
                missionFilter.disabled = operationalFilter.disabled = true;
                for (const button of stops) button.disabled = true;
            }
        }
    }
    setTimeout(poll, current?.mount_motion?.moving || current?.centering || current?.intent === 'center' ||
        current?.intent === 'aim' || current?.following || current?.jogging || current?.laser_test ? 300 : 1200);
}

async function command(action, data = {}) {
    if (!current || (saving && action !== 'stop' && action !== 'laser-off')) return;
    const version = ++revision;
    saving++;
    const feedback = feedbackButtons[action];
    const label = feedback?.element.textContent;
    if (feedback) {
        feedback.element.textContent = feedback.pending;
        feedback.element.disabled = true;
        feedback.element.setAttribute('aria-busy', 'true');
    }
    if (action !== 'jog' && action !== 'jog-stop') showNotice();
    try {
        const state = await request('api/command', {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, data }),
        });
        if (action === 'settings') edited = false;
        if (version === revision) {
            render(state);
            if (feedback) showNotice(feedback.done, true);
        }
        return true;
    } catch (error) {
        if (version === revision) showNotice(error.message);
        return false;
    } finally {
        saving--;
        if (feedback) {
            feedback.element.textContent = label;
            feedback.element.removeAttribute('aria-busy');
            feedback.element.disabled = !current;
        }
    }
}

byId('unlock').addEventListener('submit', async event => {
    event.preventDefault();
    const version = ++revision;
    key = byId('key').value.trim();
    try {
        const state = await request('api/status');
        if (version !== revision) return;
        showNotice();
        render(state);
        forgetKeys();
        try {
            window[byId('remember').checked ? 'localStorage' : 'sessionStorage'].setItem(keyName, key);
        } catch { /* The current connection still works when storage is disabled. */ }
        byId('key').value = '';
    } catch (error) {
        if (version === revision) showNotice(error.message);
    }
});

byId('lock').addEventListener('click', () => {
    revision++;
    key = '';
    current = null;
    edited = false;
    intensityEdited = false;
    forgetKeys();
    showLocked();
    showNotice();
});

document.querySelectorAll('[data-action]').forEach(button => button.addEventListener('click', () => {
    const action = button.dataset.action;
    if (Object.hasOwn(powerLabels, action)) {
        if (confirm(`${powerLabels[action]}? Tracking will stop and the laser will turn off.`))
            command(action, {confirm: true});
        return;
    }
    if (action === 'use-phone-time' && current?.following && !confirm('Update the clock and stop this following session?')) return;
    if (action === 'start') {
        const mode = byId('follow-mode').value;
        command(action, {mode, norad: mode === 'selected' ? sky.selection?.id : undefined});
    } else {
        command(action, action === 'use-phone-time' ? { utc: new Date().toISOString() } : {});
    }
}));
byId('follow-mode').addEventListener('change', updateStartButton);
byId('show-distance').addEventListener('change', renderTarget);
catalogChoice.addEventListener('change', () => command('catalog', {group: catalogChoice.value}));
for (const select of [missionFilter, operationalFilter]) {
    select.addEventListener('change', () => command('orbit-filters', {
        mission_filter: missionFilter.value, operational_filter: operationalFilter.value,
    }));
}
aim.addEventListener('submit', event => {
    event.preventDefault();
    command('aim', {azimuth: aim.elements.azimuth.valueAsNumber, elevation: aim.elements.elevation.valueAsNumber});
});
byId('laser').addEventListener('click', () => {
    if (current?.laser_requested || current?.laser_test) command('laser-off');
    else if (current?.acquired && confirm('Turn on the laser?')) command('laser-on');
    else if (!current?.following && current?.mode === 'HOLD' &&
            confirm('Test for 2 seconds? Point at a safe indoor beam stop first.')) command('laser-test');
});
byId('manual-toggle').addEventListener('click', () => command(current?.manual ? 'stop' : 'manual'));
intensity.addEventListener('input', () => {
    intensityEdited = true;
    showIntensity(intensity.value);
});
intensity.addEventListener('change', async () => {
    const percent = intensity.valueAsNumber;
    await command('brightness', {percent});
    intensityEdited = false;
    if (current) showIntensity(current.settings.brightness);
});
intensity.addEventListener('pointercancel', () => {
    intensityEdited = false;
    if (current) showIntensity(current.settings.brightness);
});
byId('settings').addEventListener('input', () => { edited = true; });
byId('settings').addEventListener('submit', event => {
    event.preventDefault();
    const data = Object.fromEntries([...fields].filter(field => field.name).map(field => [
        field.name, field.type === 'checkbox' ? field.checked : field.valueAsNumber,
    ]));
    if (current?.following && !confirm('Save settings and stop this following session?')) return;
    command('settings', data);
});

const phoneLocation = byId('phone-location');
function coordinatesFromHash(hash) {
    const params = new URLSearchParams(hash.slice(1));
    const values = ['latitude', 'longitude'].map(key => params.get(key));
    if (!values.every(value => value && /^-?\d{1,3}(\.\d{1,6})?$/.test(value))) return null;
    const [latitude, longitude] = values.map(Number);
    return Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180 ? {latitude, longitude} : null;
}

function usePhoneCoordinates({latitude, longitude}) {
    fields.latitude.value = latitude.toFixed(6);
    fields.longitude.value = longitude.toFixed(6);
    edited = true;
    showNotice('Location filled in. Tap Save settings to use it.');
}

if (window.isSecureContext && navigator.geolocation) {
    phoneLocation.hidden = false;
    phoneLocation.addEventListener('click', () => {
        const version = revision;
        phoneLocation.disabled = true;
        navigator.geolocation.getCurrentPosition(({coords}) => {
            phoneLocation.disabled = false;
            if (version !== revision) return;
            usePhoneCoordinates(coords);
        }, error => {
            phoneLocation.disabled = false;
            if (version === revision) showNotice(error.message || 'Phone location unavailable.');
        }, {timeout: 10000, maximumAge: 30000});
    });
} else if (!window.isSecureContext) {
    const url = new URL('https://betanumeric.github.io/star_pointer/compass/');
    const controller = localController(location.origin);
    url.hash = new URLSearchParams({mode: 'location', ...(controller && {controller: controller.href})});
    const link = document.createElement('a');
    link.href = url.href;
    link.referrerPolicy = 'no-referrer';
    phoneLocation.hidden = false;
    phoneLocation.addEventListener('click', () => link.click());
}

function useCompassHeading(heading) {
    fields.heading.value = heading;
    edited = true;
    showNotice('Heading filled in. Tap Save settings to use it.');
}

const compassDetails = byId('mount-compass');
const compassPanel = compassDetails.querySelector('.mount-compass');
if (window.isSecureContext) {
    const stopCompass = mountCompass(compassPanel, heading => {
        useCompassHeading(heading);
        compassDetails.open = false;
    });
    const settingsDetails = byId('settings').closest('details');
    for (const details of [compassDetails, settingsDetails]) {
        details.addEventListener('toggle', () => { if (!details.open) stopCompass(); });
    }
} else {
    const link = document.createElement('a');
    const compassUrl = new URL('https://betanumeric.github.io/star_pointer/compass/');
    const controller = localController(location.origin);
    if (controller) compassUrl.hash = new URLSearchParams({controller: controller.href});
    link.href = compassUrl.href;
    link.referrerPolicy = 'no-referrer';
    link.textContent = 'Open phone compass';
    const note = document.createElement('p');
    note.textContent = 'Requires internet. You can copy the reading back into Mount heading.';
    compassPanel.append(link, note);
}

showLocked();
poll();
if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('service-worker.js').catch(() => {});
}
