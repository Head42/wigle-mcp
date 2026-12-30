"""French address geocoding via the IGN Géoplateforme (Base Adresse Nationale).

The former BAN API (api-adresse.data.gouv.fr) is deprecated; its replacement is
https://data.geopf.fr/geocodage, iso-functional for /search and /reverse.
No API key is required (limit: 50 requests/second/IP). The base URL can be
overridden with the ``WIGLE_MCP_GEOCODE_URL`` environment variable.
"""

from __future__ import annotations

import math
import os
from datetime import UTC, datetime
from typing import Any

import httpx

DEFAULT_GEOCODE_BASE = "https://data.geopf.fr/geocodage"
SOURCE = "IGN Géoplateforme - Base Adresse Nationale"
_METERS_PER_DEG_LAT = 111_320.0

_KEEP = (
    "label",
    "score",
    "type",
    "id",
    "banId",
    "housenumber",
    "street",
    "postcode",
    "citycode",
    "city",
    "district",
    "context",
)


def geocode_base() -> str:
    return os.environ.get("WIGLE_MCP_GEOCODE_URL", DEFAULT_GEOCODE_BASE).rstrip("/")


def bbox_around(lat: float, lon: float, radius_m: float) -> dict[str, float]:
    """Square bounding box of half-side ``radius_m`` around a point (WiGLE parameter names)."""
    dlat = radius_m / _METERS_PER_DEG_LAT
    dlon = radius_m / (_METERS_PER_DEG_LAT * max(math.cos(math.radians(lat)), 1e-6))
    return {
        "lat_min": round(lat - dlat, 6),
        "lat_max": round(lat + dlat, 6),
        "long_min": round(lon - dlon, 6),
        "long_max": round(lon + dlon, 6),
    }


def _feature(feature: dict[str, Any]) -> dict[str, Any]:
    props = feature.get("properties") or {}
    out = {k: props[k] for k in _KEEP if props.get(k) is not None}
    lon, lat = (feature.get("geometry") or {}).get("coordinates", [None, None])[:2]
    out["latitude"], out["longitude"] = lat, lon
    return out


async def search(
    query: str,
    *,
    postcode: str | None = None,
    citycode: str | None = None,
    limit: int = 4,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"q": query, "index": "address", "limit": limit}
    if postcode:
        params["postcode"] = postcode
    if citycode:
        params["citycode"] = citycode
    own = client is None
    http = client or httpx.AsyncClient(timeout=15.0, headers={"User-Agent": "wigle-mcp"})
    try:
        resp = await http.get(f"{geocode_base()}/search", params=params)
        resp.raise_for_status()
        data = resp.json()
    finally:
        if own:
            await http.aclose()
    return [_feature(f) for f in data.get("features", []) if f.get("geometry")]


def precision_warning(match: dict[str, Any], min_score: float) -> str | None:
    kind = match.get("type")
    if match.get("score", 0) < min_score:
        return f"Low geocoding score ({match.get('score', 0):.2f} < {min_score}): check the matched label."
    if kind == "street":
        return "Matched a street, not a house number: the point is the street centroid. Consider a larger radius."
    if kind in ("municipality", "locality"):
        return (
            f"Matched a {kind}, not an address: the point is an area centroid. Use a larger radius or a full address."
        )
    return None


def queried_at() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
