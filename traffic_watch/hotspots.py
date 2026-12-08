"""Accident statistics and hotspot detection.

Hotspots are found with a grid count plus a simple neighbour check: a cell is a
hotspot when it holds more accidents than the average cell and at least one of
its neighbours also has accidents. Every number returned here is plain
counting, so each figure on the dashboard can be traced back to the records.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from statistics import mean
from typing import Any, Iterable

# ~450 m grid cells around Chennai.
CELL = 0.004

SEVERITY_ORDER = {"Fatal": 3, "Serious": 2, "Minor": 1}
SEVERITY_COLOUR_KEY = {"Fatal": "fatal", "Serious": "serious", "Minor": "minor"}


def _cell(lat: float, lon: float) -> tuple[int, int]:
    return (round(lat / CELL), round(lon / CELL))


def _parse_hour(ts: str) -> int:
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).hour
    except ValueError:
        return 0


def severity_weight(rows: Iterable[dict]) -> float:
    return sum(SEVERITY_ORDER.get(r["severity"], 1) for r in rows)


def hotspot_cells(accidents: list[dict], min_count: int = 4) -> list[dict[str, Any]]:
    """Group accidents into grid cells and keep the busy ones."""
    groups: dict[tuple[int, int], list[dict]] = defaultdict(list)
    for a in accidents:
        groups[_cell(a["lat"], a["lon"])].append(a)

    if not groups:
        return []

    counts = [len(v) for v in groups.values()]
    average = mean(counts)
    busiest = max(counts)

    hotspots = []
    for (gy, gx), rows in groups.items():
        neighbours = sum(
            len(groups.get((gy + dy, gx + dx), []))
            for dy in (-1, 0, 1) for dx in (-1, 0, 1)
            if not (dy == 0 and dx == 0)
        )
        severe = sum(1 for r in rows if r["severity"] in ("Fatal", "Serious"))
        is_hot = len(rows) >= min_count and (len(rows) >= average or neighbours >= len(rows))
        if not is_hot:
            continue
        score = round(
            len(rows) * 1.0
            + severe * 0.4
            + neighbours * 0.25,
            2,
        )
        hotspots.append({
            "lat": round(gy * CELL, 5),
            "lon": round(gx * CELL, 5),
            "count": len(rows),
            "severe": severe,
            "neighbours": neighbours,
            "score": score,
            "intensity": round(len(rows) / max(busiest, 1), 2),
            "roads": Counter(r.get("road", "") for r in rows).most_common(2),
            "areas": Counter(r.get("area", "") for r in rows).most_common(1),
            "fatal": sum(1 for r in rows if r["severity"] == "Fatal"),
            "serious": sum(1 for r in rows if r["severity"] == "Serious"),
            "minor": sum(1 for r in rows if r["severity"] == "Minor"),
        })

    hotspots.sort(key=lambda h: (h["count"], h["severe"]), reverse=True)
    return hotspots


def summaries(accidents: list[dict]) -> dict[str, Any]:
    total = len(accidents)
    if not total:
        return {
            "total": 0, "by_severity": {}, "by_hour": [], "by_month": [],
            "by_road": [], "by_weather": [], "hotspots": [], "worst_cell": None,
            "top_road_share": 0,
        }

    severity = Counter(a["severity"] for a in accidents)
    hour = Counter(_parse_hour(a["ts"]) for a in accidents)
    month = Counter(a["ts"][:7] for a in accidents)
    road = Counter(a.get("road") or a.get("area") or "Unknown" for a in accidents)
    weather = Counter(a.get("weather") or "Clear" for a in accidents)

    top_road, top_count = road.most_common(1)[0]
    hotspots = hotspot_cells(accidents)
    cell_counts = Counter(_cell(a["lat"], a["lon"]) for a in accidents)
    worst_cell, worst_count = cell_counts.most_common(1)[0]

    return {
        "total": total,
        "by_severity": {s: severity.get(s, 0) for s in ("Fatal", "Serious", "Minor")},
        "by_hour": [{"hour": h, "count": hour.get(h, 0)} for h in range(24)],
        "by_month": [{"month": m, "count": c} for m, c in sorted(month.items())],
        "by_road": [{"road": r, "count": c} for r, c in road.most_common(8)],
        "by_weather": [{"weather": w, "count": c} for w, c in weather.most_common()],
        "hotspots": hotspots[:8],
        "worst_cell": {
            "accidents": worst_count,
            "share": round(100 * worst_count / total, 1),
        },
        "top_road_share": round(100 * top_count / total, 1),
        "top_road": top_road,
        "average_per_hotspot": round(
            sum(h["count"] for h in hotspots) / len(hotspots), 1
        ) if hotspots else 0,
    }


def accidents_near(accidents: list[dict], lat: float, lon: float,
                   radius_km: float = 1.0) -> int:
    """Quick count of accidents within a radius, using a flat-earth shortcut."""
    import math

    hits = 0
    for a in accidents:
        dy = (a["lat"] - lat) * 111.0
        dx = (a["lon"] - lon) * 111.0 * math.cos(math.radians(lat))
        if (dy * dy + dx * dx) ** 0.5 <= radius_km:
            hits += 1
    return hits
