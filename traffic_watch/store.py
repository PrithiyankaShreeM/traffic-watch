"""SQLite storage for readings, accidents and alerts."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from . import config

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


SCHEMA = """
CREATE TABLE IF NOT EXISTS segments (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    area        TEXT NOT NULL,
    camera      TEXT NOT NULL,
    capacity    INTEGER NOT NULL,
    coords      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS readings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id  TEXT NOT NULL,
    ts          TEXT NOT NULL,
    vehicles    INTEGER NOT NULL,
    occupancy   REAL NOT NULL,
    level       TEXT NOT NULL,
    source      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS readings_segment_ts ON readings(segment_id, ts);

CREATE TABLE IF NOT EXISTS accidents (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    lat          REAL NOT NULL,
    lon          REAL NOT NULL,
    severity     TEXT NOT NULL,
    road         TEXT NOT NULL,
    area         TEXT NOT NULL,
    vehicles     INTEGER NOT NULL DEFAULT 2,
    weather      TEXT NOT NULL DEFAULT 'Clear',
    source       TEXT NOT NULL DEFAULT 'sample'
);
CREATE INDEX IF NOT EXISTS accidents_ts ON accidents(ts);

CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id  TEXT NOT NULL,
    ts          TEXT NOT NULL,
    kind        TEXT NOT NULL,
    level       TEXT NOT NULL,
    message     TEXT NOT NULL
);

"""


def connect() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            config.DATA_DIR.mkdir(parents=True, exist_ok=True)
            _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.executescript(SCHEMA)
            _conn.commit()
            _sync_segments(_conn)
        return _conn


@contextmanager
def cursor():
    conn = connect()
    with _lock:
        cur = conn.cursor()
        try:
            yield cur
            conn.commit()
        finally:
            cur.close()


def _sync_segments(conn: sqlite3.Connection) -> None:
    for seg in config.SEGMENTS:
        conn.execute(
            """INSERT INTO segments (id, name, area, camera, capacity, coords)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 name=excluded.name, area=excluded.area, camera=excluded.camera,
                 capacity=excluded.capacity, coords=excluded.coords""",
            (
                seg["id"], seg["name"], seg["area"], seg["camera"],
                seg["capacity"], json.dumps(seg["coords"]),
            ),
        )
    conn.commit()


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


# --- segments -------------------------------------------------------------
def segments() -> list[dict[str, Any]]:
    with cursor() as cur:
        cur.execute("SELECT * FROM segments ORDER BY name")
        rows = [dict(r) for r in cur.fetchall()]
    for row in rows:
        row["coords"] = json.loads(row["coords"])
    return rows


def segment(segment_id: str) -> dict[str, Any] | None:
    with cursor() as cur:
        cur.execute("SELECT * FROM segments WHERE id = ?", (segment_id,))
        row = cur.fetchone()
    if not row:
        return None
    item = dict(row)
    item["coords"] = json.loads(item["coords"])
    return item


# --- readings -------------------------------------------------------------
def add_reading(segment_id: str, vehicles: int, source: str,
                ts: str | None = None) -> dict[str, Any]:
    seg = config.SEGMENTS_BY_ID.get(segment_id)
    capacity = seg["capacity"] if seg else 40
    vehicles = max(0, int(vehicles))
    level = config.segment_level(vehicles, capacity)
    occupancy = config.level_ratio(vehicles, capacity)
    ts = ts or now_iso()
    with cursor() as cur:
        cur.execute(
            """INSERT INTO readings (segment_id, ts, vehicles, occupancy, level, source)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (segment_id, ts, vehicles, round(occupancy, 4), level, source),
        )
        rid = cur.lastrowid
    return {
        "id": rid, "segment_id": segment_id, "ts": ts, "vehicles": vehicles,
        "occupancy": round(occupancy, 4), "level": level, "source": source,
    }


def readings(segment_id: str, limit: int = 400) -> list[dict[str, Any]]:
    """Newest last, so a Markov chain can read transitions in order."""
    with cursor() as cur:
        cur.execute(
            """SELECT * FROM readings WHERE segment_id = ?
               ORDER BY ts DESC, id DESC LIMIT ?""",
            (segment_id, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
    rows.reverse()
    return rows


def export_readings(segment_id: str | None = None, limit: int = 10000) -> list[dict[str, Any]]:
    """Return readings newest-first for CSV export."""
    with cursor() as cur:
        if segment_id:
            cur.execute(
                """SELECT * FROM readings WHERE segment_id = ?
                   ORDER BY ts DESC, id DESC LIMIT ?""",
                (segment_id, limit),
            )
        else:
            cur.execute(
                """SELECT * FROM readings
                   ORDER BY ts DESC, id DESC LIMIT ?""",
                (limit,),
            )
        return [dict(r) for r in cur.fetchall()]


def latest_readings() -> dict[str, dict[str, Any]]:
    with cursor() as cur:
        cur.execute(
            """SELECT r.* FROM readings r
               JOIN (SELECT segment_id, MAX(id) AS mid FROM readings GROUP BY segment_id) m
               ON r.id = m.mid"""
        )
        rows = [dict(r) for r in cur.fetchall()]
    return {r["segment_id"]: r for r in rows}


def clear_readings() -> None:
    with cursor() as cur:
        cur.execute("DELETE FROM readings")
        cur.execute("DELETE FROM alerts")


# --- accidents ------------------------------------------------------------
def add_accident(acc: dict[str, Any]) -> None:
    with cursor() as cur:
        cur.execute(
            """INSERT INTO accidents (ts, lat, lon, severity, road, area, vehicles, weather, source)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                acc["ts"], float(acc["lat"]), float(acc["lon"]),
                acc.get("severity", "Minor"), acc.get("road", ""),
                acc.get("area", ""), int(acc.get("vehicles", 2)),
                acc.get("weather", "Clear"), acc.get("source", "import"),
            ),
        )


def accident_rows(days: int | None = None) -> list[dict[str, Any]]:
    query = "SELECT * FROM accidents"
    params: list[Any] = []
    if days:
        since = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0)
        query += " WHERE ts >= ?"
        params.append(since.isoformat())
    query += " ORDER BY ts DESC"
    with cursor() as cur:
        cur.execute(query, params)
        return [dict(r) for r in cur.fetchall()]


def accident_count() -> int:
    with cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM accidents")
        return int(cur.fetchone()[0])


def clear_accidents(source: str | None = None) -> None:
    with cursor() as cur:
        if source:
            cur.execute("DELETE FROM accidents WHERE source = ?", (source,))
        else:
            cur.execute("DELETE FROM accidents")


# --- alerts ---------------------------------------------------------------
def add_alerts(items: Iterable[dict[str, Any]]) -> None:
    with cursor() as cur:
        for a in items:
            cur.execute(
                """INSERT INTO alerts (segment_id, ts, kind, level, message)
                   VALUES (?, ?, ?, ?, ?)""",
                (a["segment_id"], a["ts"], a["kind"], a["level"], a["message"]),
            )


def alerts(limit: int = 40) -> list[dict[str, Any]]:
    with cursor() as cur:
        cur.execute("SELECT * FROM alerts ORDER BY id DESC LIMIT ?", (limit,))
        return [dict(r) for r in cur.fetchall()]


def stats() -> dict[str, Any]:
    with cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM readings")
        rd = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM accidents")
        ac = int(cur.fetchone()[0])
        cur.execute("SELECT COUNT(*) FROM accidents WHERE source = 'sample'")
        sample = int(cur.fetchone()[0])
    return {"readings": rd, "accidents": ac, "sample_accidents": sample}
