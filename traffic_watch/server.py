"""Small web server for the dashboard.

Only the Python standard library is used for the web part, so the app starts
with `python -m traffic_watch` even on a machine without extra packages.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import mimetypes
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import camera, config, demo_data, pipeline, store
from .seed import ensure_demo_data

WORKERS: dict[str, camera.CameraWorker] = {}
WORKER_LOCK = threading.Lock()


def _json(data, status: int = 200) -> tuple[int, bytes, str]:
    return status, json.dumps(data).encode(), "application/json"


def api_overview(_q) -> tuple:
    from .seed import ensure_demo_data
    ensure_demo_data()
    data = pipeline.overview()
    with WORKER_LOCK:
        data["live_cameras"] = [w.segment_id for w in WORKERS.values() if w.running]
    return _json(data)


def api_segment(q) -> tuple:
    sid = (q.get("id") or [""])[0]
    if sid not in config.SEGMENTS_BY_ID:
        return _json({"error": "Unknown road"}, 404)
    report = pipeline.segment_report(sid)
    return _json({
        "segment": report["segment"],
        "latest": report["latest"],
        "history": report["history"],
        "chain": report["chain"],
        "prediction": report["prediction"],
        "accuracy": report["accuracy"],
        "readings_total": report["readings"],
        "accidents_near": _accidents_near(sid),
    })


def _accidents_near(sid: str) -> int:
    from .hotspots import accidents_near
    seg = config.SEGMENTS_BY_ID[sid]
    lat, lon = seg["coords"][len(seg["coords"]) // 2]
    return accidents_near(store.accident_rows(), lat, lon, 0.8)


def api_accidents(_q) -> tuple:
    rows = store.accident_rows()
    summary = pipeline.accidents_payload(rows)
    return _json({
        "summary": summary,
        "points": [
            {
                "lat": a["lat"], "lon": a["lon"], "severity": a["severity"],
                "ts": a["ts"], "road": a["road"], "area": a["area"],
                "weather": a["weather"],
            }
            for a in rows[:900]
        ],
    })


def api_alerts(_q) -> tuple:
    return _json({"alerts": store.alerts(limit=40)})


def api_camera_state(_q) -> tuple:
    with WORKER_LOCK:
        workers = [w.info() for w in WORKERS.values()]
    return _json({"workers": workers, "capabilities": camera.capabilities()})


def api_camera_start(q) -> tuple:
    sid = (q.get("id") or [""])[0]
    source = (q.get("source") or ["demo"])[0]
    if sid not in config.SEGMENTS_BY_ID:
        return _json({"error": "Unknown road"}, 400)
    if source == "demo":
        # A demo camera replaces whatever was running.
        with WORKER_LOCK:
            for s, w in list(WORKERS.items()):
                if w.source == "demo":
                    w.stop()
                    WORKERS.pop(s, None)
            if sid in WORKERS:
                WORKERS[sid].stop()
                WORKERS.pop(sid, None)
            worker = camera.CameraWorker(sid, source="demo")
            WORKERS[sid] = worker
    else:
        with WORKER_LOCK:
            if source == "video":
                return _json({"error": "Choose a video file with /api/camera/upload"}, 400)
            if sid in WORKERS:
                WORKERS[sid].stop()
            worker = camera.CameraWorker(sid, source="webcam")
            WORKERS[sid] = worker
    worker.start()
    if worker.status == "error":
        return _json({"error": worker.error, "worker": worker.info()}, 400)
    return _json({"ok": True, "worker": worker.info()})


def api_camera_stop(q) -> tuple:
    sid = (q.get("id") or ["all"])[0]
    with WORKER_LOCK:
        if sid == "all" or sid not in config.SEGMENTS_BY_ID:
            for w in WORKERS.values():
                w.stop()
            WORKERS.clear()
        else:
            if sid in WORKERS:
                WORKERS[sid].stop()
                WORKERS.pop(sid, None)
    return _json({"ok": True})


def api_camera_still(_q) -> tuple:
    with WORKER_LOCK:
        for w in WORKERS.values():
            if w.latest_jpeg:
                return 200, w.latest_jpeg, "image/jpeg"
    return 204, b"", "image/jpeg"


def api_reading_add(body: dict) -> tuple:
    """Accept a manual count, for times when a camera is not available."""
    sid = body.get("segment_id", "")
    if sid not in config.SEGMENTS_BY_ID:
        return _json({"error": "Unknown road"}, 400)
    try:
        vehicles = int(body.get("vehicles", 0))
    except (TypeError, ValueError):
        return _json({"error": "Vehicle count must be a whole number"}, 400)
    row = store.add_reading(sid, vehicles, "manual")
    alerts = pipeline.after_reading(sid)
    return _json({"reading": row, "alerts": alerts})


def api_clear_readings(_body) -> tuple:
    store.clear_readings()
    return _json({"ok": True})


def api_reset(_body) -> tuple:
    with WORKER_LOCK:
        for w in WORKERS.values():
            w.stop()
        WORKERS.clear()
    store.clear_readings()
    store.clear_accidents()
    seeded = ensure_demo_data()
    return _json({"ok": True, **seeded})


def api_accidents_import(fields: dict, files: dict) -> tuple:
    """CSV upload with columns: ts/date, lat, lon, severity, road, area."""
    if "file" not in files:
        return _json({"error": "No file received"}, 400)
    raw = files["file"]
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return _json({"error": "Please upload a UTF-8 CSV file"}, 400)
    reader = csv.DictReader(io.StringIO(text))
    required = {"lat", "lon"}
    if not reader.fieldnames or not required.issubset({f.lower() for f in reader.fieldnames}):
        return _json({"error": "CSV needs at least a lat and a lon column"}, 400)

    added, skipped = 0, 0
    store.clear_accidents("import")
    for raw_row in reader:
        row = {k.lower().strip(): (v or "").strip() for k, v in raw_row.items() if k}
        try:
            lat, lon = float(row["lat"]), float(row["lon"])
        except (KeyError, ValueError):
            skipped += 1
            continue
        if not (12.4 < lat < 13.5 and 79.7 < lon < 80.6):
            skipped += 1
            continue
        ts = row.get("ts") or row.get("date") or row.get("datetime") or ""
        if not ts:
            ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        else:
            ts = ts.replace(" ", "T")
            if "T" not in ts:
                ts += "T00:00:00+00:00"
            elif "+" not in ts and not ts.endswith("Z"):
                ts += "+00:00"
        severity = (row.get("severity") or "Minor").title()
        if severity not in ("Minor", "Serious", "Fatal"):
            severity = "Minor"
        store.add_accident({
            "ts": ts, "lat": lat, "lon": lon, "severity": severity,
            "road": row.get("road", ""), "area": row.get("area", ""),
            "vehicles": _as_int(row.get("vehicles"), 2),
            "weather": row.get("weather") or "Clear", "source": "import",
        })
        added += 1
    return _json({"ok": True, "added": added, "skipped": skipped})


def _as_int(value, default: int) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def api_sample_accidents(_body) -> tuple:
    n = demo_data.seed_accidents()
    return _json({"ok": True, "added": n})


def api_clear_accidents(_body) -> tuple:
    store.clear_accidents()
    return _json({"ok": True})


def api_data_info(_q) -> tuple:
    return _json({**store.stats(), "capabilities": camera.capabilities()})


def _camera_start_post(body: dict) -> tuple:
    return api_camera_start({
        "id": [body.get("id", "")],
        "source": [body.get("source", "demo")],
    })


def _camera_stop_post(body: dict) -> tuple:
    return api_camera_stop({"id": [body.get("id", "all")]})


POST_ROUTES = {
    "/api/camera/start": ("json", _camera_start_post),
    "/api/camera/stop": ("json", _camera_stop_post),
    "/api/reading": ("json", api_reading_add),
    "/api/clear-readings": ("json", api_clear_readings),
    "/api/reset": ("json", api_reset),
    "/api/accidents/import": ("multipart", api_accidents_import),
    "/api/accidents/sample": ("json", api_sample_accidents),
    "/api/accidents/clear": ("json", api_clear_accidents),
}

def api_health(_q) -> tuple:
    return _json({"ok": True, "app": config.APP_NAME})


GET_ROUTES = {
    "/api/health": api_health,
    "/api/overview": api_overview,
    "/api/segment": api_segment,
    "/api/accidents": api_accidents,
    "/api/alerts": api_alerts,
    "/api/camera": api_camera_state,
    "/api/camera/start": api_camera_start,
    "/api/camera/stop": api_camera_stop,
    "/api/camera/still": api_camera_still,
    "/api/data": api_data_info,
}


def _parse_multipart(body: bytes, content_type: str) -> tuple[dict, dict]:
    import email.parser
    import email.policy

    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
    msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(header + body)
    fields, files = {}, {}
    if not msg.is_multipart():
        return fields, files
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename:
            files[name] = payload
        else:
            fields[name] = payload.decode("utf-8", "replace")
    return fields, files


class Handler(BaseHTTPRequestHandler):
    server_version = "TrafficWatch/1.0"
    protocol_version = "HTTP/1.1"   # keep-alive, and proxies are happier
    head_only = False               # set for HEAD requests

    def log_message(self, fmt, *args):  # quieter console
        if os.environ.get("TW_DEBUG"):
            super().log_message(fmt, *args)

    def _send(self, status: int, body: bytes, ctype: str,
              extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.head_only or self.command == "HEAD" or not body:
            return
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path, query = parsed.path, parse_qs(parsed.query)
        if path.startswith("/api/"):
            handler = GET_ROUTES.get(path)
            if not handler:
                self._send(*_json({"error": "Not found"}, 404))
                return
            try:
                status, body, ctype = handler(query)
            except Exception as exc:
                status, body, ctype = _json({"error": str(exc)}, 500)
            self._send(status, body, ctype)
            return
        self._serve_static(path)

    def do_HEAD(self) -> None:  # noqa: N802
        """Health checks and some proxies probe with HEAD before loading a page."""
        self.head_only = True
        self.do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        handler = POST_ROUTES.get(path)
        if not handler:
            self._send(*_json({"error": "Not found"}, 404))
            return
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        kind, fn = handler
        try:
            if kind == "json":
                data = json.loads(body or b"{}")
                status, out, ctype = fn(data)
            else:
                fields, files = _parse_multipart(body, self.headers.get("Content-Type", ""))
                status, out, ctype = fn(fields, files)
        except Exception as exc:
            status, out, ctype = _json({"error": str(exc)}, 500)
        self._send(status, out, ctype)

    STATIC_ALIASES = {
        "/sample-accidents.csv": "/sample-accidents.csv",
        "/examples/accidents.csv": "/sample-accidents.csv",
    }

    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        if path == "/favicon.ico":
            # empty icon answer stops browsers from logging a 404
            self._send(204, b"", "image/x-icon")
            return
        path = self.STATIC_ALIASES.get(path, path)
        target = (config.WEB_DIR / path.lstrip("/")).resolve()
        if not str(target).startswith(str(config.WEB_DIR.resolve())) or not target.is_file():
            self._send(404, b"Not found", "text/plain")
            return
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        data = target.read_bytes()
        self._send(200, data, ctype)


class Server(ThreadingHTTPServer):
    """Threaded server tuned for a browser talking to a preview proxy.

    A browser opens several connections at once (page, CSS, JS, Leaflet, API),
    so the default backlog of 5 is too small. Worker threads are daemons so a
    stop request never hangs on an open camera stream.
    """

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


def serve(host: str = "0.0.0.0", port: int = 8000) -> None:
    seeded = ensure_demo_data()
    if seeded["traffic"] or seeded["accidents"]:
        print(
            f"First run: saved {seeded['traffic']:,} traffic readings and "
            f"{seeded['accidents']} sample accidents.",
            flush=True,
        )
    try:
        httpd = Server((host, port), Handler)
    except OSError as exc:
        raise SystemExit(
            f"Port {port} is not free ({exc}). Stop the other copy or run "
            f"with --port <number>."
        ) from exc
    print(f"Traffic Watch running at http://localhost:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with WORKER_LOCK:
            for w in WORKERS.values():
                w.stop()
        httpd.server_close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Traffic Watch dashboard")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    args = parser.parse_args()
    serve(args.host, args.port)


if __name__ == "__main__":
    main()
