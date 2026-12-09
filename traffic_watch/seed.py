"""Fill the database with a realistic backlog of traffic readings.

Used once so the Markov chain and the charts have history to work with.
The readings follow the same time-of-day shape used by the demo camera.
"""

from __future__ import annotations

import random
from datetime import timedelta, timezone

from . import config, store
from .demo_data import local_now, traffic_shape


def seed_traffic(days: int = 7, step_minutes: int = 15) -> int:
    rng = random.Random(41)
    now = local_now().replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(days=days)
    written = 0
    with store.cursor() as cur:
        t = start
        while t < now:
            for seg in config.SEGMENTS:
                pressure = traffic_shape(seg["id"], t.hour, t.minute)
                pressure *= rng.uniform(0.82, 1.16)
                count = int(seg["capacity"] * pressure * rng.uniform(0.5, 0.88))
                count = max(0, count)
                level = config.segment_level(count, seg["capacity"])
                occ = config.level_ratio(count, seg["capacity"])
                cur.execute(
                    """INSERT INTO readings (segment_id, ts, vehicles, occupancy, level, source)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (seg["id"], t.astimezone(timezone.utc).isoformat(), count, round(occ, 4), level, "history"),
                )
                written += 1
            t += timedelta(minutes=step_minutes)
    # Back-dated alerts so the alert list is not empty on first open.
    alerts = []
    for seg in config.SEGMENTS:
        for k in range(2):
            ts = (now - timedelta(hours=rng.randint(2, 60))).astimezone(timezone.utc).isoformat()
            alerts.append({
                "segment_id": seg["id"], "ts": ts,
                "kind": rng.choice(["now", "forecast"]), "level": "H",
                "message": f"Heavy traffic on {seg['name']}.",
            })
    store.add_alerts(alerts)
    return written


def ensure_demo_data() -> dict:
    """Only seeds when the database is empty."""
    stats = store.stats()
    result = {"traffic": 0, "accidents": 0}
    if stats["readings"] == 0:
        result["traffic"] = seed_traffic()
    if stats["accidents"] == 0:
        from .demo_data import seed_accidents
        result["accidents"] = seed_accidents()
    return result
