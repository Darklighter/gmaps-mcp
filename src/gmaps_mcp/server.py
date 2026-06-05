"""Google Maps MCP server.

Read-only MCP exposing exactly the Google Maps Platform features the Hermes agent needs
for Prague public-transport routing:

  * plan_journey   — A→B transit itinerary (Routes API computeRoutes, travelMode=TRANSIT)
  * geocode_place  — place/address name → coordinates (Geocoding API)
  * reverse_geocode — coordinates → address (Geocoding API; for a Telegram location pin)

Design notes (mirrors the Hermes gramps-mcp conventions):
  * Python + httpx → honours HTTP_PROXY/HTTPS_PROXY natively, so when the gateway spawns
    this as a stdio child with those vars set, egress to *.googleapis.com routes through
    the orchestrator Squid allowlist. No global-agent shim.
  * Tools return COMPACT, already-parsed JSON (total duration, per-leg mode/line/stops),
    not the raw Routes/Geocoding payload.
  * All three tools are GET/POST reads → no destructive surface.

Auth: Routes uses the `X-Goog-Api-Key` + `X-Goog-FieldMask` headers; Geocoding uses `key=`.
Entrypoint: `python -m src.gmaps_mcp.server stdio` (run from the repo root).
"""

from __future__ import annotations

import os
import sys
from typing import Any

import httpx
from mcp.server.fastmcp import FastMCP

ROUTES_BASE = os.environ.get("GMAPS_ROUTES_BASE", "https://routes.googleapis.com").rstrip("/")
GEOCODE_BASE = os.environ.get("GMAPS_GEOCODE_BASE", "https://maps.googleapis.com").rstrip("/")
LANGUAGE = os.environ.get("GMAPS_LANGUAGE", "ru-RU")
REGION = os.environ.get("GMAPS_REGION", "cz")
HTTP_TIMEOUT = float(os.environ.get("GMAPS_TIMEOUT", "20"))

# Routes API field mask — request only what the compact parser needs.
_FIELD_MASK = ",".join(
    [
        "routes.duration",
        "routes.distanceMeters",
        "routes.legs.duration",
        "routes.legs.steps.travelMode",
        "routes.legs.steps.staticDuration",
        "routes.legs.steps.transitDetails",
    ]
)

mcp = FastMCP("gmaps")


def _api_key() -> str:
    key = os.environ.get("GOOGLE_MAPS_API_KEY", "").strip()
    if not key:
        raise RuntimeError("GOOGLE_MAPS_API_KEY is not set (Google Cloud → Routes API + Geocoding API enabled).")
    return key


def _dur_to_min(value: Any) -> int | None:
    """Convert a Routes duration ('780s') to whole minutes."""
    if isinstance(value, str) and value.endswith("s"):
        try:
            return round(int(value[:-1]) / 60)
        except ValueError:
            return None
    if isinstance(value, (int, float)):
        return round(value / 60)
    return None


def _hhmm(iso: Any) -> str | None:
    if isinstance(iso, str) and "T" in iso:
        return iso.split("T", 1)[1][:5]
    return None


def _waypoint(place: str) -> dict[str, Any]:
    """A Routes waypoint from a name, a 'lat,lon' string, or a 'place_id:...' token."""
    p = place.strip()
    if p.startswith("place_id:"):
        return {"placeId": p.split(":", 1)[1]}
    parts = p.split(",")
    if len(parts) == 2:
        try:
            lat, lon = float(parts[0]), float(parts[1])
            return {"location": {"latLng": {"latitude": lat, "longitude": lon}}}
        except ValueError:
            pass
    return {"address": p}


def _fmt_route(route: dict[str, Any]) -> dict[str, Any]:
    legs = route.get("legs") or []
    out_legs: list[dict[str, Any]] = []
    transit_legs = 0
    first_dep: str | None = None
    last_arr: str | None = None
    for leg in legs:
        for step in leg.get("steps") or []:
            mode = step.get("travelMode")
            if mode == "TRANSIT":
                td = step.get("transitDetails") or {}
                line = td.get("transitLine") or {}
                vehicle = ((line.get("vehicle") or {}).get("type")) or ((line.get("vehicle") or {}).get("name"))
                stop = td.get("stopDetails") or {}
                dep_t = _hhmm(stop.get("departureTime"))
                arr_t = _hhmm(stop.get("arrivalTime"))
                if first_dep is None:
                    first_dep = dep_t
                if arr_t:
                    last_arr = arr_t
                transit_legs += 1
                out_legs.append(
                    {
                        "mode": vehicle or "TRANSIT",
                        "line": line.get("nameShort") or line.get("name"),
                        "from": (stop.get("departureStop") or {}).get("name"),
                        "to": (stop.get("arrivalStop") or {}).get("name"),
                        "stops": td.get("stopCount"),
                        "headsign": td.get("headsign"),
                        "departure": dep_t,
                        "arrival": arr_t,
                    }
                )
            elif mode == "WALK":
                out_legs.append({"mode": "WALK", "duration_min": _dur_to_min(step.get("staticDuration"))})
    return {
        "duration_min": _dur_to_min(route.get("duration")),
        "distance_m": route.get("distanceMeters"),
        "departure": first_dep,
        "arrival": last_arr,
        "transfers": max(0, transit_legs - 1),
        "legs": out_legs,
    }


@mcp.tool()
async def plan_journey(
    from_place: str,
    to_place: str,
    time: str | None = None,
    arrive_by: bool = False,
) -> list[dict[str, Any]]:
    """Plan a public-transport journey A→B in Prague and return compact itineraries.

    `from_place`/`to_place` may each be a place/address name (e.g. "Anděl"), a
    "lat,lon" string (e.g. a Telegram pin → use as origin), or "place_id:...".
    `time` is an RFC3339 timestamp (e.g. "2026-06-05T17:00:00Z"); omit for "now".
    `arrive_by=True` treats `time` as the desired ARRIVAL time, else departure.

    Each itinerary: total duration (min), distance, departure/arrival (HH:MM), number of
    transfers, and per-leg detail (mode = SUBWAY/TRAM/BUS/WALK, line, from/to stop, stops).
    """
    body: dict[str, Any] = {
        "origin": _waypoint(from_place),
        "destination": _waypoint(to_place),
        "travelMode": "TRANSIT",
        "computeAlternativeRoutes": True,
        "languageCode": LANGUAGE,
        "units": "METRIC",
    }
    if time:
        body["arrivalTime" if arrive_by else "departureTime"] = time
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": _api_key(),
        "X-Goog-FieldMask": _FIELD_MASK,
    }
    url = f"{ROUTES_BASE}/directions/v2:computeRoutes"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        resp = await client.post(url, json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    routes = data.get("routes") or []
    if not routes:
        return []
    return [_fmt_route(r) for r in routes]


async def _geocode(params: dict[str, Any]) -> list[dict[str, Any]]:
    params = {**params, "key": _api_key(), "language": LANGUAGE, "region": REGION}
    url = f"{GEOCODE_BASE}/maps/api/geocode/json"
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        resp = await client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()
    out: list[dict[str, Any]] = []
    for r in (data.get("results") or [])[:5]:
        loc = ((r.get("geometry") or {}).get("location")) or {}
        out.append(
            {
                "address": r.get("formatted_address"),
                "lat": loc.get("lat"),
                "lon": loc.get("lng"),
                "place_id": r.get("place_id"),
                "types": r.get("types"),
            }
        )
    return out


@mcp.tool()
async def geocode_place(query: str) -> list[dict[str, Any]]:
    """Resolve a place/address name to coordinates + formatted address (Prague/CZ biased).

    Returns up to 5 candidates with lat/lon and a place_id (which can be passed to
    plan_journey as "place_id:<id>"). Use to turn a user's place name into coordinates.
    """
    return await _geocode({"address": query})


@mcp.tool()
async def reverse_geocode(lat: float, lon: float) -> list[dict[str, Any]]:
    """Resolve a coordinate (e.g. a Telegram location pin) to the nearest address(es)."""
    return await _geocode({"latlng": f"{lat},{lon}"})


def main() -> None:
    transport = sys.argv[1] if len(sys.argv) > 1 else "stdio"
    mcp.run(transport=transport)


if __name__ == "__main__":
    main()
