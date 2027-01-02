# SPHEREx Explorer API (Task 30)

This service is in development. The request models in `contracts.py` cover
ordered comparison inputs and standalone measurement targets. POST comparison
and measurement routes validate requests and call an injected submission
service. Without that service they return 503. The service must authorize
the caller and commit the job before returning its UUID; HTTP 202 includes
that ID and its status URL. `GET /v1/jobs/{job_id}` uses an injected
`job_status` service to return job state, reason code, retryability and output
IDs. The service must enforce access before returning any job data. Every
route returns 503 until its service is configured.

`PostgresJobStatus(db, authorize)` reads the stored state and reason code
by public job UUID. It checks access through the supplied callback before
querying. A `retrying` job will be claimed again by a worker. For a
succeeded ingest job it returns the published observation's public UUID in
`output_observation_ids`, for a succeeded comparison job the public UUIDs of
its candidate tracks in `output_track_ids`, and for a succeeded measurement
of a source or position the source's public UUID in `output_source_ids`.
`stage` stays empty.

The API's dependencies (FastAPI, Pydantic, asyncpg, Uvicorn, and httpx for
tests) are part of the locked project environment:

```sh
uv sync --locked
uv run pytest tests/test_api_contracts.py tests/test_api_health.py tests/test_api_submissions.py
```

CI runs these on every push, and runs `tests/test_api_postgres_integration.py`
against a throwaway PostgreSQL 17 database with schema v2.2.

`create_app(probes=...)` accepts asynchronous boolean probes for PostgreSQL
and the workers. All must return `True` for
`GET /v1/health` to return 200. Missing, false, failed or timed-out probes
return 503. Probes run concurrently with a two-second timeout each. Responses
contain coarse component states only. Without probes the service returns 503;
`production.py` supplies both. Legacy `/health` reports process health.

Request bounds (100 inputs, 60 arcminute cutout width, 50 pixel aperture
radius) are provisional resource limits requiring workflow review. They do
not establish science eligibility. Only the audited `primary` plane selector
is currently accepted. IDs are UUIDs, and measurement requests must specify
exactly one fixed source, track or sky position.

`GET /v1/sources` accepts a sky cone (`ra_deg`, `dec_deg`, `radius_deg`),
an optional `observation_id` and pagination (`limit`, `offset`). The cone
parameters must be supplied together. The injected `source_search` service
must apply visibility rules and a stable ordering before pagination. The
HTTP route returns public source UUIDs and sky coordinates.

`PostgresSourceSearch(db, scope)` applies the cone and observation filters
to the public source UUIDs provided by the visibility policy. For a filtered
query, the policy must also authorize disclosure of the source's link to
the requested observation. The adapter orders by public UUID and reads
one extra row to decide whether to return a next offset. The production
visibility policy still needs to be supplied at application startup.

`POST /v1/observations/ingest` accepts an `archive_url` for an IRSA SPHEREx
Level 2 FITS product. It uses the downloader's product URL validation,
then delegates to the submission service. The service authorizes and
commits the ingest job before the route returns 202. Downloading belongs
to the worker.

The ingest submission service can call `enqueue_ingest(db, request,
grant_access)` after authorizing the request. Pass a dedicated database
connection and a callback that records access with that connection.
The job and its access grant commit together, and a grant failure rolls
back the job. The job parameters carry `archive_url` for the worker.

Pass `PostgresIngestSubmission(pool.acquire, authorize_ingest)` as the
`submissions` argument to `create_app`. The authorization callback
receives the validated request and credentials and returns the grant
writer for the authorized caller. It raises on denial before the adapter
acquires a database connection. Provide `other_submissions` to delegate
comparison and measurement requests.

### Comparison and measurement submissions (A25)

`PostgresJobSubmission(pool.acquire, authorize, max_waiting=50)` queues
`POST /v1/comparisons` and `POST /v1/measurements`; pass it as
`other_submissions`. Like ingest, `authorize` receives the validated request
and credentials, raises 401 or 403 on denial, and returns a grant writer.
The job, its ordered `comparison_input` rows (input 1 is the reference) and
the grant commit in one transaction.

Before anything is written, stored metadata is checked. A request that could
never run gets 409 with a reason code, and `observation_ids` naming the
inputs at fault where there are any:

| Code | Applies to | Meaning |
| --- | --- | --- |
| `INPUT_NOT_AVAILABLE` | both | an input is not a stored observation |
| `INPUTS_SAME_EPOCH` | comparison | two inputs share a midpoint, so there is no time baseline |
| `FOOTPRINT_UNAVAILABLE` | comparison | an input has no spherical footprint, so shared sky cannot be checked |
| `INPUTS_NO_SHARED_SKY` | comparison | an input's footprint cap misses the reference's |
| `TARGET_NOT_AVAILABLE` | measurement | the source or track is not stored |
| `TRACK_NOT_ELIGIBLE` | measurement | the track has no motion fit to follow |

Footprint caps contain their footprints, so `INPUTS_NO_SHARED_SKY` is never
a false refusal. The worker makes the exact coverage and science checks
(A1 and the later gates) and rejects a job with its own reason code.

The same work is queued once. Each job stores an `execution_signature`, a
SHA-256 of its kind, the validated request and the pipeline version. A
submission that matches a queued, running, retrying or succeeded job returns
that job; after a rejected or failed job it queues a new one. Grant writers
are called for the returned job too, so they must be idempotent.

While `max_waiting` comparison and measurement jobs are queued, running or
retrying, new work gets 429 `QUEUE_FULL` with `Retry-After: 60`. A repeat
of waiting work still gets its job back. The limit is soft: a burst of
different requests can overshoot it by its size.

`production.py` wires this service: the tokens in `SPHEREX_INGEST_TOKENS` may
queue all three kinds of job, and other callers get 401. Docker Compose runs
the API with all three workers. Outside Compose, start each worker as shown
below; a job with no worker stays `queued`.

`GET /v1/observations` accepts a sky cone, timezone-aware `start` and `end`,
`band`, `product`, `limit` and `offset`. The injected `observation_search`
service applies visibility, region and time filters before pagination.
Results include public UUIDs, archive IDs, observation midpoints, sky
centres and reported capabilities. The route returns 503 until that
service is configured.

Pass `PostgresObservationSearch(db, scope)` as `observation_search` with
schema v2.2. The scope returns visible observation UUIDs and their
capabilities. Time filtering includes the start and excludes the end.
A cone search first takes the observations whose bounding caps meet the cone
(`footprint_candidates`), then keeps only those whose stored footprint
polygon reaches the cone (`Footprint.reaches`). Observations without
spherical footprints are excluded from region searches. Pagination orders by
exposure midpoint and public UUID.

`GET /v1/provenance/{run_id}` reports recorded job inputs by observation UUID,
archive ID and SHA-256, and the run's result files (`artifacts`) by UUID, type
and SHA-256. The server's file paths are not published. The run ID is the job
ID, and scientific products link here through `provenance_url`. Pass `PostgresProvenance(db, authorize)` as
`provenance`. The callback must authorize the run and its input metadata.
The adapter returns 404 for a missing run and 409 when immutable input
provenance is unavailable, including runs with no recorded input links.

`GET /v1/candidates` accepts job UUID, sky cone, time range, flag, review
state and pagination filters. A track matches the time range or cone when
any of its member detections does, since a moving object is somewhere else
at each epoch. `flag` must be one of the `TrackQualityFlag` names (422
otherwise) and is filtered in SQL. `GET /v1/tracks/{track_id}` returns track
epochs, provisional status, motion rates and, when fitted, the rate
variances; the off-diagonal covariance terms are null because the schema
stores only per-axis uncertainties. `alternatives` stays empty until
alternative links are stored. Each epoch has the `provenance_url` of the run
that detected it. `spectrum` and `light_curve` hold the measurements that
followed the track, in the fields of a fixed source, and `residuals` the signed
difference-image evidence at its detections; all three are empty when there is
none. Pass `PostgresCandidateRead(pool, scope, authorize_track)` as
`candidates` with schema v2.2. A missing or concealed track returns 404.

Source spectrum and light curve routes read through `PostgresSourceScience(pool,
authorize)` as `source_science`. Responses carry signed flux in µJy,
wavelength in µm, timestamps with timezones and measurement status. An upper
limit is reported with status `upper_limit` in both routes, keeps its signed
flux, and carries `upper_limit_ujy` = max(0, flux) + `limit_sigma` ×
uncertainty (the A18/A21 rule) and its one-sided Gaussian
`limit_confidence`. `passband_key` is null: the detector alone does not
define a passband, and A21 passband groups are not stored yet.

`POST /v1/candidates/{track_id}/reviews` accepts a decision and a nonblank
rationale. The injected `review_service` derives the reviewer identity
from verified credentials, checks access to the track and commits the
review before returning its public ID and timestamp. The route responds
with HTTP 201 after that service succeeds.

Use `PostgresCandidateReview(pool.acquire, authorize_review)` as the review
service. The callback verifies credentials and track access on the supplied
connection. It returns the verified reviewer identity, returns `None` for
a concealed or missing track, or raises an HTTP error (401 or 403).
`create_review_app` below raises 403 for any track outside a token's grant,
whether or not it exists, so it never reveals which tracks exist.
The write appends the review and sets the track state to accepted, rejected
or under review in one transaction.

For a review deployment, `create_review_app(pool.acquire, grants)` wires
the PostgreSQL adapter to bearer credential verification. Supply SHA-256
digests of independently generated high-entropy tokens, mapped to
`ReviewerGrant` records with verified identities and allowed track UUIDs.
Load the grants from deployment configuration and serve behind HTTPS.
Replace the configuration and restart to revoke a token. The factory
configures the review endpoint and leaves other services to their own
application wiring.

`tests/test_api_postgres_integration.py` covers the ingest route (401
without credentials, 202 and `queued` with them), a grant failure rolling
back the queued job, the exact cone filter, candidate filters across
epochs, upper limits, and reviews through `create_review_app` (401, 401
for a wrong token, 403 outside the grant, 201). It also covers comparison
and measurement submissions: inputs stored in request order, every 409
reason code with nothing written, one job for repeated work until that job
fails, and 429 on a full queue.

Its Task 35 tests use the deployed app's own wiring: all six job states, 401
on every write route for missing, wrong or borrowed credentials, 422 for
malformed requests with nothing written, and the queue limit. A valid token
gets 422, not 401, for a malformed body; so does an anonymous caller, because
the body is checked first.

`tests/test_api_appendix_a.py` compares the OpenAPI document with plan
Appendix A: the exact set of `/v1` routes, the success and refusal codes of
each, and the fields the plan names. The
[Task 35 report](../../docs/research/task-35-api-integration.md) maps every
acceptance criterion to its tests and lists the limits.


## Run everything with Docker Compose (A25)

Copy `.env.example` to `.env`, set the secrets, then:

```sh
SPHEREX_GIT_SHA=$(git rev-parse HEAD) docker compose up -d --build
curl -s http://127.0.0.1:8000/v1/health
```

Health answers 200 once PostgreSQL and the three workers are connected.
`SPHEREX_GIT_SHA` is built into the image and written to every run manifest;
without it the manifest's `git_sha` is null.

| Service | Runs | Files |
| --- | --- | --- |
| `api` | the API and the web app | none |
| `worker` | ingest jobs | writes `/data/fits` |
| `comparison-worker` | comparison jobs | reads `/data/fits`, writes `/data/runs` |
| `measurement-worker` | measurement jobs | reads `/data/fits`, writes `/data/runs` |

The science workers mount the FITS store read-only, so they cannot change an
input.

`scripts/run_pipeline_demo.py` takes two images through all three kinds of job
over the API; see [the recorded run](../../docs/research/task-a25-pipeline-demo.md).

## PostgreSQL job dispatch

PostgreSQL is the queue and the source of job state and typed error codes.
The API commits the queued job before returning HTTP 202. Task 31 workers
poll PostgreSQL and claim eligible jobs in a short transaction using row
locks with `SKIP LOCKED`. Workers run the job after the claim commits.
The lease and attempt token let workers reclaim expired work and prevent
stale attempts from publishing results. Task 31 owns the claim, heartbeat
and retry implementation.

The status adapter returns output IDs only for succeeded jobs, so a queued
job with an early input link reports none.

### Run the ingest worker locally

Apply the database schema through v2.2 and the detector bands, set
`SPHEREX_DATABASE_URL`, then run the worker:

```sh
psql "$SPHEREX_DATABASE_URL" -f docs/database/seed_spectral_bands.sql
uv run python -m spherex_reduction.ingest_worker /path/to/fits-store
```

Without the band rows every job fails with `DETECTOR_BAND_NOT_CONFIGURED`.
Add `--once` to process at most one eligible job. The storage directory
must be available to downstream science processes.

Worker defaults:
- `--lease-seconds 600` (10 minutes): bounds crash recovery while giving FITS downloads headroom.
- `--heartbeat-interval 60` (1 minute): renews the active owner's lease ~10 times per lease window during downloads (`renew_lease`).
- `--poll-interval 2` (2 seconds): balances queue responsiveness against idle PostgreSQL polling load.

**Retries.** Each attempt's download already retries transient failures
three times with growing waits (`download_product`). A job whose download
still fails transiently becomes `retrying` and is claimed again on the next
poll, at most three attempts in all. A job whose worker dies keeps its lease
until it expires, is then claimed again, and after three attempts fails with
`ATTEMPT_LIMIT`. An unexpected error in one job is logged and the worker
carries on. While the database is down, the worker tries to reconnect on every
poll. The [A27 report](../../docs/research/task-a27-recovery.md) records what
happens to jobs when a worker is killed or the database crashes.

**Reason codes** a client can see in `reason_code`:

| Code | State | Meaning |
| --- | --- | --- |
| `ARCHIVE_UNAVAILABLE` | `retrying`, then `failed` | network error, timeout, incomplete download, HTTP 429 or 5xx |
| `ARCHIVE_PRODUCT_NOT_FOUND` | `rejected` | HTTP 404 |
| `ARCHIVE_REQUEST_REJECTED` | `rejected` | any other HTTP error |
| `INVALID_ARCHIVE_PRODUCT` | `rejected` | the URL or product failed validation |
| `NOT_A_FITS_PRODUCT` | `rejected` | no readable `IMAGE` extension with `DETECTOR` |
| `DETECTOR_BAND_NOT_CONFIGURED` | `failed` | no `spectral_band` row for the detector |
| `ARCHIVE_CHECKSUM_MISMATCH` | `rejected` | the archive ID is stored with a different SHA-256 |
| `LOCAL_STORAGE_ERROR` | `failed` | the store directory could not be written |
| `ATTEMPT_LIMIT` | `failed` | three attempts used |

**Disk.** Each attempt downloads to `<store>/<lease token>/`. Only a file that
becomes a stored observation is kept; every other download (failed,
refused, fenced, or a duplicate of an observation already stored) is
removed when its attempt ends.

**Liveness.** Each worker names its PostgreSQL connection, for example
`spherex-ingest-worker` (`job_queue.WORKER_NAMES`).
`job_queue.workers_connected(db)` is true while at least one worker of every
kind is connected, even with an empty queue, and is the API's `worker`
readiness probe. So `GET /v1/health` answers 503 when any kind of job would
wait with nobody to run it.

#### Task 31 scope boundary

Task 31 owns the PostgreSQL job queue lifecycle (`FOR UPDATE SKIP LOCKED` claims,
lease/heartbeat renewal, stale-worker fencing, retry/error classification, and
atomic publication) and `ingest` worker execution (`job_type = 'ingest'`).
A24 governs the schema/persistence lease and publication contract. The queue
code is shared (`job_queue.py`), and each worker claims one job type:
`ingest_worker` never claims a `comparison` or `measurement` job (A25).

`tests/test_ingest_worker_integration.py` covers concurrent claims, lease
expiry and reclaim, stale-worker fencing, heartbeat renewal, error
classification by HTTP code, the attempt limit, atomic publication
rollback, download clean-up, the poll loop surviving an unexpected error and
the liveness probe. CI runs it against PostgreSQL 17.

### Run the science workers locally (A25)

`comparison_worker` and `measurement_worker` share `job_run.py`: it claims a
job, keeps its lease, sorts refusals from faults and publishes everything in
one transaction. Each worker adds its own science and its own rows.

### Run the comparison worker locally (A25)

```sh
uv run python -m spherex_reduction.comparison_worker /path/to/run-store
```

It needs the same `SPHEREX_DATABASE_URL`, and it reads each input from the
path stored at ingest, so it must see the ingest worker's storage directory.
`--once` processes at most one job. The lease, heartbeat, poll interval and
three-attempt limit are the ingest worker's defaults.

A job runs these steps on its inputs, reference first:

1. Check every file against the SHA-256 stored at ingest.
2. Check that each target can be tracked against the reference (A1).
3. Detect and fit the sources of each image, inside the cutout if one is set.
4. Link detections across dates into candidate tracks, with a motion fit and
   review flags.
5. For each target that passes every difference gate, subtract the reference
   and group the significant pixels into signed residuals.
6. Publish the detections, tracks, difference images, residuals and run
   manifest in one transaction, only while the lease is still held.

The manifest is `<run-store>/<lease token>/run_manifest.json`, recorded as a
`run_manifest` artifact with its SHA-256. It holds the job's execution
signature, input hashes, parameters, decisions and results.

**Difference mode** (decision D2). A closed gate never fails the job: direct
tracking stands on its own, no difference is stored for that target, and the
manifest's `differences` entry gives the reason in `refused_by`. The gates run
in this order:

| `refused_by` starts with | Gate |
| --- | --- |
| `suitability:` | A1: same detector and calibration, matching passbands, enough usable shared sky |
| `coverage:` | the cutout lies fully inside both images |
| `alignment:` | A11: held-out stars line up |
| `psf_match:` | Task 14: star shapes and fluxes match |
| `input_uncertainty:` | both matched images carry variance |
| `noise:` | Tasks 16 and 17: blank-sky median, scatter and tails |

A pair that passes stores `difference_<input order>.fits` as a
`difference_fits` artifact (difference, variance and valid mask) and its
residuals as `difference_residual` rows: positive where the target is
brighter. Each residual links to the epoch detections at its position.
Residuals never enter tracks. `quality_flags` is a bitmask of `ResidualFlag`
(`residuals.py`): 1 image edge, 2 beside a masked pixel, 4 single pixel,
8 opposite sign next to it. `signed_flux` stays null because the flux of a
residual is not measured yet.

`GET /v1/tracks/{track_id}` returns the residuals at a track's detections. The
other residuals and the refusal reason are only in the database and the manifest.

| Code | State | Meaning |
| --- | --- | --- |
| an A1 reason, such as `NO_VARIANCE` or `NO_OVERLAP` | `rejected` | a target cannot be tracked against the reference |
| `TIME_SPAN_TOO_LONG` | `rejected` | the inputs span more than 120 h, the longest checked for straight-line motion |
| `TOO_MANY_SOURCES` | `rejected` | too many source pairs to link; request a smaller cutout |
| `NO_USABLE_SKY` | `rejected` | an image has no usable sky pixels to measure its background |
| `UNREADABLE_INPUT` | `rejected` | a stored file is not a usable Level 2 product |
| `INPUT_NOT_AVAILABLE` | `rejected` | fewer than two inputs, or one has no stored SHA-256 |
| `INPUT_CHANGED` | `failed` | a stored file no longer matches its SHA-256 |
| `LOCAL_STORAGE_ERROR` | `retrying`, then `failed` | a stored file could not be read, or a result file could not be written |
| `ATTEMPT_LIMIT` | `failed` | three attempts used |

`tests/test_comparison_worker_integration.py` runs whole jobs on fixtures, on
the DR1 Ophelia pair (refused by A1) and, with `SPHEREX_M101_DR1_DIR` set, on a
December 2025 M101 pair that passes every gate.

### Run the measurement worker locally (A25)

```sh
uv run python -m spherex_reduction.measurement_worker /path/to/run-store
```

It takes the same settings as the comparison worker. A job measures one target
in every input and stores one `source_measurement` row per input:

1. Check every file against the SHA-256 stored at ingest.
2. Find the target. A `source_id` is measured at its stored position. A
   `position` within 1 arcsec of a stored source is that source; otherwise a new
   source is created when the job publishes. A `track_id` is refitted from its
   stored detections and followed to each input's midpoint.
3. Sum the pixels in the aperture, less the median of a sky annulus. A 2.5-pixel
   aperture uses the annulus checked in A17 and A18, 5 to 9 pixels; a larger one
   keeps the same 2.5-pixel gap and 4-pixel width.
4. Publish the rows and the run manifest in one transaction.

| `value_status` | Meaning |
| --- | --- |
| `measured` | signed flux in µJy, with its uncertainty when the file has usable variance |
| `masked` | an unusable pixel in the aperture, or no usable sky in the annulus; no flux |
| `no_coverage` | the aperture and annulus do not fit inside the image; no flux |

A gap does not fail the job. `method` is `forced_fixed` for a source or position
and `forced_track` for a track. `quality_flags` holds every FLAGS bit set inside
the aperture, so a masked row shows why; bit names are in the file's header.

The stored flux is the plain aperture sum. When a file carries its ePSF, the
manifest adds the throughput and the corrected total flux. No upper limits are
stored: when to report one is still open (A18), and a limit can be computed
from the stored flux and uncertainty.

`GET /v1/sources/{source_id}/spectrum` and `/lightcurve` read the rows of a
source, and `GET /v1/tracks/{track_id}` those of a track.

| Code | State | Meaning |
| --- | --- | --- |
| `NOT_MEASURABLE` | `rejected` | an input has no usable FLAGS or calibrated unit |
| `TARGET_NOT_AVAILABLE` | `rejected` | the source or track is no longer stored |
| `TRACK_NOT_ELIGIBLE` | `rejected` | the track has fewer than two detections with sky positions |
| `TIME_SPAN_TOO_LONG` | `rejected` | an input and the track's detections span more than 120 h |
| `TRACK_POSITION_UNCERTAIN` | `rejected` | the predicted position is uncertain by more than half a pixel (1 sigma) |

`UNREADABLE_INPUT`, `INPUT_NOT_AVAILABLE`, `INPUT_CHANGED`, `LOCAL_STORAGE_ERROR`
and `ATTEMPT_LIMIT` mean the same as for a comparison job; here one input is enough.

`tests/test_measurement_worker_integration.py` runs whole jobs on fixtures,
follows a track found by a comparison job, and checks the A17 reference flux on
the DR1 Ophelia image.
