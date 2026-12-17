# Bundled star data

`stars.csv` is a filtered, transformed subset of the **HYG Stellar Database
4.1**, by David Nash / Astronexus. Source:
https://github.com/astronexus/HYG-Database/tree/main/hyg
(current upstream: https://codeberg.org/astronexus/hyg).

The source and this derived data file are licensed under **Creative Commons
Attribution-ShareAlike 4.0 International**:
https://creativecommons.org/licenses/by-sa/4.0/
Legal text: https://creativecommons.org/licenses/by-sa/4.0/legalcode

Changes: select stars with Hipparcos identifiers and visual magnitude <= 4.5;
retain names, constellation abbreviations and magnitudes; normalize J2000
Cartesian positions and space velocities by the position-vector length;
round to 12 significant figures and sort by magnitude. There are 919 stars.
Rebuild with `python tools/build_star_catalog.py` (network required only for
that development command). The application reads the bundled file offline.

The schematic constellation connections in `astronomy.py` were drawn for this
application. They are recognition aids, not official constellation boundaries.
