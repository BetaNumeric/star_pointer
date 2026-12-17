import '../phone_controller/vendor/satellite.min.js';
import {orbitModels} from '../phone_controller/orbits.mjs';
import {lookAt} from './model.mjs';

const frameStep = 10;
const day = 86400_000;

async function readAsset(name) {
  const response = await fetch(new URL(`./data/${name}`, import.meta.url));
  if (!response.ok) throw new Error(`The demo could not load ${name}.`);
  return response.json();
}

export async function loadDemo() {
  const [sample, stars] = await Promise.all([readAsset('sample-orbits.json'), readAsset('demo-stars.json')]);
  return demoData(sample, stars);
}

export function demoData(sample, stars) {
  const sgp4 = globalThis.satellite;
  const models = [...orbitModels(sample.records).values()].sort((a, b) => a.id - b.id).map(model => ({
    ...model, epoch: new Date(sgp4.invjday(model.model.jdsatepoch)).toISOString(),
  }));
  if (!models.length) throw new Error('The bundled catalog has no usable orbits.');
  const epochs = models.map(model => model.epoch).sort();
  const metadata = {
    count: models.length, source: 'Bundled CelesTrak snapshot', group: 'sample',
    default_time: sample.downloaded || epochs[Math.floor(epochs.length / 2)],
    newest_epoch: epochs.at(-1), catalogs: [{id: 'sample', name: 'Bundled snapshot', count: models.length}],
  };

  function frames({time, window: duration, stations, all_satellites}) {
    const start = Date.parse(time);
    const samples = Array.from({length: duration / frameStep + 1}, (_, i) => {
      const date = new Date(start + i * frameStep * 1000);
      const sidereal = sgp4.gstime(date);
      return {date, cos: Math.cos(sidereal), sin: Math.sin(sidereal)};
    });
    const satellites = [];
    let propagated = 0;
    for (const {id, name, model, epoch} of models) {
      const positions = [];
      for (const {date, cos, sin} of samples) {
        const point = sgp4.propagate(model, date)?.position;
        if (!point || ![point.x, point.y, point.z].every(Number.isFinite)) break;
        const {x, y, z} = point;
        positions.push([cos*x + sin*y, -sin*x + cos*y, z]);
      }
      if (positions.length !== samples.length) continue;
      propagated++;
      if (all_satellites || positions.some(position => stations.some(station => lookAt(station, position).el >= 0))) {
        satellites.push({id, name, epoch, positions});
      }
    }
    if (!propagated) throw new Error('No usable orbits at this time. Try Snapshot time.');
    const older_orbits = models.filter(model => Math.abs(start - Date.parse(model.epoch)) > 7 * day).length;
    return {start: time, step: frameStep, duration, all_satellites, older_orbits, satellites};
  }

  const routes = {'/api/bootstrap': () => metadata, '/api/stars': () => stars, '/api/frames': frames};
  return (url, body) => {
    if (!Object.hasOwn(routes, url)) throw new Error('This feature requires the local visualizer.');
    return routes[url](body);
  };
}
