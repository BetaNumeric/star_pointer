import * as THREE from 'three';
import {toLocal, fromLocal, lookAt} from './model.mjs';
import {earthOccludes} from './navigation.mjs';
import {visibleAircraft} from './aircraft.mjs';

export class AircraftScene {
  constructor(scene, canvas, labelRoot) {
    this.canvas = canvas; this.labelRoot = labelRoot; this.labels = new Map(); this.rows = [];
    const sprite = document.createElement('canvas'); sprite.width = sprite.height = 32;
    const c = sprite.getContext('2d'); c.fillStyle = '#ffffff'; c.beginPath();
    c.moveTo(16, 2); c.lineTo(29, 16); c.lineTo(16, 30); c.lineTo(3, 16); c.closePath(); c.fill();
    this.points = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({color: '#65e8d4', size: 7,
      map: new THREE.CanvasTexture(sprite), sizeAttenuation: false, transparent: true, alphaTest: .1, depthWrite: false, fog: false}));
    this.points.renderOrder = 1; scene.add(this.points);
    this.paths = new THREE.LineSegments(new THREE.BufferGeometry(), new THREE.LineBasicMaterial({color: '#65e8d4',
      transparent: true, opacity: .45, depthWrite: false, fog: false}));
    this.paths.renderOrder = 1; scene.add(this.paths); this.signature = '';
  }

  update(camera, settings) {
    const field = settings.field;
    const now = Date.now();
    this.rows = settings.aircraft && settings.aircraftActive ? visibleAircraft(settings.aircraftData, field, now)
      .map(plane => ({...plane, trail: plane.trail.filter(point => now - Date.parse(point.time) >= 0 && now - Date.parse(point.time) <= 300000)})) : [];
    this.points.visible = this.rows.length > 0;
    if (this.points.geometry.getAttribute('position')?.count !== this.rows.length) {
      this.points.geometry.dispose(); this.points.geometry = new THREE.BufferGeometry();
      this.points.geometry.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(this.rows.length * 3), 3));
    }
    const attr = this.points.geometry.getAttribute('position');
    this.rows.forEach((plane, i) => attr.setXYZ(i, ...toLocal(plane.position, field)));
    attr.needsUpdate = true; this.points.geometry.computeBoundingSphere();
    const signature = `${field.lat},${field.lon}:` + JSON.stringify(this.rows.map(p => [p.id, p.observed, p.trail.length, p.trail[0]?.time]));
    if (signature !== this.signature) {
      this.signature = signature;
      const segments = [];
      for (const plane of this.rows) for (let i = 1; i < plane.trail.length; i++) {
        const a = plane.trail[i - 1], b = plane.trail[i], gap = Date.parse(b.time) - Date.parse(a.time);
        if (gap > 0 && gap <= 30000) segments.push(...toLocal(a.position, field), ...toLocal(b.position, field));
      }
      this.paths.geometry.dispose(); this.paths.geometry = new THREE.BufferGeometry();
      this.paths.geometry.setAttribute('position', new THREE.Float32BufferAttribute(segments, 3));
    }
    this.paths.visible = settings.aircraftPaths === true && this.rows.length > 0;
    const wanted = new Set(), observer = fromLocal(camera.position.toArray(), field);
    for (const plane of settings.aircraftLabels ? this.rows : []) {
      wanted.add(plane.id); let label = this.labels.get(plane.id);
      if (!label) { label = document.createElement('div'); label.className = 'object-label aircraft-label'; this.labelRoot.append(label); this.labels.set(plane.id, label); }
      const direction = lookAt(field, plane.position), p = new THREE.Vector3(...toLocal(plane.position, field)).project(camera);
      label.textContent = `${plane.name} · ${direction.range.toFixed(1)} km`;
      label.style.left = `${(p.x * .5 + .5) * this.canvas.clientWidth}px`;
      label.style.top = `${(-p.y * .5 + .5) * this.canvas.clientHeight}px`;
      label.hidden = earthOccludes(observer, plane.position) || p.z < -1 || p.z > 1 || Math.abs(p.x) > .98 || Math.abs(p.y) > .94;
    }
    for (const [id, label] of this.labels) if (!wanted.has(id)) { label.remove(); this.labels.delete(id); }
  }

  pick(event, camera, field) {
    const rect = this.canvas.getBoundingClientRect(), observer = fromLocal(camera.position.toArray(), field);
    let id = null, nearest = 12;
    for (const plane of this.rows) {
      if (earthOccludes(observer, plane.position)) continue;
      const p = new THREE.Vector3(...toLocal(plane.position, field)).project(camera);
      if (p.z < -1 || p.z > 1) continue;
      const distance = Math.hypot((p.x * .5 + .5) * rect.width + rect.left - event.clientX,
        (-p.y * .5 + .5) * rect.height + rect.top - event.clientY);
      if (distance < nearest) { id = plane.id; nearest = distance; }
    }
    return id;
  }
}
