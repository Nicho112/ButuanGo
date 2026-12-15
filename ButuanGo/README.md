# ButuanGo — Web GIS Commuter Navigation System for DATSCO Routes

Full-stack build of the system described in Chapters 1–2 of the study:
Django 6 + Django REST Framework back end, Leaflet/OpenStreetMap front end, Dijkstra routing over a
weighted DATSCO graph, fare matrix, travel-time estimate, destination directory, role-based admin portal,
audit log and an accuracy-testing tool (route-match rate, MAE, RMSE).

## Run it (5 minutes)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser                       # becomes an Admin Staff account
python manage.py seed_sample                           # OPTIONAL demo network (UNVERIFIED sample data)
python manage.py runserver
```

* Commuter portal: http://127.0.0.1:8000/  (no sign-in)
* Staff portal: http://127.0.0.1:8000/admin-dashboard.html
* Tests: `python manage.py test` (31 back-end tests)

## IMPORTANT — data

The thesis chapters contain **no verified route geometry, stop lists or fares**. `seed_sample` creates a
**placeholder** network (approximate coordinates, invented stop sequences, formula-generated fares) so the system
can be demonstrated. Every sample record is flagged *unverified* and commuters see a warning banner until staff
replace the data through the admin portal and tick **Verified**. Do not present sample output as official DATSCO information.
Skip `seed_sample` to start empty.

Tunable assumptions (walking speed, transfer penalty, road-circuity factor, fallback fare formula, 20 % discount)
are in `butuango/settings.py` → `ROUTING`.

## How it maps to the study

| Study element | Implementation |
|---|---|
| ERD (Fig. 3), 9 entities | `transit/models.py` (staff_admins, audit_logs, boarding_stops, destination_areas, datsco_routes, route_stops, fare_matrix, graph_nodes, graph_edges) |
| Graph G=(V,E), w = d/v̄·60 + penalty | `transit/graph.py` (route segments, transfer links, walking links) |
| Dijkstra, ties → fewest transfers | `transit/routing.py` (cost = (minutes, transfers), binary heap) |
| Fare F(b,a), passenger categories | `transit/fares.py` (matrix → 20 % discount rule → labelled formula fallback) |
| Admin panel, hashed passwords, audit | staff portal + `transit/views.py` (PBKDF2, expiring tokens, throttled login) |
| Objective 5 metrics | Staff portal → *Routing & Accuracy* (`POST /api/admin/accuracy/`) |
| Privacy by design | commuter side needs no account; location is only sent when you use the route finder |

Roles: **Admin Staff** (everything incl. staff accounts) · **DATSCO** (edit data) · **CTTMD / LTFRB** (read-only).

## Deliberate deviations (documented honestly)

* **Database:** SQLite by default so it runs anywhere; set `DATABASE_URL=postgres://…` for PostgreSQL. Coordinates are
  stored as lat/lng (WGS84) instead of PostGIS geometry columns, so no GDAL install is needed.
* **Routing runs in Python** (Dijkstra with a heap) on the graph built from the database, not through pgRouting.
  The graph is also persisted to `graph_nodes` / `graph_edges` whenever data changes.
* **No A\*.** Figure 1 mentions an A* module, but the text and ethics section say Dijkstra only; this build follows the text.
* Straight-line distance × `CIRCUITY` approximates road length. Import road-following geometry later if available.
* No real-time vehicle tracking (out of scope per the study).

## API (JSON)

Public: `GET /api/meta/ routes/ stops/ destinations/ nearby/?lat&lng` · `POST /api/plan/`
`{"origin":{"lat":..,"lng":..}|{"stop_id":..}|{"destination_id":..},"destination":{…},"passenger_type":"Regular|Student|Senior|PWD"}`
Staff (token auth): `POST /api/auth/login/`, `/api/admin/{routes,stops,fares,destinations,staff,audit-logs}/`,
`PUT /api/admin/routes/<id>/stops/`, `GET /api/admin/overview/`, `POST /api/admin/graph/rebuild/`, `POST /api/admin/accuracy/`.

## Deploying

```bash
export DJANGO_SECRET_KEY='long-random-string' DJANGO_ALLOWED_HOSTS='your-domain' DATABASE_URL='postgres://…'
python manage.py migrate && gunicorn butuango.wsgi
```
Static front end is served by WhiteNoise. With a secret key set, `DEBUG` is off and HTTPS redirect/HSTS are enabled
(`DJANGO_SSL_REDIRECT=0` to disable behind a non-HTTPS proxy). Back up the database regularly.
