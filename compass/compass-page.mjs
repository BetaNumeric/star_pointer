import {localController, mountCompass} from '../phone_controller/compass.mjs';

const controller = localController(new URLSearchParams(location.hash.slice(1)).get('controller'));
mountCompass(document.getElementById('compass'), controller && (heading => {
    controller.hash = `mount-heading=${heading}`;
    location.assign(controller.href);
}), {buttonLabel: 'Use heading in controller', copy: true});
