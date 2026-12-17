import * as THREE from 'three';
import {E2, groundPosition, geodetic, toWorld, fromWorld, toLocal, fromLocal} from './model.mjs';
import {smooth, logBlend, earthOccludes} from './navigation.mjs';
import {FieldScene} from './field_scene.js';
import {StarScene} from './star_scene.js';
import {AircraftScene} from './aircraft_scene.js';

const vector = values => new THREE.Vector3(...values);

function earthTexture(land) {
  const canvas = document.createElement('canvas');
  canvas.width = 2048; canvas.height = 1024;
  const c = canvas.getContext('2d');
  c.fillStyle = '#102435'; c.fillRect(0, 0, 2048, 1024);
  c.fillStyle = '#294953'; c.strokeStyle = '#4b7070'; c.lineWidth = .65;
  const ring = points => {
    points.forEach(([lon, lat], i) => {
      const x = (lon + 180) / 360 * 2048, y = (90 - lat) / 180 * 1024;
      if (!i) c.moveTo(x, y); else c.lineTo(x, y);
    });
    c.closePath();
  };
  for (const feature of land.features) {
    const polygons = feature.geometry.type === 'Polygon' ? [feature.geometry.coordinates] : feature.geometry.coordinates;
    for (const polygon of polygons) {
      c.beginPath(); polygon.forEach(ring); c.fill('evenodd'); c.stroke();
    }
  }
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace; texture.wrapS = THREE.RepeatWrapping; texture.anisotropy = 4;
  return texture;
}

// Put the Earth and its orbital geometry into the same metre frame as the stands.
export function planetMatrix(field) {
  const centre = vector(toLocal([0, 0, 0], field));
  const axes = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    .map(axis => vector(toLocal(fromWorld(axis), field)).sub(centre));
  return new THREE.Matrix4().makeBasis(...axes).setPosition(centre);
}

// Write Earth depth at field scale with finer geometry than the distant globe.
export function earthOccluderGeometry(field) {
  const size = 200_000, segments = 96, points = [], indices = [];
  const coordinate = index => (index / segments * 2 - 1) ** 3 * size;
  for (let z = 0; z <= segments; z++) for (let x = 0; x <= segments; x++) {
    const {lat, lon} = geodetic(fromLocal([coordinate(x), 0, coordinate(z)], field));
    points.push(...toLocal(groundPosition(lat, lon), field));
  }
  for (let z = 0; z < segments; z++) for (let x = 0; x < segments; x++) {
    const a = z * (segments + 1) + x, b = a + 1, c = a + segments + 1, d = c + 1;
    indices.push(a, c, b, b, c, d);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(points, 3));
  geometry.setIndex(indices); geometry.computeBoundingSphere();
  return geometry;
}

export class OrbitalScene {
  constructor(canvas, labelRoot, pick) {
    this.canvas = canvas; this.pick = pick;
    this.renderer = new THREE.WebGLRenderer({canvas, antialias: true, alpha: false, logarithmicDepthBuffer: true});
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.outputColorSpace = THREE.SRGBColorSpace;
    this.renderer.toneMapping = THREE.ACESFilmicToneMapping; this.renderer.toneMappingExposure = 1.4;
    this.fieldScene = new FieldScene(this.renderer, canvas, labelRoot, pick);
    this.scene = this.fieldScene.scene; this.camera = this.fieldScene.camera; this.navigation = this.fieldScene.navigation;
    this.planet = new THREE.Group(); this.planet.matrixAutoUpdate = false; this.scene.add(this.planet);
    this.earth = new THREE.Mesh(new THREE.SphereGeometry(1, 512, 256),
      new THREE.MeshPhongMaterial({color: 0xffffff, shininess: 12, specular: 0x274251, fog: false}));
    this.earth.scale.y = Math.sqrt(1 - E2); this.planet.add(this.earth);
    const atmosphere = new THREE.Mesh(new THREE.SphereGeometry(1.012, 96, 64),
      new THREE.ShaderMaterial({transparent: true, depthWrite: false, side: THREE.BackSide,
        blending: THREE.AdditiveBlending,
        vertexShader: `varying vec3 n; varying vec3 v;
          #include <common>
          #include <logdepthbuf_pars_vertex>
          void main(){ vec4 p=modelViewMatrix*vec4(position,1.0); n=normalize(normalMatrix*normal);
            v=normalize(-p.xyz); gl_Position=projectionMatrix*p;
            #include <logdepthbuf_vertex>
          }`,
        fragmentShader: `varying vec3 n; varying vec3 v;
          #include <logdepthbuf_pars_fragment>
          void main(){
            #include <logdepthbuf_fragment>
            float f=pow(1.0-abs(dot(normalize(n),normalize(v))),3.5);
            gl_FragColor=vec4(0.16,0.42,0.55,f*0.2);
          }`}));
    atmosphere.scale.y = Math.sqrt(1 - E2); this.planet.add(atmosphere);
    this.grid = new THREE.Group(); this.planet.add(this.grid);
    this.gridMaterial = new THREE.LineBasicMaterial({color: 0x668997, transparent: true, opacity: .16, fog: false});
    const addGrid = points => this.grid.add(new THREE.Line(
      new THREE.BufferGeometry().setFromPoints(points.map(p => vector(toWorld(p)))), this.gridMaterial));
    for (let lat = -75; lat <= 75; lat += 15) addGrid(Array.from({length: 361}, (_, i) => groundPosition(lat, -180 + i, 1)));
    for (let lon = -180; lon < 180; lon += 15) addGrid(Array.from({length: 181}, (_, i) => groundPosition(-90 + i, lon, 1)));
    this.stars = new StarScene(this.scene, canvas, labelRoot);
    this.aircraft = new AircraftScene(this.scene, canvas, labelRoot);
    this.earthOccluder = new THREE.Mesh(new THREE.BufferGeometry(), new THREE.MeshBasicMaterial({colorWrite: false}));
    this.earthOccluder.renderOrder = -1; this.scene.add(this.earthOccluder);
    this.marker = new THREE.Mesh(new THREE.SphereGeometry(1, 12, 8),
      new THREE.MeshBasicMaterial({color: '#ffd67b', transparent: true, depthWrite: false, fog: false}));
    this.scene.add(this.marker);
    this.observerSignature = ''; this.groundSky = new THREE.Color('#0c1426'); this.spaceSky = new THREE.Color('#080f19');
    this.fieldScene.beforeRender = (pose, settings, selected) => {
      const space = logBlend(30, 150_000, pose.range);
      this.scene.background.copy(this.groundSky).lerp(this.spaceSky, space);
      this.scene.fog.color.copy(this.scene.background); this.scene.fog.density = .0018 * (1 - logBlend(50, 5000, pose.range));
      this.planet.visible = pose.stage === 'regional' || pose.stage === 'globe';
      this.earthOccluder.visible = !this.planet.visible;
      this.grid.visible = settings.grid; this.gridMaterial.opacity = .16 * smooth(5000, 100_000, pose.range);
      const radius = Math.max(1, pose.range * .003);
      this.marker.position.set(0, radius, 0); this.marker.scale.setScalar(radius);
      this.marker.material.opacity = smooth(20_000, 100_000, pose.range);
      this.marker.material.color.set(this.stations.find(s => s.id === selected)?.color || '#ffd67b');
      this.marker.visible = this.marker.material.opacity > 0;
      const skySettings = this.fieldScene.skyHidden ? {...settings, stars: false, constellations: false, aircraft: false} : settings;
      this.stars.update(this.camera, skySettings);
      this.aircraft.update(this.camera, skySettings);
      this.onNavigate?.(pose);
    };
    this.resizeObserver = new ResizeObserver(() => this.resize()); this.resizeObserver.observe(canvas.parentElement);
    let press = null;
    canvas.addEventListener('pointerdown', e => { if (e.button === 0) press = [e.clientX, e.clientY]; });
    canvas.addEventListener('pointerup', e => {
      if (press && Math.hypot(e.clientX - press[0], e.clientY - press[1]) < 5) this.pickObject(e);
      press = null;
    });
    canvas.addEventListener('pointercancel', () => { press = null; });
    canvas.addEventListener('webglcontextlost', e => { e.preventDefault(); this.onError?.('The graphics context was lost. Reload this tab to restore the 3D view.'); });
    this.resize();
  }

  async loadMap() {
    const response = await fetch('./data/land.geojson');
    if (!response.ok) throw new Error('Could not load the bundled Earth map.');
    this.earth.material.map = earthTexture(await response.json());
    this.earth.material.needsUpdate = true;
  }

  resize() {
    const {width, height} = this.canvas.parentElement.getBoundingClientRect();
    this.renderer.setSize(width, height, false);
    this.camera.aspect = width / Math.max(1, height); this.camera.updateProjectionMatrix();
  }

  setView(view, station, stations, field) { this.fieldScene.setView(view, field, stations); }
  resetCamera(stations, field) { this.fieldScene.setView('walk', field, stations, true); }
  zoom(pixels) { this.fieldScene.keys.clear(); this.navigation.zoom(pixels, this.fieldScene.walker); }

  update(stations, satellites, positions, assignments, frames, settings, selected) {
    this.stations = stations;
    const field = settings.field, signature = `${field.lat},${field.lon}`;
    if (signature !== this.observerSignature) {
      this.observerSignature = signature; this.planet.matrix.copy(planetMatrix(field));
      this.earthOccluder.geometry.dispose(); this.earthOccluder.geometry = earthOccluderGeometry(field);
    }
    this.fieldScene.update(stations, satellites, positions, assignments, frames, settings, selected);
  }

  pickObject(event) {
    const plane = this.aircraft.pick(event, this.camera, this.fieldScene.field);
    if (plane != null) { this.pick({aircraft: plane}); return; }
    if (this.marker.visible) {
      const rect = this.canvas.getBoundingClientRect(), p = this.marker.position.clone().project(this.camera);
      const distance = Math.hypot((p.x * .5 + .5) * rect.width - event.clientX + rect.left,
        (-p.y * .5 + .5) * rect.height - event.clientY + rect.top);
      if (distance < 13 && p.z > -1 && p.z < 1 && !earthOccludes(
        fromLocal(this.camera.position.toArray(), this.fieldScene.field), fromLocal(this.marker.position.toArray(), this.fieldScene.field))) {
        this.pick({station: this.stations[0].id}); return;
      }
    }
    this.fieldScene.pickObject(event);
  }
}
