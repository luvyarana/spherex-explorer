# Task 30 API service

This service is in development. The request models in `contracts.py` cover
ordered comparison inputs and standalone measurement targets. POST comparison
and measurement routes validate requests and call an injected submission
service. Without that service they return 503. The service must authorize
the caller and commit the job before returning its UUID; HTTP 202 includes
that ID and its status URL. The current tests use a test backend, not a real
database transaction. `GET /v1/jobs/{job_id}` uses an injected `job_status` service to return job
state, stage, reason code, retryability and output source or track IDs. The
service must enforce access before returning any job data. The route returns
503 until a service is configured. Production authorization, submission persistence
and dispatch still need adapters.

`PostgresJobStatus(db, authorize)` reads the stored state and reason code
by public job UUID. It checks access through the supplied callback before
querying. A `retrying` job reports that a retry is scheduled. This adapter
leaves stage and output IDs empty until their worker and visibility contracts
are wired.

The API dependencies are separate from the locked scientific environment:

```sh
python -m pip install -r services/api/requirements-test.txt
PYTHONPATH=workers/reduction python -m pytest tests/test_api_contracts.py tests/test_api_health.py
```

Use Python 3.12 for the project environment. The initial local HTTP checks
were run on Python 3.14; Python 3.12 CI coverage remains to be connected.
The requirements pin direct dependencies, not a complete transitive lock.
API tests skip when their optional service dependencies are absent.
Run `tests/test_api_submissions.py` as well to verify submission routing.

`create_app(probes=...)` accepts asynchronous boolean probes for PostgreSQL
and a recent worker heartbeat. All must return `True` for
`GET /v1/health` to return 200. Missing, false, failed or timed-out probes
return 503. Probes run concurrently with a two-second timeout each. Responses
contain coarse component states only. Production adapters are not yet wired,
so the default service returns 503. Legacy `/health` reports process health.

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

`GET /v1/observations` accepts a sky cone, timezone-aware `start` and `end`,
`band`, `product`, `limit` and `offset`. The injected `observation_search`
service applies visibility, region and time filters before pagination.
Results include public UUIDs, archive IDs, observation midpoints, sky
centres and reported capabilities. The route returns 503 until that
service is configured.

Pass `PostgresObservationSearch(db, scope)` as `observation_search` with
schema v2.2. The scope returns visible observation UUIDs and their
capabilities. Time filtering includes the start and excludes the end.
Region filtering uses bounding caps, so some returned footprints may miss
the cone. Observations without spherical footprints are excluded from
region searches. Pagination orders by exposure midpoint and public UUID.

`GET /v1/provenance/{run_id}` reports recorded job inputs by observation UUID,
archive ID and SHA-256. Pass `PostgresProvenance(db, authorize)` as
`provenance`. The callback must authorize the run and its input metadata.
The adapter returns 404 for a missing run and 409 when immutable input
provenance is unavailable, including runs with no recorded input links.

`GET /v1/candidates` accepts job UUID, sky cone, time range, flag, review
state and pagination filters. `GET /v1/tracks/{track_id}` returns track
epochs and alternatives, provisional status, motion rates and covariance
when available. Pass `PostgresCandidateRead(pool, scope, authorize_track)` as
`candidates` with schema v2.2. A missing or concealed track returns 404.

Source spectrum and light curve routes read through `PostgresSourceScience(pool,
authorize)` as `source_science`. Responses carry signed flux in µJy, wavelength
in µm, timestamps with timezones and measurement status. Light curve
points also carry passband keys and upper-limit metadata. Both adapters are
verified against PostgreSQL 17 via `tests/test_api_postgres_integration.py`.

`POST /v1/candidates/{track_id}/reviews` accepts a decision and a nonblank
rationale. The injected `review_service` derives the reviewer identity
from verified credentials, checks access to the track and commits the
review before returning its public ID and timestamp. The route responds
with HTTP 201 after that service succeeds.

Use `PostgresCandidateReview(pool.acquire, authorize_review)` as the review
service. The callback verifies credentials and track access on the supplied
connection. It returns the verified reviewer identity, returns `None` for
a concealed or missing track, or raises an HTTP authentication error.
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

Local PostgreSQL 17.11 verification on schema v2.2 exercised the ingest
HTTP route with a test authorization policy and a transactional grant
table. An authorized request returned 202 after the job and its grant
committed. The returned status URL reported `queued` to the caller
allowed to read it. A simulated grant failure rolled back both rows.
This check covers submission and status lookup. Worker dispatch,
download and observation publication require the worker integration.


## PostgreSQL job dispatch

PostgreSQL is the queue and the source of job state and typed error codes.
The API commits the queued job before returning HTTP 202. Task 31 workers
poll PostgreSQL and claim eligible jobs in a short transaction using row
locks with `SKIP LOCKED`. Workers run the job after the claim commits.
The lease and attempt token let workers reclaim expired work and prevent
stale attempts from publishing results. Task 31 owns the claim, heartbeat
and retry implementation.

On PostgreSQL 17.11, a seeded queued ingest job returned an empty
`output_observation_ids` list even with an observation link present.
After setting the job to `succeeded`, the status adapter returned the
linked observation's public UUID. This verifies the status lookup with
seeded rows. The full ingest lifecycle awaits the Task 31 worker.

### Run the ingest worker locally

Install `asyncpg` in the project Python environment and apply the database
schema through v2.2. Configure spectral band rows named by detector, such
as `D2`. Set `SPHEREX_DATABASE_URL` for the worker connection, then run:

```sh
PYTHONPATH=workers/reduction python -m spherex_reduction.ingest_worker /path/to/fits-store
```

Add `--once` to process at most one eligible job. The storage directory
must be available to downstream science processes.

Worker defaults:
- `--lease-seconds 600` (10 minutes): bounds crash recovery while giving FITS downloads headroom.
- `--heartbeat-interval 60` (1 minute): renews the active owner's lease ~10 times per lease window during downloads (`renew_lease`).
- `--poll-interval 2` (2 seconds): balances queue responsiveness against idle PostgreSQL polling load.

#### Task 31 scope boundary

Task 31 owns the PostgreSQL job queue lifecycle (`FOR UPDATE SKIP LOCKED` claims,
lease/heartbeat renewal, stale-worker fencing, retry/error classification, and
atomic publication) and `ingest` worker execution (`job_type = 'ingest'`).
A24 governs the schema/persistence lease and publication contract. Classical
worker execution for `comparison` and `measurement` jobs belongs to A25 and is
not claimed by `ingest_worker`.

Verified on PostgreSQL 17.11 using a cached Ophelia DR1 FITS file in place
of the network download. A queued job and a job with an expired lease
both reached `succeeded` and exposed the same observation UUID through
the status adapter. The database held one observation and one footprint,
with one input link per job. The worker returned no work on the empty
queue.

Concurrent claims, lease expiration/reclaim, stale-worker fencing, heartbeat
lease renewal, retry/error classification, and atomic publication rollback are
verified against PostgreSQL 17 via:

```sh
SPHEREX_TEST_DATABASE_URL=postgresql://... PYTHONPATH=workers/reduction pytest tests/test_ingest_worker_integration.py
```
