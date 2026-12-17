export function mountDirection([pan, tilt], {heading, clockwise}) {
    return [tilt === 0 ? null : (heading + (clockwise ? pan : -pan) + (tilt < 0 ? 180 : 0) + 360) % 360,
        90 - Math.abs(tilt)];
}

// Use the same 20 ms acceleration and braking steps as the Uno and the
// desktop preview. The initial velocity is estimated as zero.
export function mountPath(start, {target, speed, limits, acceleration}, alignment) {
    const position = [...start], velocity = [0, 0];
    const points = [mountDirection(position, alignment)];
    if (position[0] === target[0] && position[1] === target[1]) return points;
    const dt = .02, dv = acceleration * dt;
    for (let tick = 1; tick <= 30000; tick++) {
        for (let axis = 0; axis < 2; axis++) {
            const goal = target[axis], difference = goal - position[axis];
            if (!difference || (Math.abs(difference) <= .0001 && Math.abs(velocity[axis]) <= dv)) {
                position[axis] = goal;
                velocity[axis] = 0;
                continue;
            }
            const braking = Math.sqrt(dv*dv + 2*acceleration*Math.abs(difference)) - dv;
            const desired = Math.sign(difference) * Math.min(speed, braking);
            velocity[axis] += Math.max(-dv, Math.min(dv, desired - velocity[axis]));
            const step = velocity[axis] * dt;
            if (Math.sign(step) === Math.sign(difference) && Math.abs(step) >= Math.abs(difference)) {
                position[axis] = goal;
                velocity[axis] = 0;
            } else {
                const [low, high] = limits[axis];
                const next = position[axis] + step;
                position[axis] = Math.max(low, Math.min(high, next));
                if (next <= low || next >= high) velocity[axis] = 0;
            }
        }
        const done = position[0] === target[0] && position[1] === target[1];
        if (done || tick % 5 === 0) points.push(mountDirection(position, alignment));
        if (done) {
            const stride = Math.max(1, Math.ceil(points.length / 119));
            const sampled = points.filter((_, i) => i % stride === 0);
            if (sampled.at(-1) !== points.at(-1)) sampled.push(points.at(-1));
            return sampled;
        }
    }
    return [];
}
