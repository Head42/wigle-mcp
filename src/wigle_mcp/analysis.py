"""Sighting analysis for WiGLE detail records.

WiGLE's ``trilat``/``trilong`` is a signal-weighted average of every sighting.
For a device seen along a journey it lands somewhere in the middle of the route,
where the device may never have stayed. This module describes *how* a device was
observed (single sighting, stationary, local, trajectory, multi-site), groups
sightings into ~1 km cells and selects representative sample points, so agents
do not mistake a centroid for a place of presence.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

STATIONARY_KM = 1.0
LOCAL_KM = 20.0
CELL_DEG = 0.01  # ~1.1 km in latitude, ~0.75 km in longitude at 47N
MAX_CLUSTERS = 5

# WiGLE QoS: 0..7, a confidence score of the computed position.
_QOS_LABELS = {0: "none", 1: "very_low", 2: "low", 3: "low", 4: "medium", 5: "medium", 6: "high", 7: "high"}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def qos_label(qos: Any) -> str | None:
    return _QOS_LABELS.get(qos) if isinstance(qos, int) else None


def _points(locations: list[Any]) -> list[dict[str, Any]]:
    out = []
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        lat, lon = loc.get("latitude"), loc.get("longitude")
        if isinstance(lat, int | float) and isinstance(lon, int | float):
            out.append(loc)
    return out


def _day(loc: dict[str, Any]) -> str | None:
    t = loc.get("time") or loc.get("lastupdt")
    return t[:10] if isinstance(t, str) and len(t) >= 10 else None


def analyze_sightings(locations: list[Any], qos: Any = None) -> dict[str, Any] | None:
    """Describe the spatial/temporal pattern of a device's sightings."""
    pts = _points(locations or [])
    if not pts:
        return None

    lats = [p["latitude"] for p in pts]
    lons = [p["longitude"] for p in pts]
    spread = haversine_km(min(lats), min(lons), max(lats), max(lons))
    days = sorted({d for p in pts if (d := _day(p))})
    sessions = {p["transid"] for p in pts if p.get("transid")}

    cells: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for p in pts:
        cells[(math.floor(p["latitude"] / CELL_DEG), math.floor(p["longitude"] / CELL_DEG))].append(p)
    ranked = sorted(cells.values(), key=len, reverse=True)
    clusters = []
    for members in ranked[:MAX_CLUSTERS]:
        member_days = {d for p in members if (d := _day(p))}
        clusters.append(
            {
                "latitude": round(sum(p["latitude"] for p in members) / len(members), 5),
                "longitude": round(sum(p["longitude"] for p in members) / len(members), 5),
                "count": len(members),
                "share": round(len(members) / len(pts), 3),
                "distinctDays": len(member_days),
            }
        )

    if len(pts) == 1:
        pattern = "single_sighting"
    elif spread <= STATIONARY_KM:
        pattern = "stationary"
    elif spread <= LOCAL_KM:
        pattern = "local"
    elif len(days) <= 1 or (days and max(c["distinctDays"] for c in clusters) <= 1):
        pattern = "trajectory"
    else:
        pattern = "multi_site"

    top = clusters[0]
    dominant = top if top["share"] >= 0.5 and top["distinctDays"] >= 2 else None

    result: dict[str, Any] = {
        "pattern": pattern,
        "sightings": len(pts),
        "spreadKm": round(spread, 1),
        "boundingBox": {
            "lat_min": min(lats),
            "lat_max": max(lats),
            "long_min": min(lons),
            "long_max": max(lons),
        },
        "distinctDays": len(days),
        "days": days[:31],
        "topCells": clusters,
        "dominantArea": dominant,
    }
    if sessions:
        result["distinctUploads"] = len(sessions)
    label = qos_label(qos)
    if label:
        result["positionQuality"] = label

    if pattern == "trajectory":
        result["warning"] = (
            "Sightings follow a journey: trilat/trilong is the centroid of the route, "
            "not a place where the device stayed."
        )
    elif pattern == "multi_site" and dominant is None:
        result["warning"] = (
            "Sightings are spread over several distant areas with no dominant one: "
            "trilat/trilong does not represent a place of presence."
        )
    if label in ("none", "very_low", "low"):
        result.setdefault("warning", "WiGLE rates this computed position as low quality.")
    return result


def sample_locations(locations: list[Any], limit: int) -> list[Any]:
    """Pick representative points: most recent sighting of each top cell, then most recent overall.

    Falls back to the first ``limit`` entries when points carry no timestamps.
    """
    pts = _points(locations or [])
    if len(locations) <= limit:
        return list(locations)
    if not pts or not any(p.get("time") for p in pts):
        return list(locations[:limit])

    def ts(p: dict[str, Any]) -> str:
        return p.get("time") or ""

    cells: dict[tuple[int, int], list[dict[str, Any]]] = defaultdict(list)
    for p in pts:
        cells[(math.floor(p["latitude"] / CELL_DEG), math.floor(p["longitude"] / CELL_DEG))].append(p)
    chosen: list[dict[str, Any]] = [max(pts, key=ts)]  # always keep the latest sighting
    for members in sorted(cells.values(), key=len, reverse=True):
        if len(chosen) >= limit:
            break
        candidate = max(members, key=ts)
        if candidate not in chosen:
            chosen.append(candidate)
    for p in sorted(pts, key=ts, reverse=True):
        if len(chosen) >= limit:
            break
        if p not in chosen:
            chosen.append(p)
    return sorted(chosen, key=ts)


def latest_location(locations: list[Any]) -> dict[str, Any] | None:
    """Most recent point by timestamp; the last list entry when timestamps are missing."""
    pts = _points(locations or [])
    if not pts:
        return None
    if any(p.get("time") for p in pts):
        return max(pts, key=lambda p: p.get("time") or "")
    return pts[-1]
