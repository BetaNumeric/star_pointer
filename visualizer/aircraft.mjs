import {lookAt} from './model.mjs';

export const AIRCRAFT_MAX_AGE_MS = 30000;
export function liveAircraftTime(time, playing, speed, now = Date.now()) {
  return Number.isFinite(time) && playing && speed === 1 && Math.abs(time - now) <= AIRCRAFT_MAX_AGE_MS;
}

export function visibleAircraft(data, field, now = Date.now()) {
  if (!data || data.observer.lat !== field.lat || data.observer.lon !== field.lon) return [];
  return data.aircraft.filter(plane => {
    const age = now - Date.parse(plane.observed);
    return age >= -5000 && age <= AIRCRAFT_MAX_AGE_MS && lookAt(field, plane.position).el >= 0;
  });
}
