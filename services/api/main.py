"""Versioned HTTP service with bounded dependency readiness checks."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from services.api.contracts import (
    AcceptedJob,
    CandidatePage,
    CandidateQuery,
    CandidateReviewRequest,
    CandidateReviewResult,
    ComparisonRequest,
    IngestRequest,
    JobStatus,
    MeasurementRequest,
    ObservationPage,
    ObservationQuery,
    RunProvenance,
    SourceLightCurve,
    SourcePage,
    SourceQuery,
    SourceSpectrum,
    TrackDetail,
)

COMPONENTS = ("postgresql", "worker")
Probe = Callable[[], Awaitable[bool]]

_REFUSALS = {
    401: "Missing or unknown credentials",
    403: "The credentials do not cover this resource",
    404: "Not found, or not visible to the caller",
    409: "Stored data cannot satisfy the request; `detail.code` says why",
    429: "The job queue is full; retry after the `Retry-After` seconds",
    503: "The service behind this route is not configured",
}


def _refusals(*codes: int) -> dict[int | str, dict[str, object]]:
    """The OpenAPI entries of the refusals a route can answer with."""
    return {code: {"description": _REFUSALS[code]} for code in codes}


class SubmissionService(Protocol):
    """Authorize requests and return a job UUID only after transaction commit.

    Implementations must reject missing/invalid credentials with 401 and
    insufficient scope with 403 before writing. Science incompatibility is
    409. This seam does not dispatch workers or implement database writes.
    """

    async def submit(
        self,
        kind: str,
        payload: ComparisonRequest | IngestRequest | MeasurementRequest,
        authorization: str | None,
    ) -> UUID: ...


class JobStatusService(Protocol):
    """Read job status after enforcing caller access.

    Raise HTTP 401 or 403 for denied access, or return None when no job is
    visible to the caller. Return only fields safe for the API response.
    """

    async def get_status(self, job_id: UUID, authorization: str | None) -> JobStatus | None: ...


class SourceSearchService(Protocol):
    """Return only sources visible to the caller, including anonymous browsing."""

    async def search(self, query: SourceQuery, authorization: str | None) -> SourcePage: ...


class ObservationSearchService(Protocol):
    """Search the observations and capabilities visible to the caller."""

    async def search(
        self, query: ObservationQuery, authorization: str | None
    ) -> ObservationPage: ...


class ProvenanceService(Protocol):
    """Read provenance after enforcing access to the run and its input metadata."""

    async def get_provenance(self, run_id: UUID, authorization: str | None) -> RunProvenance: ...


class CandidateReadService(Protocol):
    """Return candidate and track data visible to the caller."""

    async def search(self, query: CandidateQuery, authorization: str | None) -> CandidatePage: ...

    async def get_track(self, track_id: UUID, authorization: str | None) -> TrackDetail | None: ...


class SourceScienceService(Protocol):
    """Return only science products visible to the caller."""

    async def spectrum(
        self, source_id: UUID, authorization: str | None
    ) -> SourceSpectrum | None: ...

    async def light_curve(
        self, source_id: UUID, authorization: str | None
    ) -> SourceLightCurve | None: ...


class CandidateReviewService(Protocol):
    """Verify reviewer identity and track access before committing a review."""

    async def submit_review(
        self, track_id: UUID, payload: CandidateReviewRequest, authorization: str | None
    ) -> CandidateReviewResult | None: ...


def create_app(
    probes: Mapping[str, Probe] | None = None,
    *,
    submissions: SubmissionService | None = None,
    job_status: JobStatusService | None = None,
    source_search: SourceSearchService | None = None,
    observation_search: ObservationSearchService | None = None,
    provenance: ProvenanceService | None = None,
    candidates: CandidateReadService | None = None,
    source_science: SourceScienceService | None = None,
    review_service: CandidateReviewService | None = None,
) -> FastAPI:
    """Build an API; probes verify the database and the workers are connected."""
    checks = dict(probes or {})
    if set(checks) - set(COMPONENTS):
        raise ValueError("Unknown readiness component.")
    app = FastAPI(title="SPHEREx Explorer API", version="0.1.0")

    async def submit(kind, payload, authorization):
        if submissions is None:
            raise HTTPException(503, detail={"code": "SUBMISSION_UNAVAILABLE"})
        job_id = await submissions.submit(kind, payload, authorization)
        return AcceptedJob(job_id=job_id, status_url=f"/v1/jobs/{job_id}")

    @app.get(
        "/v1/observations",
        response_model=ObservationPage,
        responses=_refusals(503),
    )
    async def search_observations(
        query: Annotated[ObservationQuery, Query()],
        authorization: Annotated[str | None, Header()] = None,
    ) -> ObservationPage:
        if observation_search is None:
            raise HTTPException(503, detail={"code": "OBSERVATION_SEARCH_UNAVAILABLE"})
        return await observation_search.search(query, authorization)

    @app.post(
        "/v1/observations/ingest",
        status_code=202,
        response_model=AcceptedJob,
        responses=_refusals(401, 403, 503),
    )
    async def ingest_observation(
        payload: IngestRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> AcceptedJob:
        return await submit("ingest", payload, authorization)

    @app.post(
        "/v1/comparisons",
        status_code=202,
        response_model=AcceptedJob,
        responses=_refusals(401, 403, 409, 429, 503),
    )
    async def comparison(
        payload: ComparisonRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> AcceptedJob:
        return await submit("comparison", payload, authorization)

    @app.post(
        "/v1/measurements",
        status_code=202,
        response_model=AcceptedJob,
        responses=_refusals(401, 403, 409, 429, 503),
    )
    async def measurement(
        payload: MeasurementRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> AcceptedJob:
        return await submit("measurement", payload, authorization)

    @app.get(
        "/v1/jobs/{job_id}",
        response_model=JobStatus,
        responses=_refusals(401, 403, 404, 503),
    )
    async def read_job(
        job_id: UUID,
        authorization: Annotated[str | None, Header()] = None,
    ) -> JobStatus:
        if job_status is None:
            raise HTTPException(503, detail={"code": "JOB_STATUS_UNAVAILABLE"})
        status = await job_status.get_status(job_id, authorization)
        if status is None:
            raise HTTPException(404, detail={"code": "JOB_NOT_FOUND"})
        if status.job_id != job_id:
            raise HTTPException(500, detail={"code": "JOB_STATUS_MISMATCH"})
        return status

    @app.get(
        "/v1/sources",
        response_model=SourcePage,
        responses=_refusals(503),
    )
    async def search_sources(
        query: Annotated[SourceQuery, Query()],
        authorization: Annotated[str | None, Header()] = None,
    ) -> SourcePage:
        if source_search is None:
            raise HTTPException(503, detail={"code": "SOURCE_SEARCH_UNAVAILABLE"})
        return await source_search.search(query, authorization)

    @app.get(
        "/v1/provenance/{run_id}",
        response_model=RunProvenance,
        responses=_refusals(401, 403, 404, 409, 503),
    )
    async def read_provenance(
        run_id: UUID,
        authorization: Annotated[str | None, Header()] = None,
    ) -> RunProvenance:
        if provenance is None:
            raise HTTPException(503, detail={"code": "PROVENANCE_SERVICE_UNAVAILABLE"})
        return await provenance.get_provenance(run_id, authorization)

    @app.get("/v1/candidates", response_model=CandidatePage, responses=_refusals(503))
    async def search_candidates(
        query: Annotated[CandidateQuery, Query()],
        authorization: Annotated[str | None, Header()] = None,
    ) -> CandidatePage:
        if candidates is None:
            raise HTTPException(503, detail={"code": "CANDIDATE_SERVICE_UNAVAILABLE"})
        return await candidates.search(query, authorization)

    @app.get("/v1/tracks/{track_id}", response_model=TrackDetail, responses=_refusals(404, 503))
    async def read_track(
        track_id: UUID,
        authorization: Annotated[str | None, Header()] = None,
    ) -> TrackDetail:
        if candidates is None:
            raise HTTPException(503, detail={"code": "CANDIDATE_SERVICE_UNAVAILABLE"})
        track = await candidates.get_track(track_id, authorization)
        if track is None:
            raise HTTPException(404, detail={"code": "TRACK_NOT_FOUND"})
        if track.track_id != track_id:
            raise HTTPException(500, detail={"code": "TRACK_ID_MISMATCH"})
        return track

    @app.get(
        "/v1/sources/{source_id}/spectrum",
        response_model=SourceSpectrum,
        responses=_refusals(404, 503),
    )
    async def read_spectrum(
        source_id: UUID,
        authorization: Annotated[str | None, Header()] = None,
    ) -> SourceSpectrum:
        if source_science is None:
            raise HTTPException(503, detail={"code": "SOURCE_SCIENCE_UNAVAILABLE"})
        result = await source_science.spectrum(source_id, authorization)
        if result is None:
            raise HTTPException(404, detail={"code": "SOURCE_NOT_FOUND"})
        if result.source_id != source_id:
            raise HTTPException(500, detail={"code": "SOURCE_ID_MISMATCH"})
        return result

    @app.get(
        "/v1/sources/{source_id}/lightcurve",
        response_model=SourceLightCurve,
        responses=_refusals(404, 503),
    )
    async def read_light_curve(
        source_id: UUID,
        authorization: Annotated[str | None, Header()] = None,
    ) -> SourceLightCurve:
        if source_science is None:
            raise HTTPException(503, detail={"code": "SOURCE_SCIENCE_UNAVAILABLE"})
        result = await source_science.light_curve(source_id, authorization)
        if result is None:
            raise HTTPException(404, detail={"code": "SOURCE_NOT_FOUND"})
        if result.source_id != source_id:
            raise HTTPException(500, detail={"code": "SOURCE_ID_MISMATCH"})
        return result

    @app.post(
        "/v1/candidates/{track_id}/reviews",
        response_model=CandidateReviewResult,
        status_code=201,
        responses=_refusals(401, 403, 404, 503),
    )
    async def submit_candidate_review(
        track_id: UUID,
        payload: CandidateReviewRequest,
        authorization: Annotated[str | None, Header()] = None,
    ) -> CandidateReviewResult:
        if review_service is None:
            raise HTTPException(503, detail={"code": "REVIEW_SERVICE_UNAVAILABLE"})
        result = await review_service.submit_review(track_id, payload, authorization)
        if result is None:
            raise HTTPException(404, detail={"code": "TRACK_NOT_FOUND"})
        if result.track_id != track_id:
            raise HTTPException(500, detail={"code": "TRACK_ID_MISMATCH"})
        return result

    @app.get("/health", tags=["Health"], deprecated=True)
    async def health_check() -> dict:
        """Legacy process health; use /v1/health for dependency readiness."""
        return {"status": "ok", "service": "spherex-explorer-api"}

    async def check_component(name: str) -> tuple[str, str]:
        if name not in checks:
            return name, "not_configured"
        try:
            ready = await asyncio.wait_for(checks[name](), timeout=2.0)
            return name, "ready" if ready is True else "unavailable"
        except Exception:
            # Do not expose database URLs, credentials or infrastructure errors.
            return name, "unavailable"

    @app.get(
        "/v1/health", tags=["Health"], responses={503: {"description": "Dependencies unavailable"}}
    )
    async def readiness_check() -> JSONResponse:
        states = dict(await asyncio.gather(*(check_component(name) for name in COMPONENTS)))
        ready = all(state == "ready" for state in states.values())
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "unavailable", "components": states},
        )

    return app


app = create_app()
