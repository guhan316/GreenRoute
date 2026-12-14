# GreenRoute

GreenRoute is a web-based, multi-objective logistics planning and fleet dispatch platform for Indian road logistics. It compares routes using travel time, estimated operating cost, and estimated CO₂ emissions, and supports delivery planning across multiple vehicles.

## Core capabilities

### Single-trip route planning
- Compare **Fastest**, **Balanced**, and **Greenest** recommendations.
- Score routes using travel time, fuel/electricity cost, and estimated CO₂.
- Adjust the Balanced objective weights.
- Search Indian addresses and landmarks with TomTom, or pin exact coordinates on the map.
- Show road alternatives and route geometry from the configured provider.
- Use TomTom traffic-aware routing when configured, with GraphHopper real-road routing as a fallback.
- For trips departing now, refresh traffic-aware results periodically when the TomTom provider is available.

### Multi-stop delivery planning
- Plan a depot and up to 12 delivery stops.
- Reorder stops, set delivery weights, and optionally return to the depot.
- Compare whole-trip strategies and inspect route legs on the map.
- Enforce the selected vehicle's payload capacity.

### Multi-fleet dispatch
- Manage up to 25 delivery orders and 10 vehicles in one optimization request.
- Assign orders to vehicles using Google OR-Tools CVRP.
- Enforce payload capacity, cargo compatibility, earliest delivery times, hard deadlines, driver shifts, and service duration.
- Use a GraphHopper road distance/time matrix when `GRAPHOPPER_API_KEY` is configured.
- Report planned arrival times, deadline status, vehicle utilization, estimated energy cost, and estimated CO₂.
- Display provider-returned route geometry on the fleet map when it is available.
- Keep draft orders and fleet records in the current browser's local storage. They are not yet synchronized across accounts or devices.

### Accounts and trip history
- Supabase magic-link authentication.
- Save and delete optimized trips.
- View trip history and a sustainability dashboard.
- Cloud history requires valid Supabase configuration and the relevant database policies/schema.

## Technology

- **Frontend:** React 19, Vite, Leaflet, OpenStreetMap tiles.
- **Backend:** Python, FastAPI, Pydantic.
- **Optimization:** Google OR-Tools.
- **Routing:** TomTom (traffic-aware routing and place search), GraphHopper (real-road fallback and fleet distance/time matrix).
- **Authentication and history:** Supabase Auth and PostgREST-backed persistence.

## Repository layout

```text
frontend/       React + Vite web application
backend/        FastAPI, routing, scoring, carbon estimates, OR-Tools dispatch
database/       SQL schema and database setup
.github/        CI workflow
```

## Local setup

### 1. Backend

Use Python 3.12 or a compatible supported Python version.

```bash
cd backend
python -m venv .venv
# Windows:
.venv\\Scripts\\activate
# macOS/Linux:
source .venv/bin/activate
pip install -r requirements.txt
```

Copy `.env.example` to `.env` and configure the providers you intend to use:

```env
TOMTOM_API_KEY=
GRAPHOPPER_API_KEY=
CORS_ORIGINS=http://localhost:5173
DEMO_FALLBACK_ENABLED=true
SUPABASE_URL=
SUPABASE_PUBLISHABLE_KEY=
```

Start the API:

```bash
uvicorn app.main:app --reload
```

The API is available at `http://localhost:8000`; interactive API documentation is at `http://localhost:8000/docs`.

### 2. Frontend

In a second terminal:

```bash
cd frontend
npm install
```

Copy `.env.example` to `.env`:

```env
VITE_API_BASE_URL=http://localhost:8000
VITE_SUPABASE_URL=
VITE_SUPABASE_PUBLISHABLE_KEY=
```

Start the web app:

```bash
npm run dev
```

Open the Vite URL shown in the terminal.

## Production configuration

Configure secrets in the hosting provider's environment-variable settings; do not commit provider API keys.

### Backend environment
- `TOMTOM_API_KEY`: enables TomTom place search and traffic-aware single-trip routing.
- `GRAPHOPPER_API_KEY`: enables real-road fallback routing and the multi-fleet road distance/time matrix.
- `CORS_ORIGINS`: comma-separated exact frontend origins, including the production domain and any required preview domain.
- `DEMO_FALLBACK_ENABLED`: controls whether synthetic/proxy demo behavior is allowed when real routing credentials are unavailable.
- `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY`: used by the backend persistence and vehicle-catalog clients.

### Frontend environment
- `VITE_API_BASE_URL`: deployed FastAPI base URL.
- `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`: Supabase browser client configuration.

After changing environment variables, redeploy the affected Vercel project. A deployment marked Ready confirms that the build/deployment completed; it does not by itself prove every provider, auth flow, or browser workflow works end to end.

## API overview

- `GET /health` — provider and service configuration status.
- `GET /api/vehicles` — built-in vehicle profiles.
- `GET /api/vehicle-catalog` — vehicle catalog.
- `GET /api/places/search` and `GET /api/places/reverse` — place search and reverse geocoding.
- `POST /api/routes/optimize` — single-trip route comparison.
- `POST /api/routes/multi-stop` — multi-stop delivery planning.
- `POST /api/dispatch/optimize` — multi-vehicle dispatch optimization.
- `POST /api/history/save`, `GET /api/history`, `DELETE /api/history/{run_id}` — authenticated trip history.
- `GET /api/dashboard` — authenticated sustainability dashboard.

## Verification

GitHub Actions runs:
1. Backend unit and API tests with demo-mode configuration.
2. A frontend production build.

These automated checks do not replace live acceptance testing with real routing credentials and a production browser session.

## Known limitations and interpretation

- Without `GRAPHOPPER_API_KEY`, multi-fleet assignment uses a clearly labelled great-circle distance proxy and estimated travel time; it is not a road-distance or road-ETA result.
- Fleet dispatch uses the latest matrix fetched for that request. It does not continuously monitor traffic or automatically re-optimize an active fleet. TomTom live-traffic refresh applies to the separate single-trip planner.
- EV battery range, state of charge, charging locations, and charging-stop scheduling are not modeled.
- Cost and CO₂ values are estimates based on the entered vehicle efficiency and energy prices. They do not include payload-dependent consumption, upstream fuel emissions, charging losses, vehicle manufacturing, or certified vehicle-specific factors. EV electricity emissions use the documented CEA FY 2022–23 grid factor currently configured in the dispatch calculation.
- Browser-local order/fleet drafts are not cloud-synced.
- Synthetic demo routes and distance proxies must never be presented as measured road distances, real ETAs, or live-traffic observations.
