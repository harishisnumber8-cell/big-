# CLAUDE.md

Storm-damage alerts for Arkansas contractors (roofers, siding, restoration). When hail or high wind hits a customer's service area, they get an SMS heads-up while the storm is active and an email + SMS summary when it ends: affected ZIPs, max hail size, max wind, and how many buildings were hit. Customers pay a monthly subscription (Local $99 / 3 counties, Pro $199 / 15 counties, Statewide $399).

Product plan: https://claude.ai/artifact/MsZpZ1fHYijpCa19q9iz8P. The MVP was built in four phases (PRs #1 to #4, all merged). `README.md` documents each phase in detail; read it before changing a phase's code.

## Stack

- Python 3 + PostgreSQL/PostGIS (`postgis/postgis:16-3.4` via `docker-compose.yml`)
- `psycopg` 3 with plain SQL. No ORM, no migration tool.
- `numpy` + `eccodes` to read NOAA MRMS GRIB2 hail grids
- `requests` for every outside API (NOAA, Iowa Environmental Mesonet, NWS, Stripe, Twilio). No vendor SDKs.
- FastAPI + uvicorn for the web app; HTML is built inline in `storm/web.py` (no templates, no JS build), Leaflet + OpenStreetMap tiles for the map
- Email over SMTP (SES or Postmark), SMS over Twilio's REST API

## Layout

| Path | What it is |
| --- | --- |
| `db/schema.sql` | Every table. Idempotent (`IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`): re-run it to upgrade a database |
| `db/load_reference.sql`, `db/build_counts.sql`, `db/check_counts.sql` | Phase 1: load counties, ZIPs, buildings; count buildings per ZIP and per 0.01° grid cell; gate check |
| `scripts/load_reference.sh` | Downloads Census TIGER + FEMA USA Structures and runs the phase 1 SQL end to end |
| `storm/mrms.py` | MRMS 30-min max hail (MESH) → Arkansas cells ≥ 0.75 in |
| `storm/reports.py` | Ground reports (IEM LSRs) and NWS warnings |
| `storm/events.py` | Groups hail + reports into storm events, closes them, scores per ZIP |
| `storm/alerts.py` | Matches events to customers' ZIPs and thresholds, records then sends alerts |
| `storm/notify.py` | Email/SMS senders; print instead of send when credentials are unset |
| `storm/web.py` | Signup + Stripe Checkout, customer dashboard (`/c/<token>`), event map, CSV, Stripe webhook |
| `storm/__main__.py` | CLI: `replay YYYY-MM-DD`, `live`, `alerts` |
| `tests/` | pytest; `conftest.py` provides the `db` fixture |

Hail cells share the 0.01° ids used by `grid_cell`, so "buildings under a storm" is a join, not a polygon overlay. Keep it that way.

## Run and test

```sh
docker compose up -d db
export DATABASE_URL=postgresql://storm:storm@localhost:5432/storm
pip install -r requirements-dev.txt
psql "$DATABASE_URL" -f db/schema.sql
pytest                                  # DROPS and recreates all tables: use a scratch database
python -m storm replay 2025-04-02       # load a past UTC day
CONTACT_EMAIL=you@example.com python -m storm live   # latest data + alerts; cron every 2-5 min
DEV_NO_BILLING=1 uvicorn storm.web:app --reload      # web app without Stripe
```

Without `DATABASE_URL`, the DB tests skip rather than fail; say so when reporting test results. When adding a table, also add it to `TABLES` in `tests/conftest.py`.

## Conventions

- Keep it small: plain functions, plain SQL, standard library first. Don't add a dependency for a few lines.
- Schema changes go into `db/schema.sql` as idempotent statements, never as a separate migration file.
- Known limits are marked in code as `# shortcut: <limit>, <when to upgrade>` (`-- shortcut:` in SQL). `grep -rn "shortcut:"` lists the open ones.
- Alerts are inserted into `alert` before sending so overlapping runs never double-send; failed sends keep their error and are not retried. Don't break this.
- The customer dashboard is an unguessable token link: never put billing or contact details on it.
- All config comes from environment variables; secrets live in `.env` (gitignored), never in the repo.
- Times are UTC in the database and CLI.

## Environment variables

| Variable | Used by |
| --- | --- |
| `DATABASE_URL` | everything |
| `CONTACT_EMAIL` | NWS/IEM User-Agent (`storm/reports.py`) |
| `BASE_URL` | links in alerts and Stripe redirects (default `http://localhost:8000`) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `FROM_EMAIL` | email |
| `TWILIO_SID`, `TWILIO_TOKEN`, `TWILIO_FROM` | SMS |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_LOCAL`, `STRIPE_PRICE_PRO`, `STRIPE_PRICE_STATEWIDE` | billing |
| `DEV_NO_BILLING=1` | local only: signup skips Stripe |
| `STRUCTURES_URL`, `DATA_DIR` | `scripts/load_reference.sh` |

## Still to do before launch (owner)

The code is done for the MVP; these are setup steps the owner has to do:

1. **Stripe**: create three monthly prices (Local $99, Pro $199, Statewide $399), set `STRIPE_PRICE_*`, `STRIPE_SECRET_KEY`, and a webhook to `<BASE_URL>/stripe/webhook` for `checkout.session.completed` and `customer.subscription.deleted` (gives `STRIPE_WEBHOOK_SECRET`).
2. **Twilio**: account + sending number (A2P 10DLC registration for US texting), set `TWILIO_*`.
3. **Email sender**: verify a domain in Amazon SES or Postmark, set `SMTP_*` and `FROM_EMAIL`.
4. **Server**: a host with PostGIS, `uvicorn storm.web:app` behind HTTPS at `BASE_URL`, and cron running `python -m storm live` every 2 to 5 minutes.
5. **Arkansas data load**: run `scripts/load_reference.sh` on the owner's machine or the server. Cloud Claude sessions can't reach census.gov or FEMA (proxy 403), so this can't be done from there. On the first real load, check the `shortcut:` notes in `db/load_reference.sql` (FEMA field names) and `db/check_counts.sql` (2% tolerance).

After setup: replay a known Arkansas hail day (`python -m storm replay`) to sanity-check events and counts, and verify the IEM LSR parameters on the first networked run (see the `shortcut:` in `storm/reports.py`).
