import {degrees, groundPosition, localAxes, radians} from '../visualizer/model.mjs';

const wrap = angle => ((angle % 360) + 360) % 360;

export function orbitModels(records) {
    const models = new Map();
    for (const record of records) {
        const id = Number(record.NORAD_CAT_ID);
        const previous = models.get(id);
        if (previous && previous.epoch >= record.EPOCH) continue;
        // Safari's date parser expects millisecond precision.
        const epoch = record.EPOCH.replace(/(\.\d{3})\d+(Z?)$/, '$1$2');
        const model = globalThis.satellite.json2satrec({...record, EPOCH: epoch});
        if (!model.error && Number.isFinite(model.jdsatepoch)) {
            models.set(id, {id, name: record.OBJECT_NAME, epoch: record.EPOCH, model});
        }
    }
    return models;
}

export function orbitFrame(at, observer) {
    const date = new Date(at);
    const sidereal = globalThis.satellite.gstime(date);
    const axes = localAxes(observer);
    const [x0, y0, z0] = groundPosition(observer.lat, observer.lon);
    const cos = Math.cos(sidereal), sin = Math.sin(sidereal);
    return ({model}, aboveHorizon = false) => {
        const result = globalThis.satellite.propagate(model, date);
        if (!result) return null;
        const {x, y, z} = result.position;
        const dx = cos*x + sin*y - x0;
        const dy = -sin*x + cos*y - y0;
        const dz = z - z0;
        const [ux, uy, uz] = axes.up;
        const up = ux*dx + uy*dy + uz*dz;
        if (!Number.isFinite(up) || (aboveHorizon && up < 0)) return null;
        const [ex, ey] = axes.east, [nx, ny, nz] = axes.north;
        const east = ex*dx + ey*dy, north = nx*dx + ny*dy + nz*dz;
        return {az: wrap(degrees(Math.atan2(east, north))), el: degrees(Math.atan2(up, Math.hypot(east, north))),
            range: Math.hypot(east, north, up)};
    };
}

export function interpolateDirection(first, last, fraction) {
    if (!last || fraction <= 0) return first;
    if (fraction >= 1) return last;
    // Interpolate local vectors so the dot can cross north or the zenith.
    const vector = ({az, el}) => {
        const a = radians(az), e = radians(el), c = Math.cos(e);
        return [c*Math.sin(a), c*Math.cos(a), Math.sin(e)];
    };
    const a = vector(first), b = vector(last);
    const [east, north, up] = a.map((n, i) => n + (b[i] - n)*fraction);
    return {az: wrap(degrees(Math.atan2(east, north))), el: degrees(Math.atan2(up, Math.hypot(east, north))),
        range: first.range + (last.range - first.range)*fraction};
}
