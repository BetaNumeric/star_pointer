"""Assemble the static visualizer and compass for GitHub Pages."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, nargs='?', default=ROOT / '.review/pages')
    output = parser.parse_args().output.resolve()
    viewer = ROOT / 'visualizer'
    modules = [path.relative_to(ROOT) for pattern in ('*.js', '*.mjs') for path in viewer.glob(pattern)]
    files = set(modules) | {Path(name) for name in (
        'visualizer/style.css', 'visualizer/icon.svg',
        'visualizer/README.md', 'data/README.md', 'visualizer/data/sample-orbits.json',
        'visualizer/data/replay-catalogs.json', 'visualizer/data/replays/active.json',
        'visualizer/data/replays/visual.json', 'visualizer/data/replays/stations.json',
        'visualizer/data/replays/weather.json', 'visualizer/data/replays/gnss.json',
        'visualizer/data/land.geojson', 'visualizer/vendor/three.module.min.js',
        'visualizer/vendor/three.core.min.js', 'visualizer/vendor/THREE-LICENSE.txt',
        'phone_controller/orbits.mjs', 'phone_controller/vendor/satellite.min.js',
        'phone_controller/vendor/SATELLITE-LICENSE.md',
        'phone_controller/compass.css', 'phone_controller/compass.mjs',
        'compass/index.html', 'compass/compass-page.mjs',
        'compass/vendor/magvar.mjs', 'compass/vendor/utils.mjs',
        'compass/vendor/WMMCOF2025.mjs', 'compass/vendor/LICENSE',
    )}
    stars = Path('visualizer/data/demo-stars.json')
    generated = {Path('index.html'), Path('visualizer/index.html'), stars}
    existing = {path.relative_to(output) for path in output.rglob('*') if path.is_file() or path.is_symlink()}
    if existing - files - generated or any((output / path).is_symlink() for path in existing):
        parser.error('Choose an output directory that contains only the Pages build.')
    for path in sorted(files):
        destination = output / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, destination)
    html = (viewer / 'index.html').read_text(encoding='utf-8').replace('<html lang="en">', '<html lang="en" data-demo>', 1)
    (output / 'visualizer/index.html').write_text(html, encoding='utf-8')
    (output / 'index.html').write_text(html.replace('<head>', '<head>\n  <base href="./visualizer/">', 1),
                                     encoding='utf-8')
    sys.path.insert(0, str(ROOT))
    from stellar_sky import stellar_sky

    sample = json.loads((viewer / 'data/sample-orbits.json').read_text(encoding='utf-8'))
    snapshot = stellar_sky(datetime.fromisoformat(sample['downloaded']))
    (output / stars).write_text(json.dumps(snapshot, separators=(',', ':')), encoding='utf-8')
    print(f'Built GitHub Pages site in {output}')


if __name__ == '__main__':
    main()
