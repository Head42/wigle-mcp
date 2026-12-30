from wigle_mcp.analysis import analyze_sightings, haversine_km, latest_location, sample_locations
from wigle_mcp.transform import summarize_result


def _pt(lat, lon, time="2026-10-15T07:00:00.000Z", transid="t1"):
    return {"latitude": lat, "longitude": lon, "time": time, "transid": transid}


def _journey():
    # Paris -> Lyon on a single day, plus a short detour two weeks later.
    pts = [_pt(48.85 - i * 0.031, 2.35 + i * 0.025) for i in range(100)]
    pts += [_pt(45.775, 4.81, "2026-11-02T08:00:00.000Z", "t2")]
    return pts


def test_haversine_paris_lyon():
    assert 385 < haversine_km(48.8566, 2.3522, 45.764, 4.8357) < 400


def test_journey_is_flagged_as_trajectory():
    a = analyze_sightings(_journey(), qos=1)
    assert a["pattern"] == "trajectory"
    assert a["spreadKm"] > 300
    assert a["distinctDays"] == 2
    assert a["distinctUploads"] == 2
    assert a["dominantArea"] is None
    assert a["positionQuality"] == "very_low"
    assert "centroid" in a["warning"]


def test_repeated_presence_gives_dominant_area():
    pts = [_pt(45.76 + 0.0001 * i, 4.83, f"2026-10-{10 + i:02d}T08:00:00.000Z") for i in range(10)]
    pts += [_pt(48.85, 2.35, "2026-10-25T08:00:00.000Z")]
    a = analyze_sightings(pts)
    assert a["pattern"] == "multi_site"
    assert a["dominantArea"]["distinctDays"] == 10
    assert "warning" not in a


def test_stationary_and_single():
    assert analyze_sightings([_pt(45.0, 4.0)])["pattern"] == "single_sighting"
    assert analyze_sightings([_pt(45.0, 4.0), _pt(45.001, 4.001)])["pattern"] == "stationary"
    assert analyze_sightings([]) is None


def test_sample_covers_route_and_latest():
    sample = sample_locations(_journey(), 5)
    assert len(sample) == 5
    assert sample[-1]["time"].startswith("2026-11-02")


def test_sample_without_timestamps_keeps_upstream_behaviour():
    pts = [{"latitude": float(i), "longitude": float(i)} for i in range(8)]
    assert sample_locations(pts, 5) == pts[:5]
    assert latest_location(pts) == pts[-1]


def test_summary_carries_compact_analysis_and_latest_time():
    record = {"netid": "F9:A5:C9:6B:3C:21", "name": "Sosh_User_12@€&$3", "qos": 1, "locationData": _journey()}
    s = summarize_result(record, kind="bluetooth")
    assert s["name"] == "Sosh_User_12@€&$3"
    assert s["positionQuality"] == "very_low"
    assert s["lastSeen"]["time"].startswith("2026-11-02")
    assert s["sightingAnalysis"]["pattern"] == "trajectory"
    assert "topCells" not in s["sightingAnalysis"]
    full = summarize_result(record, kind="bluetooth", include_locations=True)
    assert full["sightingAnalysis"]["topCells"]
    assert full["locationDataTotal"] == 101
