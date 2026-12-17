export function manualPad(pad, send, available) {
    const knob = pad.firstElementChild;
    const keys = new Set();
    const directions = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]};
    let pointer = null, x = 0, y = 0, sent = false, inFlight = false;

    function setVector(dx, dy) {
        const magnitude = Math.hypot(dx, dy);
        const scale = magnitude < .1 ? 0 : 1 / Math.max(1, magnitude);
        x = Math.round(dx*scale*100)/100;
        y = Math.round(dy*scale*100)/100;
        knob.style.transform = `translate(${x*43}px, ${y*43}px)`;
    }

    function point(event) {
        const box = pad.getBoundingClientRect();
        const radius = Math.min(box.width, box.height)*.34;
        setVector((event.clientX-box.left-box.width/2)/radius, (event.clientY-box.top-box.height/2)/radius);
    }

    function release() {
        pointer = null;
        keys.clear();
        setVector(0, 0);
        tick();
    }

    async function tick() {
        if (inFlight) return;
        if (!available() && (pointer !== null || keys.size)) {
            pointer = null;
            keys.clear();
            setVector(0, 0);
        }
        const moving = !!(x || y);
        if (!moving && !sent) return;
        inFlight = true;
        try {
            const ok = await send(moving ? 'jog' : 'jog-stop', moving ? {x, y} : {});
            if (ok) sent = moving;
            if (moving && ok === false) release();
        } finally {
            inFlight = false;
        }
    }

    pad.addEventListener('pointerdown', event => {
        if (!available() || pointer !== null || event.button !== 0) return;
        pointer = event.pointerId;
        pad.setPointerCapture(pointer);
        point(event);
        tick();
    });
    pad.addEventListener('pointermove', event => { if (pointer === event.pointerId) point(event); });
    for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) {
        pad.addEventListener(type, event => { if (pointer === event.pointerId) release(); });
    }
    function keyboard(event, pressed) {
        if (!directions[event.key] || pointer !== null || (pressed && !available())) return;
        event.preventDefault();
        if (pressed) keys.add(event.key);
        else keys.delete(event.key);
        let dx = 0, dy = 0;
        for (const key of keys) {
            dx += directions[key][0];
            dy += directions[key][1];
        }
        setVector(dx, dy);
        tick();
    }
    pad.addEventListener('keydown', event => keyboard(event, true));
    pad.addEventListener('keyup', event => keyboard(event, false));
    pad.addEventListener('blur', () => { if (pointer === null) release(); });
    window.addEventListener('blur', release);
    document.addEventListener('visibilitychange', () => { if (document.hidden) release(); });
    setInterval(tick, 140);
    return release;
}
