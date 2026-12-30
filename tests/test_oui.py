import httpx
import respx
from fastmcp import Client

from wigle_mcp import client as wigle_client
from wigle_mcp.oui import OuiDatabase, get_database, lookup, normalize_mac, vendor_summary
from wigle_mcp.server import mcp

SMALL_DB = OuiDatabase.from_lines(
    [
        "# source=test",
        "F4F5D8\tMA-L\tGoogle, Inc.\tUS",
        "70B3D5\tMA-L\tIEEE Registration Authority\tUS",
        "70B3D5123\tMA-S\tTiny Sensor SAS\tFR",
        "C85CE27\tMA-M\tSYNERGY SYSTEMS AND SOLUTIONS\tIN",
    ]
)


def test_normalize_mac_accepts_common_formats():
    assert normalize_mac("f4:f5:d8:11:22:33") == "F4F5D8112233"
    assert normalize_mac("F4-F5-D8-11-22-33") == "F4F5D8112233"
    assert normalize_mac("f4f5.d811.2233") == "F4F5D8112233"
    assert normalize_mac("f4f5d8") is None
    assert normalize_mac("") is None


def test_lookup_ma_l():
    info = lookup("F4:F5:D8:11:22:33", SMALL_DB)
    assert info["vendor"] == "Google, Inc."
    assert info["registry"] == "MA-L"
    assert info["vendorCountry"] == "US"
    assert info["addressType"] == "universal"


def test_lookup_prefers_longest_prefix():
    info = lookup("70:B3:D5:12:34:56", SMALL_DB)
    assert info["vendor"] == "Tiny Sensor SAS"
    assert info["registry"] == "MA-S"
    assert info["prefix"] == "70B3D5123"
    assert lookup("70:B3:D5:99:00:00", SMALL_DB)["registry"] == "MA-L"


def test_lookup_ma_m():
    assert lookup("C8:5C:E2:7A:00:01", SMALL_DB)["vendor"] == "SYNERGY SYSTEMS AND SOLUTIONS"


def test_lookup_flags_randomized_mac():
    info = lookup("DA:A1:19:00:00:01", SMALL_DB)
    assert info["locallyAdministered"] is True
    assert info["addressType"] == "random_or_local"
    assert info["vendor"] is None


def test_auto_multicast_suggests_ble_random_static():
    info = lookup("f9:a5:c9:6b:3c:21", SMALL_DB)
    assert info["addressType"] == "multicast"
    assert info["bleInterpretation"]["type"] == "random_static"
    assert "Bluetooth LE" in info["note"]


def test_bluetooth_random_subtypes():
    cases = {
        "F9:A5:C9:6B:3C:21": "random_static",
        "5A:00:00:00:00:01": "resolvable_private",
        "1A:00:00:00:00:01": "non_resolvable_private",
        "9A:00:00:00:00:01": "reserved",
    }
    for mac, expected in cases.items():
        info = lookup(mac, SMALL_DB, "bluetooth")
        assert info["addressType"] == "ble_random", mac
        assert info["bleRandom"]["type"] == expected, mac


def test_bluetooth_public_address_keeps_vendor():
    info = lookup("F4:F5:D8:11:22:33", SMALL_DB, "bluetooth")
    assert info["addressType"] == "public"
    assert info["vendor"] == "Google, Inc."


def test_wifi_transport_has_no_ble_interpretation():
    assert "bleInterpretation" not in lookup("F9:A5:C9:6B:3C:21", SMALL_DB, "wifi")


def test_lookup_unknown_and_invalid():
    assert lookup("00:00:01:00:00:00", SMALL_DB)["vendor"] is None
    assert lookup("not-a-mac", SMALL_DB)["valid"] is False


def test_bundled_database_loads():
    db = get_database()
    assert len(db) > 40_000
    assert "IEEE" in db.source
    assert lookup("F4:F5:D8:00:00:00", db)["vendor"]


def test_vendor_summary_shapes():
    assert vendor_summary(None) is None
    assert vendor_summary("DA:A1:19:00:00:01") == {"name": None, "addressType": "random_or_local"}
    assert vendor_summary("F4:F5:D8:00:00:00")["registry"] == "MA-L"
    assert vendor_summary("F9:A5:C9:6B:3C:21", transport="bluetooth") == {
        "name": None,
        "addressType": "ble_random",
        "bleRandomType": "random_static",
    }


@respx.mock
async def test_oui_lookup_tool_does_not_call_wigle_search():
    respx.get(f"{wigle_client.WIGLE_BASE}/stats/user").mock(return_value=httpx.Response(200, json={"success": True}))
    async with Client(mcp) as client:
        result = await client.call_tool("oui_lookup", {"macs": ["F4:F5:D8:00:00:00", "DA:A1:19:00:00:01"]})
    data = result.data
    assert data["resultCount"] == 2
    assert data["results"][0]["vendor"]
    assert data["results"][1]["addressType"] == "random_or_local"
    assert len(respx.calls) == 1  # only the startup credential check


@respx.mock
async def test_network_search_results_are_vendor_enriched():
    respx.get(f"{wigle_client.WIGLE_BASE}/stats/user").mock(return_value=httpx.Response(200, json={"success": True}))
    respx.get(f"{wigle_client.WIGLE_BASE}/network/search").mock(
        return_value=httpx.Response(
            200,
            json={"success": True, "totalResults": 1, "results": [{"netid": "F4:F5:D8:00:00:01", "ssid": "x"}]},
        )
    )
    async with Client(mcp) as client:
        result = await client.call_tool("network_search", {"ssid": "x"})
    assert result.data["results"][0]["vendor"]["registry"] == "MA-L"
