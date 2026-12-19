"""Update a running Star Pointer Pi service over SSH, with an idle-start check."""
import argparse
import base64
import inspect
from io import BytesIO
from pathlib import Path
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


ROOT = Path(__file__).resolve().parents[1]
UNIT = 'pi_setup/star-pointer.service'
RUNTIME_FILES = (
    'aircraft.py', 'aircraft_avoidance.py', 'aircraft_prediction.py', 'astronomy.py',
    'centering.py', 'controller.py', 'data/stars.csv', 'pi_aircraft.py', 'pi_controller.py',
    'pi_setup/enable-power-controls.sh',
    'pi_setup/README.md', 'pi_web.py', 'reentries.py', 'satellite_characteristics.py', 'satellite_positions.py', 'satellite_tracking.py',
    'satellites.py', 'simulator.py', 'sky_geometry.py', 'stellar_sky.py', UNIT,
    'data/satellite-characteristics.json', 'data/historical-orbits.json',
)


def install(bundle_bytes, expected_version):
    from datetime import datetime, timedelta
    import io
    import json
    import os
    from pathlib import Path
    import subprocess
    import tempfile
    import time
    import urllib.request
    from zipfile import ZipFile

    root = Path.home() / 'star_pointer'
    unit = 'star-pointer.service'
    installed_unit = Path.home() / '.config/systemd/user' / unit
    manager = ['systemctl', '--user']
    flag = 'STAR_POINTER_HOLD_STARTUP'
    headers = {'Authorization': 'Bearer ' + (root / '.pi-control-key').read_text().strip()}

    def request(path='/api/status', body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request('http://127.0.0.1:8000' + path, data=data,
                                     headers={**headers, 'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.headers.get('X-Controller-Version'), json.load(response)

    def idle(state):
        return state['mode'] in (None, 'OFF') and not any(
            state.get(key) for key in ('intent', 'following', 'centering', 'manual', 'jogging',
                                       'laser_test', 'laser_requested', 'laser_on'))

    def replace(path, data):
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(data)
                stream.close()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)

    with ZipFile(io.BytesIO(bundle_bytes)) as bundle:
        files = {}
        for name in bundle.namelist():
            path = Path(name)
            if path.is_absolute() or any(part.startswith('.') for part in path.parts):
                raise ValueError(f'Unexpected update path: {name}')
            data = bundle.read(name)
            if path.suffix == '.py':
                compile(data, name, 'exec')
            files[root / path] = data
    unit_source = root / 'pi_setup/star-pointer.service'
    if unit_source in files:
        files[installed_unit] = files[unit_source]

    previous_version, previous_status = request()
    if not idle(previous_status):
        raise SystemExit('Stop tracking and disable the mount before deploying.')
    old = {path: path.read_bytes() if path.exists() else None for path in files}
    backup = Path(tempfile.mkdtemp(prefix='.controller-backup-', dir=root))
    for path, data in old.items():
        if data is not None:
            copy = backup / ('installed.service' if path == installed_unit else path.relative_to(root))
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy.write_bytes(data)
    phone_clock = previous_status['clock'] if previous_status.get('clock_source') == 'Phone' else None
    stamp = time.monotonic()
    environment = subprocess.check_output([*manager, 'show-environment'], text=True)
    previous_flag = next((line for line in environment.splitlines() if line.startswith(flag + '=')), None)
    subprocess.run([*manager, 'set-environment', flag + '=1'], check=True)
    try:
        if not idle(request()[1]):
            raise SystemExit('The mount became active. Service left running.')
        subprocess.run([*manager, 'stop', unit], check=True)
        try:
            for path, data in files.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                replace(path, data)
            if installed_unit in files:
                subprocess.run([*manager, 'daemon-reload'], check=True)
            subprocess.run([*manager, 'start', unit], check=True)
            deadline = time.monotonic() + 55
            while time.monotonic() < deadline:
                try:
                    version, state = request()
                    if version == expected_version and idle(state) and (state['ready'] or not previous_status['ready']):
                        break
                except (OSError, ValueError):
                    pass
                time.sleep(1)
            else:
                raise RuntimeError('The updated controller did not report the expected version and idle state.')
            if phone_clock and not state['clock']:
                utc = datetime.fromisoformat(phone_clock) + timedelta(seconds=time.monotonic() - stamp)
                request('/api/command', {'action': 'use-phone-time', 'data': {'utc': utc.isoformat()}})
        except BaseException:
            subprocess.run([*manager, 'stop', unit], check=True)
            for path, data in old.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    replace(path, data)
            if installed_unit in files:
                subprocess.run([*manager, 'daemon-reload'], check=True)
            subprocess.run([*manager, 'start', unit], check=True)
            print(f'Restored previous files ({previous_version or "unversioned"}). Backup: {backup}', flush=True)
            raise
    finally:
        restore = ['set-environment', previous_flag] if previous_flag else ['unset-environment', flag]
        subprocess.run([*manager, *restore], check=True)
    print(f'Pi controller v{expected_version} verified idle. Backup: {backup}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('host', help='SSH destination, for example timpi@pizero.local.')
    parser.add_argument('--identity', type=Path)
    parser.add_argument('--ssh', default='ssh')
    parser.add_argument('--host-key-alias')
    parser.add_argument('--file', action='append', help='Limit the update to named project files. Repeat as needed.')
    args = parser.parse_args()
    sys.path.insert(0, str(ROOT))
    from pi_web import ASSETS, CONTROLLER_VERSION

    allowed = {*RUNTIME_FILES, *(path for path, _ in ASSETS.values())}
    paths = {Path(path).as_posix() for path in args.file} if args.file else allowed
    if paths - allowed:
        parser.error('Files must belong to the Pi controller.')
    archive = BytesIO()
    with ZipFile(archive, 'w', ZIP_DEFLATED) as bundle:
        for name in sorted(paths):
            bundle.write(ROOT / name, name)
    payload = base64.b64encode(archive.getvalue())
    source = f'import base64\n{inspect.getsource(install)}\n'.encode()
    source += b'install(base64.b64decode(' + repr(payload).encode() + b'), ' + repr(CONTROLLER_VERSION).encode() + b')\n'
    ssh = [args.ssh, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6', '-o', 'StrictHostKeyChecking=yes']
    if args.identity:
        ssh.extend(('-i', str(args.identity), '-o', 'IdentitiesOnly=yes'))
    if args.host_key_alias:
        ssh.extend(('-o', f'HostKeyAlias={args.host_key_alias}'))
    return subprocess.run([*ssh, '--', args.host, 'python3 -'], input=source).returncode


if __name__ == '__main__':
    raise SystemExit(main())
