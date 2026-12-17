import {demoData, readAsset} from './demo.mjs';

const sample = {id: 'sample', name: 'Original demo', count: 242, file: 'sample-orbits.json'};
const catalogs = readAsset('replay-catalogs.json')
  .then(list => [...list, sample])
  .catch(() => [sample]);
let current;

async function select(group) {
  const entries = await catalogs;
  const selected = group ? entries.find(entry => entry.id === group)
    : entries.find(entry => entry.id === 'visual') || entries[0];
  if (!selected) throw new Error('That recorded catalog is unavailable.');
  if (current?.metadata.group === selected.id) return current.metadata;
  const data = demoData(await readAsset(selected.file), null, selected,
    entries.map(({id, name, count}) => ({id, name, count})));
  current = {data, metadata: data('/api/bootstrap')};
  return current.metadata;
}

self.addEventListener('message', async ({data: {id, url, body}}) => {
  try {
    let result;
    if (url === '/api/bootstrap') result = await select();
    else if (url === '/api/catalog') result = await select(body.group);
    else if (url === '/api/frames' && body.group === current?.metadata.group) result = current.data(url, body);
    else throw new Error('The requested replay is unavailable.');
    self.postMessage({id, result});
  } catch (error) {
    self.postMessage({id, error: error.message});
  }
});
