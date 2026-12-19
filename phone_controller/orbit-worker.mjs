import './satellite.min.js';
import {orbitFrame, orbitModels} from './orbits.mjs';

let models = new Map(), version = null;
const decoder = new TextDecoder();

function historicalPass(record, observer) {
    const model = orbitModels([record]).values().next().value;
    if (!model) return {rows: []};
    const epoch = Math.round((model.model.jdsatepoch - 2440587.5) * 86400_000);
    const rows = [];
    for (let at = epoch; at >= epoch - 86400_000; at -= 15_000) {
        const row = orbitFrame(at, observer)(model, true);
        if (row) rows.push({...row, at});
        else if (rows.length) break;
    }
    return {epoch, rows: rows.reverse()};
}

self.addEventListener('message', ({data}) => {
    try {
        if (data.type === 'clear') {
            models.clear();
            version = null;
        } else if (data.type === 'load') {
            models = orbitModels(JSON.parse(decoder.decode(data.payload)));
            version = data.version;
            const lowOrbits = [];
            for (const {id, name, model} of models.values()) {
                const apogee = model.alta * globalThis.satellite.constants.earthRadius;
                if (apogee > 0 && apogee <= 250) {
                    lowOrbits.push({id, name, apogee: Math.round(apogee), epoch: (model.jdsatepoch - 2440587.5) * 86400_000});
                }
            }
            self.postMessage({type: 'loaded', version, count: models.size, lowOrbits});
        } else if (data.type === 'ghost') {
            self.postMessage({type: 'ghost', request: data.request, ...historicalPass(data.record, data.observer)});
        } else if (data.type === 'frame' && data.version === version) {
            const {at, observer, selected, tracked, interval} = data;
            const first = orbitFrame(at, observer), last = orbitFrame(at + interval, observer);
            const rows = [];
            for (const model of models.values()) {
                const start = first(model, model.id !== selected && model.id !== tracked);
                if (!start) continue;
                rows.push({id: model.id, name: model.name, start, end: last(model)});
            }
            const passModel = models.get(data.pass?.id);
            const pass = data.pass && {key: data.pass.key, rows: passModel ?
                Array.from({length: 121}, (_, i) => orbitFrame(at + i*10000, observer)(passModel)) : []};
            self.postMessage({type: 'frame', version, request: data.request, at, interval, rows, pass});
        }
    } catch (error) {
        if (data.type === 'ghost') self.postMessage({type: 'ghost', request: data.request, rows: []});
        else self.postMessage({type: 'error', version: data.version, message: error.message});
    }
});
