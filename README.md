# African Bamboo Dashboard

A full-stack web application with a Next.js frontend, Django REST Framework backend, and PostgreSQL database, orchestrated with Docker Compose.

## Tech Stack

| Layer    | Technology                                            |
| -------- | ----------------------------------------------------- |
| Frontend | Next.js 15 (App Router, Turbopack), React 19, Tailwind CSS 4, Axios |
| Backend  | Django 4.2, Django REST Framework 3.16, SimpleJWT, drf-spectacular |
| Database | PostgreSQL 13 (ltree extension)                       |
| Infra    | Docker Compose                                        |

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) and [Docker Compose](https://docs.docker.com/compose/install/)

## Getting Started

Follow these steps in order on a fresh install. Steps 3–5 apply to every environment (local, test, production). Skip them and the app looks like it runs, but parts of it stay empty.

### 1. Configure environment

```bash
cp .env.example .env
```

At minimum, set `SECRET_KEY`, `SESSION_SECRET` (generate each with `openssl rand -hex 32`) and `NEXT_PUBLIC_MAPBOX_TOKEN`. The other variables have working defaults. See the comments in [.env.example](.env.example).

### 2. Start the services

```bash
docker compose up -d
```

The backend applies database migrations on startup.

### 3. Seed default data (required)

```bash
docker compose exec backend python manage.py seed_field_settings
```

This seeds the standard plot-detail fields (enumerator, farmer, father's name, etc.). Without it, the **Detail Fields** tab in **Forms → Configure** shows *"No field settings available. Run the seed command first."* and you can't map detail fields. The command is idempotent, so you can safely run it again after every deploy.

### 4. Create the first admin

Users sign in with their KoboToolbox credentials. A new user starts as **pending** and can't sign in until an admin approves them. To create the first admin, register a superuser with the **same email as your KoboToolbox account**:

```bash
docker compose exec backend python manage.py createsuperuser
```

Then sign in to the dashboard with your KoboToolbox credentials. The login matches the email, links your Kobo account, and activates you as admin. From then on you can invite and approve other users from the dashboard.

> If your Kobo account has no email set, the login can't match it and your account stays pending. To fix it, sign in at `/admin/` with the superuser email and password you just created, open **System users**, and set your Kobo user's status to **Active**.

### 5. Register and configure a form

1. Go to **Forms**, enter the KoboToolbox asset UID, and click **Register**.
2. Click **Configure** and map the fields in the **Plot Structure**, **Detail Fields** and **Farmer Fields** tabs.
3. Click **Sync** to pull submissions and generate plots.

### Services

`docker compose up` starts the following services:

| Service  | URL                       | Description             |
| -------- | ------------------------- | ----------------------- |
| Frontend | http://localhost:3000     | Next.js application     |
| Backend  | http://localhost:8000     | Django REST API         |
| API Docs | http://localhost:8000/api/docs/ | Swagger UI         |
| PgAdmin  | http://localhost:5050     | Database management UI  |

PgAdmin credentials: `dev@akvo.org` / `password`

## Local Kobo Mock

For local development without a KoboToolbox account, `kobo-mock/` is a
small fake Kobo server (Go, ~8 MB image). It is opt-in through a compose
profile:

```bash
docker compose --profile kobo-mock up -d --build
```

Log in to the dashboard with **KoboToolbox Server URL**
`http://localhost:8090` and a user from `kobo-mock/data/users.json`
(`admin` / `Test#123`, or `newuser` / `Test#123`, which lands as pending
so you can try the approval flow). To make `admin` a dashboard admin on a
fresh database, create the superuser with the same email first:
`docker compose exec backend python manage.py createsuperuser` with
`admin@localapp.test`.

Login matches a dashboard user by Kobo username **and** server URL. If
your dashboard user is already linked to another Kobo account (you have
logged in with real Kobo before), logging in to the mock creates a second,
pending user instead. Either approve that user from your existing admin
session, or point your user at the mock (this unlinks it from real Kobo
until you point it back):

```bash
docker compose exec backend python manage.py shell -c "from api.v1.v1_users.models import SystemUser; SystemUser.objects.filter(email='you@example.org').update(kobo_username='admin', kobo_url='http://localhost:8090')"
```

Then register the sample form `aMockBambooPlots01` under **Forms**, map
Plot Structure (polygon `plot_boundary`, region `region`, sub-region
`woreda`, plot name `farmer_name`, `father_name`) and click **Sync**.

### Data

```
kobo-mock/data/
  users.json                 # [{username, password, name, email}]
  <asset_uid>/               # one folder per form; folder name = asset uid
    asset.json               # Kobo asset detail; needs "content": {survey, choices}
    submissions.json         # array of Kobo submission records
    attachments/<file>       # files named by _attachments[].media_file_basename
```

- Each submission needs `_id` (unique), `_uuid` and `_submission_time`.
  `_validation_status` is optional; leave it `{}` for pending.
- In `_attachments` write only `uid`, `media_file_basename`, `mimetype`,
  `question_xpath`; the mock fills in the download URLs.
- Files are read once at start: any change (a new form, a removed or
  edited submission) takes effect only after
  `docker compose restart kobo-mock`. If a file is invalid the mock exits;
  `docker compose logs kobo-mock` names the file and the problem.
- Real Kobo responses can be pasted in as they are
  (`/api/v2/assets/<uid>/?format=json` and its `data.json` results).

### Writes and reset

Approve, reject and edit in the dashboard update the mock **in memory**,
so a later Sync keeps them. `docker compose restart kobo-mock` throws
those changes away and serves the files again. A Sync after a restart
puts local approval states and edited fields back to the files' values;
Plot IDs and rejection history already created locally stay.

To stop the stack including the mock, pass the profile so the mock is
stopped too: `docker compose --profile kobo-mock down`.

## Planting & Carbon Figures

The Planting & carbon tab reads `frontend/src/data/planting.json`, an
aggregate (no personal data) rebuilt from AB's single master workbook
`AB_Akvo_Master_Data.xlsx`. That workbook is the agreed interface between
AB and Akvo — AB keeps it in a fixed shape (four named Excel tables) and
emails the whole file whenever the dashboard needs updating. The full
contract is in [`docs/v31_planting_kpis_from_master_workbook_plan.md`](docs/v31_planting_kpis_from_master_workbook_plan.md).

### Refreshing the figures (every 3–6 months)

When AB sends a new workbook:

1. **Drop the file into `storage/`**, keeping its exact name
   `AB_Akvo_Master_Data.xlsx`. `STORAGE_PATH` (default `./storage`) is a
   persistent, git-ignored volume, so the file — which holds personal
   data (farmer names, phones, GPS) — never enters git and survives
   restarts.

2. **Regenerate** `planting.json`. The command reads the workbook from
   `STORAGE_PATH` and writes the new JSON to **stdout**. Capture it to a
   temp file and move it into place only if the run succeeds, so a stopped
   run leaves the last good `planting.json` untouched (never redirect
   straight onto `planting.json` — the shell would empty it before the
   command runs):

   ```bash
   # make the current committed file readable inside the container
   cp frontend/src/data/planting.json storage/planting.prev.json
   docker compose exec -T backend python manage.py build_planting_kpis \
     --baseline storage/planting.prev.json > /tmp/planting.json \
     && mv /tmp/planting.json frontend/src/data/planting.json
   ```

   `--baseline` is the current committed file (copied into `storage/` so
   the container can read it); the run **stops** if a KPI moves more than
   25% from it. For a deliberately large change (e.g. a new cohort) drop
   `--baseline` and pass `--allow-large-change` instead — one of the two
   is required. `--storage-file NAME` reads a different file under
   `STORAGE_PATH` (or an absolute path). The validation report (dropped
   and flagged rows) prints to stderr.

3. **Review the JSON diff** and the stderr report, commit `planting.json`
   with the release, verify on staging, then promote to production. Each
   run **replaces** all figures; it is a snapshot, not an append.

### What the command checks

It recomputes every KPI from the tables (never from AB's typed totals) and
validates per the spec:

- **Stops the run** (leaving the last good `planting.json` in place, via
  the temp-file-then-`mv` step above) on a missing table or required
  column, more than 10% of a table's rows failing, or — when `--baseline`
  is given — a KPI swinging more than 25% from it. Use
  `--allow-large-change` instead of `--baseline` when a big jump is
  expected (e.g. a new cohort).
- **Drops and reports** rows with a broken KPI value (duplicate key,
  `survived > planted`, future date, missing/invalid monitoring date on an
  included visit, a non-numeric figure, out-of-range plot size, unknown
  cohort).
- **Warns but keeps** rows with gaps that don't corrupt a KPI (provisional
  IDs, blank gender, an included survival visit whose `plot_id`/`farmer_id`
  matches no planting record — so AB can reconcile the ID).

## Access to Finance Data

The Access to finance tab shows only when `A2F_ENABLED=True` in the
backend environment **and** a workbook has been imported; otherwise
`/api/v1/a2f/metrics/` returns 404 and the tab is hidden. Compose
defaults the flag to `False`; set it in `.env` and recreate the backend
(`docker compose up -d backend`). On servers it comes from the Vault
secret per environment.

Each import replaces all finance data. Locally, import the dummy
workbook:

```bash
docker compose exec backend python manage.py import_a2f \
  api/v1/v1_a2f/tests/fixtures/a2f_dummy.xlsx
```

For a real file, put it in `storage/` (git-ignores `.xlsx`) and pass
`/app/storage/<file>.xlsx`. In a deployed environment, `kubectl cp` the
file into the backend pod and run the command there. The workbook needs
the sheets `cooperatives`, `members`, `loans`, `parcels` and
`parameters` (with `data_as_of`), with headers exactly as in the
client's template; see
`docs/v30_access_to_finance_dashboard_plan.md` §3.2.

## Project Structure

```
├── frontend/          # Next.js 15 application
│   └── src/app/       # App Router pages and layouts
├── backend/           # Django project
│   ├── african_bamboo_dashboard/   # Project settings and root URLs
│   ├── utils/                      # Shared utilities (kobo_client, polygon, encryption)
│   └── api/v1/
│       ├── v1_init/               # Health-check / init endpoints
│       ├── v1_users/              # Auth & user management (JWT, Kobo login)
│       └── v1_odk/                # ODK data (forms, submissions, plots)
├── database/
│   ├── docker-entrypoint-initdb.d/ # DB initialization SQL
│   └── script/                     # Utility scripts (e.g., dump-db.sh)
├── docker-compose.yml              # Service definitions
└── docker-compose.override.yml     # Dev overrides (ports, pgadmin)
```

## Development

### Frontend

Commands run inside the `frontend/` directory:

```bash
yarn dev       # Start dev server with Turbopack
yarn build     # Production build
yarn lint      # Run ESLint + Prettier checks
```

### Backend

Commands run inside the `backend/` directory:

```bash
python manage.py migrate                 # Apply database migrations
python manage.py seed_field_settings     # Seed default detail fields (idempotent)
python manage.py createsuperuser         # Create admin user (use your Kobo email)
python manage.py runserver 0.0.0.0:8000  # Start dev server
```

Code quality:

```bash
black .        # Format Python code
isort .        # Sort imports
flake8         # Lint (max line length: 80)
```

Run tests:

```bash
docker compose exec backend ./test.sh   # Full test suite with coverage
```

### Database

Dump the database:

```bash
docker compose exec -T db pg_dump --user akvo --clean --create --format plain african_bamboo_dashboard > database/docker-entrypoint-initdb.d/001-init.sql
```

## API

- **Versioning**: URL-path based (`/api/v1/...`)
- **Authentication**: JWT via SimpleJWT (12h access / 7d refresh tokens)
- **Pagination**: LimitOffset (default page size: 10)
- **Schema**: OpenAPI 3.0 auto-generated at `/api/schema/`
- **Documentation**: Interactive Swagger UI at `/api/docs/`

### Authentication (KoboToolbox)

All API requests (except login) require a Bearer token. Obtain one by logging in with your KoboToolbox credentials:

```bash
curl -X POST http://localhost:8000/api/v1/auth/login \
  -H "Content-Type: application/json" \
  -d '{
    "kobo_url": "https://kf.kobotoolbox.org",
    "kobo_username": "your_username",
    "kobo_password": "your_password"
  }'
```

Use the returned `token` as a Bearer token:

```
Authorization: Bearer <token>
```

### ODK API — Forms & Sync

The ODK API acts as a local proxy/cache for KoboToolbox:

1. **Register a form** by its KoboToolbox `asset_uid`
2. **Configure field mappings** to map form fields to plot attributes
3. **Trigger sync** to fetch submissions and auto-generate plots
4. **Query locally** — list, filter, and approve/reject submissions

#### Register a Form

```bash
curl -X POST http://localhost:8000/api/v1/odk/forms/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{ "asset_uid": "aYRqYXmmPLFfbcwC2KAULa", "name": "Bamboo Plot Survey" }'
```

#### Configure Field Mappings

Fetch available fields from KoboToolbox:

```bash
curl http://localhost:8000/api/v1/odk/forms/aYRqYXmmPLFfbcwC2KAULa/form_fields/ \
  -H "Authorization: Bearer <token>"
```

Save mappings (comma-separated for multi-value fields):

```bash
curl -X PATCH http://localhost:8000/api/v1/odk/forms/aYRqYXmmPLFfbcwC2KAULa/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "polygon_field": "consent_group/consented/boundary_mapping/Open_Area_GeoMapping",
    "region_field": "region",
    "sub_region_field": "woreda",
    "plot_name_field": "consent_group/consented/First_Name,consent_group/consented/Father_s_Name"
  }'
```

#### Sync Submissions

```bash
curl -X POST http://localhost:8000/api/v1/odk/forms/aYRqYXmmPLFfbcwC2KAULa/sync/ \
  -H "Authorization: Bearer <token>"
```

Response:

```json
{
  "synced": 42,
  "created": 42,
  "plots_created": 42,
  "plots_updated": 0
}
```

Sync automatically creates/updates a Plot for each Submission using the configured field mappings.

### ODK API — Submissions & Approval

List submissions:

```bash
curl "http://localhost:8000/api/v1/odk/submissions/?asset_uid=aYRqYXmmPLFfbcwC2KAULa" \
  -H "Authorization: Bearer <token>"
```

Approve or reject a submission:

```bash
# Approve (approval_status: 1)
curl -X PATCH http://localhost:8000/api/v1/odk/submissions/<uuid>/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{ "approval_status": 1 }'

# Reject (approval_status: 2) — reason_category is required
curl -X PATCH http://localhost:8000/api/v1/odk/submissions/<uuid>/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{ "approval_status": 2, "reason_category": "polygon_error", "reason_text": "Polygon too small" }'
```

Approval status: `null` = Pending, `1` = Approved, `2` = Rejected.

Rejection categories: `polygon_error`, `overlap`, `duplicate`, `other`.

### ODK API — Plots

Plots are auto-generated during sync. They cannot be created manually (POST returns 405).

List plots with filters:

```bash
# By form
curl "http://localhost:8000/api/v1/odk/plots/?form_id=aYRqYXmmPLFfbcwC2KAULa" \
  -H "Authorization: Bearer <token>"

# By approval status
curl "http://localhost:8000/api/v1/odk/plots/?status=pending" \
  -H "Authorization: Bearer <token>"
```

Update plot geometry:

```bash
curl -X PATCH http://localhost:8000/api/v1/odk/plots/<uuid>/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{
    "polygon_wkt": "POLYGON((38.7 9.0, 38.8 9.0, 38.8 9.1, 38.7 9.1, 38.7 9.0))",
    "min_lat": 9.0, "max_lat": 9.1, "min_lon": 38.7, "max_lon": 38.8
  }'
```

Find overlapping plots by bounding box:

```bash
curl -X POST http://localhost:8000/api/v1/odk/plots/overlap_candidates/ \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{ "min_lat": 9.0, "max_lat": 9.1, "min_lon": 38.7, "max_lon": 38.8 }'
```

### Exported Shapefile — Polygons Not Visible in QGIS

If polygons don't appear after opening an exported Shapefile in QGIS, the plots may be spread across distant geographic regions. QGIS zooms to fit the full extent, making small polygons invisible at that scale.

To verify: open the attribute table, right-click a row, and select **Zoom to Feature** — the polygon should appear.

### API Endpoint Summary

| Method | Endpoint | Description |
| ------ | -------- | ----------- |
| POST | `/api/v1/auth/login` | Login with KoboToolbox credentials |
| GET | `/api/v1/odk/forms/` | List registered forms |
| POST | `/api/v1/odk/forms/` | Register a new form |
| GET | `/api/v1/odk/forms/{asset_uid}/` | Get form detail |
| PATCH | `/api/v1/odk/forms/{asset_uid}/` | Update form (field mappings) |
| DELETE | `/api/v1/odk/forms/{asset_uid}/` | Remove a form |
| GET | `/api/v1/odk/forms/{asset_uid}/form_fields/` | List available KoboToolbox fields |
| POST | `/api/v1/odk/forms/{asset_uid}/sync/` | Sync submissions from KoboToolbox |
| GET | `/api/v1/odk/submissions/` | List submissions (`?asset_uid=` filter) |
| GET | `/api/v1/odk/submissions/{uuid}/` | Get submission detail |
| PATCH | `/api/v1/odk/submissions/{uuid}/` | Update approval status and notes |
| GET | `/api/v1/odk/submissions/latest_sync_time/` | Latest sync time (`?asset_uid=` required) |
| GET | `/api/v1/odk/plots/` | List plots (`?form_id=`, `?status=` filters) |
| GET | `/api/v1/odk/plots/{uuid}/` | Get plot detail |
| PATCH | `/api/v1/odk/plots/{uuid}/` | Update plot (geometry) |
| DELETE | `/api/v1/odk/plots/{uuid}/` | Delete a plot |
| POST | `/api/v1/odk/plots/overlap_candidates/` | Find overlapping plots |
| GET | `/api/v1/settings/telegram/` | Get Telegram notification config |
| PUT | `/api/v1/settings/telegram/` | Update Telegram notification config |
| GET | `/api/v1/settings/telegram/groups/` | List Telegram groups visible to the bot |

## Telegram Notifications

When a plot is rejected, the system can send notifications to Telegram groups after the rejection syncs to KoboToolbox.

### Setup

1. **Create a bot** — message [@BotFather](https://t.me/BotFather) on Telegram, send `/newbot`, and follow the prompts. Copy the bot token.

2. **Add the bot to your group(s)** — add the bot to the Telegram group(s) you want to receive notifications, then send at least one message in each group so the bot can see it. A new group appears in the dropdown only after a message has been posted in it and Re-sync is clicked.

3. **Configure via the UI** — go to **Settings > Telegram** in the dashboard:
   - Enable notifications
   - Paste the bot token and click the refresh button to load available groups
   - Add a row per group, pick the group, and pick the regions it covers (leave empty for *All regions*)
   - Save

   Alternatively, configure via environment variables in `.env`:

   ```env
   TELEGRAM_ENABLED=True
   TELEGRAM_BOT_TOKEN=<your_bot_token>
   ```

   DB settings (saved via the UI) override environment variables.

4. **Fetch groups via API** (optional) — if you prefer the CLI:

   ```bash
   # List groups the bot can see
   curl "http://localhost:8000/api/v1/settings/telegram/groups/" \
     -H "Authorization: Bearer <token>"

   # Or with a specific bot token
   curl "http://localhost:8000/api/v1/settings/telegram/groups/?bot_token=<your_bot_token>" \
     -H "Authorization: Bearer <token>"
   ```

   Response:

   ```json
   [
     { "id": "-100123456789", "title": "AB Oromia", "type": "supergroup", "member_count": 12 },
     { "id": "-100987654321", "title": "AB Sidama", "type": "group", "member_count": 12 }
   ]
   ```

### How it works

- Rejections create a `RejectionAudit` record and dispatch a Kobo validation sync
- After successful Kobo sync, a Telegram notification is queued automatically
- Each rejection is sent to every group whose regions include the plot's region, plus every *All regions* group; if none covers it, the badge shows the notification as failed with the reason
- If `TELEGRAM_ENABLED=False` (default), no notifications are sent

### Upgrading from fixed supervisor/enumerator groups

Groups are managed only in Settings. The one-time `migrate` carries the old two groups over into group rows.

- Deployments that inject `TELEGRAM_SUPERVISOR_GROUP_ID` / `TELEGRAM_ENUMERATOR_GROUP_ID` into the container environment (e.g. Kubernetes secrets) must keep them until `migrate` has run once. After that they can be deleted.
- Local docker-compose no longer forwards these variables. A group configured only through `.env` is not carried over; re-add it in **Settings > Telegram** after upgrading. Groups saved earlier through the Settings UI are carried over regardless.

## Image Attachments

During sync, image attachments from KoboToolbox submissions are downloaded and stored locally in `storage/attachments/{submission_uuid}/`. This avoids requiring Kobo credentials for every image request.

### How it works

1. **Sync** triggers an async task (`download_submission_attachments`) for each submission with image attachments
2. Images are saved to `storage/attachments/{submission_uuid}/{att_uid}.{ext}`
3. The API returns signed URLs (`/storage/attachments/...?key=STORAGE_SECRET`) in submission `resolved_data`
4. **Nginx** serves files from `/storage/attachments/` directly, requiring a `key` query parameter

### EXIF Orientation Fix

Images uploaded via mobile devices often contain EXIF orientation metadata. During download, the system automatically applies EXIF transpose using Pillow so images display in the correct orientation.

To fix existing attachments that were downloaded before this feature:

```bash
# Preview what would be fixed
docker compose exec backend python manage.py fix_attachment_orientation --dry-run

# Fix all existing attachments (applies EXIF transpose locally, then re-downloads from Kobo large URL)
docker compose exec backend python manage.py fix_attachment_orientation

# Fix a single submission
docker compose exec backend python manage.py fix_attachment_orientation --submission-uuid <uuid>
```

### Configuration

Set `STORAGE_SECRET` in `.env` to control the key used for signed URLs. If not set, it defaults to `SECRET_KEY`.

```env
STORAGE_SECRET=your_secret_here
```

The nginx config (`nginx/conf.d/default.conf`) serves `/storage/attachments/` with a key check and 7-day cache headers.
