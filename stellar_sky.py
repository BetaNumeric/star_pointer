"""The desktop star catalog expressed as Earth-fixed sky directions for the viewer."""
import math

from astronomy import CONSTELLATIONS, PATTERNS, load_stars, local_sidereal_degrees, star_equatorial


def stellar_sky(moment):
    sidereal = local_sidereal_degrees(moment, 0)
    stars = []
    for star in load_stars():
        ra, dec = star_equatorial(star, moment)
        longitude, latitude = math.radians(ra-sidereal), math.radians(dec)
        stars.append(dict(hip=star.hip, name=star.name, constellation=CONSTELLATIONS[star.constellation],
                          magnitude=star.magnitude, direction=[math.cos(latitude)*math.cos(longitude),
                          math.cos(latitude)*math.sin(longitude), math.sin(latitude)]))
    return dict(epoch=moment.isoformat(), stars=stars,
                patterns=[dict(name=name, paths=paths) for name, paths in PATTERNS.items()],
                source='HYG Stellar Database 4.1 · bundled bright stars (magnitude ≤ 4.5)')
