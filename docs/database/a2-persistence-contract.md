# A2 persistence contract

## Observation

Store one row per archive product. Map the ingest manifest's source ID,
release, SHA-256 and UTC retrieval time to `archive_id`, `data_release`,
`sha256` and `retrieved_at`. Store the local file or object URI in
`fits_uri`. Use the exposure midpoint from FITS `DATE-AVG` for
`observation_time`, normalized to UTC, and preserve the original value
and scale together. Supply the ICRS image center and an existing spectral band.

## Comparison job

Create a queued comparison job and all of its input links in one transaction.
Each link names an existing observation and its plane. Use `primary` for
the audited single-science-plane FITS products. For a comparison, input
order starts at 1 for the reference and continues with the targets. A
failed input insert must roll back the job as well.

## Run the application integration test

Apply `schema.sql` followed by the v2, v2.1, and v2.2 migrations to a disposable
PostgreSQL database. In the project's Python environment with `asyncpg`
installed, set `SPHEREX_TEST_DATABASE_URL` to that database's PostgreSQL
connection URL and run:

```sh
python -m pytest -q tests/test_persistence_integration.py tests/test_ingest_integration.py
```

The test creates two observations and an ordered comparison. It then checks
that a comparison with a missing observation leaves no job behind. Test rows
are rolled back at the end.


## Ingest footprints

Ingest reads the IMAGE header once, builds the spherical footprint from its
WCS, and stores it alongside the observation in one transaction. A failed
footprint insert rolls back the observation. The integration test covers
successful storage and an injected footprint-write failure.
