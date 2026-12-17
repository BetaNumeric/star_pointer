import * as THREE from 'three';
import {fromLocal} from './model.mjs';
import {earthOccludes} from './navigation.mjs';
import {skyDirections, skyArc, SKY_RADIUS, STAR_REFRESH_MS} from './stars.mjs';

export class StarScene {
  constructor(scene, canvas, labelRoot) {
    this.canvas = canvas; this.labelRoot = labelRoot;
    this.shell = new THREE.Group(); scene.add(this.shell);
    const sprite = document.createElement('canvas'); sprite.width = sprite.height = 32;
    const c = sprite.getContext('2d'), glow = c.createRadialGradient(16, 16, 0, 16, 16, 16);
    glow.addColorStop(0, '#ffffff'); glow.addColorStop(.3, '#ffffffff'); glow.addColorStop(1, '#ffffff00');
    c.fillStyle = glow; c.fillRect(0, 0, 32, 32);
    const map = new THREE.CanvasTexture(sprite);
    this.points = [2.7, 1.9, 1.25].map((size, i) => {
      const points = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({
        color: '#e7edf6', size, sizeAttenuation: false, map, transparent: true,
        opacity: [1, .85, .65][i], depthWrite: false, fog: false, toneMapped: false}));
      this.shell.add(points); return points;
    });
    this.lines = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({
      color: '#88a8d3', transparent: true, opacity: .32, depthWrite: false, fog: false}));
    this.shell.add(this.lines); this.labels = new Map(); this.data = null; this.lastTime = -Infinity;
  }

  configure(data) {
    this.data = data; this.lastTime = -Infinity;
    this.directions = data.stars.map(star => star.direction);
    const indices = new Map(data.stars.map((star, i) => [star.hip, i]));
    this.bins = [[], [], []]; this.entries = [];
    data.stars.forEach((star, index) => {
      this.bins[star.magnitude <= 1.5 ? 0 : star.magnitude <= 3 ? 1 : 2].push(index);
      if (star.magnitude <= 1.5) this.entries.push({key: `star-${star.hip}`, title: star.name, index});
    });
    this.edges = [];
    for (const pattern of data.patterns) {
      const used = new Set();
      for (const path of pattern.paths) {
        path.forEach(hip => used.add(indices.get(hip)));
        for (let i = 1; i < path.length; i++) {
          const a = indices.get(path[i - 1]), b = indices.get(path[i]);
          if (a == null || b == null) continue;
          const arc = skyArc(this.directions[a], this.directions[b]);
          for (let j = 1; j < arc.length; j++) {
            const start = this.directions.length; this.directions.push(arc[j - 1], arc[j]); this.edges.push(start, start + 1);
          }
        }
      }
      const center = [0, 0, 0];
      for (const index of used) if (index != null) this.directions[index].forEach((n, i) => { center[i] += n; });
      const length = Math.hypot(...center);
      if (length) {
        const index = this.directions.length; this.directions.push(center.map(n => n / length));
        this.entries.push({key: `pattern-${pattern.name}`, title: pattern.name, index, constellation: true});
      }
    }
    for (const [i, points] of this.points.entries()) this.allocate(points, this.bins[i].length);
    this.allocate(this.lines, this.edges.length);
  }

  allocate(object, count) {
    object.geometry.dispose(); object.geometry = new THREE.BufferGeometry();
    object.geometry.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(count * 3), 3));
  }

  update(camera, settings) {
    const data = settings.starData, time = settings.time, field = settings.field;
    this.shell.visible = Boolean(data && Number.isFinite(time) &&
      (settings.staticStars || Math.abs(time - Date.parse(data.epoch)) <= STAR_REFRESH_MS) &&
      (settings.stars || settings.constellations));
    if (!this.shell.visible) { for (const label of this.labels.values()) label.hidden = true; return; }
    if (data !== this.data) this.configure(data);
    const location = `${field.lat},${field.lon}`;
    if (Math.abs(time - this.lastTime) >= 1000 || location !== this.location) {
      this.lastTime = time; this.location = location;
      this.local = skyDirections(this.directions, data.epoch, time, field);
      const write = (object, indices) => {
        const attr = object.geometry.getAttribute('position');
        indices.forEach((index, i) => attr.setXYZ(i, ...this.local[index].map(n => n * SKY_RADIUS)));
        attr.needsUpdate = true; object.geometry.computeBoundingSphere();
      };
      this.points.forEach((points, i) => write(points, this.bins[i])); write(this.lines, this.edges);
    }
    this.shell.position.copy(camera.position);
    this.points.forEach(points => { points.visible = settings.stars === true; }); this.lines.visible = settings.constellations === true;
    const observer = fromLocal(camera.position.toArray(), field), wanted = new Set();
    for (const entry of settings.starLabels ? this.entries : []) {
      if (entry.constellation ? !settings.constellations : !settings.stars) continue;
      wanted.add(entry.key);
      let label = this.labels.get(entry.key);
      if (!label) {
        label = document.createElement('div'); label.className = `object-label stellar-label${entry.constellation ? ' constellation-label' : ''}`;
        label.textContent = entry.title; this.labelRoot.append(label); this.labels.set(entry.key, label);
      }
      const world = new THREE.Vector3(...this.local[entry.index]).multiplyScalar(SKY_RADIUS).add(camera.position);
      const p = world.clone().project(camera);
      label.hidden = earthOccludes(observer, fromLocal(world.toArray(), field)) || p.z < -1 || p.z > 1 || Math.abs(p.x) > .97 || Math.abs(p.y) > .94;
      label.style.left = `${(p.x * .5 + .5) * this.canvas.clientWidth}px`;
      label.style.top = `${(-p.y * .5 + .5) * this.canvas.clientHeight}px`;
    }
    for (const [key, label] of this.labels) if (!wanted.has(key)) { label.remove(); this.labels.delete(key); }
  }
}
