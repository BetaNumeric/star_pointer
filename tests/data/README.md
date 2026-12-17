# Satellite test fixtures

`satellite_sample.tle` contains the ISS and HST examples published in the
[python-sgp4 documentation](https://pypi.org/project/sgp4/). The orbital
elements are from December 2019 and are test data, **not current tracking data**.
`satellite_omm.json` is the same data exported with sgp4's `export_omm` routine.

`satellite_reference.json` records an independent Astropy 8.0.2 / ERFA
comparison using these element sets: SGP4 TEME -> ITRS -> subtraction of
the WGS84 observer's ITRS position -> topocentric ITRS -> geometric AltAz.
Astropy used its bundled Earth orientation data, sea-level observers, zero
pressure and no downloads. The reference metadata documents the procedure;
the application does not depend on Astropy.

Reference values cover two satellites, three instants and four locations,
including northern/southern, equatorial and near-polar observers. Tests compare
angular separation on the sphere (avoiding azimuth wrap/zenith issues) and
slant range. They do not measure the actual satellite ephemeris error.

## Deep-space observer tables

`probe_ephemerides.json` contains reduced real NASA/JPL Horizons API responses
for Voyager 1 (-31), Voyager 2 (-32), New Horizons (-98), James Webb (-170),
JUICE (-28), and Europa Clipper (-159), retrieved 13 November 2026. Rows cover
10:00–10:09 UTC that day, observed from Bremen (53.073635° N, 8.806422° E,
geodetic altitude zero). The original request covered two days at one-minute
steps, using `EPHEM_TYPE=OBSERVER`, `CENTER=coord@399`, `APPARENT=AIRLESS`,
`QUANTITIES=4,20`, CSV output and second-resolution time labels. Headers and
rows needed by the parser are retained; the rest of each response is omitted.

Azimuth/elevation are degrees. The source `delta` column is observer range in AU;
the program converts it using the exact AU of 149,597,870.7 km. These fixtures
are dated test data, not the application's live cache. Source and definitions:
[JPL Horizons API](https://ssd-api.jpl.nasa.gov/doc/horizons.html) and
[observer table quantities](https://ssd.jpl.nasa.gov/horizons/manual.html).
