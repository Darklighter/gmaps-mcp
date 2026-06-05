# gmaps-mcp

Read-only [MCP](https://modelcontextprotocol.io) server exposing exactly the Google Maps
Platform features the **Hermes** agent needs for Prague public-transport routing:

| Tool | API | Purpose |
|------|-----|---------|
| `plan_journey(from_place, to_place, time?, arrive_by?)` | Routes (`computeRoutes`, `travelMode=TRANSIT`) | A→B transit itinerary: duration, transfers, per-leg mode/line/stops |
| `geocode_place(query)` | Geocoding | place/address name → coordinates + place_id |
| `reverse_geocode(lat, lon)` | Geocoding | coordinates (e.g. a Telegram pin) → address |

`from_place`/`to_place` accept a name (`"Anděl"`), a `"lat,lon"` string (a Telegram pin
used as origin), or `"place_id:<id>"`. Output is **compact** (parsed legs), not the raw
Routes payload.

Built for `roles/hermes_gmaps` in the private-servers IaC, mirroring the `gramps-mcp`
conventions: a Python/`httpx` **stdio** child of the gateway. `httpx` honours
`HTTP_PROXY`/`HTTPS_PROXY` natively, so egress to `*.googleapis.com` routes through the
orchestrator Squid allowlist with no shim.

## Config (env)

| Var | Required | Default |
|-----|----------|---------|
| `GOOGLE_MAPS_API_KEY` | **yes** | — (enable **Routes API** + **Geocoding API**, billing account required) |
| `GMAPS_LANGUAGE` | no | `ru-RU` |
| `GMAPS_REGION` | no | `cz` |
| `GMAPS_ROUTES_BASE` | no | `https://routes.googleapis.com` |
| `GMAPS_GEOCODE_BASE` | no | `https://maps.googleapis.com` |
| `GMAPS_TIMEOUT` | no | `20` (seconds) |

> **Cost:** Routes API Compute Routes has a 10,000-call/month free tier (Essentials SKU);
> a personal assistant stays well within it. A billing account is still required.

## Run

Requires [uv](https://docs.astral.sh/uv/). Entrypoint `python -m src.gmaps_mcp.server`
run **from the repo root** (src-layout):

```bash
uv sync
GOOGLE_MAPS_API_KEY=... uv run --no-sync python -m src.gmaps_mcp.server stdio
```

> **First-time setup:** generate the lockfile with `uv lock` and commit `uv.lock` — the
> Hermes role builds with `uv sync --frozen`, which requires it.

## Notes / caveats

* Validate the compact `plan_journey` parser against live Routes responses with a real
  key — transit `transitDetails` field names (`stopDetails.departureTime`,
  `transitLine.vehicle.type`, `stopCount`) are per the current Routes API; trim/adjust the
  field mask in `server.py` if Google's schema shifts.
* `time` must be RFC3339 (e.g. `2026-06-05T17:00:00Z`) and, for departures, in the future.

## Licence

MIT
