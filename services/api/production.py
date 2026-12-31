"""The deployed API: every service on PostgreSQL, configured from the environment.

Run with ``uvicorn --factory services.api.production:build_app``.

Environment:

- ``SPHEREX_DATABASE_URL``: PostgreSQL DSN, schema v2.2 (required).
- ``SPHEREX_INGEST_TOKENS``: comma-separated SHA-256 hex digests of bearer
  tokens allowed to queue jobs of every kind: ingest, comparison, measurement.
- ``SPHEREX_REVIEWERS``: comma-separated ``<sha256 hex>:<identity>`` pairs
  allowed to review any track.
- ``SPHEREX_WEB_DIST``: built web app served at ``/`` (optional).

Reads are public: DR1 is a public archive, so every observation, source,
track, job and provenance record is visible to anonymous callers. Writes
need a bearer token whose SHA-256 digest is configured; tokens themselves
never reach the server's configuration. Without tokens the write routes
answer 401 to everyone.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from services.api.candidate_store import PostgresCandidateRead
from services.api.ingest_store import PostgresIngestSubmission
from services.api.job_status import PostgresJobStatus
from services.api.job_submission import PostgresJobSubmission
from services.api.main import create_app
from services.api.observation_search import PostgresObservationSearch
from services.api.provenance import PostgresProvenance
from services.api.review_auth import (
    ReviewerGrant,
    bearer_match,
    review_authorizer,
    unauthenticated,
)
from services.api.review_store import PostgresCandidateReview
from services.api.source_science import PostgresSourceScience
from services.api.source_search import PostgresSourceSearch
from spherex_reduction.ingest_worker import worker_connected


class LazyPool:
    """An asyncpg pool opened on first use, inside the server's event loop."""

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._pool: asyncpg.Pool | None = None
        self._lock = asyncio.Lock()

    async def _get(self) -> asyncpg.Pool:
        async with self._lock:
            if self._pool is None:
                self._pool = await asyncpg.create_pool(self._dsn, min_size=1, max_size=10)
        return self._pool

    @asynccontextmanager
    async def acquire(self):
        pool = await self._get()
        async with pool.acquire() as conn:
            yield conn

    async def fetch(self, query: str, *args: object):
        return await (await self._get()).fetch(query, *args)

    async def fetchrow(self, query: str, *args: object):
        return await (await self._get()).fetchrow(query, *args)

    async def fetchval(self, query: str, *args: object):
        return await (await self._get()).fetchval(query, *args)


def _digest(text: str) -> bytes:
    digest = bytes.fromhex(text.strip())
    if len(digest) != 32:
        raise ValueError("Token digests must be 64 hex characters (SHA-256).")
    return digest


def parse_ingest_tokens(value: str) -> dict[bytes, bool]:
    return {_digest(item): True for item in value.split(",") if item.strip()}


def parse_reviewers(value: str) -> dict[bytes, ReviewerGrant]:
    grants = {}
    for item in value.split(","):
        if not item.strip():
            continue
        digest, _, identity = item.partition(":")
        if not identity.strip():
            raise ValueError("Reviewers are <sha256 hex>:<identity> pairs.")
        grants[_digest(digest)] = ReviewerGrant(identity.strip(), None)
    return grants


def build_app(env: Mapping[str, str] = os.environ) -> FastAPI:
    """The API wired to PostgreSQL; fails fast on missing or malformed configuration."""
    dsn = env.get("SPHEREX_DATABASE_URL")
    if not dsn:
        raise RuntimeError("Set SPHEREX_DATABASE_URL to the PostgreSQL v2.2 database.")
    ingest_tokens = parse_ingest_tokens(env.get("SPHEREX_INGEST_TOKENS", ""))
    reviewers = parse_reviewers(env.get("SPHEREX_REVIEWERS", ""))
    pool = LazyPool(dsn)

    async def authorize_job(_request, authorization):
        if not bearer_match(authorization, ingest_tokens):
            raise unauthenticated()

        async def no_grant_table(_db, _job_id):  # jobs are public, like the archive
            return None

        return no_grant_table

    async def public(*_args):
        return None

    async def visible(*_args):
        return True

    # shortcut: the scope lists every public ID on each request; fine for one
    # survey field, replace with a SQL-side "public" rule when tables grow large.
    async def observation_scope(_auth):
        rows = await pool.fetch("SELECT public_id FROM observation")
        return {row["public_id"]: [] for row in rows}

    async def source_scope(_observation_id, _auth):
        return [row["public_id"] for row in await pool.fetch("SELECT public_id FROM source")]

    async def candidate_scope(_auth):
        rows = await pool.fetch("SELECT public_id FROM candidate_track")
        return [row["public_id"] for row in rows]

    app = create_app(
        probes={
            "postgresql": lambda: pool.fetchval("SELECT true"),
            "worker": lambda: _worker_probe(pool),
        },
        submissions=PostgresIngestSubmission(
            pool.acquire,
            authorize_job,
            other_submissions=PostgresJobSubmission(pool.acquire, authorize_job),
        ),
        job_status=PostgresJobStatus(pool, public),
        observation_search=PostgresObservationSearch(pool, observation_scope),
        source_search=PostgresSourceSearch(pool, source_scope),
        provenance=PostgresProvenance(pool, public),
        candidates=PostgresCandidateRead(pool, candidate_scope, visible),
        source_science=PostgresSourceScience(pool, visible),
        review_service=PostgresCandidateReview(pool.acquire, review_authorizer(reviewers)),
    )
    web = env.get("SPHEREX_WEB_DIST")
    if web:
        if not (Path(web) / "index.html").is_file():
            raise RuntimeError(f"SPHEREX_WEB_DIST has no index.html: {web}")
        app.mount("/", StaticFiles(directory=web, html=True), name="web")  # after the API routes
    return app


async def _worker_probe(pool: LazyPool) -> bool:
    async with pool.acquire() as conn:
        return await worker_connected(conn)
