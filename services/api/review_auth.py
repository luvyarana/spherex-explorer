"""Wire reviewer credentials and track grants into the review endpoint."""

from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from uuid import UUID

from fastapi import FastAPI, HTTPException

from services.api.main import create_app
from services.api.review_store import PostgresCandidateReview, ReviewConnection


@dataclass(frozen=True)
class ReviewerGrant:
    identity: str
    tracks: frozenset[UUID]


def create_review_app(
    acquire: Callable[[], AbstractAsyncContextManager[ReviewConnection]],
    grants: Mapping[bytes, ReviewerGrant],
) -> FastAPI:
    """Build a review API from provisioned SHA-256 digests of random bearer tokens."""
    configured = tuple(grants.items())
    if any(len(digest) != 32 or not grant.identity.strip() for digest, grant in configured):
        raise ValueError("Reviewer grants require SHA-256 digests and nonblank identities.")

    async def authorize(db: ReviewConnection, track_id: UUID, authorization: str | None) -> str:
        scheme, _, token = (authorization or "").partition(" ")
        grant = None
        if scheme.lower() == "bearer" and token and not any(char.isspace() for char in token):
            digest = sha256(token.encode()).digest()
            for expected, candidate in configured:
                if compare_digest(digest, expected):
                    grant = candidate
        if grant is None:
            raise HTTPException(
                401,
                detail={"code": "AUTHENTICATION_REQUIRED"},
                headers={"WWW-Authenticate": "Bearer"},
            )
        if track_id not in grant.tracks:
            raise HTTPException(403, detail={"code": "REVIEW_ACCESS_DENIED"})
        return grant.identity

    return create_app(review_service=PostgresCandidateReview(acquire, authorize))
