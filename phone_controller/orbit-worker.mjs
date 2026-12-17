import './satellite.min.js';
import {orbitFrame, orbitModels} from './orbits.mjs';

let models = new Map(), version = null;
const decoder = new TextDecoder();

self.addEventListener('message', ({data}) => {
    try {
        if (data.type === 'clear') {
            models.clear();
            version = null;
        } else if (data.type === 'load') {
            models = orbitModels(JSON.parse(decoder.decode(data.payload)));
            version = data.version;
            self.postMessage({type: 'loaded', version, count: models.size});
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
        self.postMessage({type: 'error', version: data.version, message: error.message});
    }
});
