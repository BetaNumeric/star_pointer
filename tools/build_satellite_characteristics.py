"""Build the Pi mission lookup from a downloaded GCAT psatcat.tsv (CC BY 4.0)."""
import argparse
from calendar import monthrange
import csv
from datetime import date, datetime
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PURPOSES = {
    'navigation': {'NAV'},
    'weather': {'MET', 'MET-RO'},
    'communications': {'COM'},
    'observation': {'IMG', 'IMG-R', 'EOSCI'},
}


def ended_before(value, updated):
    if '?' in value or not value[:4].isdigit():
        return False
    fields = value.split()
    try:
        year = int(fields[0])
        month = datetime.strptime(fields[1], '%b').month if len(fields) > 1 else 12
        day = int(fields[2]) if len(fields) > 2 and fields[2].isdigit() else monthrange(year, month)[1]
        return date(year, month, day) <= updated.date()
    except ValueError:
        return False


def build(sources):
    satellites = {}
    updates = []
    for path in sources:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            header = next(stream).lstrip('#')
            update = datetime.strptime(next(stream).strip().removeprefix('# Updated '), '%Y %b %d %H%M:%S')
            updates.append(update)
            rows = csv.DictReader((line for line in stream if not line.startswith('#')),
                                  fieldnames=header.strip().split('\t'), delimiter='\t')
            for row in rows:
                jcat = row['JCAT'].strip()
                if not jcat.startswith('S') or not jcat[1:].isdigit():
                    continue
                codes = {code.strip().rstrip('*') for code in row['Category'].split('/')}
                confirmed = {code for code in codes if '?' not in code and code not in ('', '-')}
                missions = [mission for mission, values in PURPOSES.items() if confirmed & values]
                defence_imaging = 'D' in row['Class'].strip('? ') and bool(confirmed & {'IMG', 'IMG-R'})
                if confirmed & {'EW', 'SIG'} or (defence_imaging and '?' not in row['Class']):
                    missions.append('surveillance')
                flag, end = row['TF'].strip(), row['TOp'].strip()
                entry = dict(known_purpose=bool(confirmed), missions=missions)
                if flag == 'Z':
                    entry['zombie'] = True
                if flag in ('-', 'Z') and ended_before(end, update):
                    entry['ended'] = True
                satellites[int(jcat[1:])] = entry
    return {'source': 'Jonathan McDowell, GCAT, CC BY 4.0', 'updated': max(updates).date().isoformat(),
            'satellites': satellites}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sources', type=Path, nargs='+')
    args = parser.parse_args()
    data = build(args.sources)
    target = ROOT / 'data/satellite-characteristics.json'
    with target.open('w', encoding='utf-8', newline='\n') as stream:
        stream.write(json.dumps({key: value for key, value in data.items() if key != 'satellites'})[:-1]
                     + ',\n"satellites":{\n')
        stream.write(',\n'.join(f'"{norad}":' + json.dumps(entry, separators=(',', ':'))
                                for norad, entry in sorted(data['satellites'].items())))
        stream.write('\n}}\n')
    print(f'Wrote characteristics for {len(data["satellites"])} payloads.')


if __name__ == '__main__':
    main()
