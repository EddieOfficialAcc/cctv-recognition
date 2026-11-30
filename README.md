# CCTV Recognition

Development starter for the retail CCTV health and visual anomaly inspection
system described in the project requirements. It contains a React, TypeScript,
Vite and Tailwind CSS frontend and a Python FastAPI backend.

## Structure

- `frontend/` - web application.
- `backend/app/` - FastAPI application.
- `backend/tests/` - backend tests.

The Best Mart 360-inspired interface keeps RetailVision as the product name.
It opens on **Monitoring overview**, centered on periodic,
LLM-powered camera inspections: schedule fresh Dahua and Hikvision snapshots, inspect them
with the configured vision model, then review the findings. The overview
refreshes service readiness, enabled schedules, the next planned check (Hong
Kong time), and recent capture batches every ten seconds. These indicators
describe automation readiness, not live camera health. Capture completion
does not imply that AI review is complete.

Use **Automatic AI checks** to manage schedules. In **Inspection center**,
start a manual capture of configured Dahua and Hikvision cameras or review capture and
AI progress. An unlimited manual capture follows the separate automatic analysis setting;
starting it does not necessarily start AI review.
The center opens on AI review for capture batches, which include current
scheduled checks; capture details and legacy daily runs remain available.
Links from schedule history open capture progress.
The capture report and AI results link each camera channel to its saved snapshot.
They show shop name and company from the current camera configuration, not
historical values; missing or conflicting details are left blank.
Use quick search in either report to filter by shop name or an exact channel
number, together with the result filter. Numeric searches match channel numbers;
shop-name searches use the current shop details.
**Recognition records** provides searchable findings, evidence and operator
review with notes. Manual screenshot upload remains available there as a
secondary, one-off inspection tool. Individual records or all records can be
permanently deleted after confirmation; delete all ignores active filters.
Deletion also removes stored recognition evidence, checks, reviews, approved
baselines and corresponding AI results and comparison evidence. Delete all also
clears queued, in-progress, failed and previously orphaned AI results, even if
no recognition records remain; in-flight model requests cannot be recalled,
but their results are discarded. Capture archives remain available, and new
captures or explicitly re-queued analysis can create new results. The SQL
database and the archive queue are separate stores; if a deletion is interrupted
or reports a storage error, retry it. Delete all can also clear orphaned results
when no recognition records remain. One vision API request analyzes the
screenshot and optional burst frames and approved baseline. Automation is
opt-in and is never enabled by visiting the overview. Recorder behavior must
be verified before enabling capture. The health endpoint checks the API
process, not any camera or database.

The authenticated **Camera configuration** tab displays a read-only,
paginated selection of current `dbo.cctv_config` fields for all brands. Brand,
region and company filters can be combined; they filter the database before
pagination. This tab reads the existing table and does not import or sync the
workbook.
Use **Refresh** to reload it; the tab does not poll automatically. It shows
only whether both credentials are present, never the username or password.
The application database login requires SELECT permission on `dbo.cctv_config`.

### Recorder snapshots

Manual batches and scheduled checks select `DAHAU` and `HIKVISION` rows in
`dbo.cctv_config` and request channels 1 through `cam_qty`. Dahua uses its CGI
snapshot endpoint; Hikvision uses ISAPI. Both use HTTP Digest authentication
and the port embedded in `internal_ip` (default 81). The separate `port` field
is not used for capture.

The backend uses each row's `admin_name` and `admin_password` when present,
falling back to `admin` and the respective private
`SCHEDULED_INSPECTION_DAHAU_PASSWORD` or
`SCHEDULED_INSPECTION_HIKVISION_PASSWORD` setting. At least one shared password
must be configured to start batches or enable schedules. Never commit passwords.
Rows with missing credentials, invalid counts or missing addresses are reported
as skipped; capture failures are reported per channel. A rejected login stops
further attempts on that recorder.

Use **Inspection center** to start a batch or inspect its saved results. Manual
batches default to both brands; the capture dialog can restrict a batch to
Dahua or Hikvision. This selection does not change scheduled checks. Use
the optional maximum channel count to attempt the first eligible channels in shop-code
order and automatically queue successfully saved images for AI review, regardless of the
manual automatic-analysis setting. Excluded channels are omitted unless rechecked; failed
captures are not replaced, so the number of saved images can be lower than requested.
This limited capture requires configured vision credentials and does not change schedules.
Use **Automatic AI checks** to configure schedules in Hong Kong time. The web
backend must stay running; `SNAPSHOT_ANALYSIS_WORKER_ENABLED=false` disables
both its AI worker and scheduler. Manual batches and scheduled checks save JPEGs
and reports under `camera-snapshots/batches` (or
`SCHEDULED_INSPECTION_SNAPSHOT_DIR`) on the backend host. Sharing a SQL Server
database does not share these files between backend deployments. The automatic analysis setting controls
AI review of future unlimited manual batches; limited captures and scheduled reviews queue analysis. A
single-camera capture in **Camera configuration** is archived separately and
can also be downloaded in the browser.

For a completed or interrupted capture batch, **Inspection center → Snapshot
AI review → Select snapshots for AI review** searches its saved images by shop
code, current shop name, camera name, channel, or batch recorder number. Select
individual images or all matching images, then queue them for review; the
cameras are not recaptured. Shop names come from current configuration, while
camera names are those in the capture report (often a channel label). Already
queued images are not analyzed again; use **Retry failed analyses** for failed
jobs. The selection applies to one batch and does not change future schedules.
Selected IDs are validated against that batch before any are queued.

For a running batch, **Inspection center** can stop capture separately for each
brand. The current capture and download finish; unstarted channels for that
brand are marked stopped, while the other brand continues. The selected manual
or scheduled batch displays progress and outcome counts separately by brand.
Stopped and interrupted items do not count as processed; older items without
recorded brand information are shown separately rather than guessed. No new
SQL Server tables are needed. Stopping AI review
applies only to the selected batch or daily run: all reviews already in flight
finish, and queued or newly captured snapshots wait until review is resumed.
Saved snapshots and completed results are retained. Stopping one scheduled
occurrence does not disable future schedules.

The workbook is not automatically imported. Check network access, credentials,
camera compatibility, archive permissions and storage capacity before enabling
capture. HTTP does not encrypt snapshots; use a trusted network. API login
success does not guarantee that every recorder or channel supports snapshots.
Restrict the archive and confirm that sending images to the vision service is
approved. No new SQL tables are required specifically for Hikvision capture.

## Local development (Windows PowerShell)

Prerequisites: Node.js and npm supported by the Vite version in `frontend/`,
and Python 3.10 or later.

Start the backend from the project root:

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
Set-Location backend
.\.venv\Scripts\python -m uvicorn app.main:app --reload
```

In another terminal, start the frontend:

```powershell
Set-Location frontend
npm install
npm run dev
```

Open the URL printed by Vite (normally http://localhost:5173). Its development
server forwards `/api` requests to FastAPI at http://127.0.0.1:8000. API
documentation is available at http://127.0.0.1:8000/docs.

The entry screen requires an account. Set up SQL Server, the schema, and an
account as described below before signing in. For local HTTP development only,
set `AUTH_COOKIE_SECURE=false` in `backend\.env`. The default is `true` and
requires HTTPS, including in production.

## SQL Server connection

SQL Server on Linux uses the same SQL Server protocol as Windows. Install
Microsoft ODBC Driver 18 for SQL Server on the backend machine (Driver 17 also
works when selected with `DB_DRIVER`).

Create `backend/.env` and set the SQL Server host, database, SQL login and
password. The local file is ignored by Git and excluded from the Docker image.
Never place credentials in frontend code. Environment variables override the
file; it is loaded independently of the working directory.

```powershell
# From the project root, after creating and filling in backend\.env:
Set-Location backend
.\.venv\Scripts\python -m app.database
```

The check runs only `SELECT DB_NAME()` and verifies the selected database.
`GET /api/health/database` returns `{"status":"ok","database":"cctv_recognition"}`
when connected and HTTP 503 when configuration or connectivity fails.
`GET /api/health` remains an independent API liveness check.

Encryption is always enabled. `DB_TRUST_SERVER_CERTIFICATE=true` can be used
for a development server with a self-signed certificate, matching a database
client's "Trust Server Certificate" option. For production, configure a trusted
certificate and leave this setting `false`. Use a dedicated least-privilege
application login rather than `sa`, and rotate any password shared in chat.

If the server's SQL port is accessible directly, use its address and port in
`DB_HOST` and `DB_PORT`. An SSH tunnel configured in a database client is not
automatically available to the backend. If tunneling is required, run this in
a separate terminal with your SSH account (not the SQL login):

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:11433:localhost:1433 SSH_USER@SSH_HOST
```

Then set `DB_HOST=127.0.0.1` and `DB_PORT=11433` for the locally running backend.
Keep the SSH terminal open; enter its password interactively. Inside Docker,
`127.0.0.1` is the container itself, not the host or a database-client tunnel.

## Screenshot recognition & records

Use **LLM API settings** below **Automatic AI checks** to configure the shared
HTTPS endpoint, model or deployment, and API key. The backend uses the
OpenAI-compatible chat completions API and requires image inputs and JSON
responses. Choose `gpt-6.2-sol`, `gpt-6-luna`, or enter another model or
deployment name. Availability and compatibility depend on the configured
provider. Changes apply to new analyses, not requests already in progress.
The key is never returned to the browser. Changing the endpoint requires a new
key, to prevent forwarding the previous key to another service.

The settings and any key entered in the UI are stored unencrypted in
`vision-config.sqlite3` under `SCHEDULED_INSPECTION_SNAPSHOT_DIR` on the backend
host. Restrict access to that directory, its backups, and the backend account;
on Windows ensure its inherited ACL permits only trusted administrators and
the service account. All authenticated users can change these shared settings.
Multiple backend deployments need the same protected, persistent directory to
share settings. Environment variables `VISION_API_KEY`, `VISION_ENDPOINT`, and
`VISION_DEPLOYMENT` in `backend\.env` remain the initial defaults; a saved UI
configuration takes precedence, with the environment key used if no key was
saved. Never commit keys to Git.

Each upload sends the image, any additional burst frames, and the matching
approved baseline (if present) to the configured vision service. Confirm your
organization's data handling requirements before using real camera evidence.
No live API request is made during the automated tests.

After configuring SQL Server, explicitly apply the additive schema using a login
authorized to create tables and indexes:

```powershell
Set-Location backend
.\.venv\Scripts\python -m app.schema
```

This also creates `dbo.auth_users` and `dbo.auth_sessions`; the SQL statements
are in `backend/app/schema.sql` and can be run in a SQL Server client instead.
Create the first account interactively (use the application runtime login if it
has INSERT permission on `dbo.auth_users`):

```powershell
# From backend/, after applying the schema:
.\.venv\Scripts\python -m app.create_user operator
```

Enter and confirm a password of 12–256 characters at the prompts. Usernames are
case-insensitive and allow ASCII letters, numbers, `.`, `_` and `-` (1–64
characters). The command stores a salted scrypt hash, not the password. There
is no self-service registration or password reset. To disable an account, set
`is_active` to `0`; its existing sessions will immediately stop working.

Login creates an eight-hour server-side session with an HttpOnly, SameSite=Strict
browser-session cookie by default (browsers with session restore may retain it).
Selecting **Remember me for 30 days** instead creates a persistent cookie and
server-side session that expire 30 days after login, without extending on use.
Use this option only on a trusted device. Password autofill is handled by the
browser's password manager; the application never stores passwords in browser
storage. Both session types store only the token hash in `dbo.auth_sessions`,
with the choice in its `remember_me` column. Re-run `python -m app.schema` from
`backend/` before deploying this update; the additive migration defaults existing
sessions to `remember_me = 0` without changing their expiry.
The login API accepts an optional boolean `remember_me` (default `false`).
Sign-out deletes the current session, including remembered sessions.
Five failed attempts lock an account for
15 minutes. To revoke all sessions for an account, delete its rows in
`dbo.auth_sessions`. The runtime database login needs SELECT and UPDATE on
`dbo.auth_users`, and SELECT, INSERT and DELETE on `dbo.auth_sessions`.
Account creation additionally needs INSERT on `dbo.auth_users`. Keep schema
administration privileges separate from the runtime account. The application
does not provide roles, MFA, audit attribution, distributed IP rate limiting,
or account recovery. Restrict access to trusted users and networks.

This idempotent setup creates `dbo.recognition_records` (camera/shop metadata,
upload and optional capture times, overall result, review status/note/time,
analyzer version, and JPEG evidence), `dbo.recognition_checks` (one row per
signal, timestamp, and scene check), `dbo.recognition_burst_frames` (additional
burst evidence and duration), and `dbo.recognition_baselines` (baseline
approvals). It does not replace existing tables. Re-run the schema setup after
upgrading an existing deployment to add the burst and baseline tables.
Runtime operations require SELECT, INSERT, UPDATE and DELETE permissions on these
tables, not schema administration permissions. Evidence and all three check
results are inserted in one transaction; a failed save never returns success.

In the application, choose **Upload screenshot**, provide shop, camera and
region, and optionally enter the actual capture time in Hong Kong time.
JPEG, PNG and single-frame WebP images are accepted up to 10 MB and 20 MP.
Images are decoded and re-encoded as JPEG without original file metadata.
Upload and capture times are stored in UTC and displayed in Asia/Hong_Kong.
Screenshots are not automatically grouped into bursts or used as baselines.

The interface offers **English**, **Traditional Chinese (繁體中文)** and
**Simplified Chinese (简体中文)** using the header language selector. The choice
is saved in browser local storage and restored on reload. Labels, accessible
names, validation/error messages, current analyzer explanations and displayed
dates change language without modifying database values. All dates remain in
Hong Kong time. Shop/camera names, filenames, operator notes and explanations
from future/unknown analyzer versions remain as originally recorded.

For manual SQL setup, open `backend/app/schema.sql` in your SQL Server client
and execute it against the configured application database. The Python setup
command reads that same file, so both installation methods use one schema.
The script creates all four recognition tables only if absent, plus their
indexes and foreign keys. `NVARCHAR` metadata
supports both Traditional and Simplified Chinese. No SQL Server schema changes
happen merely by opening the UI or changing its language.

The `vision-llm-v2` analyzer requests signal, timestamp reading/comparison and scene
analysis in a single model call. A matching approved baseline is supplied for
scene comparison when available. Without a baseline, a scene pass is changed
to **Not assessed**; obvious visible problems can still be flagged. The model
can make mistakes and has not been validated against the project's accuracy
KPIs. Verify results against labeled representative images before operational
use and review the live feed; a single screenshot cannot verify freeze or
flicker. An unflagged record remains **Needs verification**, not certified
healthy. Model/service errors abort the upload rather than silently saving a
success-shaped result.

### Checking rules

Open **Checking rules** to view the shared signal criteria, scene criteria,
preferred timestamp corner and allowed clock drift. Choose **Edit rules**, make changes,
then **Save rules**. Criteria are sent to the vision model as written; do not
include secrets. **Reset draft to defaults** only changes the editor until saved.
Concurrent changes are rejected rather than overwriting another operator's
settings; reload the latest revision before saving again.

Rules apply to scheduled checks, on-demand batch reviews and manual uploads
when a new model analysis starts. Queued work that has not started uses the
latest rules. In-flight analyses, cached model results and saved recognition
records retain their original results. Saving rules does not change capture
schedules, channel exclusions, the model endpoint or credentials, and does not
trigger a model call or require a backend restart.

Settings persist in `checking-rules.sqlite3` under the configured snapshot
archive (`SCHEDULED_INSPECTION_SNAPSHOT_DIR`). The backend automatically creates
the local SQLite table; no additional SQL Server schema setup is required.
Keep this file with the persistent archive when deploying or backing up.
Before the first save, defaults use the current criteria, upper-right
preferred timestamp corner and `VISION_DRIFT_SECONDS` threshold (180 seconds unless
configured otherwise). Saved rules take precedence over that environment
threshold. Fixed safeguards remain: uncertain timestamp readings and missing
capture times never pass, LLM/server disagreements require manual review,
the 60-second threshold uncertainty band is retained,
and viewpoint comparison cannot pass without the appropriate reference.
Automated checks use a previous snapshot; without it, the scene check is
not assessed. Manual uploads use an approved baseline; without one, visible
problems can still be flagged but the scene check cannot pass.

### Optional manual burst checks (experimental)

Upload the first frame as the screenshot and choose 5–9 additional frames in
**Additional burst frames**. Name the additional files in capture order; the
interface sorts them by filename. Supply the actual elapsed time between the
first and last frame, from 1.5 to 2 seconds. Additional frames must each be
at most 1 MB, have the same dimensions as the first image, and use the accepted
image formats. All frames and the duration are saved with the record in one
transaction and can be reviewed in the record drawer.

All frames are included in the same model request. Burst analysis is
experimental; it may miss faults or mistake a stationary scene or lighting
changes for a fault. It cannot verify capture timing or prove a stream healthy.

### Baseline approval

In a record's review drawer, use **Load current baseline** to see the latest
approved reference for that camera. To approve the record's first image as a
new reference, choose **Approve this screenshot as baseline** and confirm.
Each approval is appended to the database; it references the original evidence
rather than replacing it. The current reference is the most recently approved
one for the exact region, shop code and camera name, including letter case.
It is not necessarily an image from yesterday.
Use consistent camera names across uploads.

Approval is not attributed to an authenticated user and the UI has no approval
history view. Access must be restricted to trusted operators. Subsequent
manual uploads include the approved baseline in the vision request. Automated
checks do not use it as their previous comparison.

Automated recognition records instead compare the most recent earlier saved
capture for the same recorder and channel, including capture-only batches.
There is no maximum age. The review drawer shows the current
capture and the exact comparison image and capture time used. An unavailable,
changed or invalid comparison is marked not assessed; older analysis records
are not reanalyzed. Existing batch reports with recorder identities are indexed
when the worker starts. Legacy scheduled captures made before this update and
old batch reports without recorder identities cannot reliably be matched.
The capture index and the exact comparison evidence are stored in the archive's
`analysis.sqlite3`; back it up with the JPEGs and retain it with the reports.
The comparison image is selected once and retained across retries.

### Timestamp verification

The vision model checks the preferred corner selected in **Checking rules**
(upper-right by default) in the current screenshot first. If no camera timestamp
overlay is found there, it also checks the other corners, including the upper-left
used by some Hikvision cameras. Conflicting or uncertain overlays are not
assessed. No separate OCR library is used. In the same call, the LLM receives
the actual snapshot capture time normalized to Hong Kong time (UTC+8), allowed
drift and 60-second uncertainty band. It compares the full visible date and
time against this reference and returns `within`, `outside` or `not_assessed`.
Capture metadata must never be
used to guess unreadable digits. Upload time is never substituted.

The backend independently validates the normalized `YYYY-MM-DD HH:MM:SS`
reading and calculates its difference from the actual capture time. An LLM/server
disagreement never passes: a server-verified out-of-range time remains flagged;
other disagreements are **Not assessed**. Both require manual review. The record
shows the reading, capture time, signed server-calculated difference (camera minus
capture time), LLM comparison, configured threshold and reason. Older records
without an LLM comparison remain readable and are not reanalyzed.
The default drift threshold is
180 seconds, initially configurable with `VISION_DRIFT_SECONDS` and editable in
**Checking rules**. Since the form captures time to the minute, results
within 60 seconds of the threshold are **Not assessed**. Missing capture time
and unsupported or unreadable timestamps are also **Not assessed**. The
model's reading can be wrong and requires manual verification. A still image
cannot establish that the camera clock is advancing. Existing records retain
their original results and do not have the new evidence details.

The table includes evidence thumbnails, shop/region, upload time, individual
check statuses, overall result and operator review. Filters and pagination run
on the server; summary cards cover all records, not just the filtered page.
Operators can acknowledge, mark a false positive, or return a record to
unreviewed. Notes and the latest review time are retained without changing the
original recognition findings. There is no authenticated reviewer identity or
historical review audit trail yet.

API endpoints:

- `POST /api/recognitions`: multipart screenshot and metadata.
- `GET /api/recognitions`: search, outcome, region, review-status and pagination.
- `GET /api/recognitions/{id}`: saved record and individual checks.
- `GET /api/recognitions/{id}/evidence`: JPEG evidence, with no-store caching.
- `GET /api/recognitions/{id}/burst`: frame count and supplied burst duration.
- `GET /api/recognitions/{id}/burst/{index}`: additional JPEG frame, numbered
  from 1 after the primary evidence frame.
- `GET /api/recognitions/{id}/baseline`: latest baseline for the same camera;
  returns HTTP 404 when none exists.
- `POST /api/recognitions/{id}/baseline`: append an approval for that record's
  primary evidence as the camera baseline.
- `PATCH /api/recognitions/{id}/review`: review status and optional note.

Missing schema/configuration and database errors produce HTTP 503 and an
explicit UI error; there is no in-memory or mock-data fallback. Invalid uploads
return HTTP 422. Vision configuration, API and response failures return HTTP
502 and the record is not saved. Nginx allows a 20 MB multipart request; direct backend
deployments should configure an equivalent ingress request-size limit.

## Linux Docker deployment

The frontend and backend run in separate containers. The existing
`sqlserver-db` container remains independent; Compose does not create, stop,
or delete it. Restrict port 8080
to trusted internal users or a VPN and configure HTTPS at a trusted ingress.
Do not expose it directly to the internet. Also restrict the already
published SQL Server port 1433 using appropriate network controls.

Install Docker Engine, a recent Docker Compose plugin supporting `up --wait`,
Git and curl on the Linux server. The examples below assume the existing
SQL Server container is named `sqlserver-db`, SSH uses port 22, and the
deployment account can use Docker. Docker access grants host-level privileges;
use a dedicated, trusted account. Clone this repository on the server for
initial setup, and run the following from the clone's root:

```sh
sudo install -d -o "$USER" -m 700 /opt/cctv-recognition
sudo install -d -o "$USER" -m 700 /opt/cctv-recognition/releases
umask 077
if [ ! -e /opt/cctv-recognition/backend.env ]; then
  install -m 600 /dev/null /opt/cctv-recognition/backend.env
fi
# Configure /opt/cctv-recognition/backend.env privately before deployment.
```

Set `DB_HOST=sqlserver-db`, `DB_PORT=1433`, and the database name and dedicated
SQL login credentials in that file. Create the database and application login
in SQL Server first; the application does not create them. The file stays
outside the release directory and Git. Compose parses its env file, so quote
values as needed according to Compose env-file syntax. With certificate
validation enabled, the server certificate must be trusted by the backend
container and valid for `sqlserver-db`; alternatively use a DNS name matching
the certificate and reachable on the shared network. Set
`DB_TRUST_SERVER_CERTIFICATE=true` only when accepting the security risks of a
self-signed certificate on a trusted network.

Create a dedicated network and attach the existing SQL container once:

```sh
docker network create cctv-sql
docker network connect cctv-sql sqlserver-db
```

If the network or connection already exists, inspect it with
`docker network inspect cctv-sql` instead of creating it again. Reattach SQL
Server if its container is replaced. The backend joins this network as well
as the private application network; SQL Server's published host port is not
used by the application. Neither the database nor its volumes are managed by
this Compose project.

Build and start the application:

```sh
export BACKEND_ENV_FILE=/opt/cctv-recognition/backend.env
docker compose -p cctv-recognition -f compose.yaml -f compose.server.yaml up -d --build --wait
docker compose -p cctv-recognition -f compose.yaml -f compose.server.yaml ps
curl -fsS http://127.0.0.1:8080/api/health/database
```

The database health check verifies connectivity, not the recognition schema.
Apply `backend/app/schema.sql` to the application database using an authorized
SQL client before using uploads, and grant the runtime login SELECT, INSERT and
UPDATE and DELETE on the four recognition tables and the authentication permissions
described above. Alternatively, run the schema command
in a one-off container with a separately provisioned administrator env file:

```sh
BACKEND_ENV_FILE=/secure/path/schema-admin.env docker compose -p cctv-recognition \
  -f compose.yaml -f compose.server.yaml run --rm --no-deps backend python -m app.schema
```

Keep that file restricted and remove it when no longer needed. Reapply the
additive schema when a release requires it; deployment does not run schema
changes automatically. Back up the database before upgrades.
Create an application account interactively with
`docker compose -p cctv-recognition -f compose.yaml -f compose.server.yaml run --rm --no-deps backend python -m app.create_user operator`.
Keep `AUTH_COOKIE_SECURE=true` and access the app through HTTPS.

Visit the application through the HTTPS ingress on the restricted internal network.
Nginx serves the frontend and proxies `/api/` to the backend; only the frontend
port is published by Compose. For logs or shutdown, run the same Compose command
with `logs -f` or `down` instead of `up ...`. `down` does not stop the
independently managed SQL Server container. The API liveness check is
`/api/health`; `/api/health/database` checks database connectivity.

### GitHub Actions CI

The workflow runs backend tests, frontend lint/build/localization tests and
builds both Docker images on pull requests and pushes to `main`. It does not
deploy the application.

## Checks

```powershell
# From backend/
.\.venv\Scripts\python -m unittest discover -s tests

# From frontend/
npm run lint
npm run build

# Localization tests (Node.js 22.18+ or 24+ with native TypeScript support):
node --test tests\localization.test.mjs
```

## Security

The local `Project Description/` and `Sample Camera Photos/` directories are
ignored by Git because they may contain sensitive device information or
imagery. Do not commit credentials, connection inventories or camera images.
Use a secrets manager or environment vault and read-only device accounts when
device integration is implemented.
