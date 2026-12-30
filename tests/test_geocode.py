import httpx
import pytest
import respx
from fastmcp import Client
from fastmcp.exceptions import ToolError

from wigle_mcp import client as wigle_client
from wigle_mcp import geocode
from wigle_mcp.analysis import haversine_km
from wigle_mcp.server import mcp

GEOPF = "https://data.geopf.fr/geocodage/search"


def _feature(lon, lat, **props):
    base = {"label": "2 Rue André Bonin 69004 Lyon", "score": 0.96, "type": "housenumber", "citycode": "69384"}
    base.update(props)
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": base}


def _startup():
    respx.get(f"{wigle_client.WIGLE_BASE}/stats/user").mock(return_value=httpx.Response(200, json={"success": True}))


def test_default_base_is_geoplateforme(monkeypatch):
    monkeypatch.delenv("WIGLE_MCP_GEOCODE_URL", raising=False)
    assert geocode.geocode_base() == "https://data.geopf.fr/geocodage"
    monkeypatch.setenv("WIGLE_MCP_GEOCODE_URL", "http://localhost:7878/")
    assert geocode.geocode_base() == "http://localhost:7878"


def test_bbox_around_has_requested_half_side():
    box = geocode.bbox_around(45.77502, 4.813061, 150)
    assert box["lat_min"] < 45.77502 < box["lat_max"]
    north = haversine_km(45.77502, 4.813061, box["lat_max"], 4.813061) * 1000
    east = haversine_km(45.77502, 4.813061, 45.77502, box["long_max"]) * 1000
    assert north == pytest.approx(150, abs=2)
    assert east == pytest.approx(150, abs=2)


def test_precision_warning():
    assert geocode.precision_warning({"type": "housenumber", "score": 0.9}, 0.6) is None
    assert "street" in geocode.precision_warning({"type": "street", "score": 0.9}, 0.6)
    assert "municipality" in geocode.precision_warning({"type": "municipality", "score": 0.9}, 0.6)
    assert "Low" in geocode.precision_warning({"type": "housenumber", "score": 0.3}, 0.6)


@respx.mock
async def test_geocode_to_bbox_tool():
    _startup()
    route = respx.get(GEOPF).mock(
        return_value=httpx.Response(
            200,
            json={
                "features": [
                    _feature(4.813061, 45.77502, banId="0b60dc7e", id="69384_0265_00002"),
                    _feature(4.8, 45.7, label="Rue André Bonin 69004 Lyon", type="street", score=0.7),
                ]
            },
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("geocode_to_bbox", {"address": "2 rue André Bonin 69004 Lyon", "radius_m": 100})
    data = result.data
    assert route.calls.last.request.url.params["q"] == "2 rue André Bonin 69004 Lyon"
    assert route.calls.last.request.url.params["index"] == "address"
    assert data["found"] is True
    assert data["match"]["banId"] == "0b60dc7e"
    assert data["match"]["latitude"] == 45.77502
    assert data["bbox"]["lat_min"] < 45.77502 < data["bbox"]["lat_max"]
    assert "warning" not in data
    assert data["alternatives"][0]["type"] == "street"
    assert "Géoplateforme" in data["source"]
    # Only the startup credential check hits WiGLE: geocoding is quota-free.
    assert sum(1 for c in respx.calls if "wigle.net" in str(c.request.url)) == 1


@respx.mock
async def test_geocode_to_bbox_not_found_and_error():
    _startup()
    respx.get(GEOPF).mock(side_effect=[httpx.Response(200, json={"features": []}), httpx.Response(503, text="down")])
    async with Client(mcp) as client:
        empty = await client.call_tool("geocode_to_bbox", {"address": "nulle part"})
        assert empty.data["found"] is False
        with pytest.raises(ToolError, match="503"):
            await client.call_tool("geocode_to_bbox", {"address": "nulle part"})


GEOPF_REVERSE = "https://data.geopf.fr/geocodage/reverse"


def _reverse_response(request):
    lat = float(request.url.params["lat"])
    if lat > 50:  # pretend this point is outside France
        return httpx.Response(200, json={"features": []})
    if lat < 0:
        return httpx.Response(503, text="down")
    props = {"label": "4 Rue André Bonin 69004 Lyon", "citycode": "69384", "banId": "74ac", "distance": 36}
    return httpx.Response(200, json={"features": [{"geometry": {"coordinates": [4.81, 45.77]}, "properties": props}]})


@respx.mock
async def test_enrich_addresses_dedupes_and_flags():
    route = respx.get(GEOPF_REVERSE).mock(side_effect=_reverse_response)
    summaries = [
        {"netid": "a", "trilat": 45.775651, "trilong": 4.813831},
        {"netid": "b", "trilat": 45.775652, "trilong": 4.813832},  # same ~1 m cell as "a"
        {"netid": "c", "trilat": 51.5, "trilong": -0.12},
        {"netid": "d", "trilat": -10.0, "trilong": 4.0},
        {"netid": "e"},
        {"netid": "f", "trilat": 46.7, "trilong": 4.5, "sightingAnalysis": {"pattern": "trajectory"}},
    ]
    report = await geocode.enrich_addresses(summaries)
    assert route.call_count == 4
    assert report["uniquePoints"] == 4 and report["errors"] == 1 and report["enriched"] == 3
    assert summaries[0]["address"]["distanceM"] == 36
    assert summaries[1]["address"]["banId"] == "74ac"
    assert "address" not in summaries[2]
    assert "addressError" in summaries[3]
    assert "address" not in summaries[4]
    assert "trajectory" in summaries[5]["address"]["caution"]
    assert route.calls[0].request.url.params["index"] == "address"


@respx.mock
async def test_network_search_enrich_address_option():
    _startup()
    respx.get(f"{wigle_client.WIGLE_BASE}/network/search").mock(
        return_value=httpx.Response(
            200,
            json={
                "success": True,
                "totalResults": 1,
                "results": [
                    {"netid": "F4:F5:D8:00:00:01", "ssid": "CNR-INVITE", "trilat": 45.77565, "trilong": 4.81383}
                ],
            },
        )
    )
    rev = respx.get(GEOPF_REVERSE).mock(side_effect=_reverse_response)
    async with Client(mcp) as client:
        plain = await client.call_tool("network_search", {"ssid": "CNR-INVITE"})
        assert "address" not in plain.data["results"][0] and rev.call_count == 0
        enriched = await client.call_tool("network_search", {"ssid": "CNR-INVITE", "enrich_address": True})
    assert enriched.data["results"][0]["address"]["citycode"] == "69384"
    assert enriched.data["addressEnrichment"]["enriched"] == 1
