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
    tracks: frozenset[UUID] | None  # None: every track


def bearer_match(authorization: str | None, digests: Mapping[bytes, object]):
    """The value whose SHA-256 token digest matches the bearer token, or None.

    Every configured digest is compared in constant time, so the response
    time does not reveal which one (if any) matched.
    """
    scheme, _, token = (authorization or "").partition(" ")
    found = None
    if scheme.lower() == "bearer" and token and not any(char.isspace() for char in token):
        digest = sha256(token.encode()).digest()
        for expected, value in digests.items():
            if compare_digest(digest, expected):
                found = value
    return found


def unauthenticated() -> HTTPException:
    return HTTPException(
        401, detail={"code": "AUTHENTICATION_REQUIRED"}, headers={"WWW-Authenticate": "Bearer"}
    )


def review_authorizer(grants: Mapping[bytes, ReviewerGrant]):
    """The review service's access callback for provisioned token digests."""
    configured = dict(grants)
    if any(len(digest) != 32 or not grant.identity.strip() for digest, grant in configured.items()):
        raise ValueError("Reviewer grants require SHA-256 digests and nonblank identities.")

    async def authorize(db: ReviewConnection, track_id: UUID, authorization: str | None) -> str:
        grant = bearer_match(authorization, configured)
        if grant is None:
            raise unauthenticated()
        if grant.tracks is not None and track_id not in grant.tracks:
            raise HTTPException(403, detail={"code": "REVIEW_ACCESS_DENIED"})
        return grant.identity

    return authorize


def create_review_app(
    acquire: Callable[[], AbstractAsyncContextManager[ReviewConnection]],
    grants: Mapping[bytes, ReviewerGrant],
) -> FastAPI:
    """Build a review API from provisioned SHA-256 digests of random bearer tokens."""
    return create_app(review_service=PostgresCandidateReview(acquire, review_authorizer(grants)))
