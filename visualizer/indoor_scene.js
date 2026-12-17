import * as THREE from 'three';
import {INDOOR_DEFAULTS} from './model.mjs';

const SAMPLE_INTERVAL = 50;

function wallDistance(origin, direction, halfSize) {
  if (direction === 0) return Infinity;
  return (Math.sign(direction) * halfSize - origin) / direction;
}

function strokeJoin(incoming, outgoing) {
  const normal = {x: -outgoing.z, z: outgoing.x};
  const x = -incoming.z + normal.x, z = incoming.x + normal.z;
  const denominator = x * normal.x + z * normal.z;
  // Round caps handle reversals where the two edges cannot share a finite join.
  if (denominator < .25) return {x: 0, z: 0};
  return {x: x / denominator, z: z / denominator};
}

function trailMaterial(halfWidth, halfDepth) {
  return new THREE.ShaderMaterial({
    uniforms: {
      fadeTime: {value: 0},
      trailColor: {value: new THREE.Color(INDOOR_DEFAULTS.trailColor)},
      trailRadius: {value: INDOOR_DEFAULTS.trailMm / 2000},
      ceilingBounds: {value: new THREE.Vector2(halfWidth, halfDepth)}
    },
    side: THREE.DoubleSide,
    transparent: true,
    forceSinglePass: true,
    depthWrite: false,
    blending: THREE.AdditiveBlending,
    vertexShader: `
      attribute vec3 markStart;
      attribute vec3 markEnd;
      attribute vec4 markJoin;
      attribute vec4 markColorTime;
      uniform float fadeTime;
      uniform vec3 trailColor;
      uniform float trailRadius;
      varying vec2 ceilingPoint;
      varying vec2 markPoint;
      varying vec2 markSize;
      varying vec2 markCaps;
      varying vec2 markAge;
      varying vec4 glow;
      #include <common>
      #include <logdepthbuf_pars_vertex>
      void main() {
        vec2 segment = markEnd.xy - markStart.xy;
        float segmentLength = length(segment);
        float radius = markStart.z > 0. ? trailRadius : 0.;
        vec2 axis = segmentLength > .00001 ? segment / segmentLength : vec2(1., 0.);
        vec2 normal = vec2(-axis.y, axis.x);
        markCaps = vec2(length(markJoin.xy) < .001 ? 1. : 0., length(markJoin.zw) < .001 ? 1. : 0.);
        vec2 startOffset = markCaps.x > .5 ? normal : markJoin.xy;
        vec2 endOffset = markCaps.y > .5 ? normal : markJoin.zw;
        vec2 startEdge = markStart.xy - axis * radius * markCaps.x + startOffset * position.y * radius * 2.;
        vec2 endEdge = markEnd.xy + axis * radius * markCaps.y + endOffset * position.y * radius * 2.;
        ceilingPoint = mix(startEdge, endEdge, position.x + .5);
        vec2 local = ceilingPoint - markStart.xy;
        markPoint = vec2(dot(local, axis), dot(local, normal));
        markSize = vec2(segmentLength, radius);
        markAge = max(vec2(0.), vec2(fadeTime) - vec2(markColorTime.a, markEnd.z));
        float intensity = markColorTime.a < 0. ? .95 : .26;
        if (markColorTime.a < 0.) markAge = vec2(0.);
        glow = vec4(trailColor, intensity);
        gl_Position = projectionMatrix * modelViewMatrix * vec4(ceilingPoint.x, 0., ceilingPoint.y, 1.);
        #include <logdepthbuf_vertex>
      }`,
    fragmentShader: `
      uniform vec2 ceilingBounds;
      varying vec2 ceilingPoint;
      varying vec2 markPoint;
      varying vec2 markSize;
      varying vec2 markCaps;
      varying vec2 markAge;
      varying vec4 glow;
      #include <logdepthbuf_pars_fragment>
      void main() {
        if (glow.a <= .001 || markSize.y <= 0. || any(greaterThan(abs(ceilingPoint), ceilingBounds))) discard;
        #include <logdepthbuf_fragment>
        float beyondEnd = max(0., max(-markPoint.x * markCaps.x, (markPoint.x - markSize.x) * markCaps.y));
        float distanceFromTrace = length(vec2(beyondEnd, markPoint.y));
        float spread = distanceFromTrace / markSize.y;
        float edge = 1. - smoothstep(.2, 1., spread);
        float progress = markSize.x > .00001 ? clamp(markPoint.x / markSize.x, 0., 1.) : 1.;
        float age = mix(markAge.x, markAge.y, progress);
        float fade = exp(-age * 3.81) * (1. - smoothstep(.75, 1., age));
        float exposure = glow.a > .5 && markSize.x > .00001 ? smoothstep(0., 1., progress) : 1.;
        gl_FragColor = vec4(glow.rgb, glow.a * fade * edge * edge * exposure);
        #include <colorspace_fragment>
      }`
  });
}

export class IndoorScene {
  constructor(field, stationCount) {
    this.group = new THREE.Group();
    this.halfWidth = (field.columns - 1) * field.spacing / 2 + 7;
    this.halfDepth = (field.rows - 1) * field.spacing / 2 + 11;
    this.walkBounds = {x: this.halfWidth - .35, z: this.halfDepth - .35};

    const width = this.halfWidth * 2, depth = this.halfDepth * 2;
    this.surface = new THREE.PlaneGeometry();
    const panel = (color, [x, y, z], [w, h], rx = 0, ry = 0) => {
      const mesh = new THREE.Mesh(this.surface, new THREE.MeshBasicMaterial({color, toneMapped: false}));
      mesh.position.set(x, y, z); mesh.scale.set(w, h, 1); mesh.rotation.set(rx, ry, 0);
      this.group.add(mesh);
      return mesh;
    };
    // Faces point inward so the room becomes a cutaway when the camera orbits outside.
    this.floor = panel('#131a23', [0, .002, 0], [width, depth], -Math.PI / 2);
    this.ceiling = panel('#1c2a30', [0, 0, 0], [width, depth], Math.PI / 2);
    this.walls = [
      panel('#273440', [0, 0, -this.halfDepth], [width, 1]),
      panel('#273440', [0, 0, this.halfDepth], [width, 1], 0, Math.PI),
      panel('#202c37', [-this.halfWidth, 0, 0], [depth, 1], 0, Math.PI / 2),
      panel('#202c37', [this.halfWidth, 0, 0], [depth, 1], 0, -Math.PI / 2)
    ];
    this.surfaces = [this.floor, this.ceiling, ...this.walls];

    const seams = [];
    const tileSize = Math.max(2, Math.ceil(Math.max(width, depth) / 200) * 2);
    for (let x = -this.halfWidth + tileSize; x < this.halfWidth; x += tileSize) {
      seams.push(x, 0, -this.halfDepth, x, 0, this.halfDepth);
    }
    for (let z = -this.halfDepth + tileSize; z < this.halfDepth; z += tileSize) {
      seams.push(-this.halfWidth, 0, z, this.halfWidth, 0, z);
    }
    this.seams = new THREE.LineSegments(
      new THREE.BufferGeometry().setAttribute('position', new THREE.Float32BufferAttribute(seams, 3)),
      new THREE.LineBasicMaterial({color: '#26383f', toneMapped: false}));
    this.group.add(this.seams);

    this.stationCount = stationCount;
    this.capacity = stationCount * (Math.ceil(INDOOR_DEFAULTS.trailSeconds * 1000 / SAMPLE_INTERVAL) + 1);
    this.stampCount = 0;
    this.liveSlots = 0;
    this.fadeTime = 0;
    this.hits = new Map();
    const geometry = new THREE.InstancedBufferGeometry(), quad = new THREE.PlaneGeometry();
    geometry.setIndex(quad.index);
    geometry.setAttribute('position', quad.attributes.position);
    const attribute = size => new THREE.InstancedBufferAttribute(
      new Float32Array((this.stationCount + this.capacity) * size), size).setUsage(THREE.DynamicDrawUsage);
    this.starts = attribute(3); this.ends = attribute(3); this.colors = attribute(4); this.joins = attribute(4);
    geometry.setAttribute('markStart', this.starts);
    geometry.setAttribute('markEnd', this.ends);
    geometry.setAttribute('markColorTime', this.colors);
    geometry.setAttribute('markJoin', this.joins);
    geometry.instanceCount = 0;
    this.trail = new THREE.Mesh(geometry, trailMaterial(this.halfWidth, this.halfDepth));
    this.trail.frustumCulled = false;
    this.trail.renderOrder = 2;
    this.group.add(this.trail);
    this.setHeight(INDOOR_DEFAULTS.ceilingHeight);
    this.setTransparency(INDOOR_DEFAULTS.roomTransparency);
  }

  setTransparency(percent) {
    const opacity = 1 - percent / 100;
    if (opacity === this.opacity) return;
    this.opacity = opacity;
    for (const object of [...this.surfaces, this.seams]) {
      const material = object.material, transparent = opacity < 1;
      const side = transparent ? THREE.DoubleSide : THREE.FrontSide;
      const changed = material.transparent !== transparent || material.side !== side;
      material.opacity = opacity;
      material.transparent = transparent;
      material.depthWrite = !transparent;
      material.side = side;
      material.forceSinglePass = true;
      if (changed) material.needsUpdate = true;
      object.visible = opacity > 0;
      object.renderOrder = 1;
    }
  }

  setHeight(height) {
    if (this.height === height) return;
    this.height = height;
    this.walkBounds.maxEyeHeight = height - Math.min(.12, height * .2);
    this.floor.position.y = Math.min(.002, height * .002);
    this.ceiling.position.y = height;
    this.seams.position.y = height - Math.min(.004, height * .004);
    this.trail.position.y = height - Math.min(.01, height * .01);
    for (const wall of this.walls) {
      wall.position.y = height / 2;
      wall.scale.y = height;
    }
    this.hits.clear();
    this.stampCount = 0;
  }

  contains({x, y, z}) {
    return Math.abs(x) < this.halfWidth && Math.abs(z) < this.halfDepth && y >= 0 && y < this.height;
  }

  beginFrame(now, frame, trailSeconds = INDOOR_DEFAULTS.trailSeconds) {
    // Measure age in fractions of a fade so changing its duration never revives old marks.
    this.fadeTime += (now - (this.now ?? now)) / (trailSeconds * 1000);
    this.now = now;
    this.frame = frame;
    this.previousHits = this.hits;
    this.hits = new Map();
  }

  clipBeam(id, origin, direction, length, target, stopAtCeiling = true) {
    if (!this.contains(origin)) return length;
    const roof = direction.y > 0 ? (this.height - origin.y) / direction.y : Infinity;
    const floor = direction.y < 0 ? -origin.y / direction.y : Infinity;
    const wall = Math.min(wallDistance(origin.x, direction.x, this.halfWidth),
      wallDistance(origin.z, direction.z, this.halfDepth));
    const stop = Math.min(length, roof, floor, wall);
    if (Number.isFinite(roof) && roof === stop) {
      this.hits.set(id, {x: origin.x + direction.x * roof, z: origin.z + direction.z * roof, target,
        frame: this.frame, time: this.now, fadeTime: this.fadeTime});
      if (!stopAtCeiling) return length;
    }
    return stop;
  }

  writeMark(index, start, end, color, radius, time, endTime = time, join = {x: 0, z: 0}) {
    this.starts.setXYZ(index, start.x, start.z, radius);
    this.ends.setXYZ(index, end.x, end.z, endTime);
    this.colors.setXYZW(index, color.r, color.g, color.b, time);
    this.joins.setXYZW(index, join.x, join.z, 0, 0);
    for (const attribute of [this.starts, this.ends, this.colors, this.joins]) {
      attribute.addUpdateRange(index * attribute.itemSize, attribute.itemSize);
      attribute.needsUpdate = true;
    }
  }

  growTrail() {
    const oldCapacity = this.capacity, oldest = this.stampCount % oldCapacity;
    const previousGeometry = this.trail.geometry;
    const geometry = new THREE.InstancedBufferGeometry();
    geometry.setIndex(previousGeometry.index.clone());
    geometry.setAttribute('position', previousGeometry.getAttribute('position').clone());
    for (const [property, name] of [['starts', 'markStart'], ['ends', 'markEnd'], ['colors', 'markColorTime'], ['joins', 'markJoin']]) {
      const old = this[property], size = old.itemSize, live = this.stationCount * size;
      const data = new Float32Array((this.stationCount + oldCapacity * 2) * size);
      data.set(old.array.subarray(0, live));
      const split = (this.stationCount + oldest) * size;
      data.set(old.array.subarray(split), live);
      data.set(old.array.subarray(live, split), live + (oldCapacity - oldest) * size);
      this[property] = new THREE.InstancedBufferAttribute(data, size).setUsage(THREE.DynamicDrawUsage);
      geometry.setAttribute(name, this[property]);
    }
    this.trail.geometry = geometry;
    previousGeometry.dispose();
    const remap = slot => this.stationCount + (slot - this.stationCount - oldest + oldCapacity) % oldCapacity;
    const tails = new Set([...this.hits.values(), ...this.previousHits.values()].map(hit => hit.tail).filter(Boolean));
    for (const tail of tails) {
      tail.slot = remap(tail.slot);
      if (tail.previousSlot != null) tail.previousSlot = remap(tail.previousSlot);
    }
    this.capacity = oldCapacity * 2;
    this.stampCount = oldCapacity;
  }

  nextMark() {
    const oldest = this.stationCount + this.stampCount % this.capacity;
    if (this.stampCount >= this.capacity && this.fadeTime - this.ends.getZ(oldest) < 1) this.growTrail();
    return this.stationCount + this.stampCount++ % this.capacity;
  }

  drawTrail(color, radius, cameraY, writing = true) {
    this.trail.material.uniforms.trailColor.value.copy(color);
    this.trail.material.uniforms.trailRadius.value = radius;
    let active = 0;
    for (const [id, hit] of this.hits) {
      const previous = this.previousHits.get(id);
      const continuous = previous && previous.target === hit.target && previous.frame === hit.frame;
      this.writeMark(active++, continuous && writing ? previous : hit, hit, color, radius, -1);
      if (!writing) {
        if (continuous) {
          hit.tail = previous.tail;
          hit.fadeTime = previous.fadeTime;
          hit.time = previous.time;
        }
        continue;
      }
      let tail = continuous ? previous.tail : null;
      if (!tail) tail = {slot: this.nextMark(), start: {x: hit.x, z: hit.z, fadeTime: hit.fadeTime}, started: this.now};
      const moved = previous && Math.max(Math.hypot(hit.x - tail.start.x, hit.z - tail.start.z),
        Math.hypot(previous.x - tail.start.x, previous.z - tail.start.z)) >= radius * .2;
      const moving = previous && Math.hypot(hit.x - previous.x, hit.z - previous.z) > .000001;
      if (tail.direction && moved && moving && this.now - tail.started >= SAMPLE_INTERVAL) {
        const slot = this.nextMark();
        tail = {slot, start: {x: previous.x, z: previous.z, fadeTime: previous.fadeTime}, started: previous.time,
          previousSlot: tail.slot, previousEndTime: this.ends.getZ(tail.slot), incoming: tail.direction};
      }
      hit.tail = tail;
      const dx = hit.x - tail.start.x, dz = hit.z - tail.start.z, length = Math.hypot(dx, dz);
      if (length > .000001) tail.direction = {x: dx / length, z: dz / length};
      const join = tail.incoming && tail.direction ? strokeJoin(tail.incoming, tail.direction) : {x: 0, z: 0};
      this.writeMark(tail.slot, tail.start, hit, color, radius, tail.start.fadeTime, this.fadeTime, join);
      if (tail.previousSlot != null && tail.previousSlot !== tail.slot &&
          this.ends.getZ(tail.previousSlot) === tail.previousEndTime) {
        this.joins.setZ(tail.previousSlot, join.x); this.joins.setW(tail.previousSlot, join.z);
        this.joins.addUpdateRange(tail.previousSlot * 4 + 2, 2); this.joins.needsUpdate = true;
      }
    }
    const liveSlots = Math.max(active, this.liveSlots);
    for (let slot = active; slot < liveSlots; slot++) {
      this.starts.setZ(slot, 0);
      this.starts.addUpdateRange(slot * 3, 3);
      this.starts.needsUpdate = true;
    }
    this.liveSlots = active;
    this.trail.geometry.instanceCount = this.stationCount + Math.min(this.capacity, this.stampCount);
    this.trail.material.uniforms.fadeTime.value = this.fadeTime;
    this.seams.visible = cameraY < this.height && this.opacity > 0;
  }

  dispose() {
    this.group.removeFromParent();
    this.group.traverse(object => object.material?.dispose());
    this.surface.dispose(); this.seams.geometry.dispose(); this.trail.geometry.dispose();
  }
}
