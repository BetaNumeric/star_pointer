import {localController, mountCompass} from '../phone_controller/compass.mjs';
import {magneticField} from './vendor/magvar.mjs';

async function locate() {
    if (!navigator.geolocation) throw new Error('Location unavailable');
    const {coords} = await new Promise((resolve, reject) => {
        navigator.geolocation.getCurrentPosition(resolve,
            () => reject(new Error('Location unavailable')), {timeout: 10000, maximumAge: 300000});
    });
    const now = new Date();
    const year = now.getUTCFullYear();
    if (year < 2025 || year >= 2030) throw new Error('True north model expired');
    const {declination, h} = magneticField(coords.latitude, coords.longitude, 0, now);
    if (!Number.isFinite(declination) || !(h >= 2000)) throw new Error('True north unavailable here');
    return declination;
}

const params = new URLSearchParams(location.hash.slice(1));
const controller = localController(params.get('controller'));
const root = document.getElementById('compass');
if (params.get('mode') === 'location') {
    document.title = 'Phone location · Star Pointer';
    root.setAttribute('aria-label', 'Phone location');
    root.innerHTML = `
        <button type="button" data-locate>Get phone location</button>
        <p role="status">Allow access when your browser asks.</p>
        <output></output>
        <div class="compass-actions">
            <a data-use hidden>Use these coordinates</a>
            <a data-back hidden>Return to controller</a>
        </div>`;
    const button = root.querySelector('[data-locate]');
    const status = root.querySelector('[role=status]');
    const output = root.querySelector('output');
    const use = root.querySelector('[data-use]');
    const back = root.querySelector('[data-back]');
    if (controller) {
        back.href = controller.href;
        back.hidden = false;
    }
    button.addEventListener('click', () => {
        if (!navigator.geolocation) {
            status.textContent = 'Phone location unavailable in this browser.';
            return;
        }
        button.disabled = true;
        status.textContent = 'Getting location…';
        navigator.geolocation.getCurrentPosition(({coords}) => {
            const latitude = coords.latitude.toFixed(6);
            const longitude = coords.longitude.toFixed(6);
            output.textContent = `${latitude}, ${longitude}`;
            status.textContent = controller ? 'Coordinates ready to review in Settings.' : 'Enter these coordinates in Settings.';
            if (controller) {
                controller.hash = new URLSearchParams({latitude, longitude});
                use.href = controller.href;
                use.hidden = false;
            }
            button.disabled = false;
        }, error => {
            status.textContent = error.message || 'Phone location unavailable.';
            button.disabled = false;
        }, {timeout: 10000, maximumAge: 30000});
    });
} else {
    mountCompass(root, controller && (heading => {
        controller.hash = `mount-heading=${heading}`;
        location.assign(controller.href);
    }), {buttonLabel: 'Use heading', copy: true, locate});
}
