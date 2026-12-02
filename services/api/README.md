# Task 30 API service

This service is in development. The request models in `contracts.py` cover
ordered comparison inputs and standalone measurement targets. Submission,
lookup, authorization and persistence routes are not yet connected.

The API dependencies are separate from the locked scientific environment:

```sh
python -m pip install -r services/api/requirements-test.txt
PYTHONPATH=workers/reduction python -m pytest tests/test_api_contracts.py tests/test_api_health.py
```

Use Python 3.12 for the project environment. The initial local HTTP checks
were run on Python 3.14; Python 3.12 CI coverage remains to be connected.
The requirements pin direct dependencies, not a complete transitive lock.
API tests skip when their optional service dependencies are absent.

`create_app(probes=...)` accepts asynchronous boolean probes for PostgreSQL,
Redis and a recent worker heartbeat. All must return `True` for
`GET /v1/health` to return 200. Missing, false, failed or timed-out probes
return 503. Probes run concurrently with a two-second timeout each. Responses
contain coarse component states only. Production adapters are not yet wired,
so the default service returns 503. Legacy `/health` reports process health.

Request bounds (100 inputs, 60 arcminute cutout width, 50 pixel aperture
radius) are provisional resource limits requiring workflow review. They do
not establish science eligibility. Only the audited `primary` plane selector
is currently accepted. IDs are UUIDs, and measurement requests must specify
exactly one fixed source, track or sky position.
