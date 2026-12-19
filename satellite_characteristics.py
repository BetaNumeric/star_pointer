"""Published mission and end-of-operations records, keyed by NORAD number."""
import json
from pathlib import Path


DATA = Path(__file__).with_name('data')
MISSIONS = ('all', 'navigation', 'weather', 'communications', 'observation', 'surveillance', 'unknown',
            'observation-surveillance-unknown')
OPERATIONAL_FILTERS = ('all', 'ended', 'decommissioned', 'zombie')

# Confirmed by the operator. End of operations alone does not establish decommissioning.
# https://www.nesdis.noaa.gov/news/legacy-orbit-noaa-decommissions-the-poes-satellite-constellation
DECOMMISSIONED = frozenset((25338, 28654, 33591))

# AMSAT confirms AO-7 returned to service after 21 years.
# https://www.amsat.org/november-14-is-ao-7s-40th-anniversary-w7o-special-events-station/
REVIVED = frozenset((7530,))


class SatelliteCharacteristics:
    def __init__(self, path=DATA / 'satellite-characteristics.json'):
        self.updated = None
        self.records = {}
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            self.records = {int(norad): entry for norad, entry in data['satellites'].items()}
            self.updated = data['updated']
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            pass

    def matches(self, norad, mission, operational):
        characteristics = self.records.get(norad, {})
        missions = characteristics.get('missions', ())
        unknown = self.updated and not characteristics.get('known_purpose')
        if mission == 'unknown':
            if not unknown:
                return False
        elif mission == 'observation-surveillance-unknown':
            if not (unknown or 'observation' in missions or 'surveillance' in missions):
                return False
        elif mission != 'all' and mission not in missions:
            return False
        if operational == 'decommissioned':
            return norad in DECOMMISSIONED
        if operational == 'zombie':
            return norad in REVIVED or characteristics.get('zombie', False)
        if operational == 'ended':
            return norad in DECOMMISSIONED or (norad not in REVIVED and characteristics.get('ended', False))
        return True
