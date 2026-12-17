import {degrees, groundPosition, lookAt, radians} from '../visualizer/model.mjs';

const maxAge = 30000;
const trailAge = 300000;

function direction(plane, observer, seconds = 0) {
    let {lat, lon, height} = plane;
    if (seconds > 0 && plane.speed > 0 && plane.track !== null) {
        const phi = radians(lat), bearing = radians(plane.track);
        const angle = plane.speed * 1.852 / 3600 * seconds / 6371;
        const later = Math.asin(Math.max(-1, Math.min(1, Math.sin(phi)*Math.cos(angle) +
            Math.cos(phi)*Math.sin(angle)*Math.cos(bearing))));
        lon += degrees(Math.atan2(Math.sin(bearing)*Math.sin(angle)*Math.cos(phi),
            Math.cos(angle) - Math.sin(phi)*Math.sin(later)));
        lat = degrees(later);
        height += (plane.climb || 0)*.0003048*seconds/60;
    }
    return lookAt(observer, groundPosition(lat, lon, height));
}

function exclusion(ctx, map, {az, el}, radius) {
    const lat = radians(el), angle = radians(radius);
    ctx.beginPath();
    for (let i = 0; i <= 40; i++) {
        const bearing = i*Math.PI/20;
        const nextLat = Math.asin(Math.max(-1, Math.min(1, Math.sin(lat)*Math.cos(angle) +
            Math.cos(lat)*Math.sin(angle)*Math.cos(bearing))));
        const nextAz = az + degrees(Math.atan2(Math.sin(bearing)*Math.sin(angle)*Math.cos(lat),
            Math.cos(angle) - Math.sin(lat)*Math.sin(nextLat)));
        const point = map.project(nextAz, degrees(nextLat));
        if (i) ctx.lineTo(...point);
        else ctx.moveTo(...point);
    }
    ctx.closePath();
    ctx.fillStyle = '#b7484c24';
    ctx.strokeStyle = '#e68592';
    ctx.fill();
    ctx.stroke();
}

export class AircraftLayer {
    constructor(request) {
        this.request = request;
        this.clear();
    }

    clear() {
        this.context = null;
        this.data = null;
        this.history = new Map();
        this.frame = null;
        this.loading = false;
        this.next = 0;
        this.error = '';
        this.generation = (this.generation ?? 0) + 1;
    }

    async update(observer, range) {
        const context = [observer.lat, observer.lon, range].join(',');
        if (context !== this.context) {
            this.clear();
            this.context = context;
        }
        const now = performance.now(), generation = this.generation;
        if (this.loading || now < this.next) return;
        this.loading = true;
        this.next = now + 5000;
        try {
            const data = await this.request('api/aircraft');
            if (generation !== this.generation || data.observer?.join(',') !== context) return;
            this.error = data.error || '';
            this.data = data;
            this.frame = null;
            for (const plane of data.aircraft) {
                const points = this.history.get(plane.id) || [];
                if (!points.length || points.at(-1).time < plane.observed) {
                    points.push({...direction(plane, observer), time: plane.observed});
                    this.history.set(plane.id, points);
                }
            }
            const cutoff = (data.at ?? Date.now()) - trailAge;
            for (const [id, points] of this.history) {
                while (points.length && points[0].time < cutoff) points.shift();
                if (!points.length) this.history.delete(id);
            }
        } catch {
            if (generation === this.generation) this.error = 'Aircraft feed unavailable';
        } finally {
            if (generation === this.generation) this.loading = false;
        }
    }

    draw(map, now, {below, labels, trails, vectorSeconds, guardRadius}) {
        const observer = map.observer;
        const slot = Math.floor(now/500);
        if (this.frame?.slot !== slot || this.frame.vectorSeconds !== vectorSeconds) {
            const rows = new Map();
            for (const plane of this.data?.aircraft ?? []) {
                const age = now - plane.observed;
                if (age < -5000 || age > maxAge) continue;
                const seconds = Math.max(0, age/1000);
                const current = direction(plane, observer, seconds);
                const future = vectorSeconds && plane.speed > 0 && plane.track !== null ?
                    Array.from({length: 7}, (_, i) => direction(plane, observer, seconds + i*vectorSeconds/6)) : [];
                rows.set(plane.id, {...current, id: plane.id, name: plane.name, future});
            }
            this.frame = {slot, vectorSeconds, rows};
        }
        const {rows} = this.frame;
        const ctx = map.ctx, selected = map.selection?.kind === 'aircraft' ? map.selection.id : null;
        let visible = 0, labelCount = 0;
        ctx.save();
        ctx.beginPath();
        ctx.arc(0, 0, map.radius, 0, 2*Math.PI);
        ctx.clip();
        for (const row of rows.values()) {
            if (guardRadius && row.el + guardRadius > 0) exclusion(ctx, map, row, guardRadius);
            if (!below && row.el < 0) continue;
            const path = trails ? (this.history.get(row.id) || []).filter(p => now-p.time <= trailAge) : [];
            ctx.beginPath();
            let before = null;
            for (const point of path) {
                const xy = map.project(point.az, point.el);
                if (before && point.time - before.time <= maxAge) ctx.lineTo(...xy);
                else ctx.moveTo(...xy);
                before = point;
            }
            ctx.strokeStyle = '#679aaa';
            ctx.stroke();
            ctx.beginPath();
            row.future.forEach(({az, el}, i) => {
                const xy = map.project(az, el);
                if (i) ctx.lineTo(...xy);
                else ctx.moveTo(...xy);
            });
            ctx.setLineDash([3, 4]);
            ctx.stroke();
            ctx.setLineDash([]);
        }
        ctx.restore();
        for (const row of rows.values()) {
            if (row.el < 0 && !below) continue;
            const [x, y] = map.project(row.az, row.el < 0 ? Math.min(-3, Math.max(-7, row.el)) : row.el);
            const color = row.el < 0 ? '#ada3ce' : '#79d9ee';
            ctx.beginPath();
            ctx.moveTo(x, y-4);
            ctx.lineTo(x+3.6, y+3);
            ctx.lineTo(x-3.6, y+3);
            ctx.closePath();
            ctx.fillStyle = color;
            ctx.fill();
            map.hits.push({kind: 'aircraft', id: row.id, x, y});
            if (row.id === selected) map.ring(x, y, 7, color);
            if (row.id === selected || (labels && labelCount++ < 25)) map.label(row.name, x+7, y-5, color);
            visible++;
        }
        const notice = this.error || (this.data?.at === null || !this.data ? 'Waiting for aircraft reports' :
            now-this.data.at > maxAge ? 'Aircraft reports expired' : `${visible} aircraft · ADS-B`);
        return {notice, selected: rows.get(selected)};
    }
}
