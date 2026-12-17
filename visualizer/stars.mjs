import {localAxes} from './model.mjs';

export const STAR_REFRESH_MS = 6 * 3600_000;
export const SKY_RADIUS = 1_000_000_000;

export function siderealDegrees(time) {
  const days = (time - Date.UTC(2000, 0, 1, 12)) / 86400_000, t = days / 36525;
  return ((280.46061837 + 360.98564736629 * days + .000387933 * t * t - t * t * t / 38710000) % 360 + 360) % 360;
}

// Directions, not positions: camera translation must not introduce stellar parallax.
export function skyDirections(directions, epoch, time, observer) {
  const angle = (siderealDegrees(time) - siderealDegrees(Date.parse(epoch))) * Math.PI / 180;
  const c = Math.cos(angle), s = Math.sin(angle), axes = localAxes(observer);
  return directions.map(([x, y, z]) => {
    const p = [c * x + s * y, -s * x + c * y, z];
    const dot = axis => axis.reduce((value, n, i) => value + n * p[i], 0);
    return [dot(axes.east), dot(axes.up), -dot(axes.north)];
  });
}

export function skyArc(a, b) {
  const angle = Math.acos(Math.max(-1, Math.min(1, a.reduce((sum, n, i) => sum + n * b[i], 0))));
  const steps = Math.max(1, Math.ceil(angle / (Math.PI / 90)));
  return Array.from({length: steps + 1}, (_, i) => {
    const t = i / steps;
    const p = a.map((n, j) => n * (1 - t) + b[j] * t), length = Math.hypot(...p);
    return p.map(n => n / length);
  });
}
