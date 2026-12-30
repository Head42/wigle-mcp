"""Shape WiGLE API records into compact summaries for LLM consumption."""

from __future__ import annotations

from typing import Any, Literal

from wigle_mcp.analysis import analyze_sightings, latest_location, qos_label, sample_locations

MAX_LOCATIONS = 5

DeviceKind = Literal["wifi", "bluetooth", "cell"]

_SUMMARY_KEYS: dict[DeviceKind, tuple[str, ...]] = {
    "wifi": (
        "netid",
        "ssid",
        "encryption",
        "channel",
        "frequency",
        "trilat",
        "trilong",
        "firsttime",
        "lasttime",
        "country",
        "region",
        "city",
        "type",
    ),
    "bluetooth": (
        "netid",
        "name",
        "type",
        "trilat",
        "trilong",
        "firsttime",
        "lasttime",
        "country",
        "region",
        "city",
    ),
    "cell": (
        "netid",
        "operator",
        "networkType",
        "trilat",
        "trilong",
        "firsttime",
        "lasttime",
        "country",
        "region",
        "city",
    ),
}


_COMPACT_ANALYSIS_KEYS = ("pattern", "sightings", "spreadKm", "distinctDays", "positionQuality", "warning")


def summarize_result(
    record: dict[str, Any],
    *,
    kind: DeviceKind,
    include_locations: bool = False,
) -> dict[str, Any]:
    """Return a compact summary of a WiGLE result record.

    When sighting data is present, ``sightingAnalysis`` explains how reliable
    ``trilat``/``trilong`` is (e.g. a journey centroid). The full analysis
    (bounding box, top ~1 km cells, dominant area) is returned with
    ``include_locations``; otherwise a compact version.
    """
    summary: dict[str, Any] = {}
    for key in _SUMMARY_KEYS[kind]:
        if key in record and record[key] is not None:
            summary[key] = record[key]
    label = qos_label(record.get("qos"))
    if label:
        summary["positionQuality"] = label

    locations = record.get("locationData")
    if isinstance(locations, list):
        summary["sightingCount"] = len(locations)
        analysis = analyze_sightings(locations, record.get("qos"))
        if include_locations:
            if len(locations) > MAX_LOCATIONS:
                summary["locationData"] = sample_locations(locations, MAX_LOCATIONS)
                summary["locationDataTruncated"] = True
                summary["locationDataTotal"] = len(locations)
                summary["locationDataSampling"] = "latest sighting, then most recent sighting per top ~1 km cell"
            else:
                summary["locationData"] = locations
            if analysis:
                summary["sightingAnalysis"] = analysis
        else:
            latest = latest_location(locations)
            if latest is not None:
                summary["lastSeen"] = {"latitude": latest["latitude"], "longitude": latest["longitude"]}
                if latest.get("time"):
                    summary["lastSeen"]["time"] = latest["time"]
            if analysis and len(locations) > 1:
                summary["sightingAnalysis"] = {k: analysis[k] for k in _COMPACT_ANALYSIS_KEYS if k in analysis}

    return summary
