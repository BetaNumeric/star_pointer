export const predictionColor = '#d2a3ff';
export const lowOrbitColor = '#ff9b67';
const maxOrbitAge = 48 * 3600_000;

const utc = value => new Date(value).toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
const byId = id => document.getElementById(id);
const forecastText = row => `${utc(row.estimate)} ± ${row.window} min`;
const ghostTypes = {PAY: 'Satellite', 'R/B': 'Rocket body', DEB: 'Debris'};

export function matchesGhost(kind) {
    const filter = byId('ghost-type').value;
    return filter === 'all' || filter === kind || (filter === 'other' && !Object.hasOwn(ghostTypes, kind));
}

export class ReentryLayer {
    constructor(request, onInspect, onDecays, onGhost) {
        this.request = request;
        this.onInspect = onInspect;
        this.onDecays = onDecays;
        this.onGhost = onGhost;
        this.clear();
    }

    clear() {
        this.payload = null;
        this.decayed = new Set();
        this.predictions = new Map();
        this.low = new Map();
        this.nextCheck = 0;
        this.generation = (this.generation ?? 0) + 1;
    }

    async update() {
        const now = performance.now();
        if (now < this.nextCheck) return;
        const generation = this.generation;
        this.nextCheck = now + 60_000;
        try {
            const payload = await this.request('api/reentries');
            if (generation !== this.generation) return;
            this.payload = payload;
            this.predictions = new Map((payload.predicted.rows || []).map(row => [row.id, row]));
            this.decayed = new Set((payload.recent.rows || []).map(row => row.id));
            this.onDecays();
            if (payload.loading) this.nextCheck = performance.now() + 3000;
            this.render();
        } catch {
            if (generation === this.generation) byId('reentry-status').textContent = 'Reports unavailable.';
        }
    }

    setLowOrbits(rows) {
        this.low = new Map(rows.map(row => [row.id, row]));
        this.render();
    }

    prediction(id, now) {
        const row = this.predictions.get(id);
        return row && !this.decayed.has(id) && Date.parse(row.until) >= now ? row : null;
    }

    lowOrbit(id, now) {
        const row = this.low.get(id);
        return row && !this.decayed.has(id) && Math.abs(now - row.epoch) <= maxOrbitAge ? row : null;
    }

    color(id, now) {
        return this.prediction(id, now) ? predictionColor : this.lowOrbit(id, now) ? lowOrbitColor : null;
    }

    matchesView(id, now, view) {
        if (this.decayed.has(id) || view === 'ghost') return false;
        if (view === 'all') return true;
        const color = this.color(id, now);
        if (view === 'forecast') return color === predictionColor;
        if (view === 'low') return color === lowOrbitColor;
        return color !== null;
    }

    detail(id, now) {
        const prediction = this.prediction(id, now);
        if (prediction) return `Re-entry estimate ${forecastText(prediction)}`;
        const low = this.lowOrbit(id, now);
        return low ? `Low orbit · apogee ${low.apogee} km` : '';
    }

    fillList(id, rows, description, onSelect) {
        const list = byId(id);
        list.replaceChildren(...rows.map(row => {
            const item = document.createElement('li');
            const label = document.createElement(onSelect ? 'button' : 'span');
            label.textContent = row.name || `NORAD ${row.id}`;
            if (onSelect) {
                label.type = 'button';
                label.addEventListener('click', () => onSelect(row));
            }
            const detail = document.createElement('small');
            detail.textContent = description(row);
            item.append(label, detail);
            return item;
        }));
        list.hidden = !rows.length;
    }

    render() {
        const now = Date.now();
        const {recent = {}, predicted = {}, forecast_configured: configured, loading} = this.payload || {};
        const forecasts = [...this.predictions.values()].filter(row => this.prediction(row.id, now));
        const low = [...this.low.values()].filter(row => this.lowOrbit(row.id, now) && !this.prediction(row.id, now));
        low.sort((a, b) => a.apogee - b.apogee);
        byId('reentry-status').textContent = loading ? 'Checking reports…' : (recent.error ? 'CelesTrak update unavailable.' : '');
        byId('reentry-forecast-note').textContent = !configured ? 'A Space-Track account enables published forecasts.' :
            predicted.error ? 'Space-Track update unavailable.' :
            forecasts.length ? (predicted.checked ? `Checked ${utc(predicted.checked)}` : '') : 'No current predictions.';
        byId('reentry-low-note').textContent = low.length ? 'Apogee up to 250 km · Elements within 48 hours' :
            'No very low orbits with fresh elements in this catalog.';
        this.fillList('reentry-forecast', forecasts, row => `${forecastText(row)} · Issued ${utc(row.issued)}`, this.onInspect);
        this.fillList('reentry-low', low, row => `Apogee ${row.apogee} km · NORAD ${row.id}`, this.onInspect);
        this.renderHistory();
    }

    renderHistory() {
        const recent = this.payload?.recent || {};
        const filtered = (recent.rows || []).filter(row => matchesGhost(row.kind));
        byId('reentry-recent-note').textContent = recent.checked ?
            `${filtered.length} reports · Checked ${utc(recent.checked)}` : 'Waiting for CelesTrak.';
        this.fillList('reentry-recent', filtered, row =>
            [row.date, ghostTypes[row.kind] || 'Other or unknown', `NORAD ${row.id}`].join(' · '), this.onGhost);
    }
}
