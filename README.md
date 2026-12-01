# Arkansas storm-damage alerts

Storm alerts for Arkansas contractors. Plan: https://claude.ai/artifact/MsZpZ1fHYijpCa19q9iz8P

## Phase 1: reference data

Loads Arkansas counties, ZIPs (Census ZCTAs) and every building (FEMA USA Structures) into PostGIS, then precomputes building counts per ZIP and per 1 km MRMS grid cell. Later phases count buildings under a hail swath with these tables.

| File | What it does |
| --- | --- |
| `db/schema.sql` | Tables: `county`, `zip_area`, `structure`, `grid_cell` |
| `db/load_reference.sql` | Copies raw downloads into those tables, drops buildings under 400 sq ft |
| `db/build_counts.sql` | Assigns each building to a ZIP, county and grid cell, fills counts |
| `db/check_counts.sql` | Phase 1 gate: counts must add up to the buildings loaded |
| `scripts/load_reference.sh` | Runs the whole load end to end |

### Run it

You need Docker, `psql` and GDAL (`ogr2ogr`). On a Mac: `brew install gdal libpq`.

```sh
docker compose up -d db
export DATABASE_URL=postgresql://storm:storm@localhost:5432/storm
# Arkansas zip from https://gis-fema.hub.arcgis.com/pages/usa-structures
export STRUCTURES_URL='<link to the Arkansas download>'
scripts/load_reference.sh
```

Downloads go to `data/` (the national ZCTA file is about 500 MB) and are reused on later runs.

### Tests

```sh
pip install -r requirements-dev.txt
DATABASE_URL=postgresql://storm:storm@localhost:5432/storm pytest
```

The tests drop and recreate the reference tables, so point them at a scratch database.

## Phase 2: storm pipeline

| File | What it does |
| --- | --- |
| `storm/mrms.py` | Reads NOAA MRMS 30-minute max hail (MESH) and keeps every Arkansas 1 km cell with hail of 0.75 in or more |
| `storm/reports.py` | Ground storm reports (hail, wind, damage) from Iowa Environmental Mesonet, NWS severe thunderstorm and tornado warnings |
| `storm/events.py` | Groups hail and reports into storm events (within ~10 km and 45 min), closes a storm 60 min after its last hail, then scores it per ZIP: max hail, max wind, buildings under 1, 1.5 and 2 in hail |
| `python -m storm` | `replay YYYY-MM-DD` loads a past UTC day; `live` ingests the latest data (run every 2 to 5 minutes from cron) |

Hail cells use the same 0.01 degree ids as `grid_cell`, so buildings under a storm come from a join, not a polygon overlay.

```sh
pip install -r requirements.txt
psql "$DATABASE_URL" -f db/schema.sql   # adds the phase 2 tables
python -m storm replay 2025-04-02
CONTACT_EMAIL=you@example.com python -m storm live   # NWS asks for a contact in the User-Agent
```

A replay closes all of that day's storms at the end of it, so a storm that runs past midnight UTC shows up as two events.

## Phase 3: alerts

| File | What it does |
| --- | --- |
| `storm/alerts.py` | Matches storms to each customer's ZIPs. Sends one heads-up SMS while a storm is active and one summary email + SMS when it closes |
| `storm/notify.py` | Email over SMTP (works with Amazon SES or Postmark), SMS through Twilio. Prints instead of sending when no credentials are set |

A customer gets alerts when hail at or above `min_hail_in` (default 1 in) or wind at or above `min_wind_mph` (default 60) hits at least `min_buildings` (default 10) buildings in their ZIPs, for storms that start after they signed up. Each alert is recorded before it is sent, so overlapping runs never send twice. A failed send is kept with its error and not retried.

Add a customer (a signup page comes in phase 4):

```sql
INSERT INTO customer (name, email, phone, zips)
VALUES ('Acme Roofing', 'owner@acme.example', '+15015551234', '{72201,72202,72205}');
```

To send for real, set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `FROM_EMAIL`, `TWILIO_SID`, `TWILIO_TOKEN` and `TWILIO_FROM`. `python -m storm live` sends alerts after each run; `python -m storm alerts` sends any that are due.

## Phase 4: web app and billing

`storm/web.py` (run with `uvicorn storm.web:app`) serves:

| Page | What it shows |
| --- | --- |
| `/signup` | Company, email, mobile, plan (Local $99 / 3 counties, Pro $199 / 15 counties, Statewide $399) and a county picker, then Stripe Checkout |
| `/c/<token>` | The customer's storms from the last 12 months that met their thresholds |
| `/c/<token>/events/<id>` | Hail swath map, per-ZIP table, CSV download |
| `/stripe/webhook` | Turns alerts on when checkout completes and off when the subscription is cancelled |

Each customer's dashboard is a private link (`token`), and every summary alert links to its storm page. Anyone holding the link can view it, so it carries no billing or contact details.

Settings: `BASE_URL`, `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, and one Stripe price per plan: `STRIPE_PRICE_LOCAL`, `STRIPE_PRICE_PRO`, `STRIPE_PRICE_STATEWIDE`. In Stripe, point a webhook at `<BASE_URL>/stripe/webhook` for `checkout.session.completed` and `customer.subscription.deleted`. For local testing without Stripe, set `DEV_NO_BILLING=1`.

## Phase 5: pilot readiness

| What | Where |
| --- | --- |
| Deploy the whole thing: database, schema upgrade, web app, and the live pipeline every 2 minutes | `Dockerfile`, `docker-compose.yml`, `.env.example` |
| Contractors change counties (within their plan), mobile number, hail/wind/building thresholds and text quiet hours | `/c/<token>/settings` |
| Quiet hours: texts are held overnight and sent once quiet hours end; email always goes out | `storm/alerts.py` |
| Free pilot accounts without Stripe | `python -m storm add-pilot` |

### Run on a server

```sh
cp .env.example .env    # fill in passwords and keys
docker compose --profile app up -d --build
docker compose --profile app run --rm web python -m storm add-pilot "Acme Roofing" owner@acme.example --phone 5015551234 --counties Pulaski,Saline
```

The web app listens on `127.0.0.1:8000`: put an HTTPS proxy such as Caddy in front of it at `BASE_URL`. Load the Arkansas reference data once with `scripts/load_reference.sh` (see phase 1) against the same database. `docker compose up -d db` still starts only the database for local development.
