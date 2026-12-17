// Metre-scale first-person motion, independent of orbit playback speed.
export const EYE_HEIGHT = 1.7;
export const CROUCH_HEIGHT = .9;
export const LOOK_LIMIT = Math.PI / 2 - .001;
export const WALK_SPEED = 3.2;

export function walkBounds(field) {
  return {x: (field.columns - 1) * field.spacing / 2 + 22,
    z: (field.rows - 1) * field.spacing / 2 + 22};
}

export function initialWalker(field) {
  return {x: 0, z: (field.rows - 1) * field.spacing / 2 + 8,
    yaw: 0, pitch: .16, height: EYE_HEIGHT, eyeHeight: EYE_HEIGHT, traveled: 0, verticalVelocity: 0, jumpHeld: false};
}

export function turnWalker(walker, dx, dy) {
  walker.yaw += dx * .004;
  walker.pitch = Math.max(-LOOK_LIMIT, Math.min(LOOK_LIMIT, walker.pitch - dy * .004));
}

export function moveWalker(walker, keys, seconds, field, obstacles = [], bounds = walkBounds(field)) {
  const axis = (a, b) => (a.some(k => keys.has(k)) ? 1 : 0) - (b.some(k => keys.has(k)) ? 1 : 0);
  const forward = axis(['KeyW', 'ArrowUp'], ['KeyS', 'ArrowDown']);
  const right = axis(['KeyD', 'ArrowRight'], ['KeyA', 'ArrowLeft']);
  const magnitude = Math.hypot(forward, right);
  if (!magnitude) return false;
  const crouched = keys.has('ShiftLeft') || keys.has('ShiftRight');
  const running = keys.has('ControlLeft') || keys.has('ControlRight');
  const distance = WALK_SPEED * Math.min(.1, Math.max(0, seconds)) * (crouched ? .5 : running ? 2.5 : 1);
  const dx = (Math.sin(walker.yaw) * forward + Math.cos(walker.yaw) * right) * distance / magnitude;
  const dz = (-Math.cos(walker.yaw) * forward + Math.sin(walker.yaw) * right) * distance / magnitude;
  const oldX = walker.x, oldZ = walker.z;
  const clear = (x, z) => obstacles.every(p => Math.hypot(x - p[0], z - p[1]) >= .5);
  const x = Math.max(-bounds.x, Math.min(bounds.x, walker.x + dx));
  const z = Math.max(-bounds.z, Math.min(bounds.z, walker.z + dz));
  if (clear(x, walker.z)) walker.x = x;
  if (clear(walker.x, z)) walker.z = z;
  walker.traveled += Math.hypot(walker.x - oldX, walker.z - oldZ);
  return walker.x !== oldX || walker.z !== oldZ;
}

export function updateJump(walker, keys, seconds, canJump = true, maxEyeHeight = Infinity) {
  const pressed = keys.has('Space'), dt = Math.min(.1, Math.max(0, seconds));
  const oldEyeHeight = walker.eyeHeight ?? EYE_HEIGHT;
  const feet = Math.max(0, walker.height - oldEyeHeight);
  const crouching = canJump && (keys.has('ShiftLeft') || keys.has('ShiftRight'));
  const targetHeight = Math.min(crouching ? CROUCH_HEIGHT : EYE_HEIGHT, maxEyeHeight);
  walker.eyeHeight = Math.min(maxEyeHeight, targetHeight + (oldEyeHeight - targetHeight) * Math.exp(-dt / .08));
  if (Math.abs(walker.eyeHeight - targetHeight) < .001) walker.eyeHeight = targetHeight;
  let velocity = walker.verticalVelocity || 0;
  if (canJump && pressed && !walker.jumpHeld && feet <= .0001) velocity = 5;
  walker.jumpHeld = pressed;
  const nextFeet = Math.max(0, feet + velocity * dt - .5 * 9.81 * dt * dt);
  walker.height = walker.eyeHeight + nextFeet;
  walker.verticalVelocity = velocity - 9.81 * dt;
  if (nextFeet === 0) walker.verticalVelocity = 0;
  if (walker.height > maxEyeHeight) {
    walker.height = maxEyeHeight;
    walker.verticalVelocity = Math.min(0, walker.verticalVelocity);
  }
}
