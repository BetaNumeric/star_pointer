"""Rebuild the bundled, offline bright-star subset of HYG 4.1 (CC BY-SA 4.0)."""
import csv
import io
from pathlib import Path
from urllib.request import urlopen

SOURCE = "https://raw.githubusercontent.com/astronexus/HYG-Database/main/hyg/CURRENT/hygdata_v41.csv"
DESTINATION = Path(__file__).resolve().parents[1] / "data" / "stars.csv"


def main():
    stars = []
    with urlopen(SOURCE, timeout=60) as response:
        for row in csv.DictReader(io.TextIOWrapper(response, encoding="utf-8")):
            if not row["hip"] or float(row["mag"]) > 4.5:
                continue
            distance = sum(float(row[key])**2 for key in ("x", "y", "z"))**.5
            if not distance:
                continue
            stars.append([row["hip"], row["proper"] or row["bf"].strip() or "HIP " + row["hip"],
                          row["con"], row["mag"],
                          *(format(float(row[key])/distance, ".12g")
                            for key in ("x", "y", "z", "vx", "vy", "vz"))])
    stars.sort(key=lambda row: (float(row[3]), int(row[0])))
    DESTINATION.parent.mkdir(exist_ok=True)
    with DESTINATION.open("w", newline="", encoding="utf-8") as output:
        writer = csv.writer(output)
        writer.writerow(("hip", "name", "con", "mag", "x", "y", "z", "vx", "vy", "vz"))
        writer.writerows(stars)
    print(f"Wrote {len(stars)} stars to {DESTINATION}")


if __name__ == "__main__":
    main()
