"""Ties readings, the Markov chain and the alerts together."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from . import config, hotspots, markov, store


def segment_report(segment_id: str) -> dict[str, Any]:
    """Everything the dashboard shows for one road."""
    seg = config.SEGMENTS_BY_ID.get(segment_id)
    if not seg:
        return {}
    rows = store.readings(segment_id, config.HISTORY_LIMIT)
    states = markov.observed_states(rows)
    prob = markov.matrix(states)
    latest = rows[-1] if rows else None
    current = states[-1] if states else "L"
    prediction = markov.predict(prob["matrix"], current)
    return {
        "segment": seg,
        "latest": latest,
        "history": rows[-60:],
        "chain": prob,
        "prediction": prediction,
        "readings": len(rows),
        "accuracy": markov.accuracy(states),
    }


def overview(accident_list: list[dict] | None = None) -> dict[str, Any]:
    """One payload for the map and the summary cards."""
    latest = store.latest_readings()
    accidents = accident_list if accident_list is not None else store.accident_rows()
    spots = hotspots.hotspot_cells(accidents)
    roads = []
    counts = {"L": 0, "M": 0, "H": 0}
    total_vehicles = 0
    for seg in config.SEGMENTS:
        sid = seg["id"]
        rows = store.readings(sid, config.HISTORY_LIMIT)
        states = markov.observed_states(rows)
        level = states[-1] if states else None
        if level:
            counts[level] += 1
        prob = markov.matrix(states)
        pred = markov.predict(prob["matrix"], level or "L")
        last = latest.get(sid)
        mid = seg["coords"][len(seg["coords"]) // 2]
        camera_point = seg.get("camera_point") or mid
        near = hotspots.accidents_near(accidents, mid[0], mid[1])
        if last:
            total_vehicles += last["vehicles"]
        roads.append({
            "id": sid,
            "name": seg["name"],
            "area": seg["area"],
            "camera": seg["camera"],
            "capacity": seg["capacity"],
            "coords": seg["coords"],
            "camera_point": camera_point,
            "level": level,
            "vehicles": last["vehicles"] if last else None,
            "occupancy": round(100 * config.level_ratio(
                last["vehicles"] if last else 0, seg["capacity"]), 1),
            "updated": last["ts"] if last else None,
            "prediction": pred,
            "nearby_accidents": near,
            "hot": pred["heavy_risk"] >= config.PREDICTION_WARN_PROBABILITY,
        })
    return {
        "roads": roads,
        "counts": counts,
        "hotspots": spots,
        "total_accidents": len(accidents),
        "total_vehicles": total_vehicles,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "warn_threshold": config.PREDICTION_WARN_PROBABILITY,
    }


def after_reading(segment_id: str) -> list[dict[str, Any]]:
    """Run right after a new reading is saved, and raise alerts if needed."""
    rows = store.readings(segment_id, config.HISTORY_LIMIT)
    states = markov.observed_states(rows)
    if not states:
        return []
    prob = markov.matrix(states)
    pred = markov.predict(prob["matrix"], states[-1])
    seg = config.SEGMENTS_BY_ID[segment_id]
    ts = store.now_iso()
    new_alerts: list[dict[str, Any]] = []

    if states[-1] == "H":
        new_alerts.append({
            "segment_id": segment_id, "ts": ts, "kind": "now", "level": "H",
            "message": f"Heavy traffic on {seg['name']} right now.",
        })
    if pred["heavy_risk"] >= config.PREDICTION_WARN_PROBABILITY:
        pct = round(pred["heavy_risk"] * 100)
        new_alerts.append({
            "segment_id": segment_id, "ts": ts, "kind": "forecast", "level": "H",
            "message": f"{pct}% chance of heavy traffic next on {seg['name']}.",
        })
    if new_alerts:
        store.add_alerts(new_alerts)
    return new_alerts


def accidents_payload(accident_list: list[dict]) -> dict[str, Any]:
    return hotspots.summaries(accident_list)
