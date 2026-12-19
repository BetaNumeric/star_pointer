import {degrees, radians} from '../visualizer/model.mjs';
import {skyDirections} from '../visualizer/stars.mjs';
import {AircraftLayer} from './aircraft-layer.mjs';
import {interpolateDirection} from './orbits.mjs';
import {mountDirection, mountPath} from './mount-path.mjs';
import {matchesGhost, ReentryLayer} from './reentries.mjs';

const byId = id => document.getElementById(id);
const circle = 2 * Math.PI;
const wrap = angle => ((angle % 360) + 360) % 360;
const skyDirection = ([east, up, south]) => ({
    az: wrap(degrees(Math.atan2(east, -south))),
    el: degrees(Math.atan2(up, Math.hypot(east, south))),
});
const inReach = ({az, el}, coverage) => el >= 90 || coverage.some(([start, span, floor]) =>
    el >= floor && wrap(az - start) <= span);
const km = new Intl.NumberFormat(undefined, {maximumFractionDigits: 0});
const checked = name => byId(name).checked;
const ghostColor = '#94acc8';
const utcLabel = time => new Date(time).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';

function rememberLayers() {
    const fields = [...document.querySelectorAll('.layer-options input, #reentry-view, #ghost-type')];
    try {
        const saved = JSON.parse(localStorage.getItem('star-pointer-layers') || '{}');
        for (const field of fields) {
            if (field.type === 'checkbox' && typeof saved[field.id] === 'boolean') field.checked = saved[field.id];
            if (field.type === 'number' && typeof saved[field.id] === 'number') field.value = saved[field.id];
            if (field.type === 'select-one') {
                const value = saved[field.id] ?? (field.id === 'reentry-view' && saved['reentries-only'] ? 'candidates' : 'all');
                if ([...field.options].some(option => option.value === value)) field.value = value;
            }
        }
    } catch { /* The current page works without local storage. */ }
    for (const field of fields) field.addEventListener('change', () => {
        try {
            localStorage.setItem('star-pointer-layers', JSON.stringify(Object.fromEntries(fields.map(input =>
                [input.id, input.type === 'checkbox' ? input.checked : input.type === 'number' ?
                    input.valueAsNumber : input.value]))));
        } catch { /* Storage is optional. */ }
    });
}

export class SkyMap {
    constructor(request, onSelection) {
        this.request = request;
        this.onSelection = onSelection;
        this.canvas = byId('sky');
        this.ctx = this.canvas.getContext('2d');
        this.select = byId('satellite-select');
        this.reentryView = byId('reentry-view');
        this.aircraft = new AircraftLayer(request);
        this.reentries = new ReentryLayer(request, ({id}) => {
            const shown = [...this.select.options].some(option => option.value === String(id));
            byId('reentry-inspect-note').textContent = shown ? '' : 'This object is outside the current sky map view.';
            if (shown) this.choose({kind: 'satellite', id});
        }, () => {
            if (this.selection?.kind === 'satellite' && this.reentries.decayed.has(this.selection.id)) this.choose(null);
        }, row => this.showGhost(row));
        this.ghostRequest = 0;
        byId('clear-ghost').addEventListener('click', () => this.clearGhost());
        this.worker = null;
        try {
            this.worker = new Worker('/orbit-worker.mjs', {type: 'module'});
            this.worker.addEventListener('message', ({data}) => this.receiveOrbitFrame(data));
            this.worker.addEventListener('error', () => {
                this.worker?.terminate();
                this.worker = null;
                this.orbitError = true;
            });
        } catch { /* The mount controls can work without a map worker. */ }
        this.frameRequest = 0;
        this.nextFrame = 0;
        this.zoom = 1;
        this.anchor = {az: 0, el: 90};
        this.selection = null;
        this.hits = [];
        this.nextOrbitAttempt = 0;
        this.nextStarAttempt = 0;
        this.generation = 0;
        rememberLayers();
        this.reentryView.addEventListener('change', () => {
            if (this.reentryView.value === 'ghost') byId('reported-decays').open = true;
            this.updateGhostVisibility();
        });
        byId('ghost-type').addEventListener('change', () => {
            this.reentries.renderHistory();
            this.updateGhostVisibility();
        });
        this.canvas.addEventListener('click', event => this.pick(event));
        this.select.addEventListener('change', () => this.choose(this.select.value ?
            {kind: 'satellite', id: Number(this.select.value)} : null));
        for (const [id, field] of [['pick-nearest', 'nearest'], ['pick-highest', 'highest']]) {
            byId(id).addEventListener('click', () => {
                if (this[field]) this.choose({kind: 'satellite', id: this[field].id});
            });
        }
        byId('zoom-in').addEventListener('click', () => this.changeZoom(1.35));
        byId('zoom-out').addEventListener('click', () => this.changeZoom(1 / 1.35));
        byId('expand-sky').addEventListener('click', () => this.expand(!this.expanded));
        document.addEventListener('keydown', event => {
            if (event.key === 'Escape' && this.expanded) this.expand(false);
        });
        let nextDraw = 0;
        setInterval(() => {
            const now = performance.now();
            if (now >= nextDraw) {
                this.draw();
                nextDraw = now + (this.state?.mount_motion?.moving ? 40 : 95);
            }
        }, 50);
    }

    update(state) {
        if (this.state && this.selection?.kind === 'satellite' &&
                (state.orbit_group !== this.state.orbit_group ||
                 state.settings.mission_filter !== this.state.settings.mission_filter ||
                 state.settings.operational_filter !== this.state.settings.operational_filter))
            this.choose(null);
        this.state = state;
        this.reentries.update();
        this.connected = true;
        this.updateMount(state.mount_motion);
        const now = Date.parse(state.clock);
        this.clock = Number.isFinite(now) ? {now, stamp: performance.now()} : null;
        const observer = {lat: state.settings.latitude, lon: state.settings.longitude};
        if (observer.lat !== this.observer?.lat || observer.lon !== this.observer?.lon) {
            this.observer = observer;
            this.starFrame = null;
            this.resetOrbitFrame();
            if (this.ghost?.record) this.projectGhost();
        }
        if (state.orbit_version !== this.loadingVersion) {
            this.reentries.setLowOrbits([]);
            this.loadingVersion = state.orbit_version;
            this.orbitVersion = null;
            this.orbitError = !this.worker;
            this.nextOrbitAttempt = 0;
            this.resetOrbitFrame();
        }
        if (checked('show-aircraft')) this.aircraft.update(observer, state.settings.aircraft_range);
        this.loadData(state);
    }

    async loadData(state) {
        const generation = this.generation;
        const now = performance.now();
        if (!this.starData && now >= this.nextStarAttempt) {
            this.nextStarAttempt = now + 15000;
            fetch('sky-stars.json', {signal: AbortSignal.timeout(8000)})
                .then(response => {
                    if (!response.ok) throw new Error('Star data unavailable');
                    return response.json();
                })
                .then(data => { this.starData = data; })
                .catch(() => {});
        }
        const version = state.orbit_version;
        if (!this.worker || version === this.orbitVersion || now < this.nextOrbitAttempt || this.loadingOrbits) return;
        this.loadingOrbits = true;
        try {
            const payload = state.orbit_count ?
                await this.request(`api/orbits?version=${encodeURIComponent(version)}`, {}, true) :
                new TextEncoder().encode('[]').buffer;
            if (!this.worker || generation !== this.generation || version !== this.loadingVersion) return;
            this.worker.postMessage({type: 'load', version, payload}, [payload]);
            this.nextOrbitAttempt = performance.now() + 15000;
        } catch {
            if (generation !== this.generation || version !== this.loadingVersion) return;
            this.orbitError = true;
            this.nextOrbitAttempt = performance.now() + 5000;
        } finally {
            if (generation === this.generation) this.loadingOrbits = false;
        }
    }

    updateMount(motion) {
        if (!motion) {
            this.mountSample = null;
            return;
        }
        const previous = this.mountSample;
        if (previous?.motion.stamp === motion.stamp && previous?.motion.moving === motion.moving) return;
        const at = performance.now();
        const elapsed = previous ? (motion.stamp - previous.motion.stamp)*1000 : 0;
        const animate = motion.moving && previous && elapsed > 0 && elapsed < 1250;
        this.mountSample = {motion, at, from: animate ? this.commandedPose(at) : motion.pose,
            duration: animate ? Math.min(450, elapsed) : 0};
    }

    commandedPose(now = performance.now()) {
        const {motion, at, from, duration} = this.mountSample;
        const fraction = duration ? Math.min(1, (now-at)/duration) : 1;
        return motion.pose.map((angle, axis) => from[axis] + (angle-from[axis])*fraction);
    }

    disconnect() {
        this.connected = false;
        this.mountSample = null;
    }

    resetOrbitFrame() {
        this.frame = this.passFrame = null;
        this.framePending = false;
        this.frameRequest++;
        this.nextFrame = 0;
    }

    clear() {
        this.generation++;
        this.state = this.clock = null;
        this.mountSample = null;
        this.slewPreview = null;
        this.worker?.postMessage({type: 'clear'});
        this.aircraft.clear();
        this.clearGhost();
        this.reentries.clear();
        byId('reentries').open = false;
        this.orbitVersion = this.loadingVersion = null;
        this.loadingOrbits = false;
        this.orbitError = !this.worker;
        this.nextOrbitAttempt = 0;
        this.resetOrbitFrame();
        this.expand(false);
        this.choose(null);
    }

    receiveOrbitFrame(data) {
        if (data.type === 'ghost') {
            if (data.request === this.ghost?.request) this.receiveGhost(data);
            return;
        }
        if (!this.state || data.version !== this.loadingVersion) return;
        if (data.type === 'error') {
            this.orbitError = true;
            this.framePending = false;
        } else if (data.type === 'loaded') {
            this.orbitVersion = data.version;
            this.reentries.setLowOrbits(data.lowOrbits || []);
            this.orbitError = false;
            this.nextFrame = 0;
            this.onSelection();
        } else if (data.request === this.frameRequest) {
            this.framePending = false;
            this.orbitError = false;
            this.frame = data;
            if (data.pass) this.passFrame = data.pass;
        }
    }

    async showGhost({id, kind}) {
        if (!['all', 'ghost'].includes(this.reentryView.value)) {
            this.reentryView.value = 'ghost';
            this.reentryView.dispatchEvent(new Event('change'));
        }
        if (this.ghost?.id === id && (this.ghost.loading || this.ghost.record)) return;
        const ghost = {id, kind, loading: true};
        this.ghost = ghost;
        this.updateGhostVisibility();
        byId('ghost-orbit-name').textContent = `Ghost orbit · NORAD ${id}`;
        byId('ghost-orbit-note').textContent = 'Loading last orbital elements…';
        try {
            const result = await this.request(`api/reentries/ghost?id=${id}`, {signal: AbortSignal.timeout(17_000)});
            if (this.ghost !== ghost) return;
            Object.assign(ghost, result);
            byId('ghost-orbit-name').textContent = `Ghost orbit · ${ghost.name || `NORAD ${id}`}`;
            if (ghost.record) this.projectGhost();
            else byId('ghost-orbit-note').textContent = `Reported decay ${ghost.date} · No final orbital elements available.`;
        } catch (error) {
            if (this.ghost === ghost) byId('ghost-orbit-note').textContent = error.message || 'Last orbit unavailable.';
        } finally {
            ghost.loading = false;
        }
    }

    projectGhost() {
        const ghost = this.ghost;
        ghost.rows = null;
        if (!this.worker) {
            byId('ghost-orbit-note').textContent = 'Orbit calculation unavailable.';
            return;
        }
        ghost.request = ++this.ghostRequest;
        byId('ghost-orbit-note').textContent = 'Calculating a historical pass…';
        this.worker.postMessage({type: 'ghost', request: ghost.request, record: ghost.record, observer: this.observer});
    }

    receiveGhost({epoch, rows}) {
        const ghost = this.ghost;
        ghost.rows = rows;
        const elements = ghost.from_cache ? 'Saved elements' : 'Final elements';
        const history = epoch ? `${elements} ${utcLabel(epoch)} · Reported decay ${ghost.date}` : `Reported decay ${ghost.date}`;
        const detail = rows.length ? `Modeled pass ${utcLabel(rows[0].at)}` : epoch ?
            'No pass above your horizon in the 24 hours before the last elements.' : 'The archived orbit could not be calculated.';
        byId('ghost-orbit-note').textContent = `${history} · ${detail}`;
    }

    clearGhost() {
        this.ghost = null;
        this.updateGhostVisibility();
    }

    updateGhostVisibility() {
        const show = this.ghost && matchesGhost(this.ghost.kind) && ['all', 'ghost'].includes(this.reentryView.value);
        byId('ghost-orbit').hidden = !show;
    }

    requestOrbitFrame(now, selected, tracked) {
        const stamp = performance.now();
        if (!this.worker || !this.orbitVersion || this.framePending || stamp < this.nextFrame) return;
        const interval = this.state.orbit_count > 1000 ? 1500 : 1000;
        const pathId = selected ?? tracked;
        const key = pathId === null ? null : `${pathId}:${Math.floor(now/30000)}`;
        const pass = key && checked('show-path') && checked('show-satellites') &&
            this.reentries.matchesView(pathId, now, this.reentryView.value) && this.passFrame?.key !== key ?
            {id: pathId, key} : null;
        this.nextFrame = stamp + interval;
        this.framePending = true;
        this.worker.postMessage({type: 'frame', version: this.orbitVersion, request: ++this.frameRequest,
            at: now, observer: this.observer, selected, tracked, interval, pass});
    }

    expand(value) {
        this.expanded = value;
        document.body.classList.toggle('sky-expanded', value);
        byId('expand-sky').setAttribute('aria-pressed', String(value));
        byId('expand-sky').setAttribute('aria-label', value ? 'Close expanded map' : 'Expand sky map');
    }

    changeZoom(factor) {
        if (this.zoom === 1 && factor > 1) this.anchor = this.pickedDirection || {az: 0, el: 90};
        this.zoom = Math.max(1, Math.min(4, this.zoom * factor));
    }

    project(az, el, radius = this.radius) {
        const distance = radius * (90 - el) / 90;
        return [distance * Math.sin(radians(az)), -distance * Math.cos(radians(az))];
    }

    dot(x, y, radius, color) {
        const ctx = this.ctx;
        ctx.beginPath();
        ctx.arc(x, y, radius, 0, circle);
        ctx.fillStyle = color;
        ctx.fill();
    }

    ring(x, y, radius, color) {
        const ctx = this.ctx;
        ctx.beginPath();
        ctx.arc(x, y, radius, 0, circle);
        ctx.strokeStyle = color;
        ctx.stroke();
    }

    label(text, x, y, color = '#b7c8db') {
        const ctx = this.ctx;
        ctx.lineWidth = 3;
        ctx.strokeStyle = '#0c121c';
        ctx.strokeText(text, x, y);
        ctx.lineWidth = 1;
        ctx.fillStyle = color;
        ctx.fillText(text, x, y);
    }

    grid(coverage) {
        const ctx = this.ctx, r = this.radius;
        this.dot(0, 0, r, '#232332');
        for (const [start, span, floor] of coverage) {
            ctx.beginPath();
            ctx.moveTo(0, 0);
            ctx.arc(0, 0, r * (90 - floor) / 90, radians(start - 90), radians(start + span - 90));
            ctx.closePath();
            ctx.fillStyle = '#101e2b';
            ctx.fill();
        }
        for (const fraction of [1/3, 2/3, 1]) this.ring(0, 0, r * fraction, '#344459');
        ctx.beginPath();
        ctx.moveTo(-r, 0);
        ctx.lineTo(r, 0);
        ctx.moveTo(0, -r);
        ctx.lineTo(0, r);
        ctx.strokeStyle = '#344459';
        ctx.stroke();
        for (const [i, cardinal] of [...'NESW'].entries()) {
            const [x, y] = this.project(i * 90, 0, r + 12);
            this.label(cardinal, x - 4, y + 4);
        }
        this.label('60°', 5, -r / 3 - 3);
        this.label('30°', 5, -r * 2 / 3 - 3);
    }

    choose(selection) {
        this.selection = selection;
        this.passFrame = null;
        this.nextFrame = 0;
        this.pickedDirection = null;
        this.onSelection();
    }

    pick(event) {
        const rect = this.canvas.getBoundingClientRect();
        const x = event.clientX - rect.left - this.cx;
        const y = event.clientY - rect.top - this.cy;
        let closest = 16, selected = null;
        for (const hit of this.hits) {
            const distance = Math.hypot(hit.x - x, hit.y - y);
            if (distance < closest) {
                closest = distance;
                selected = hit;
            }
        }
        this.choose(selected);
    }

    drawStars(now) {
        if (!this.starData) return;
        const showStars = byId('show-stars').checked;
        const showLines = byId('show-constellations').checked;
        if (!showStars && !showLines) return;
        const slot = Math.floor(now / 5000);
        if (this.starFrame?.slot !== slot) {
            const {stars, epoch} = this.starData;
            const directions = skyDirections(stars.map(star => star.direction), epoch, now, this.observer);
            const rows = new Map(stars.map((star, i) => [star.hip, {...skyDirection(directions[i]), ...star}]));
            this.starFrame = {slot, rows};
        }
        const {rows} = this.starFrame, ctx = this.ctx;
        if (showLines) {
            ctx.beginPath();
            for (const {paths} of this.starData.patterns) {
                for (const path of paths) {
                    let visible = false;
                    for (const id of path) {
                        const star = rows.get(id);
                        if (!star || star.el < 0) { visible = false; continue; }
                        const xy = this.project(star.az, star.el);
                        if (visible) ctx.lineTo(...xy);
                        else ctx.moveTo(...xy);
                        visible = true;
                    }
                }
            }
            ctx.strokeStyle = '#45617b';
            ctx.stroke();
        }
        if (!showStars) return;
        const labels = checked('show-star-labels');
        for (const star of rows.values()) {
            if (star.el < 0) continue;
            const [x, y] = this.project(star.az, star.el);
            const selected = this.selection?.kind === 'star' && this.selection.id === star.hip;
            this.dot(x, y, Math.max(.65, 1.65 - star.magnitude * .22), '#d2deed');
            this.hits.push({kind: 'star', id: star.hip, x, y});
            if (selected) this.ring(x, y, 7, '#fff');
            if ((labels && star.name && star.magnitude <= 1.5) || selected)
                this.label(star.name || `HIP ${star.hip}`, x + 7, y - 5);
        }
    }

    drawPass(rows, coverage, color = '#ffcb81') {
        let previous = null;
        const ctx = this.ctx;
        for (const row of rows) {
            if (row && previous && row.el >= 0 && previous.el >= 0) {
                const reachable = inReach(row, coverage) && inReach(previous, coverage);
                ctx.beginPath();
                ctx.moveTo(...this.project(previous.az, previous.el));
                ctx.lineTo(...this.project(row.az, row.el));
                ctx.strokeStyle = reachable ? color : '#bc7584';
                ctx.setLineDash(reachable ? [] : [3, 4]);
                ctx.stroke();
            }
            previous = row;
        }
        ctx.setLineDash([]);
    }

    drawGhost() {
        if (byId('ghost-orbit').hidden) return;
        const rows = this.ghost?.rows;
        if (!rows?.length) return;
        const ctx = this.ctx;
        ctx.beginPath();
        ctx.moveTo(...this.project(rows[0].az, rows[0].el));
        for (const row of rows.slice(1)) ctx.lineTo(...this.project(row.az, row.el));
        ctx.strokeStyle = ghostColor;
        ctx.lineWidth = 2;
        ctx.setLineDash([5, 5]);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.lineWidth = 1;
        const last = rows.at(-1);
        this.ring(...this.project(last.az, last.el), 4, ghostColor);
    }

    drawSlew(pose, motion, alignment) {
        if (!motion.target || !checked('show-slew')) return;
        const key = JSON.stringify([pose, motion.target, motion.speed, motion.moving, alignment.heading, alignment.clockwise]);
        if (this.slewPreview?.key !== key) {
            this.slewPreview = {key, points: motion.moving ? mountPath(pose, motion, alignment) : []};
        }
        const ctx = this.ctx;
        ctx.beginPath();
        this.slewPreview.points.forEach(([az, el], index) => {
            const point = this.project(az ?? 0, el);
            if (index) ctx.lineTo(...point);
            else ctx.moveTo(...point);
        });
        ctx.lineWidth = 2;
        ctx.strokeStyle = '#75d9ff';
        ctx.setLineDash([6, 4]);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.lineWidth = 1;
        const [az, el] = mountDirection(motion.target, alignment);
        this.ring(...this.project(az ?? 0, el), 7, '#75d9ff');
    }

    drawSatellites(now, coverage, view) {
        const visible = [];
        const show = checked('show-satellites'), labels = checked('show-satellite-labels');
        const tracked = this.connected ? this.state.target_id : null;
        const highlight = checked('show-reentries');
        let selected = this.selection?.kind === 'satellite' ? this.selection.id : null;
        if (selected !== null && !this.reentries.matchesView(selected, now, view)) {
            this.choose(null);
            selected = null;
        }
        const pathId = selected ?? tracked;
        const pathColor = highlight && this.reentries.color(pathId, now);
        this.requestOrbitFrame(now, selected, tracked);
        if (show && checked('show-path') && this.reentries.matchesView(pathId, now, view) &&
            this.passFrame?.key.startsWith(`${pathId}:`))
            this.drawPass(this.passFrame.rows, coverage, pathColor || undefined);
        const frame = this.frame;
        const radius = this.state.orbit_count > 1000 ? 1.35 : 2;
        const fraction = frame ? Math.max(0, Math.min(1, (now-frame.at)/frame.interval)) : 0;
        let pickedRow = null, nearest = null, highest = null, labelCount = 0;
        for (const entry of frame?.rows ?? []) {
            if (!this.reentries.matchesView(entry.id, now, view)) continue;
            const row = {...interpolateDirection(entry.start, entry.end, fraction), id: entry.id, name: entry.name};
            const active = entry.id === tracked, picked = entry.id === selected;
            if (picked) pickedRow = row;
            if (row.el < 0) continue;
            visible.push(row);
            if (!nearest || row.range < nearest.range || (row.range === nearest.range && row.el > nearest.el)) nearest = row;
            if (!highest || row.el > highest.el || (row.el === highest.el && row.range < highest.range)) highest = row;
            if (!show) continue;
            const [x, y] = this.project(row.az, row.el);
            const reentryColor = highlight && this.reentries.color(entry.id, now);
            const color = reentryColor || (active ? '#7df5ab' : inReach(row, coverage) ? '#ffd08a' : '#bc7584');
            this.dot(x, y, active ? 4 : (picked || reentryColor) ? 3 : radius, color);
            this.hits.push({kind: 'satellite', id: entry.id, x, y});
            if (active || picked || reentryColor) this.ring(x, y, 7, active ? '#7df5ab' : color);
            if (picked || (active && checked('show-tracked-label')) || (labels && labelCount++ < 35))
                this.label(entry.name, x + 8, y - 5, color);
        }
        this.nearest = nearest;
        this.highest = highest;
        this.updateStat('pick-nearest', nearest, nearest && checked('show-distance') ? `${km.format(nearest.range)} km` : '');
        this.updateStat('pick-highest', highest, highest ? `${Math.round(highest.el)}°` : '');
        return {visible, pickedRow};
    }

    updateStat(id, row, detail) {
        const button = byId(id), [label, value] = button.lastElementChild.children;
        const text = row ? row.name : '—';
        button.disabled = !row;
        if (label.textContent !== text) label.textContent = text;
        if (value.textContent !== detail) value.textContent = detail;
    }

    updateSelection(visible, pickedRow, aircraft, coverage, now) {
        const star = this.selection?.kind === 'star' ? this.starFrame?.rows.get(this.selection.id) : null;
        const options = pickedRow && pickedRow.el < 0 ? [...visible, pickedRow] : visible;
        const signature = options.map(entry => entry.id).join(',');
        if (this.optionSignature !== signature && document.activeElement !== this.select) {
            this.optionSignature = signature;
            this.select.replaceChildren(new Option('Select a satellite', ''), ...options
                .slice().sort((a, b) => a.name.localeCompare(b.name)).map(entry => new Option(entry.name, entry.id)));
        }
        if (document.activeElement !== this.select) this.select.value = pickedRow?.id ?? '';
        const row = pickedRow || aircraft || star;
        this.pickedDirection = row && row.el >= 0 ? row : null;
        const range = row && checked('show-distance') && (pickedRow || aircraft) ? ` · ${km.format(row.range)} km` : '';
        const reach = row && (pickedRow || aircraft) ? ` · ${row.el < 0 ? 'Below horizon' :
            aircraft ? 'Aircraft' : inReach(row, coverage) ? 'In reach' : 'Outside reach'}` : '';
        const reentry = pickedRow && this.reentries.detail(pickedRow.id, now);
        const message = row ? `${row.name || `HIP ${row.hip}`} · ${row.az.toFixed(1)}° Az · ${row.el.toFixed(1)}° El${range}${reach}${reentry ? ` · ${reentry}` : ''}` :
            this.selection ? 'Position unavailable.' : 'Tap a dot to inspect it.';
        const info = byId('sky-selection');
        if (info.textContent !== message) info.textContent = message;
    }

    draw() {
        if (!this.state || document.hidden) return;
        const {clientWidth: width, clientHeight: height} = this.canvas;
        if (!width || !height) return;
        const ratio = Math.min(2, devicePixelRatio || 1);
        const w = Math.round(width * ratio), h = Math.round(height * ratio);
        if (this.canvas.width !== w || this.canvas.height !== h) {
            this.canvas.width = w;
            this.canvas.height = h;
        }
        const ctx = this.ctx, coverage = this.state.coverage;
        const now = this.clock ? this.clock.now + performance.now() - this.clock.stamp : Date.now();
        const baseRadius = Math.min(width, height) / 2 - 22;
        if (baseRadius <= 0) return;
        this.radius = baseRadius * this.zoom;
        const [dx, dy] = this.project(this.anchor.az, this.anchor.el, this.radius - baseRadius);
        this.cx = width / 2 - dx;
        this.cy = height / 2 - dy;
        this.hits = [];
        ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
        ctx.clearRect(0, 0, width, height);
        ctx.translate(this.cx, this.cy);
        ctx.font = '12px system-ui, sans-serif';
        this.grid(coverage);
        const motion = this.connected && this.mountSample && this.state.mount_motion;
        const pose = motion ? this.commandedPose() : null;
        if (motion) this.drawSlew(pose, motion, this.state.settings);
        this.drawStars(now);
        const view = this.reentryView.value;
        const {visible, pickedRow} = this.drawSatellites(now, coverage, view);
        this.drawGhost();
        const guardRadius = this.state.settings.aircraft_guard ? this.state.settings.guard_radius : 0;
        const aircraft = checked('show-aircraft') ? this.aircraft.draw(this, now, {
            below: checked('show-below-aircraft'), labels: checked('show-aircraft-labels'),
            trails: checked('show-aircraft-trails'),
            vectorSeconds: checked('show-aircraft-vectors') ?
                Math.min(300, Math.max(5, byId('vector-seconds').valueAsNumber || 60)) : 0, guardRadius,
        }) : {};
        const mount = pose ? mountDirection(pose, this.state.settings) : this.connected && this.state.mount;
        if (mount) {
            const [x, y] = this.project(mount[0] ?? 0, mount[1]);
            ctx.strokeStyle = '#75d9ff';
            ctx.strokeRect(x - 5, y - 5, 10, 10);
        }
        this.updateSelection(visible, pickedRow, aircraft.selected, coverage, now);
        const airStatus = byId('aircraft-status');
        if (airStatus.textContent !== (aircraft.notice || '')) airStatus.textContent = aircraft.notice || '';
        const summary = byId('sky-summary');
        const tally = {forecast: 'with forecasts ', low: 'in very low orbits ', candidates: 're-entry candidates '};
        const text = view === 'ghost' ? (byId('ghost-orbit').hidden ? 'Choose a reported decay in Satellite filters.' : 'Ghost orbit · historical view') :
            this.orbitError ? 'Orbit data unavailable' : !this.frame ? 'Loading satellites…' :
            `${visible.length} ${tally[view] || ''}above horizon · ${this.connected && this.clock ? 'Live' : 'Phone preview'}`;
        if (summary.textContent !== text) summary.textContent = text;
    }
}
