"""Offline, approximate bright-star positions for the servo prototype.

HYG J2000 space motion, IAU 1976 precession, mean sidereal time, geometric
altitude/azimuth. UTC approximates UT1/TT; no refraction, nutation or aberration.
This deliberately avoids network ephemerides and extra runtime dependencies.
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
import math
import time
from pathlib import Path

UTC = timezone.utc
J2000 = datetime(2000, 1, 1, 12, tzinfo=UTC)

# IAU names/abbreviations (https://www.iau.org/IAU/Astronomy-FAQs/Constellations.aspx).
CONSTELLATIONS = dict(line.split(":", 1) for line in """And:Andromeda
Ant:Antlia
Aps:Apus
Aqr:Aquarius
Aql:Aquila
Ara:Ara
Ari:Aries
Aur:Auriga
Boo:Boötes
Cae:Caelum
Cam:Camelopardalis
Cnc:Cancer
CVn:Canes Venatici
CMa:Canis Major
CMi:Canis Minor
Cap:Capricornus
Car:Carina
Cas:Cassiopeia
Cen:Centaurus
Cep:Cepheus
Cet:Cetus
Cha:Chamaeleon
Cir:Circinus
Col:Columba
Com:Coma Berenices
CrA:Corona Australis
CrB:Corona Borealis
Crv:Corvus
Crt:Crater
Cru:Crux
Cyg:Cygnus
Del:Delphinus
Dor:Dorado
Dra:Draco
Equ:Equuleus
Eri:Eridanus
For:Fornax
Gem:Gemini
Gru:Grus
Her:Hercules
Hor:Horologium
Hya:Hydra
Hyi:Hydrus
Ind:Indus
Lac:Lacerta
Leo:Leo
LMi:Leo Minor
Lep:Lepus
Lib:Libra
Lup:Lupus
Lyn:Lynx
Lyr:Lyra
Men:Mensa
Mic:Microscopium
Mon:Monoceros
Mus:Musca
Nor:Norma
Oct:Octans
Oph:Ophiuchus
Ori:Orion
Pav:Pavo
Peg:Pegasus
Per:Perseus
Phe:Phoenix
Pic:Pictor
Psc:Pisces
PsA:Piscis Austrinus
Pup:Puppis
Pyx:Pyxis
Ret:Reticulum
Sge:Sagitta
Sgr:Sagittarius
Sco:Scorpius
Scl:Sculptor
Sct:Scutum
Ser:Serpens
Sex:Sextans
Tau:Taurus
Tel:Telescopium
Tri:Triangulum
TrA:Triangulum Australe
Tuc:Tucana
UMa:Ursa Major
UMi:Ursa Minor
Vel:Vela
Vir:Virgo
Vol:Volans
Vul:Vulpecula""".splitlines())

# Recognition aids drawn for this app; these are not official IAU boundaries.
PATTERNS = {
    "Orion": ((27989, 25336, 25930, 24436, 27366, 26727, 27989),
              (25930, 26311, 26727), (25336, 26207, 27989)),
    "Ursa Major / Big Dipper": ((54061, 53910, 58001, 59774, 54061),
                                (59774, 62956, 65378, 67301)),
    "Cassiopeia": ((8886, 6686, 4427, 3179, 746),),
    "Cygnus": ((102098, 100453, 98110), (102488, 100453, 95947)),
    "Lyra": ((91262, 91971, 92420, 93194, 92791, 91971),),
    "Leo": ((49669, 50583, 50335, 48455, 47908),
            (49669, 54872, 57632, 54879, 50583)),
    "Scorpius": ((78820, 78401, 78265, 80763, 81266, 82396, 82514,
                  82729, 84143, 86228, 87073, 86670, 85927, 85696),),
    "Crux / Southern Cross": ((61084, 60718), (62434, 59747)),
    "Gemini": ((36850, 35550, 34088, 31681),
               (37826, 35350, 32246), (35550, 35350)),
    "Taurus": ((21421, 20889, 20205, 20455, 20648, 20889),
               (20889, 25428), (21421, 26451)),
    "Canis Major": ((32349, 30324), (32349, 34444, 33579, 30122, 32349),
                   (33579, 35904, 34444)),
    "Aquila": ((97278, 97649, 98036), (97649, 95501, 93747),
               (95501, 93805)),
}


@dataclass(frozen=True)
class Star:
    hip: int
    name: str
    constellation: str
    magnitude: float
    vector: tuple
    velocity: tuple


@lru_cache(maxsize=1)
def load_stars():
    path = Path(__file__).with_name("data") / "stars.csv"
    with path.open(encoding="utf-8", newline="") as source:
        return tuple(Star(int(row["hip"]), row["name"], row["con"], float(row["mag"]),
                          tuple(float(row[k]) for k in ("x", "y", "z")),
                          tuple(float(row[k]) for k in ("vx", "vy", "vz")))
                     for row in csv.DictReader(source))


def observer_coordinates(latitude, longitude):
    try:
        lat, lon = float(latitude), float(longitude)
    except (TypeError, ValueError) as exc:
        raise ValueError("Enter your latitude and longitude to show the stars.") from exc
    if not math.isfinite(lat) or not -90 <= lat <= 90:
        raise ValueError("Latitude must be between −90° and +90° (north positive).")
    if not math.isfinite(lon) or not -180 <= lon <= 180:
        raise ValueError("Longitude must be between −180° and +180° (east positive).")
    return lat, lon


def parse_utc(text):
    try:
        moment = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Use UTC time YYYY-MM-DD HH:MM:SS.") from exc
    moment = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    if not 1900 <= moment.year <= 2100:
        raise ValueError("Choose a date between 1900 and 2100.")
    return moment


def days_since_j2000(moment):
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("An explicit time zone is required.")
    return (moment.astimezone(UTC) - J2000).total_seconds() / 86400


def local_sidereal_degrees(moment, longitude):
    days = days_since_j2000(moment)
    t = days / 36525
    return (280.46061837 + 360.98564736629*days + .000387933*t*t
            - t*t*t/38710000 + longitude) % 360


def equatorial_to_horizontal(ra, dec, latitude, sidereal):
    """Degrees; ra/dec must refer to the equator/equinox of the date."""
    hour_angle = math.radians((sidereal - ra) % 360)
    dec, lat = math.radians(dec), math.radians(latitude)
    east = -math.cos(dec) * math.sin(hour_angle)
    north = math.sin(dec)*math.cos(lat) - math.cos(dec)*math.cos(hour_angle)*math.sin(lat)
    up = math.sin(dec)*math.sin(lat) + math.cos(dec)*math.cos(hour_angle)*math.cos(lat)
    return (math.degrees(math.atan2(east, north)) % 360,
            math.degrees(math.atan2(up, math.hypot(east, north))))


@lru_cache(maxsize=1)
def _precession(moment):
    days = days_since_j2000(moment)
    years, t = days/365.25, days/36525
    # J2000 -> mean equator/equinox of date (IAU 1976, arcseconds).
    scale = math.pi / (180*3600)
    zeta = (2306.2181*t + .30188*t*t + .017998*t*t*t)*scale
    zee = (2306.2181*t + 1.09468*t*t + .018203*t*t*t)*scale
    theta = (2004.3109*t - .42665*t*t - .041833*t*t*t)*scale
    return years, zeta, zee, math.sin(theta), math.cos(theta)


def star_equatorial(star, moment):
    years, zeta, zee, sin_theta, cos_theta = _precession(moment)
    x, y, z = (p + years*v for p, v in zip(star.vector, star.velocity))
    ra, dec = math.atan2(y, x), math.atan2(z, math.hypot(x, y))
    a = math.cos(dec)*math.sin(ra + zeta)
    b = cos_theta*math.cos(dec)*math.cos(ra + zeta) - sin_theta*math.sin(dec)
    c = sin_theta*math.cos(dec)*math.cos(ra + zeta) + cos_theta*math.sin(dec)
    return ((math.degrees(math.atan2(a, b) + zee)) % 360,
            math.degrees(math.atan2(c, math.hypot(a, b))))


def star_direction(star, latitude, longitude, moment):
    lat, lon = observer_coordinates(latitude, longitude)
    return equatorial_to_horizontal(*star_equatorial(star, moment), lat,
                                    local_sidereal_degrees(moment, lon))


def sky_positions(latitude, longitude, moment, *, foreground_busy=None):
    lat, lon = observer_coordinates(latitude, longitude)
    sidereal = local_sidereal_degrees(moment, lon)
    positions = []
    for index, star in enumerate(load_stars()):
        if foreground_busy is not None and index % 32 == 0:
            while foreground_busy.is_set():
                time.sleep(.002)
        positions.append((star, *equatorial_to_horizontal(*star_equatorial(star, moment), lat, sidereal)))
    return tuple(positions)
