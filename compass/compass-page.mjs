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

const controller = localController(new URLSearchParams(location.hash.slice(1)).get('controller'));
mountCompass(document.getElementById('compass'), controller && (heading => {
    controller.hash = `mount-heading=${heading}`;
    location.assign(controller.href);
}), {buttonLabel: 'Use heading', copy: true, locate});
