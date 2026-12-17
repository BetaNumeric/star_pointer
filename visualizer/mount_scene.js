import * as THREE from 'three';

const radians = degrees => degrees * Math.PI / 180;

// Bake the fixed parts of each joint into one mesh to keep array draw calls small.
function mergeParts(parts) {
  const positions = [], normals = [], colors = [], indices = [];
  for (const [source, shade, position, scale, rotation = [0, 0, 0]] of parts) {
    const matrix = new THREE.Matrix4().compose(new THREE.Vector3(...position),
      new THREE.Quaternion().setFromEuler(new THREE.Euler(...rotation)), new THREE.Vector3(...scale));
    const part = source.clone().applyMatrix4(matrix), color = new THREE.Color(shade);
    const offset = positions.length / 3;
    positions.push(...part.attributes.position.array); normals.push(...part.attributes.normal.array);
    for (let i = 0; i < part.attributes.position.count; i++) colors.push(color.r, color.g, color.b);
    for (const index of part.index.array) indices.push(index + offset);
    part.dispose();
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute('normal', new THREE.Float32BufferAttribute(normals, 3));
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(colors, 3));
  geometry.setIndex(indices); geometry.computeBoundingSphere();
  return geometry;
}

export function mountGeometries(height) {
  const scale = Math.min(1, height / .2);
  height /= scale;
  const box = new THREE.BoxGeometry(), cylinder = new THREE.CylinderGeometry(1, 1, 1, 20);
  const stem = height - .18;
  const base = mergeParts([
    [cylinder, '#444444', [0, .025, 0], [.16, .05, .16]],
    [cylinder, '#9b9b9b', [0, .05 + stem / 2, 0], [.025, stem, .025]],
    [box, '#353535', [0, height - .12, 0], [.12, .12, .09]],
    [cylinder, '#878787', [0, height - .065, 0], [.09, .018, .09]],
    [box, '#d2d2d2', [0, height - .052, -.102], [.018, .008, .03]]
  ]);
  const pan = mergeParts([
    [cylinder, '#a3a3a3', [0, -.045, 0], [.09, .02, .09]],
    [box, '#626262', [0, -.027, -.015], [.17, .018, .13]],
    [box, '#ababab', [-.075, .004, 0], [.018, .1, .075]],
    [box, '#ababab', [.075, .004, 0], [.018, .1, .075]],
    [box, '#353535', [-.105, 0, 0], [.045, .075, .09]]
  ]);
  const tilt = mergeParts([
    [cylinder, '#888888', [0, 0, 0], [.023, .2, .023], [0, 0, Math.PI / 2]],
    [box, '#b8b8b8', [0, -.025, 0], [.12, .025, .06]],
    [cylinder, '#646464', [0, .025, 0], [.033, .18, .033]],
    [cylinder, '#bdbdbd', [0, .115, 0], [.038, .025, .038]],
    [cylinder, '#171717', [0, .129, 0], [.027, .002, .027]],
    [box, '#dadada', [.093, .015, 0], [.012, .065, .018]]
  ]);
  box.dispose(); cylinder.dispose();
  for (const geometry of [base, pan, tilt]) geometry.scale(scale, scale, scale);
  return {base, pan, tilt};
}

export class ServoMount {
  constructor(geometries, material, height) {
    this.group = new THREE.Group();
    this.group.add(new THREE.Mesh(geometries.base, material));
    this.pan = new THREE.Group(); this.pan.position.y = height; this.group.add(this.pan);
    this.pan.add(new THREE.Mesh(geometries.pan, material));
    this.tilt = new THREE.Group(); this.pan.add(this.tilt);
    this.tilt.add(new THREE.Mesh(geometries.tilt, material));
    this.setPose({pan: 0, tilt: 0}, {});
  }

  setPose(pose, alignment) {
    this.group.rotation.y = -radians(alignment.reference_azimuth ?? 90);
    this.pan.rotation.y = radians(alignment.clockwise ? -pose.pan : pose.pan);
    this.tilt.rotation.x = -radians(pose.tilt);
  }

  aim(direction, alignment) {
    this.group.rotation.y = -radians(alignment.reference_azimuth ?? 90);
    if (Math.hypot(direction.x, direction.z) > .00000001) {
      const yaw = -Math.atan2(direction.x, -direction.z) - this.group.rotation.y;
      this.pan.rotation.y += Math.atan2(Math.sin(yaw - this.pan.rotation.y), Math.cos(yaw - this.pan.rotation.y));
    }
    this.tilt.rotation.x = -Math.acos(Math.max(-1, Math.min(1, direction.y)));
  }
}
