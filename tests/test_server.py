"""Offline unit tests for gmaps-mcp (no network / no API key needed)."""

import asyncio

from src.gmaps_mcp import server


def test_dur_to_min():
    assert server._dur_to_min("780s") == 13
    assert server._dur_to_min("30s") == 0  # rounds 0.5 -> 0 (banker's) is fine; just no crash
    assert server._dur_to_min(None) is None


def test_hhmm():
    assert server._hhmm("2026-06-05T18:03:00+02:00") == "18:03"
    assert server._hhmm(None) is None


def test_waypoint_variants():
    assert server._waypoint("50.0875,14.4213") == {"location": {"latLng": {"latitude": 50.0875, "longitude": 14.4213}}}
    assert server._waypoint("place_id:ChIJabc") == {"placeId": "ChIJabc"}
    assert server._waypoint("Anděl") == {"address": "Anděl"}


def test_fmt_route_transit_and_walk():
    route = {
        "duration": "900s",
        "distanceMeters": 3200,
        "legs": [
            {
                "steps": [
                    {"travelMode": "WALK", "staticDuration": "180s"},
                    {
                        "travelMode": "TRANSIT",
                        "transitDetails": {
                            "transitLine": {"nameShort": "22", "vehicle": {"type": "TRAM"}},
                            "stopCount": 5,
                            "headsign": "Bílá Hora",
                            "stopDetails": {
                                "departureStop": {"name": "Anděl"},
                                "arrivalStop": {"name": "Národní třída"},
                                "departureTime": "2026-06-05T18:03:00+02:00",
                                "arrivalTime": "2026-06-05T18:11:00+02:00",
                            },
                        },
                    },
                ]
            }
        ],
    }
    out = server._fmt_route(route)
    assert out["duration_min"] == 15
    assert out["distance_m"] == 3200
    assert out["departure"] == "18:03"
    assert out["arrival"] == "18:11"
    assert out["transfers"] == 0
    modes = [leg["mode"] for leg in out["legs"]]
    assert "WALK" in modes and "TRAM" in modes


def test_tools_registered():
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert {"plan_journey", "geocode_place", "reverse_geocode"} <= names
