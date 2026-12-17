import * as THREE from 'three';
import {DEFAULT_BEAM_COLOR, DEFAULT_FIELD, INDOOR_DEFAULTS, groundPosition, toLocal, fromLocal, skyVisibility} from './model.mjs';
import {initialWalker, walkBounds} from './walk.mjs';
import {Navigation, earthOccludes} from './navigation.mjs';
import {pointAlong} from './servo.mjs';
import {IndoorScene} from './indoor_scene.js';
import {ServoMount, mountGeometries} from './mount_scene.js';

const vector = values => new THREE.Vector3(...values);

export class FieldScene {
  constructor(renderer, canvas, labelRoot, pick) {
    this.renderer = renderer; this.canvas = canvas; this.labelRoot = labelRoot; this.pick = pick;
    this.scene = new THREE.Scene();
    this.scene.background = new THREE.Color('#0c1426');
    this.scene.fog = new THREE.FogExp2('#0c1426', .0018);
    this.camera = new THREE.PerspectiveCamera(70, 1, .05, 2_000_000_000);
    this.navigation = new Navigation();
    this.scene.add(new THREE.HemisphereLight(0xb5c8f2, 0x21362a, 1.9));
    const moon = new THREE.DirectionalLight(0xc8d8ff, 2);
    moon.position.set(-40, 70, 30); this.scene.add(moon);
    this.players = new THREE.Group(); this.scene.add(this.players);
    this.beams = new THREE.Group(); this.scene.add(this.beams);
    this.beamMaterial = new THREE.MeshBasicMaterial({color: DEFAULT_BEAM_COLOR, toneMapped: false, fog: false});
    this.trailColor = new THREE.Color(INDOOR_DEFAULTS.trailColor);
    this.paths = new THREE.Group(); this.scene.add(this.paths);
    this.paths.renderOrder = 1;
    this.satelliteColors = {above: new THREE.Color('#b9d8eb'), below: new THREE.Color('#f39c68')};
    this.skyPoints = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({color: '#ffffff', vertexColors: true, size: 3,
      sizeAttenuation: false, fog: false, transparent: true, opacity: .7}));
    this.scene.add(this.skyPoints);
    this.skyPoints.renderOrder = 1;
    this.cylinder = new THREE.CylinderGeometry(1, 1, 1, 8);
    this.mountMaterial = new THREE.MeshStandardMaterial({vertexColors: true, roughness: .6, metalness: .35});
    this.mountGeometry = new Map();
    this.labels = new Map(); this.playerNodes = new Map(); this.keys = new Set();
    this.field = {...DEFAULT_FIELD}; this.walker = initialWalker(this.field);
    this.view = 'walk'; this.signature = ''; this.beamSignature = ''; this.pathSignature = '';
    this.positions = []; this.satellites = []; this.stations = []; this.pointerDrag = null; this.lastFrame = performance.now();
    canvas.tabIndex = 0;
    canvas.addEventListener('keydown', event => {
      if (!this.navigation.walking || !['KeyW','KeyA','KeyS','KeyD','ArrowUp','ArrowDown','ArrowLeft','ArrowRight','ShiftLeft','ShiftRight','ControlLeft','ControlRight','Space'].includes(event.code)) return;
      this.keys.add(event.code); event.preventDefault();
    });
    canvas.addEventListener('keyup', event => this.keys.delete(event.code));
    canvas.addEventListener('blur', () => this.keys.clear());
    window.addEventListener('blur', () => this.keys.clear());
    canvas.addEventListener('pointerdown', event => {
      if (event.button !== 0 && event.button !== 2) return;
      canvas.focus({preventScroll: true}); this.pointerDrag = {x: event.clientX, y: event.clientY, id: event.pointerId, look: event.button === 2};
      canvas.setPointerCapture(event.pointerId);
    });
    canvas.addEventListener('pointermove', event => {
      if (!this.pointerDrag) return;
      this.navigation.drag(event.clientX - this.pointerDrag.x, event.clientY - this.pointerDrag.y, this.walker, this.pointerDrag.look);
      this.pointerDrag.x = event.clientX; this.pointerDrag.y = event.clientY;
    });
    for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) canvas.addEventListener(type, () => { this.pointerDrag = null; });
    canvas.addEventListener('contextmenu', event => event.preventDefault());
    canvas.addEventListener('wheel', event => {
      const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvas.clientHeight : 1);
      this.navigation.zoom(pixels, this.walker); event.preventDefault();
    }, {passive: false});
    // Touch buttons and mouse buttons share the same bounded walking model.
    document.querySelectorAll('[data-walk-key]').forEach(button => {
      button.addEventListener('pointerdown', event => {
        if (!this.navigation.walking) return;
        event.preventDefault(); button.setPointerCapture(event.pointerId); this.keys.add(button.dataset.walkKey);
      });
      for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) button.addEventListener(type, () => this.keys.delete(button.dataset.walkKey));
    });
  }

  clear(group) {
    for (const object of [...group.children]) {
      group.remove(object);
      object.traverse(item => {
        if (item.userData.ownGeometry) item.geometry.dispose();
        if (item.userData.ownMaterial) item.material.dispose();
      });
    }
  }

  configure(field, stations) {
    const signature = JSON.stringify([field, stations.map(s => [s.id, s.lat, s.lon, s.heightM, s.color])]);
    if (signature === this.signature) return;
    const layoutSignature = JSON.stringify([field.rows, field.columns, field.spacing, stations.length]);
    if (layoutSignature !== this.layoutSignature) {
      if (!this.layoutSignature) this.walker = initialWalker(field);
      else {
        const bounds = walkBounds(field);
        this.walker.x = Math.max(-bounds.x, Math.min(bounds.x, this.walker.x));
        this.walker.z = Math.max(-bounds.z, Math.min(bounds.z, this.walker.z));
      }
      this.keys.clear(); this.layoutSignature = layoutSignature;
    }
    this.signature = signature; this.field = {...field}; this.stations = stations;
    this.clear(this.players); this.playerNodes.clear();
    for (const model of this.mountGeometry.values()) for (const geometry of Object.values(model)) geometry.dispose();
    this.mountGeometry.clear();
    const bounds = walkBounds(field);
    const gridSize = Math.ceil((Math.max(bounds.x, bounds.z) + 5) * 2 / 5) * 5;
    this.grid?.removeFromParent(); this.grid?.dispose();
    this.grid = new THREE.GridHelper(gridSize, Math.min(100, gridSize / 5), 0x65877e, 0x547469);
    this.grid.position.y = .012; this.grid.material.transparent = true; this.grid.material.opacity = .15;
    this.scene.add(this.grid);
    for (const station of stations) {
      const position = toLocal(groundPosition(station.lat, station.lon), field);
      const height = station.heightM ?? field.height;
      if (!this.mountGeometry.has(height)) this.mountGeometry.set(height, mountGeometries(height));
      const mount = new ServoMount(this.mountGeometry.get(height), this.mountMaterial, height);
      const group = mount.group; group.position.set(position[0], 0, position[2]);
      group.userData.station = station.id; this.players.add(group);
      this.playerNodes.set(station.id, {group, mount, position, height});
    }
    // A layout edit can put a new stand where the viewer is standing.
    for (const {position} of this.playerNodes.values()) {
      const dx = this.walker.x - position[0], dz = this.walker.z - position[2], distance = Math.hypot(dx, dz);
      if (distance < .55) {
        this.walker.x = position[0] + (distance > 0 ? dx / distance : 1) * .55;
        this.walker.z = position[2] + (distance > 0 ? dz / distance : 0) * .55;
      }
    }
    if ([...this.playerNodes.values()].some(({position}) => Math.hypot(this.walker.x - position[0], this.walker.z - position[2]) < .5)) {
      this.walker.z = Math.max(...[...this.playerNodes.values()].map(({position}) => position[2])) + .55;
    }
  }

  setView(view, field, stations, home = false) {
    this.configure(field, stations); this.keys.clear();
    this.navigation.flyTo(view, field, this.walker, home);
  }

  update(stations, satellites, positions, assignments, frames, settings, selected) {
    this.configure(settings.field || DEFAULT_FIELD, stations);
    if (settings.indoor && this.roomLayout !== this.signature) {
      this.room?.dispose();
      this.room = new IndoorScene(this.field, stations.length);
      this.scene.add(this.room.group);
      this.roomLayout = this.signature;
      const {x, z} = this.room.walkBounds;
      this.walker.x = Math.max(-x, Math.min(x, this.walker.x));
      this.walker.z = Math.max(-z, Math.min(z, this.walker.z));
    } else if (!settings.indoor && this.room) {
      this.room.dispose(); this.room = null; this.roomLayout = null;
    }
    this.room?.setHeight(settings.ceilingHeight ?? INDOOR_DEFAULTS.ceilingHeight);
    this.room?.setTransparency(settings.roomTransparency ?? INDOOR_DEFAULTS.roomTransparency);
    this.positions = positions; this.satellites = satellites;
    this.visibility = settings.skyVisibility || skyVisibility(positions, this.field);
    this.displayed = this.visibility.map(above => above || settings.allSatellites === true);
    const now = performance.now(), dt = (now - this.lastFrame) / 1000; this.lastFrame = now;
    const pose = this.navigation.update(dt, this.walker, this.field, this.keys,
      [...this.playerNodes.values()].map(p => [p.position[0], p.position[2]]), this.room?.walkBounds, settings.cameraFov);
    this.view = pose.stage; this.camera.position.set(...pose.position); this.camera.lookAt(...pose.target);
    this.camera.fov = pose.fov;
    this.camera.aspect = this.canvas.clientWidth / Math.max(1, this.canvas.clientHeight); this.camera.updateProjectionMatrix();
    this.camera.updateMatrixWorld();
    this.insideRoom = this.room?.contains(this.camera.position) === true;
    this.skyHidden = this.insideRoom && this.room.opacity === 1;
    this.grid.visible = settings.grid && !this.room;
    const localPositions = this.skyHidden ? [] : positions.map(p => toLocal(p, this.field));
    const poses = new Map((settings.mountPoses || []).map(pose => [pose.id, pose]));
    const alignment = settings.alignment || {};
    for (const site of stations) {
      const node = this.playerNodes.get(site.id), row = assignments.get(site.id), pose = poses.get(site.id) || row;
      if (Number.isFinite(pose?.pan) && Number.isFinite(pose?.tilt)) {
        node.mount.setPose(pose, alignment);
      } else {
        const endpoint = Number.isFinite(pose?.el) ? pointAlong(site, pose.az, pose.el)
          : row?.beamPosition || positions[row?.index];
        if (!endpoint) continue;
        const origin = new THREE.Vector3(node.position[0], node.height, node.position[2]);
        node.mount.aim(vector(toLocal(endpoint, this.field)).sub(origin).normalize(), alignment);
      }
    }
    const skyIndices = localPositions.map((p, i) => i).filter(i => this.displayed[i]);
    if (this.skyPoints.geometry.getAttribute('position')?.count !== skyIndices.length) {
      this.skyPoints.geometry.dispose(); this.skyPoints.geometry = new THREE.BufferGeometry();
      this.skyPoints.geometry.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(skyIndices.length * 3), 3));
      this.skyPoints.geometry.setAttribute('color', new THREE.Float32BufferAttribute(new Float32Array(skyIndices.length * 3), 3));
    }
    const attribute = this.skyPoints.geometry.getAttribute('position');
    const colors = this.skyPoints.geometry.getAttribute('color');
    skyIndices.forEach((index, i) => {
      attribute.setXYZ(i, ...localPositions[index]);
      const color = this.visibility[index] ? this.satelliteColors.above : this.satelliteColors.below;
      colors.setXYZ(i, color.r, color.g, color.b);
    });
    attribute.needsUpdate = colors.needsUpdate = true;
    this.skyPoints.geometry.computeBoundingSphere(); this.skyPoints.visible = settings.satellites && !this.skyHidden;
    this.beamMaterial.color.set(settings.beamColor ?? DEFAULT_BEAM_COLOR);
    const activeBeams = [...assignments].filter(([, row]) => row.beam_on !== false).map(([id]) => id);
    const beamSignature = activeBeams.join(',');
    if (beamSignature !== this.beamSignature) {
      this.beamSignature = beamSignature; this.beams.clear();
      for (const id of activeBeams) {
        const mesh = new THREE.Mesh(this.cylinder, this.beamMaterial);
        mesh.userData.station = id;
        this.beams.add(mesh);
      }
    }
    const pixelMetres = pose.range * 2 * Math.tan(pose.fov * Math.PI / 360) / Math.max(1, this.canvas.clientHeight);
    const beamRadius = (settings.beamMm ?? 20) / 2000;
    const radius = this.room ? beamRadius : Math.max(beamRadius, pixelMetres * .32);
    this.room?.beginFrame(now, settings.trailRevision ?? frames.start, settings.trailSeconds);
    for (const mesh of this.beams.children) {
      const node = this.playerNodes.get(mesh.userData.station), row = assignments.get(mesh.userData.station);
      const origin = new THREE.Vector3(node.position[0], node.height, node.position[2]);
      const end = vector(toLocal(row.beamPosition || positions[row.index], this.field));
      const delta = end.sub(origin);
      const direction = delta.clone().normalize();
      const availableLength = Math.min(delta.length(), row.hasTarget === false ? 2000 : Math.max(2000, pose.range * 8));
      const visibleLength = this.room?.clipBeam(mesh.userData.station, origin, direction, availableLength, row.sat.id,
        settings.stopAtCeiling ?? INDOOR_DEFAULTS.stopAtCeiling) ?? availableLength;
      mesh.visible = visibleLength > 0;
      mesh.position.copy(origin).addScaledVector(direction, visibleLength / 2);
      mesh.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), direction);
      mesh.scale.set(radius, visibleLength, radius);
    }
    this.trailColor.set(settings.trailColor ?? INDOOR_DEFAULTS.trailColor);
    this.room?.drawTrail(this.trailColor, (settings.trailMm ?? INDOOR_DEFAULTS.trailMm) / 2000,
      this.camera.position.y, settings.trailWriting);
    const drawPaths = settings.paths && !this.skyHidden;
    const pathSignature = drawPaths && JSON.stringify([frames.start, this.signature, settings.allSatellites,
      [...assignments].map(([id, row]) => [id, row.sat.id, row.hasTarget, this.visibility[row.index]])]);
    if (drawPaths && pathSignature !== this.pathSignature) {
      this.pathSignature = pathSignature; this.clear(this.paths);
      const used = new Set();
      for (const [id, row] of assignments) {
        if (row.hasTarget === false || !this.displayed[row.index] || row.sat.positions.length < 2 || used.has(row.sat.id)) continue;
        used.add(row.sat.id);
        const site = stations.find(s => s.id === id);
        const geometry = new THREE.BufferGeometry().setFromPoints(row.sat.positions.map(p => vector(toLocal(p, this.field))));
        const path = new THREE.Line(geometry, new THREE.LineBasicMaterial({color: this.visibility[row.index] ? site.color : this.satelliteColors.below, fog: false, transparent: true, opacity: .2}));
        path.userData.ownGeometry = path.userData.ownMaterial = true; this.paths.add(path);
      }
    }
    this.paths.visible = drawPaths;
    this.beforeRender?.(pose, settings, selected);
    this.updateLabels(stations, assignments, settings, selected);
    this.renderer.render(this.scene, this.camera);
  }

  updateLabels(stations, assignments, settings, selected) {
    const nearby = (settings.labels ? stations.filter(s => this.navigation.range < 5000 || s.id === selected) : []).map(s => ({site: s, node: this.playerNodes.get(s.id)}))
      .sort((a, b) => (a.site.id === selected ? -1 : b.site.id === selected ? 1 :
        this.camera.position.distanceToSquared(a.node.group.position) - this.camera.position.distanceToSquared(b.node.group.position)))
      .slice(0, this.view === 'walk' ? 12 : 24);
    const entries = [];
    for (const {site, node} of nearby) {
      const row = assignments.get(site.id);
      entries.push({key: `p${site.id}`, color: site.color, title: row?.rank ? `#${row.rank} · ${site.name}` : site.name,
        small: row?.hasTarget === false ? row.phase : row ? `${row.range.toFixed(1)} km` : '', position: node.group.position.clone().add(new THREE.Vector3(0, 2.1, 0))});
    }
    const used = new Set();
    for (const site of settings.satelliteLabels && !this.skyHidden ? stations : []) {
      const row = assignments.get(site.id);
      if (!row || row.hasTarget === false || !this.displayed[row.index] || used.has(row.sat.id)) continue;
      used.add(row.sat.id);
      entries.push({key: `s${row.sat.id}`, color: this.visibility[row.index] ? site.color : '#f39c68', title: row.sat.name,
        small: `${row.range.toFixed(1)} km${this.visibility[row.index] ? '' : ' · below horizon'}`, position: vector(toLocal(this.positions[row.index], this.field))});
    }
    const wanted = new Set();
    const observer = fromLocal(this.camera.position.toArray(), this.field);
    for (const entry of entries) {
      wanted.add(entry.key);
      let label = this.labels.get(entry.key);
      if (!label) {
        label = document.createElement('div'); label.className = 'object-label field-label';
        label.append(document.createElement('span'), document.createElement('small')); this.labelRoot.append(label); this.labels.set(entry.key, label);
      }
      const p = entry.position.clone().project(this.camera);
      label.firstChild.textContent = entry.title;
      label.lastChild.textContent = entry.small;
      label.style.left = `${(p.x * .5 + .5) * this.canvas.clientWidth}px`;
      label.style.top = `${(-p.y * .5 + .5) * this.canvas.clientHeight}px`;
      label.style.setProperty('--label-color', entry.color);
      label.hidden = earthOccludes(observer, fromLocal(entry.position.toArray(), this.field)) ||
        p.z < -1 || p.z > 1 || Math.abs(p.x) > .98 || Math.abs(p.y) > .92;
    }
    for (const [id, label] of this.labels) if (!wanted.has(id)) { label.remove(); this.labels.delete(id); }
  }

  pickObject(event) {
    const rect = this.canvas.getBoundingClientRect();
    const mouse = new THREE.Vector2((event.clientX - rect.left) / rect.width * 2 - 1, -(event.clientY - rect.top) / rect.height * 2 + 1);
    const ray = new THREE.Raycaster(); ray.setFromCamera(mouse, this.camera);
    const observer = fromLocal(this.camera.position.toArray(), this.field);
    const hit = ray.intersectObject(this.players, true).find(hit => {
      for (let node = hit.object; node; node = node.parent) if (!node.visible) return false;
      return !earthOccludes(observer, fromLocal(hit.point.toArray(), this.field));
    });
    if (hit) {
      let object = hit.object;
      while (object && object.userData.station == null) object = object.parent;
      if (object) this.pick({station: object.userData.station});
      return;
    }
    let closest = null, distance = 13;
    if (!this.skyPoints.visible) return;
    this.positions.forEach((p, i) => {
      if (!this.displayed[i]) return;
      const local = toLocal(p, this.field);
      if (earthOccludes(observer, p)) return;
      const projected = vector(local).project(this.camera);
      if (projected.z < -1 || projected.z > 1) return;
      const d = Math.hypot((projected.x - mouse.x) * rect.width / 2, (projected.y - mouse.y) * rect.height / 2);
      if (d < distance) { distance = d; closest = i; }
    });
    if (closest != null) this.pick({satellite: this.satellites[closest].id});
  }
}
