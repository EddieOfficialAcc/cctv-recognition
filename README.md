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

The system also provides a weekly Monday 09:30 Hong Kong comparison board.
The overview shows the latest inspection and changed, not-assessed, and
no-baseline counts. Open **Comparison board** for server-filtered, progressively
loaded previous/current evidence and localized flagged reasons. Signal,
viewpoint, and timestamp filters can be combined without changing the window's
scroll position, including when no cameras match; use **Load more** as an
alternative to scrolling. After multiple pages are loaded, new results are
announced without replacing the list until **Reload** is selected. Evidence in
detail views can be enlarged, zoomed, rotated, and downloaded. The board does not
start capture or analysis, but its capture log can change channel exclusions.
The `counts` counters are independent: a flagged
camera can also be missing a baseline or need scene assessment.
**Changed** shows scene checks flagged against an available previous snapshot;
signal-only or timestamp-only issues, unassessed scenes, and missing baselines
are not confirmed scene changes. Its summary count uses the same definition.
**Flagged** includes issues in any check category. **All** includes every
completed analysis, including unflagged and unassessed results. Every view,
including shop search results, is ordered by shop and region, then by numeric
channel (1, 2, 3, ..., 10, 11) before pagination. Issue status never changes
channel order. Category filters and search further narrow the selected view.
The **Batch capture failures** button shows the whole batch's failure count
and opens its capture log with search, brand and issue filters cleared and the
result filter set to failed attempts. Search applies to shop code, camera name,
or channel in either view. The capture-log footer labels matching records when
search or capture filters are active; a shop search can reduce this count
without changing the button's whole-batch failure count.
Click the batch failure button again to return to all failed channels. Capture
progress links in the inspection center open the log for that specific batch
and selected status and brand. Capture failures are not proof that a camera is
physically absent; skipped and interrupted channels are separate statuses.

The shared capture log separates **Capture outcome** from **Camera health**.
Its columns follow the failed-channel workbook: shop name and number, region,
channel, camera name, recorder index, brand, failure category, recorded reason,
capture status, source, RTSP stream, coverage method and item ID. Camera
health, capture time and exclusion actions remain available. Shop name and
brand come from current configuration, may differ from the batch, and are
shown only when unambiguous. The brand filter uses the batch-recorded brand.
Saved evidence is labelled **Snapshot saved**, not healthy: an image can still
show video loss. Without a saved snapshot, health is **Unknown**; use the separate
image/AI review or verify the recorder rather than inferring offline status.
Channels blocked by an earlier authentication rejection are **Not attempted**,
not individual connection failures.

An issue-category filter distinguishes network/timeouts, RTSP errors, authentication,
authentication-blocked channels, snapshot API/channel-mapping errors, other
HTTP errors, invalid images, archive errors, configuration and exclusions.
Categories identify the recorded failure, not a proven root cause. In particular,
HTTP 400/404 does not establish that a camera is missing. Original error text
remains visible; unfamiliar historical messages are explicitly unclassified.
The item API adds derived `capture_status` and `capture_issue` fields, including
for older reports, and accepts an `issue` filter before pagination. Existing
`status` values, aggregate failure counts, evidence and exclusion rules are
unchanged; failure totals still include authentication-blocked channels.
No database migration or recapture is required. Historical failures are not
retried automatically; connection fallback for new captures is described below.

When `AUTO_INSPECTION_ENABLED=true`, the backend seeds exactly one managed
weekly schedule for Monday 09:30 Hong Kong time. The compose backend sets this
variable to `"true"`; local processes must set it in the process environment,
not in `backend/.env`. Invalid cron settings are logged and the seed marker is
not written, allowing the environment to be corrected later. If a managed
schedule is deleted, it is not recreated automatically; use
**Restore default policy** or `POST /api/review-schedules/default-policy`.
The restored schedule is paused if recorder or vision credentials are missing.
The scheduler performs one catch-up run within about 60 seconds if no success
has occurred for 7 days 12 hours or when starting after never establishing a
baseline, with at most one catch-up attempt per 24 hours.

Use **Automatic AI checks** to manage schedules. In **Inspection center**,
start a manual capture of configured Dahua and Hikvision cameras or review capture and
AI progress. An unlimited manual capture follows the separate automatic analysis setting;
starting it does not necessarily start AI review.
After confirming a manual capture, the center shows a preparation status until
the camera list and batch are ready, then opens the unified batch workspace. Recorder HTTP
clients are initialized only when their first capture starts, not for the entire
camera list before returning the batch.
The center opens on a **Batch library**, combining manual captures and current
scheduled checks, newest first. Filter by capture source, schedule, capture status
and Hong Kong date range; each scheduled occurrence remains a separate batch.
Batch cards show saved images, capture failures and AI progress.
Choose **Open batch** for a paginated, shop-grouped thumbnail gallery, including
images not yet queued for AI. Search by shop code, current shop name, camera,
channel or recorder; filter by AI status or flagged findings.
Switch to a table or open an image to browse previous/next snapshots across the
filtered batch, download evidence or review its recognition record.
Capture progress, AI queue controls and snapshots appear together without detail tabs.
AI status counts filter the gallery; batch retry and per-image retry refresh the same
queue summary and results. Targeted analysis has one entry point in the AI controls.
The collapsible **Capture log & channel settings** retains capture failures,
coverage details and channel exclusion controls, without duplicating snapshot
previews or recognition actions. Failed and skipped counts open the corresponding
brand's channels directly in this log, with recorded reasons shown prominently.
Capture reports are reviewed in the app; AI report downloads are unchanged.
The batch library lists the newest batches first and paginates on the server;
the snapshot gallery filters and paginates on the server
(six batches or 24 snapshots per page). The library can browse beyond the
latest 100 batches; the compact recent-batch selectors still show the latest 100,
plus the currently opened batch. Gallery previews can cross page boundaries.
The capture log loads only when expanded and defaults to failed and skipped
channels. Capture-result and brand filters apply before pagination; **View report**
opens all results. Legacy entries without a recorded reason are explicitly marked.

Snapshot browsing metadata, AI jobs, schedules and shared settings use the
configured SQL Server application database. The running application does not
open or create SQLite databases. Apply `backend/app/archive_schema.sql` before
deploying this version; see **SQL Server archive migration** below.
New report writes update this index; a durable pending-write journal repairs
an interrupted file/index update on subsequent reads. Existing batch reports
without legacy local databases are imported once on first use, without changing their images.
Large capture reports update only changed catalog items, with at most 500 items
per SQL statement in the same transaction. The batch summary is published last.
Once the initial catalog is imported, readers skip duplicate journal repairs
while another request holds the catalog lock, then query the committed index.
The pending-write journal is retained until its writer completes, so interrupted
file/index updates remain recoverable. No schema update is needed for this optimization.
For a large archive, pre-run the import from `backend/` before reopening browsing:

```powershell
.\.venv\Scripts\python -m app.snapshot_catalog
```

In Docker, run `python -m app.snapshot_catalog` in the backend container with
its normal snapshot volume mounted and SQL Server configured. Back up SQL Server
together with the snapshot archive, and keep all backend instances using the
same database and shared archive. Do not copy
additional historical batch directories into an already indexed live archive;
the one-time import is not a continuous directory watcher.
The full capture-report JSON API remains available to in-app review and targeted
AI selection without attachment/download headers. Operational report files and
SQL capture metadata are retained for history and recovery; there is no
download-only database storage to remove. New captures generate aspect-ratio-preserving WebP thumbnails
bounded by 480 x 360 pixels; older images generate and retain a thumbnail on
their first thumbnail request. Preview and download continue to use original
JPEG evidence. Thumbnail requests require authentication, and deleting all
records also clears the indexed batch metadata and generated thumbnails.

Use **Back to batches** beside **Refresh** at the top of any batch view to return
to the library without reloading the page or losing its filters and page.
The former date-based daily-run view has been removed; older daily runs are not
shown in the batch library, and the legacy run and item listing endpoints have
been removed. Their existing data, evidence and AI review APIs remain available.
Links from schedule history open capture progress.
The batch gallery shows shop name and company from the current camera
configuration, not historical values; missing or conflicting details are
left blank. Search saved snapshots by shop, camera or channel and filter by
AI status or flagged findings.
**Recognition records** provides cross-batch AI history, searchable by shop
code, current unambiguous shop name, camera or filename, with region and outcome
filters and links back to source batches. The API defaults to all history;
`latest_only=true` limits it to the most recent record per camera.
Only superusers can delete an individual record from this view; its batch
capture archive is retained. Use **Storage management** for batch or all-data
cleanup. One vision API request analyzes the
screenshot and optional burst frames. Automation is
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

### Operational branches

The backend refreshes the operational branch list at 08:00 Hong Kong time every
Monday to Friday, excluding Hong Kong public holidays. It catches up after a
restart on the same business day and makes at most one automatic attempt per
day; a superuser can refresh it at any time using **Operational branch sync**
in Camera configuration. The page shows the last successful refresh, shop count
and any refresh error. Expand the branch list to browse and search operational
and closed shops separately by code or name; the list reflects the last
successful refresh, including when a later refresh fails.

The branch API is paginated and returns both active and inactive branches.
Both are stored with their names, keyed by their exact shop code (including
leading zeroes). Only entries with `active=true` are eligible for manual
batches, scheduled captures and individual snapshots; shops missing from the
API are also skipped but are not classified as closed. The batch capture log
records skipped shops separately from channel exclusions. Long-running batches
re-read the stored list at most once per minute; captures already in progress
can finish.
This does not cancel AI reviews already queued for earlier snapshots or prevent
manual review of historical evidence.

Apply the updated `backend/app/archive_schema.sql` before deploying. Set
`BRANCH_API_TOKEN` in the backend environment; if omitted, the existing
`SUPPORT_TICKET_TOKEN` is used. `BRANCH_API_URL` optionally overrides
`http://192.168.1.198:8082/api/branches`. Do not commit tokens. The default
URL uses unencrypted HTTP, so use HTTPS or a trusted encrypted network path.
Restart the backend after changing the environment.
After upgrading from the earlier active-only list, refresh branches once to
populate names and closed shops; the list is unavailable until that succeeds.

Capture is blocked until the first successful refresh, if the latest refresh
fails, or if the last success predates the most recent required 08:00 business
day refresh. Weekends and holidays do not make a valid list overdue. A failed
or incomplete API response never replaces the stored list; correct the issue
and use the manual refresh button to resume capture. If the backend was offline
for an entire business day, use manual refresh or wait until the next scheduled
business day. The scheduler checks for the scheduled time approximately once
per minute; it does not refresh the remote API periodically during the day.

### Support tickets

Set `SUPPORT_TICKET_TOKEN` in the backend environment to the support platform bearer token.
`SUPPORT_TICKET_URL` optionally overrides the test endpoint
`http://192.168.1.198:8082/api/support-ticket/upsert-ticket`. Restart the backend after
changing configuration. The token must not be committed.

On the comparison board, choose **Create support ticket** on a flagged result. Review
the suggested issue and editable description, choose a responsible department and any
related departments, then submit. The previous and latest inspection snapshots are
attached as separate files labeled `previous` and `latest`, using the same previous
snapshot shown on the comparison board. If no previous snapshot exists, only the
latest snapshot is attached. Successful HTTP responses are accepted without
requiring a specific JSON object; explicit API failures still surface as errors. Only
an explicit submission creates a ticket; results are not sent automatically. If a
submission cannot be confirmed, check the support platform before retrying, since the
remote system may already have created it.
After a confirmed submission, that inspection record's comparison card shows
**Handled**. This means a ticket was submitted, not that the camera was repaired;
AI findings, filters and flagged counts remain unchanged. The status persists across
refreshes and applies only to that inspection record. Earlier tickets are not
backfilled. If the ticket is created but its status cannot be saved, check the
support platform rather than resubmitting. Apply the updated
`backend/app/schema.sql` before deploying this change.

### Recorder snapshots

For a single-channel pilot, open **Camera configuration → Capture snapshot**,
choose a recorder and channel, then select **Capture method → RTSP live stream**
and **Main stream** or **Substream**. The preview identifies the actual source
and stream confirmed by the backend. This request does not change batch or
scheduled capture settings. Rebuild both frontend and backend for this control;
the UI rejects images whose response does not confirm the requested source or
stream, including an older backend that ignores the new selection. An HTTP
selection may return RTSP only when the backend explicitly confirms an HTTP
connection fallback with `X-Capture-Fallback: http_connection`; the preview
then identifies the actual RTSP stream.

Manual batches and scheduled checks select `DAHAU` and `HIKVISION` rows in
`dbo.cctv_config` and request channels 1 through `cam_qty`, plus any higher
channel numbers previously observed as available. Excluded channels
are skipped; channel numbers are never renumbered to close gaps. Dahua uses its CGI snapshot endpoint; Hikvision uses ISAPI by default. Both
use HTTP Digest authentication and the port embedded in `internal_ip`
(default 81). The separate `port` field is not used for capture.
Verify the recorder's actual HTTP port: working iVMS live video does not prove
the configured HTTP port is reachable. Capture never guesses ports or modifies
the recorder configuration.

Manual single-channel captures, manual batches and scheduled checks (including
catch-up checks) automatically fall back from
`snapshot_api` to RTSP when the HTTP connection is refused, disconnected or
times out. They retry the same channel using the same recorder credentials and
configured RTSP port/stream. The rest of that recorder's channels use RTSP for
this batch, even if its first RTSP channel fails, avoiding repeated HTTP
timeouts. A new batch or single-channel request tries the configured source
again. HTTP authentication failures, HTTP error responses (including 400/404), invalid
images and archive failures do not trigger this fallback. RTSP failures remain
visible capture failures; they are not saved as successful evidence.

Fallback is enabled by default for scheduled and manual captures, including an
explicit HTTP selection in the manual snapshot dialog. Channel reachability
scans keep their configured transport and never enable this fallback.
Set `SCHEDULED_INSPECTION_RTSP_FALLBACK_ENABLED=false` to disable fallback
for both manual and scheduled captures.
Deploy the updated frontend and backend images and recreate `backend` and any
`inspection-worker` service to activate this behavior. The frontend update is
needed to accept a confirmed RTSP fallback from an explicit HTTP selection;
no database migration is needed. Wait for active captures to finish before
recreating these services.

The existing recorder concurrency limit and sequential per-recorder channels
are unchanged. Healthy HTTP captures do not open RTSP streams or make extra
requests. A failing recorder adds one HTTP failure wait per batch (the existing
10-second request timeout), followed by RTSP open/read work within the existing
RTSP timeouts; fallback cannot guarantee zero additional latency or CPU usage.
The batch capture log records the actual source and stream, including the first
fallback attempt, and saved fallback images carry an explanatory message.
Single-channel captures retain their existing one-at-a-time lock, and the
response headers and preview identify the actual capture source and stream.

To capture from the recorder's live video stream instead, install the current
backend image and set these values in the backend environment file for both
the `backend` and `inspection-worker` services:

```dotenv
SCHEDULED_INSPECTION_CAPTURE_SOURCE=rtsp
SCHEDULED_INSPECTION_RTSP_PORT=554
SCHEDULED_INSPECTION_RTSP_STREAM=main
SCHEDULED_INSPECTION_RTSP_TIMEOUT_SECONDS=8
```

If the brands use different RTSP ports or stream profiles, override the
shared defaults with `SCHEDULED_INSPECTION_HIKVISION_RTSP_PORT`,
`SCHEDULED_INSPECTION_DAHAU_RTSP_PORT`, `SCHEDULED_INSPECTION_HIKVISION_RTSP_STREAM`,
and/or `SCHEDULED_INSPECTION_DAHAU_RTSP_STREAM`.
The `DAHAU` spelling matches the existing database brand and environment prefix.
For a staged rollout, set only
`SCHEDULED_INSPECTION_HIKVISION_CAPTURE_SOURCE=rtsp` or
`SCHEDULED_INSPECTION_DAHAU_CAPTURE_SOURCE=rtsp`; the other brand keeps the
shared `snapshot_api` default. Set both only after both mappings are verified.

Explicit RTSP capture remains opt-in; manual and scheduled HTTP connection
failures use the fallback policy above. RTSP uses OpenCV's FFmpeg
backend over TCP by default (`OPENCV_FFMPEG_CAPTURE_OPTIONS` can override
OpenCV FFmpeg options), with bounded open/read timeouts, and saves a fresh
decoded JPEG frame. Hikvision uses `/Streaming/Channels/{channel}01` for main stream
and `02` for substream; Dahua uses `channel=N&subtype=0` for main and `1` for
substream. These are vendor-standard URL patterns, not proof of your recorder's
channel mapping. Configure a stream profile and RTSP port supported by the
recorder. RTSP failure is reported as capture failure; it never falls back to
the HTTP snapshot API, because that could silently reintroduce a mismatched
feed. The capture log records whether an image came from the snapshot API or
RTSP and the selected stream.

Before relying on RTSP for production schedules, test one known-good channel
from each brand against the terminal's live view at the same time. Verify
recorder RTSP access from the backend host, channel numbering, and whether the
terminal uses main or substream. A frame that can be decoded is not proof by
itself that it is the intended physical camera. If channel numbering or stream
paths differ, do not enable batch capture until its mapping is corrected.
RTSP uses the recorder credentials already configured in `dbo.cctv_config`
or the existing private password settings; credential-bearing URLs are never
written to capture reports or application errors.

The backend uses each row's `admin_name` and `admin_password` when present,
falling back to `admin` and the respective private
`SCHEDULED_INSPECTION_DAHAU_PASSWORD` or
`SCHEDULED_INSPECTION_HIKVISION_PASSWORD` setting. At least one shared password
must be configured to start batches or enable schedules. Never commit passwords.
Rows with missing credentials, invalid counts or missing addresses are reported
as skipped; capture failures are reported per channel. A rejected login stops
further attempts on that recorder.
Capture and download run concurrently across up to four recorders by default,
but channels on each recorder remain sequential. Set
`SCHEDULED_INSPECTION_CAPTURE_CONCURRENCY` from 1 to 16 to tune this limit for
the camera network. AI review defaults to four concurrent jobs; set
`SNAPSHOT_ANALYSIS_CONCURRENCY` from 1 to 4 if the vision service needs a lower
request rate. In dual-verification mode each job can make two concurrent requests.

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

#### Email alerts

Superusers can add or remove summary recipients in **Email alerts**. The address
`edmondxia@bestmart360.com` is mandatory and cannot be removed. Every new manual
or scheduled batch gets one summary after capture ends and its automatically
queued AI reviews finish (including failed or stopped reviews). Capture-only
batches are sent without waiting for AI. Each batch sends one shared email
listing all configured addresses in **To**, so recipients can use Reply all.
If SMTP refuses only some recipients, retries target only those addresses while
retaining the full **To** list; already accepted recipients are not resent.
The subject includes the Hong Kong
date and batch ID; the message lists capture failures, skipped or interrupted
channels, AI findings, incomplete reviews and counts. Reviews queued later do
not trigger another email. Historical batches are not emailed retroactively.
Summaries include an HTML layout and a plain-text fallback. Each problematic
channel shows the shop code, current shop name when unambiguous, region,
recorder, channel, capture time and findings. Available snapshots are embedded
inline as JPEG previews (up to 800 x 450 pixels, 100 KB each, and 20 previews per
email). All findings remain listed when previews are omitted. Missing snapshots
and capture failures are explicitly labeled; originals remain in RetailVision.

Run `python -m app.schema` with the schema-administration account before
deployment. Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME` and
`SMTP_PASSWORD` in the protected backend environment file (not in Git);
the defaults are `smtp.office365.com` and port `587`. The server must allow
authenticated SMTP with STARTTLS for the configured mailbox. Restart the backend
after changing these settings. The Email alerts page shows configuration and
pending/failing counts; failed sends retry every five minutes and do not block
capture. Delivery is at least once: a crash after SMTP accepts a message but
before its delivery is recorded can result in a duplicate. Deleting a batch
also deletes its pending alert. The backend must remain running for delivery.

For a completed or interrupted capture batch, **Inspection center → open a batch →
Select snapshots for AI review** searches its saved images by shop
code, current shop name, camera name, channel, or batch recorder number. Select
individual images or all matching images, then queue them for review; the
cameras are not recaptured. Shop names come from current configuration, while
camera names are those in the capture report (often a channel label). Already
queued images are not analyzed again; use **Retry failed analyses** for failed
jobs. The selection applies to one batch and does not change future schedules.
Selected IDs are validated against that batch before any are queued.

In **Batch snapshots**, a failed item offers **Retry this AI review**. It requeues
only that snapshot in the selected report; completed reviews and other failed,
queued or in-progress snapshots are untouched. The bulk **Retry failed analyses**
action still retries only failed jobs in that report, never completed ones.
Retries use the archived image and pinned comparison, without camera recapture.
If a complete AI result was cached before a database failure, it is reused rather
than requesting the model again. Otherwise the snapshot's combined AI review is
resent (not just one detection goal), which may incur provider charges. Each
provider failure, rejection (including safety filtering), invalid response or
result storage failure receives at most five automatic retries after the initial
attempt. Delays are 4, 8, 16, 32 and 64 seconds; longer provider `Retry-After`
delays are honored. After five unsuccessful retries, the review is marked failed
for manual handling. A manual retry starts a new retry allowance. On
first worker startup after this change, previously failed provider rejections and
invalid responses are requeued once; stopped reports remain stopped. Other
failures, such as invalid configuration or missing snapshots, still require
manual correction. Rate limits pause the queue. Use **Stop** to pause a report;
in-flight requests finish. Retrying may incur charges, and persistent rejections
may never succeed.
Repeated clicks cannot reset a queued or in-progress job or create duplicate
work. Signal and camera movement checks are AI-only. Timestamp checks also
support the optional local OCR pilot described below.

For a running batch, **Inspection center** can stop capture separately for each
brand. All captures and downloads already in flight finish; unstarted channels for that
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

### Channel management

**Channel management** lists current Dahua and Hikvision recorders and their
individual channels, including channels previously observed beyond `cam_qty`.
Inventory reads use persistent channel observations directly; opening this page
does not load or repair capture batches. Search by shop, region, brand or exact channel number; filter
by last observed result or show excluded channels only. Invalid recorder
configuration remains visible as an unverified recorder entry. Reachability
means that a valid image was returned, not that a physical camera is
healthy or even connected: recorders can return placeholder images.

Use **Scan recorder channels** to check existing channels on all Dahua and Hikvision
recorders: channels 1 through `cam_qty`, plus higher numbers previously confirmed
available. Excluded channels are checked too. This is a standalone reachability
check, **not a capture batch or channel-number discovery sweep**. It does not create
a batch/library entry, save snapshots or reports, enqueue AI jobs, change exclusions,
or navigate away. Images are validated in memory and discarded; outcomes and last-checked
times appear directly in the channel table. Canonical Hikvision ISAPI IDs
(`channel * 100 + 1`) prevent confusing stream IDs with camera numbers.

`POST /api/camera-channels/scan` starts the bounded background scan and
`GET /api/camera-channels/scan` returns its latest status and counts. A separate SQL
session lock prevents duplicate scans without sharing the capture-batch lock.
Progress is saved after each recorder; network failures or authentication rejection
remain unverified, and a rejected login is not retried on every remaining channel.
An interrupted backend is reported as an interrupted scan, not successful completion.
The obsolete `channel_audit_max` batch-start input is rejected with HTTP 422.
Existing historical audit batches are not deleted or rewritten by this change.

**HTTP 404 / suspected absent** is evidence, not proof of a nonexistent camera.
In capture batches and scheduled checks, a channel is automatically excluded only when another channel on the same
recorder returns a valid image during that capture. Whole-recorder 404 failures,
timeouts, HTTP 400/503, login failures and black images are not automatically
excluded. Use **Skip next time** only for channels known not to exist; use
**Re-enable channel** to restore them. All exclusions survive reachability scans,
including successful rechecks. Ordinary batch **Recheck skipped channels**
retains its existing behavior of clearing exclusions after a successful retry.
Settings apply to future manual batches and scheduled checks, not plans already
running. Newly discovered working channel numbers are added to future plans
without treating `cam_qty` as the highest possible channel; invalid camera-count
configuration must still be corrected before ordinary captures can run.

Inventory and exclusions are kept in SQL Server's
`dbo.channel_observations` and `dbo.channel_exclusions`, independently of capture
report retention. Changing a recorder's shop, region or normalized address gives
it a new identity; old exclusions and observations do not transfer. No camera
or SQL Server configuration is rewritten by a scan.
The latest scan state (not a scan history or batch list) is stored in
`dbo.channel_scan_state`. Apply the additive schema with `python -m app.schema`
before deploying this update; no existing capture evidence or history is removed.

### Storage management

**Storage management** shows the snapshot filesystem's total and available space,
the archive's logical file sizes and a breakdown of batches, single-camera
captures and other files (including any retained legacy database backups). Archive figures are
cached for up to 30 seconds per backend process; the Refresh button forces a new
scan. Available space and reserve checks are always current. While users are signed in, a lightweight filesystem check
also runs once per minute and displays warnings throughout the application.
The storage page updates when a snapshot capture or AI check finishes and shows its last successful update;
failed refreshes explicitly mark retained readings as stale.
Completion updates received during an archive request are coalesced into one
follow-up refresh instead of cancelling the active request. Archive requests time
out after 60 seconds with an explicit error and retry control rather than leaving
the archive card loading indefinitely.
**Storage & snapshot trends** plots available space, archive size and retained
original camera snapshots (not thumbnails or other archive files). Snapshot counts
are inventory, not cumulative captures: deleting images decreases the count.
Choose the last hour, 24 hours, 7 days or 30 days; hover or use the keyboard-accessible
sample slider to inspect values in Hong Kong time. Each chart has an independent
value scale. Lines connect recorded samples; values between samples are estimates,
not additional observations.

Apply the additive schema update with `python -m app.schema` from `backend/`
before deploying this feature. Completion observations are stored in `dbo.storage_history`,
scoped to the configured archive path and retained for 30 days. The backend records
observations after a manual capture, finished capture batch (including interruptions) or completed AI check,
even when the page is closed. Multiple completions in the same minute retain the
last observation. There is no timed filesystem sampling or 30-second page refresh.
The authenticated `/api/storage/events` stream watches the persisted completion
revision (including completions from other backend/worker processes) and notifies
an open storage page to reload status and history. Keep proxy buffering disabled
for this stream. Manual Refresh remains available; loading history does not create
an observation. Historical data starts after deployment, survives backend/browser
restarts, and cannot reconstruct earlier filesystem usage. Longer chart ranges
return the last real sample in each time bucket (at most 241 points), not averages.
History/database errors do not prevent the current filesystem status from loading.
SQL Server data, backups, other filesystems and other
applications are not included in the archive breakdown.

Snapshot writes stop when they would leave at most the free-space reserve:
the greater of 1 GiB or 5% of the snapshot filesystem by default. Batch captures
are interrupted at that point; saved evidence remains available in Inspection
center and Recognition records. A warning appears in Storage management when
available space falls to 10% or the reserve, whichever is greater. Set
`SNAPSHOT_STORAGE_RESERVE_BYTES`, `SNAPSHOT_STORAGE_RESERVE_PERCENT` and
`SNAPSHOT_STORAGE_WARNING_PERCENT` in the backend environment to adjust these
thresholds; use the same settings for the optional inspection worker. Restart
the services after changes. No snapshots or records are automatically deleted
or moved to external storage.

Superusers can use Storage management to delete an individual batch and its
linked recognition and comparison results, or all recognition records and
capture batches. Cleanup is rejected while any manual or scheduled capture is
active. SQL state is shared between backends, but only the local archive on the
backend handling the request is removed; other hosts' files require separate
storage administration. Queued and in-progress AI reviews for deleted data are
cancelled, although already submitted model requests may still incur charges.
After cleanup, storage usage and history are refreshed. If local archive removal
fails after SQL cleanup, retry cleanup to remove the staged archive.

This is a best-effort snapshot write safeguard, not a filesystem quota: other
processes, concurrent writes, databases, reports and backups can still consume
space between checks. Use filesystem or host monitoring and sufficient reserved
capacity, and monitor SQL Server storage separately. Plan retention and verified
backups before removing evidence.
Restrict the archive and confirm that sending images to the vision service is
approved. No new SQL tables are required specifically for Hikvision capture.

## Local development (Windows PowerShell)

Prerequisites: Node.js and npm supported by the Vite version in `frontend/`,
and Python 3.10 or later.

Start the backend from the project root:

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python -m pip install -r backend\requirements-dev.txt
$env:AUTO_INSPECTION_ENABLED = "true"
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

The entry screen requires an account. Set up SQL Server and the schema as
described below, then select **Create account** or use a CLI-created account.
For local HTTP development only,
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
`GET /api/comparison-board` provides the read-only latest or requested batch
comparison board. Repeated `checks` parameters such as `scene:flagged` and
`signal:flagged` match any specified check, in addition to the selected view
and search; counts remain batch-wide. `POST /api/review-schedules/default-policy` restores the
managed weekly policy idempotently.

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

After **Save connection**, a success or error message appears beside the save
button. Success confirms that the backend stored the settings, not that the
provider accepted the endpoint, key or model. Saving makes no LLM API request;
**Key configured** only indicates a stored key. To verify the connection, run an
AI review in **Inspection center** and inspect its result and any API errors.

Optionally enable **dual-model intersection verification** and configure a second
connection with its own HTTPS base URL, model and API key. Both connections must
support the same OpenAI-compatible image/JSON API. They must use a different
endpoint or model; different models at the same endpoint are allowed, although
different model families/providers may reduce correlated errors. Dual mode is
off by default and is not enabled just by opening settings. Both services receive
the same current image, timestamp detail crops, actual capture time, rules and
optional comparison image independently; neither sees the other's answer.
Requests run concurrently, approximately doubling request/image usage and cost.
Use only services approved to receive the camera evidence.

Unchecking dual-model verification immediately hides the second connection.
Save to apply single-model mode. The previously saved second connection and key
are retained for reuse; hidden, unsaved edits are not applied when dual mode is off.

With the timestamp OCR pilot disabled, each of the three checks passes or is
confirmed flagged only when both server-validated statuses agree. Timestamp
verification additionally requires exactly matching normalized date/time
readings, not merely two times within the drift allowance. Any disagreement or
insufficient evidence is **Not assessed**
and requires manual review; an individual model's warning is preserved in the
record's **Independent model findings** even if it is not confirmed by the other
model. Agreement is per check category, not proof that both identified the same
underlying defect, and does not guarantee correctness.
API failures, rejections and invalid responses use the queue's five-retry,
backoff policy; neither model alone can supply a dual-verified result.
Other permanent review failures are explicitly shown with all aggregate checks
**Not assessed** and any successful model findings retained for manual review.
With the OCR pilot enabled, signal and scene still use intersection verification;
the aggregate timestamp instead uses the local OCR result when available, or
the two-model intersection as its fallback. Independent model findings remain
available and are not represented as OCR readings.

The settings and both keys entered in the UI are stored without application-level
encryption in SQL Server's `dbo.vision_config`. Restrict access to that table,
SQL backups, and the backend account, and use your organization's database
encryption and access controls. All authenticated users can change these shared settings.
Multiple backend deployments use the same SQL Server database to share settings.
Environment variables `VISION_API_KEY`, `VISION_ENDPOINT`, and
`VISION_DEPLOYMENT` in `backend\.env` remain the initial defaults; a saved UI
configuration takes precedence, with the environment key used if no key was
saved. Never commit keys to Git.

Each AI review sends the captured image and, when available, the previous
snapshot for comparison to the configured vision service (both services in dual mode). Confirm your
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
case-insensitive. The CLI accepts legacy names containing ASCII letters,
numbers, `.`, `_` and `-` (1–64 characters), or `@bestmart360.com` addresses
of up to 64 characters. The command stores a salted scrypt hash, not the password. There
is also self-service registration through **Create account** on the sign-in
screen (`POST /api/auth/signup`), but it is **disabled by default**. Administrators
can create accounts using the CLI above. Set `AUTH_SIGNUP_ENABLED=true` in the
backend environment and restart it only if unverified registration is acceptable
on a trusted, access-restricted network. New self-service usernames must end in exactly
`@bestmart360.com`, with 1–48 ASCII letters, numbers, dots, underscores or hyphens
before `@` (64 characters total maximum). Other domains and subdomains are rejected;
case is normalized to lowercase. Existing legacy accounts still sign in unchanged.
Signup requires a password of 12–256 characters and password confirmation in
the browser, and returns to sign-in after
success. Duplicate usernames are rejected without changing the existing account.
Self-service accounts are enabled standard users only; role/status fields are
rejected by the API. There is no password reset or email verification:
the domain restriction does not prove that the person owns the mailbox.
New CLI accounts are also standard users.
Signup requires INSERT permission on `dbo.auth_users` for the runtime database
login and the existing role migration below; no new schema changes are needed.
When enabled, signup is available to anyone who can reach the application;
it does not verify identity or mailbox ownership.

#### Enabling signup in an existing deployment

**No new table or column is required for signup or company-domain usernames.**
Accounts use the existing `dbo.auth_users` table and sign-in uses
`dbo.auth_sessions`. The existing `VARCHAR(64)` username column supports these
addresses. If the role/session migrations below were already applied, do not
create any tables manually.

The "runtime database login" is the SQL account configured as `DB_USER` in
`backend/.env` (or the backend container's environment), not a RetailVision
user. INSERT permission lets that SQL account add a row when someone signs up.
It does not give website users SQL access or administrator roles.

1. Connect in SSMS, Azure Data Studio or your SQL client using the backend's
   SQL account, and select the database configured as `DB_NAME`. Run:

   ```sql
   SELECT DB_NAME() AS database_name, USER_NAME() AS database_user,
          HAS_PERMS_BY_NAME(N'dbo.auth_users', N'OBJECT', N'INSERT') AS can_create_users;
   ```

   If `can_create_users` is `1`, the required permission is already present;
   no grant is needed. A `0` means it is missing; `NULL` can mean the table
   is missing or not visible to this account.
2. If the tables or role/session columns are missing, have a database
   administrator run `backend/app/schema.sql` in that same application database.
   The script preserves existing tables and adds missing schema. Do not grant
   schema-administration privileges to the backend account.
3. If INSERT is missing, reconnect as a database administrator, keep the same
   database selected, and run the following. Replace `YOUR_BACKEND_DATABASE_USER`
   with the `database_user` returned by step 1 (the mapped database user can
   differ from the SQL login name):

   ```sql
   GRANT INSERT ON OBJECT::dbo.auth_users TO [YOUR_BACKEND_DATABASE_USER];
   ```

   This is the only additional permission signup needs beyond the existing
   sign-in permissions. Do not grant `db_owner` or `sysadmin`. If an explicit
   DENY still blocks INSERT, have the database administrator resolve that policy.
4. Repeat step 1 as the backend SQL account; confirm the result is `1`.
   Deploy/restart the updated backend and frontend using your normal deployment
   process. To allow self-service signup, set `AUTH_SIGNUP_ENABLED=true` in the
   backend environment, restart the backend, then select **Create account** and
   register a company address. Do this only on a trusted, restricted network.
   SQL permission changes themselves do not require a SQL Server restart.

#### User management and roles

Before deploying this update, re-run `python -m app.schema` from `backend/`
using the schema-administration database login. No new tables are needed:
the additive migration adds `is_superuser BIT NOT NULL DEFAULT 0` to
`dbo.auth_users`. On this first migration only, the existing `admin` account
is promoted to superuser; subsequent schema runs preserve role changes.
For a fresh installation, create `admin` using the command above and have a
database administrator explicitly grant the initial role:

```sql
UPDATE dbo.auth_users SET is_superuser = 1 WHERE username = 'admin' AND is_active = 1;
```

Superusers see **User management** directly below **LLM API settings**.
They can grant/revoke superuser status and enable/disable other existing
accounts. Standard users can use monitoring, the inspection center,
recognition records, and the comparison board, but **Checking rules**,
**Camera configuration**, **Channel management**,
**Automatic AI checks**, **Storage management**, **LLM API settings**, and
**User management** are visible only to superusers. This is account-level
module visibility, not individually configurable per-module permissions.
All management APIs enforce authorization on the server. Users cannot change
their own permissions, preventing accidental removal of the last administrator.
Role/status changes revoke the affected account's sessions, so it must sign in
again; disabled accounts cannot sign in. Accounts can be created through signup
or the CLI; only superusers can subsequently grant elevated permissions.
The top bar displays the current session's username beside Sign out.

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
15 minutes. The bundled HTTPS nginx proxy also limits login and signup together
to six requests per minute per connecting IP, with a burst of five; excess
requests receive HTTP 429. This includes successful requests and users sharing
an IP. The limit is per nginx instance, does not trust forwarded IP headers, and
does not apply if the backend is reached directly or through another proxy.
Keep the backend private, configure equivalent limits on any other ingress, and
use a shared/distributed limiter for multiple ingress instances. If nginx is
behind another proxy, the connecting IP will be that proxy unless real-client IP
handling is securely configured with trusted proxies. Nginx also caps login and
signup request bodies at 4 KiB. To revoke all sessions for an account, delete its rows in
`dbo.auth_sessions`. The runtime database login needs SELECT and UPDATE on
`dbo.auth_users`, and SELECT, INSERT and DELETE on `dbo.auth_sessions`.
Account creation additionally needs INSERT on `dbo.auth_users`. Keep schema
administration privileges separate from the runtime account. The application
does not provide per-module permissions, MFA, system-wide audit logging, distributed IP rate limiting,
or account recovery. Restrict access to trusted users and networks.

This idempotent setup creates `dbo.recognition_records` (camera/shop metadata,
upload and optional capture times, overall result,
analyzer version, and JPEG evidence), `dbo.recognition_checks` (one row per
signal, timestamp, and scene check), and `dbo.recognition_burst_frames`
(additional burst evidence and duration). It does not replace existing tables.
The application no longer creates or uses camera-baseline approvals. An
existing `dbo.recognition_baselines` table is left untouched; matching legacy
rows are removed when their recognition record is deleted.
Re-run the schema setup after upgrading an existing deployment to add the burst table.
Runtime operations require SELECT, INSERT and DELETE permissions on these
tables, not schema administration permissions. If a legacy baseline table
exists, record deletion also requires DELETE permission on that table.
Evidence and all three check results are inserted in one transaction; a failed
save never returns success.

Operator review decisions, notes and history have been removed from the UI and
API. New schemas do not create their columns or history table. Existing database
columns and history are left untouched and unused; no destructive migration is
required. Existing default constraints allow new records to be inserted without
the retired review fields. Recognition evidence, AI findings, comparisons and
automatic AI review schedules are unchanged.

Schedule camera captures or start a capture from the inspection center, then
run AI review to create recognition records. Record and capture times are stored
in UTC and displayed in Asia/Hong_Kong. Existing manually uploaded records and
their evidence remain available for review.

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

The analyzer requests signal, timestamp reading/comparison and scene analysis
in a single model call per configured service. It uses the previous capture for scene comparison when
available. Without a comparison, the scene check is **Not assessed**. The model
can make mistakes and has not been validated against the project's accuracy
KPIs. Verify results against labeled representative images before operational
use and review the live feed; a single screenshot cannot verify freeze or
flicker. An unflagged record remains **Needs verification**, not certified
healthy. Model/service errors do not silently save a success-shaped result.

Dual-model records retain each model's identity, server-validated checks,
timestamp readings and explicit failure state in the cached record under
SQL Server's `dbo.snapshot_jobs.result`; SQL Server also stores the compact aggregate checks. The record
drawer loads the original independent findings from the authenticated
`/api/recognitions/{id}/verification` endpoint. Keep this SQL Server state with
the SQL records and image archive when moving or backing up deployments.
Missing or corrupt findings are shown as an error, never reconstructed from
another model. Cached completed results survive SQL retries without repeating
API calls; deleting a record removes its independent findings too. Existing
single-model records are unchanged. Apply the archive SQL Server schema and
explicitly migrate any legacy local state before starting this version.
The drawer separates independent findings from the aggregate checks, with spaced
model cards and dividers between each model's checks for readability.

### Checking rules

Open **Checking rules** to view the shared signal criteria, scene criteria,
preferred timestamp corner and allowed clock drift. Choose **Edit rules**, make changes,
then **Save rules**. Criteria are sent to the vision model as written; do not
include secrets. **Reset draft to defaults** only changes the editor until saved.
Concurrent changes are rejected rather than overwriting another operator's
settings; reload the latest revision before saving again.

Rules apply to scheduled checks and on-demand batch reviews
when a new model analysis starts. Queued work that has not started uses the
latest rules. In-flight analyses, cached model results and saved recognition
records retain their original results. Saving rules does not change capture
schedules, channel exclusions, the model endpoint or credentials, and does not
trigger a model call or require a backend restart.

Settings persist in SQL Server's `dbo.checking_rules`. Apply the archive
schema before deployment; the backend does not create tables at runtime.
Back up this table with the rest of the application database.
Before the first save, defaults use the current criteria, upper-right
preferred timestamp corner and `VISION_DRIFT_SECONDS` threshold (180 seconds unless
configured otherwise). Saved rules take precedence over that environment
threshold. The preferred timestamp corner only sets the search order; a clear
timestamp in another corner is equally acceptable. A valid readable timestamp
passes regardless of its difference from the actual capture time. The signed
difference and reference threshold remain visible for context but do not affect
the result. Missing, unreadable or uncertain timestamps still require review
when the OCR pilot is disabled. Viewpoint comparison cannot pass without the
appropriate reference.
Automated checks use a previous snapshot; without it, the scene check is
not assessed. Previously saved burst frames remain reviewable in the record drawer.

Automated recognition records instead compare the most recent earlier saved
capture for the same recorder and channel, including capture-only batches.
There is no maximum age. The review drawer shows the current
capture and the exact comparison image and capture time used. An unavailable,
changed or invalid comparison is marked not assessed; older analysis records
are not reanalyzed. Existing batch reports with recorder identities are indexed
when the worker starts. Legacy scheduled captures made before this update and
old batch reports without recorder identities cannot reliably be matched.
The capture index and exact comparison evidence are stored in SQL Server's
`dbo.snapshot_captures` and `dbo.snapshot_comparisons`; back up SQL Server
together with the JPEGs and reports.
The comparison image is selected once and retained across retries.

### Timestamp verification

By default, the vision model checks the preferred corner selected in **Checking rules**
(upper-right by default) in the current screenshot first. If no camera timestamp
overlay is found there, it also checks the other corners, including the upper-left
used by some Hikvision cameras. The preferred corner changes search order only:
a clear timestamp in either upper corner is equally acceptable. The same request includes enlarged, full-width
top and bottom quarter-image crops from the current screenshot to help read small
overlays without cutting off dates or times at a corner boundary. Detail images
are resized up to three times their original width, capped at 2048 pixels wide;
they are labeled for timestamp reading only, not as additional captures or scene
comparison evidence. The original evidence is retained. The model does not assess
conflicting or uncertain overlays; enlargement cannot recover missing digits or
guarantee a readable result. In the same call, the LLM receives
the actual snapshot capture time normalized to Hong Kong time (UTC+8) and the
reference drift threshold. It compares the full visible date and time against
this reference for informational context. Timestamp assessment is based on
whether a valid overlay is clearly readable, not on the clock difference.
Capture metadata must never be
used to guess unreadable digits. Upload time is never substituted.

Local timestamp OCR is enabled by default. Set `TIMESTAMP_OCR_ENABLED=false`
in the backend process environment (or Docker backend environment file) to
disable it, then restart the backend. This setting applies to new analyses only;
existing records are unchanged.
RapidOCR uses its packaged PP-OCRv6 Chinese/English models locally without
runtime model downloads. It searches both full-width edge regions and detects
text boxes, including adjacent date and time boxes. Supported readings include
year-first numeric dates, Chinese dates such as `2026年12月10日 14時35分01秒`,
and English month names such as `Dec 10, 2026 02:35:01 PM`. Numeric day-first
and month-first dates are accepted only when their order is unambiguous.

The pilot accepts a complete, valid reading only when the OCR line confidence
is at least 0.8 and accepted readings do not conflict. The threshold is
provisional, not a calibrated probability. Its aggregate timestamp check
records the normalized reading, engine, line confidence and image-coordinate
bounding box. The record drawer shows the source and confidence. If OCR cannot
produce a reading, the existing vision result is the fallback; if that also
cannot produce a valid reading, the timestamp check is **Flagged**, not a
fabricated success. OCR initialization or execution errors fail the analysis
explicitly. The vision request still runs for the other checks and preserves
independent model findings. The OCR engine is serialized per backend process
and limited to two inference threads; it increases CPU use and latency.
This is a single-image pilot, not multi-frame voting, and its accuracy has not
been established on representative cameras.

The backend independently validates the normalized `YYYY-MM-DD HH:MM:SS`
reading and calculates its difference from the actual capture time when available.
The record shows the reading, capture time, signed difference (camera minus
capture time), LLM comparison, reference threshold and reason. These comparison
details do not change the timestamp result. Older records
without an LLM comparison remain readable and are not reanalyzed.
The default reference drift threshold is
180 seconds, initially configurable with `VISION_DRIFT_SECONDS` and editable in
**Checking rules**. It is shown for context only. Missing, unsupported or
unreadable timestamps are **Not assessed** when the pilot is disabled. Either
method can misread digits; OCR confidence does not guarantee accuracy. A still image
cannot establish that the camera clock is advancing. Existing records retain
their original results and do not have the new evidence details.

The table includes evidence thumbnails, shop/region, upload time, individual
check statuses and overall result. Filters and pagination run
on the server; summary cards cover all records, not just the filtered page.
The detail drawer displays evidence and AI results without operator decisions,
notes or review history.

API endpoints:

- `GET /api/recognitions`: search, outcome, region and pagination.
- `GET /api/recognitions/{id}`: saved record and individual checks.
- `GET /api/recognitions/{id}/evidence`: JPEG evidence, with no-store caching.
- `GET /api/recognitions/{id}/burst`: frame count and supplied burst duration.
- `GET /api/recognitions/{id}/burst/{index}`: additional JPEG frame, numbered
  from 1 after the primary evidence frame.

Missing schema/configuration and database errors produce HTTP 503 and an
explicit UI error; there is no in-memory or mock-data fallback. Vision
configuration, API and response failures are reported in the analysis result.

## Linux Docker deployment

The frontend and backend run in separate containers. The existing
`sqlserver-db` container remains independent; Compose does not create, stop,
or delete it. Nginx terminates HTTPS on port 443 and redirects port 80 to
HTTPS. Do not expose the application directly to the internet; restrict access
to trusted internal users or a VPN. Also restrict the already published SQL
Server port 1433 using appropriate network controls.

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

Before starting Compose, provide a certificate and private key for the address
users will open in their browsers:

```sh
sudo install -d -o "$USER" -g 101 -m 750 deploy/tls
install -m 644 /path/to/fullchain.pem deploy/tls/fullchain.pem
sudo install -o "$USER" -g 101 -m 640 /path/to/privkey.pem deploy/tls/privkey.pem
```

The certificate must include that exact DNS name or IP address in its Subject
Alternative Name (SAN). For a LAN IP such as `192.168.101.250`, use a
certificate issued by your organization's internal CA with that IP in its SAN,
and install the CA certificate as trusted on every client device. For a public
hostname, use a certificate from a publicly trusted CA. A self-signed or
mismatched certificate will show browser warnings and does not provide
authenticated HTTPS. Keep the private key out of Git; `deploy/tls/` is ignored.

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
docker compose -p cctv-recognition -f compose.yaml -f compose.server.yaml up -d --build --wait
docker compose -p cctv-recognition -f compose.yaml -f compose.server.yaml ps
curl -fsS https://YOUR_HOST/api/health/database
```

With `compose.server.yaml`, both backend services always default to
`/opt/cctv-recognition/backend.env`; no shell export is required. Keep all
production settings, including recorder passwords and SMTP credentials, in that
mode-600 file. `BACKEND_ENV_FILE` can explicitly override it for administration.
The server override replaces, rather than combines with, the base Compose
environment file, preventing accidental fallback to `backend/.env` on redeploy.
This requires Docker Compose 2.24.4 or newer for `!override`. Base Compose alone
retains its local `backend/.env` default.

The database health check verifies connectivity, not the recognition schema.
Apply `backend/app/schema.sql` to the application database using an authorized
SQL client before using recognition records, and grant the runtime login SELECT, INSERT and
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

Visit `https://YOUR_HOST/` on the restricted internal network. Nginx serves the
frontend and proxies `/api/` to the backend; only ports 80 and 443 on the
frontend are published by Compose, and HTTP is redirected to HTTPS. After
renewing the certificate, restart the frontend container so Nginx loads it.
For logs or shutdown, run the same Compose command with `logs -f` or `down`
instead of `up ...`. `down` does not stop the independently managed SQL Server
container. The API liveness check is `/api/health`; `/api/health/database`
checks database connectivity.

### GitHub Actions CI

The workflow runs backend tests, frontend lint/build/localization tests and
builds both Docker images on pull requests and pushes to `main`. It does not
deploy the application.

## SQL Server archive migration

This update removes runtime SQLite storage for metadata, AI jobs, scheduler
leases/history, checking rules, AI connection settings and channel exclusions.
Original JPEGs, generated thumbnails and report exports remain on disk.
The SQL Server tables must be provisioned by an administrator; no web request
creates or alters tables. Use SQL Server 2016 or later and database compatibility
level 130 or later (`OPENJSON` is required). Do not point independent archives
at the same application database: one database corresponds to one shared archive.

1. Stop **all** backends, capture processes, AI workers and schedulers using the
   archive/database. Back up the application SQL database and entire snapshot
   archive, including legacy files. Keep them stopped until the import succeeds.
2. In SSMS, select the existing application database and run
   [`backend/app/archive_schema.sql`](backend/app/archive_schema.sql). It contains
   the complete additive `CREATE TABLE`, index and singleton-seed statements.
   The script is rerunnable and does not delete existing data.
   Alternatively, from `backend/`, using an account authorized for schema changes:

   ```powershell
   .\.venv\Scripts\python -m app.schema
   ```

   This uses the existing `DB_*` configuration and applies both the recognition
   and archive schemas. For SQLCMD with Windows authentication, from `backend/`:

   ```powershell
   sqlcmd -S "YOUR_SERVER,1433" -d "YOUR_APPLICATION_DATABASE" -E -b -i ".\app\archive_schema.sql"
   ```

   Use your normal SQL Server authentication if Windows authentication is not
   available; do not put passwords in command history. The runtime login needs
   `SELECT`, `INSERT`, `UPDATE` and `DELETE` on the new tables, plus permission
   to use transaction-owned `sp_getapplock` locks. It does not need DDL permissions.
3. If any legacy local databases exist, run the **new code's** explicit importer
   from `backend/` with the actual archive root:

   ```powershell
   .\.venv\Scripts\python -m app.migrate_archive_sqlserver --source "D:\path\to\your\existing-snapshot-archive" --confirm-stopped
   ```

   Replace the example path with `SCHEDULED_INSPECTION_SNAPSHOT_DIR` (the default
   is `backend/camera-snapshots`). For Docker, use a one-off backend container with the normal environment and
   archive volume mounted, and pass that container's archive path to `--source`.
   The importer opens old SQLite files read-only, writes SQL Server in one
   transaction, preserves settings/keys/jobs/comparison evidence/history, expires
   old leader leases, and rebuilds metadata from JSON reports. It never writes
   to or deletes the legacy files. Missing newer legacy columns receive their
   documented defaults. Failure rolls back the SQL import; fix the error and retry.
   Nonempty destination state and repeated imports are rejected rather than
   overwriting newer SQL data. Only the explicit importer uses the SQLite reader.
4. Start the new backend and frontend. If legacy files exist without the migration
   marker, reads fail explicitly rather than silently ignoring old settings or jobs.
   On a new deployment without legacy databases, the JSON-report metadata backfill
   can run on first use or via `python -m app.snapshot_catalog`.
5. Verify batch browsing, AI settings and schedules before enabling automated
   capture. Keep legacy backups protected (they can contain API keys).
   Back up SQL Server and the image/report archive together.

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

Archive SQL integration tests never use the application database by default.
They skip unless `CCTV_TEST_DB_NAME` names a separately provisioned database
starting with `cctv_test_` and different from `DB_NAME`. Apply both schema scripts
to that disposable test database first. These tests delete its archive rows
between cases; never use real application data. They use the normal `DB_*`
server/login with only the database name replaced. The mock SQL contract and
read-only legacy-import tests run without SQL Server:

```powershell
# From backend/
.\.venv\Scripts\python -m unittest tests.test_sql_archive tests.test_sql_settings tests.test_sql_schedules tests.test_schema

# Optional, only after provisioning a dedicated empty test database:
$env:CCTV_TEST_DB_NAME = "cctv_test_archive"
.\.venv\Scripts\python -m unittest tests.test_snapshot_batches tests.test_snapshot_analysis tests.test_review_schedules tests.test_comparison_board tests.test_checking_rules tests.test_vision_config
```

## Security

The local `Project Description/` and `Sample Camera Photos/` directories are
ignored by Git because they may contain sensitive device information or
imagery. Do not commit credentials, connection inventories or camera images.
Use a secrets manager or environment vault and read-only device accounts when
device integration is implemented.
