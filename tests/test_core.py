"""Checks for the chain, the hotspot maths and the API."""

from __future__ import annotations

import json
import urllib.request

import pytest

from traffic_watch import config, hotspots, markov, pipeline, store


# --- markov ---------------------------------------------------------------
def test_matrix_rows_add_up_to_one():
    states = ["L", "L", "M", "M", "H", "H", "M", "L", "H", "H"]
    result = markov.matrix(states)
    for row in result["states"]:
        assert abs(sum(result["matrix"][row].values()) - 1.0) < 0.005


def test_transition_counts_are_right():
    states = ["L", "L", "M", "H"]
    counts = markov.transitions(states)
    assert counts[("L", "L")] == 1
    assert counts[("L", "M")] == 1
    assert counts[("M", "H")] == 1
    assert counts[("H", "L")] == 0


def test_unseen_transition_is_smoothed_not_zero():
    result = markov.matrix(["L", "L", "L", "L", "M"])
    assert result["matrix"]["H"]["L"] > 0
    assert result["matrix"]["M"]["M"] > 0


def test_forecast_of_a_sticky_road_stays_put():
    result = markov.matrix(["L", "M", "M", "M", "M", "L"])
    chance = markov.forecast(result["matrix"], "M")
    assert chance["M"] > chance["L"]
    assert chance["M"] > chance["H"]


def test_three_step_forecast_is_still_a_distribution():
    result = markov.matrix(["L", "M", "H", "M", "L", "H", "H", "M"])
    dist = markov.forecast(result["matrix"], "M", steps=3)
    assert abs(sum(dist.values()) - 1.0) < 0.01


def test_accuracy_needs_enough_data():
    assert markov.accuracy(["L", "M"])["accuracy"] is None


def test_accuracy_beats_always_guessing():
    states = ["L"] * 60 + ["M"] * 40
    perfect_chain = []
    for s in states:
        perfect_chain += [s, s, s]
    result = markov.accuracy(perfect_chain)
    assert result["accuracy"] is not None
    assert result["accuracy"] > result["baseline"]


# --- levels ---------------------------------------------------------------
def test_level_thresholds():
    assert config.segment_level(0, 40) == "L"
    assert config.segment_level(9, 40) == "L"      # 22.5%
    assert config.segment_level(10, 40) == "M"     # 25%
    assert config.segment_level(21, 40) == "M"     # 52.5%
    assert config.segment_level(22, 40) == "H"     # 55%
    assert config.segment_level(80, 40) == "H"


# --- hotspots ------------------------------------------------------------
def _acc(lat, lon, severity="Minor", road="Test Road", area="Test Area", ts=None):
    return {
        "lat": lat, "lon": lon, "severity": severity, "road": road,
        "area": area, "ts": ts or "2026-10-01T09:00:00+00:00",
    }


def test_quiet_street_is_not_a_hotspot():
    rows = [_acc(13.00 + i * 0.05, 80.20 + i * 0.05) for i in range(8)]
    assert hotspots.hotspot_cells(rows, min_count=4) == []


def test_busy_corner_becomes_a_hotspot():
    # nine records inside one 450 m grid cell
    rows = [_acc(13.0110 + i * 0.00005, 80.2110 + i * 0.00005,
                 "Serious" if i < 3 else "Minor") for i in range(9)]
    spots = hotspots.hotspot_cells(rows, min_count=4)
    assert len(spots) == 1
    assert spots[0]["count"] == 9
    assert spots[0]["serious"] + spots[0]["fatal"] == 3
    assert spots[0]["score"] > 9


def test_severity_summary_adds_up():
    rows = [_acc(13.01, 80.21, "Fatal"), _acc(13.02, 80.22, "Minor"),
            _acc(13.03, 80.23, "Serious"), _acc(13.04, 80.24, "Minor")]
    summary = hotspots.summaries(rows)
    assert summary["total"] == 4
    assert summary["by_severity"] == {"Fatal": 1, "Serious": 1, "Minor": 2}
    assert len(summary["by_hour"]) == 24
    assert sum(h["count"] for h in summary["by_hour"]) == 4


def test_hour_bucket_uses_the_recorded_time():
    rows = [_acc(13.01, 80.21, ts="2026-10-01T19:20:00+00:00")]
    summary = hotspots.summaries(rows)
    assert summary["by_hour"][19]["count"] == 1
    assert summary["by_hour"][9]["count"] == 0


def test_distance_count_uses_a_radius():
    rows = [_acc(13.0100, 80.2100), _acc(13.0105, 80.2105), _acc(13.2000, 80.4000)]
    assert hotspots.accidents_near(rows, 13.0100, 80.2100, 1.0) == 2


# --- storage and pipeline -----------------------------------------------
@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "test.db")
    store._conn = None
    yield
    if store._conn is not None:
        store._conn.close()
    store._conn = None


def test_reading_round_trip(fresh_db):
    row = store.add_reading("gst-road", 12, "manual")   # 12 of 28 fits = 43%
    assert row["level"] == "M"
    saved = store.readings("gst-road")
    assert len(saved) == 1
    assert saved[0]["vehicles"] == 12


def test_pipeline_raises_alert_on_heavy(fresh_db):
    capacity = config.SEGMENTS_BY_ID["gst-road"]["capacity"]
    store.add_reading("gst-road", capacity + 10, "manual")
    alerts = pipeline.after_reading("gst-road")
    assert any(a["kind"] == "now" for a in alerts)


def test_overview_has_every_road(fresh_db):
    data = pipeline.overview(accident_list=[])
    assert len(data["roads"]) == len(config.SEGMENTS)
    assert all(r["level"] is None for r in data["roads"])
    assert data["total_vehicles"] == 0


# --- http api -------------------------------------------------------------
def test_api_answers(server):
    base = server
    for path in ("/api/overview", "/api/accidents", "/api/alerts", "/api/data"):
        with urllib.request.urlopen(base + path, timeout=10) as res:
            assert res.status == 200
            json.loads(res.read())


def test_api_rejects_unknown_road(server):
    req = urllib.request.Request(
        server + "/api/reading",
        data=json.dumps({"segment_id": "nowhere", "vehicles": 3}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req, timeout=10)
    assert err.value.code == 400


def test_head_requests_are_supported(server):
    """Proxies and browsers probe with HEAD before loading the page."""
    import http.client

    url = server.replace("http://", "")
    host, port = url.split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=10)
    conn.request("HEAD", "/")
    res = conn.getresponse()
    assert res.status == 200
    assert res.getheader("Content-Type", "").startswith("text/html")
    assert int(res.getheader("Content-Length", "0")) > 1000
    conn.close()
