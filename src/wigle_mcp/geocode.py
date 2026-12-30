"""French address geocoding via the IGN Géoplateforme (Base Adresse Nationale).

The former BAN API (api-adresse.data.gouv.fr) is deprecated; its replacement is
https://data.geopf.fr/geocodage, iso-functional for /search and /reverse.
No API key is required (limit: 50 requests/second/IP). The base URL can be
overridden with the ``WIGLE_MCP_GEOCODE_URL`` environment variable.
"""

from __future__ import annotations

import asyncio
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


# --- Reverse geocoding / enrichment -------------------------------------------------

REVERSE_CONCURRENCY = 8  # stay well below the 50 requests/second/IP limit
FAR_ADDRESS_M = 100
_REVERSE_KEEP = ("label", "housenumber", "street", "postcode", "citycode", "city", "district", "id", "banId", "type")


async def reverse(lat: float, lon: float, *, client: httpx.AsyncClient) -> dict[str, Any] | None:
    """Nearest BAN address to a point, or None (e.g. outside France)."""
    resp = await client.get(
        f"{geocode_base()}/reverse", params={"lat": lat, "lon": lon, "index": "address", "limit": 1}
    )
    resp.raise_for_status()
    features = resp.json().get("features") or []
    if not features:
        return None
    props = features[0].get("properties") or {}
    out = {k: props[k] for k in _REVERSE_KEEP if props.get(k) is not None}
    if isinstance(props.get("distance"), int | float):
        out["distanceM"] = props["distance"]
    return out


async def enrich_addresses(summaries: list[dict[str, Any]]) -> dict[str, Any]:
    """Add an ``address`` block to each summary with trilat/trilong, in place.

    Identical points (rounded to ~1 m) are geocoded once. Failures are reported
    per result and never fail the whole call.
    """
    points: dict[tuple[float, float], list[dict[str, Any]]] = {}
    for s in summaries:
        lat, lon = s.get("trilat"), s.get("trilong")
        if isinstance(lat, int | float) and isinstance(lon, int | float):
            points.setdefault((round(lat, 5), round(lon, 5)), []).append(s)

    sem = asyncio.Semaphore(REVERSE_CONCURRENCY)
    errors = 0
    found = 0

    async with httpx.AsyncClient(timeout=15.0, headers={"User-Agent": "wigle-mcp"}) as client:

        async def one(key: tuple[float, float], targets: list[dict[str, Any]]) -> None:
            nonlocal errors, found
            async with sem:
                try:
                    addr = await reverse(key[0], key[1], client=client)
                except httpx.HTTPError as exc:
                    errors += 1
                    for t in targets:
                        t["addressError"] = str(exc)[:200]
                    return
            if addr is None:
                return
            found += len(targets)
            for t in targets:
                block = dict(addr)
                pattern = (t.get("sightingAnalysis") or {}).get("pattern")
                if pattern in ("trajectory", "multi_site"):
                    block["caution"] = f"Position is a {pattern} centroid: the address may be unrelated."
                elif addr.get("distanceM", 0) > FAR_ADDRESS_M:
                    block["caution"] = f"Nearest address is more than {FAR_ADDRESS_M} m away."
                t["address"] = block

        await asyncio.gather(*(one(k, v) for k, v in points.items()))

    return {
        "source": SOURCE,
        "queriedAt": queried_at(),
        "uniquePoints": len(points),
        "enriched": found,
        "errors": errors,
    }
