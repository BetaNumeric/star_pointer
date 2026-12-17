export const utcInput = time => new Date(time).toISOString().slice(0, 19);

export function parseUtcInput(value) {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/.test(value)) throw new Error('Choose a UTC date and time.');
  const normalized = value.length === 16 ? value + ':00' : value;
  const time = Date.parse(normalized + 'Z');
  if (!Number.isFinite(time) || Number(normalized.slice(0, 4)) < 1900 || Number(normalized.slice(0, 4)) > 2100 || utcInput(time) !== normalized)
    throw new Error('Choose a valid UTC date between 1900 and 2100.');
  return time;
}
