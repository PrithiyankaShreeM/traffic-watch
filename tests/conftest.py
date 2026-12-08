"""Shared test setup: a throwaway database and a running server."""

from __future__ import annotations

import socket
import threading
import time

import pytest

from traffic_watch import config, store


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    """Point the store at a fresh SQLite file."""
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    store._conn = None
    yield tmp_path
    if store._conn is not None:
        store._conn.close()
    store._conn = None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """Run the real HTTP server in a thread on a free port."""
    from http.server import ThreadingHTTPServer

    from traffic_watch import server as web

    old_path = config.DB_PATH
    config.DB_PATH = tmp_path_factory.mktemp("db") / "api.db"
    store._conn = None

    port = _free_port()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), web.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    # give the first request time to seed the demo rows
    for _ in range(50):
        try:
            import urllib.request
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/data", timeout=2).read()
            break
        except Exception:
            time.sleep(0.2)

    yield f"http://127.0.0.1:{port}"

    httpd.shutdown()
    httpd.server_close()
    if store._conn is not None:
        store._conn.close()
    store._conn = None
    config.DB_PATH = old_path
