"""Sample accident records, for the demo only.

These are made-up records spread along the real roads in config.py so the
hotspot page has something to show before you import your own accident data.
The dashboard marks them clearly as sample data and they can be removed with
one button.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from . import store

# Weighted spots: (area, lat, lon, road, weight, peak hour).
SPOTS = [
    ("Guindy", 13.0102, 80.2205, "GST Road", 22, 9),
    ("Chromepet", 12.9510, 80.1830, "GST Road", 18, 18),
    ("Koyambedu", 13.0700, 80.1945, "Jawaharlal Nehru Salai", 16, 19),
    ("Teynampet", 13.0360, 80.2455, "Anna Salai (Mount Road)", 15, 10),
    ("Perungudi", 12.9670, 80.2430, "Rajiv Gandhi Salai (OMR)", 13, 20),
    ("Velachery", 13.0110, 80.2130, "Velachery Main Road", 12, 18),
    ("Kilpauk", 13.0768, 80.2450, "Poonamallee High Road", 11, 9),
    ("Adyar", 13.0095, 80.2255, "Sardar Patel Road", 10, 17),
    ("Aminjikarai", 13.0660, 80.2230, "Nelson Manickam Road", 9, 19),
    ("Tambaram", 12.9200, 80.1600, "GST Road", 8, 8),
    ("Marina", 13.0470, 80.2810, "Kamarajar Salai", 7, 21),
    ("Ramapuram", 13.0260, 80.2050, "Mount Poonamallee Road", 6, 10),
    ("Porur", 13.0355, 80.1855, "Mount Poonamallee Road", 6, 18),
    ("Anna Nagar", 13.0812, 80.2755, "Poonamallee High Road", 5, 19),
    ("Ashok Nagar", 13.0320, 80.2010, "Jawaharlal Nehru Salai", 5, 9),
]

WEATHER = [("Clear", 0.58), ("Rain", 0.24), ("Overcast", 0.12), ("Fog", 0.06)]

# Roads differ: a main arterial carries more traffic than a beach road.
ROAD_FACTOR = {
    "anna-salai": 1.08,
    "poonamallee-high-road": 1.0,
    "gst-road": 1.02,
    "omr": 1.12,
    "inner-ring-road": 0.95,
    "sardar-patel-road": 0.86,
    "nelson-manickam-road": 0.92,
    "velachery-main-road": 0.88,
    "marina-salai": 0.78,
    "mount-poonamallee-road": 0.9,
}


def _pick_weighted(rng: random.Random, pairs):
    total = sum(w for _, w in pairs)
    r = rng.random() * total
    upto = 0.0
    for name, weight in pairs:
        upto += weight
        if r <= upto:
            return name
    return pairs[-1][0]


def seed_accidents(months: int = 12, total: int = 260, source: str = "sample") -> int:
    """Write a fresh batch of sample accidents and return how many."""
    store.clear_accidents(source)
    rng = random.Random(2026)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    weights = [(s, s[4]) for s in SPOTS]

    for _ in range(total):
        area, lat, lon, road, _, peak = _pick_weighted(rng, weights)
        # Spread records over the last `months` months, a bit denser recently.
        days_ago = int(abs(rng.gauss(months * 30 / 2, months * 30 / 4)))
        days_ago = min(days_ago, months * 30 - 1)
        ts = now - timedelta(days=days_ago)

        # Rush hours have more crashes; pick an hour close to a peak hour.
        if rng.random() < 0.62:
            hour = min(23, max(0, int(rng.gauss(peak, 1.6))))
        else:
            hour = rng.randrange(24)
        ts = ts.replace(hour=hour, minute=rng.randrange(60), second=0)

        severity = _pick_weighted(
            rng, [("Minor", 0.58), ("Serious", 0.30), ("Fatal", 0.12)]
        )
        store.add_accident({
            "ts": ts.isoformat(),
            "lat": round(lat + rng.uniform(-0.0028, 0.0028), 5),
            "lon": round(lon + rng.uniform(-0.0028, 0.0028), 5),
            "severity": severity,
            "road": road,
            "area": area,
            "vehicles": rng.choice([2, 2, 2, 3, 3, 4]),
            "weather": _pick_weighted(rng, WEATHER),
            "source": source,
        })
    return total


def local_now() -> datetime:
    """Current time in Chennai, so rush hours land in the right place."""
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def traffic_shape(segment_id: str, hour: int, minute: int) -> float:
    """0..1 traffic pressure for a road at a given time of day.

    Written as a few rush-hour bumps so a demo looks alive without inventing
    anything complicated: office hours, evening return and a small lunch rise.
    """
    import math

    # morning office run, lunch rise, evening return, and a softer late-evening hum
    peaks = [(9.5, 1.0), (13.5, 0.35), (18.0, 1.0), (20.2, 0.18)]
    value = 0.12
    clock = hour + minute / 60
    for centre, height in peaks:
        value += height * math.exp(-((clock - centre) ** 2) / (2 * 1.1 ** 2))
    # Roads in the IT corridor get busier in the evening, the beach road on weekends.
    if segment_id == "omr" and 17 <= hour <= 21:
        value += 0.18
    if segment_id == "marina-salai" and hour >= 17:
        value += 0.10
    if segment_id in ("anna-salai", "poonamallee-high-road") and 7 <= hour <= 21:
        value += 0.07
    value *= ROAD_FACTOR.get(segment_id, 1.0)
    return max(0.05, min(value, 1.1))
