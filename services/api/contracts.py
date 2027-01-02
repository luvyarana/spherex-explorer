"""Bounded Appendix A requests; science eligibility is checked after validation."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from spherex_reduction.archive import archive_product_identity
from spherex_reduction.track_quality import TrackQualityFlag

FiniteRA = Annotated[float, Field(ge=0, lt=360, allow_inf_nan=False)]
FiniteDec = Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


def provenance_url(run_id: UUID) -> str:
    """Where a product's inputs and result files are listed (the run is its job)."""
    return f"/v1/provenance/{run_id}"


class SkyPosition(Contract):
    ra_deg: FiniteRA
    dec_deg: FiniteDec


class Cutout(SkyPosition):
    width_arcmin: float = Field(gt=0, le=60, allow_inf_nan=False)


class ObservationInput(Contract):
    observation_id: UUID
    order: int = Field(ge=1, le=100, strict=True)
    plane_selector: Literal["primary"] = "primary"


class ComparisonRequest(Contract):
    inputs: list[ObservationInput] = Field(min_length=2, max_length=100)
    algorithm_profile: Literal["validated-v1"]
    cutout: Cutout | None = None

    @model_validator(mode="after")
    def validate_inputs(self):
        if [item.order for item in self.inputs] != list(range(1, len(self.inputs) + 1)):
            raise ValueError("Inputs must be ordered consecutively from 1.")
        ids = [item.observation_id for item in self.inputs]
        if len(set(ids)) != len(ids):
            raise ValueError("Comparison inputs must be distinct observations.")
        return self


class MeasurementRequest(Contract):
    inputs: list[ObservationInput] = Field(min_length=1, max_length=100)
    source_id: UUID | None = None
    track_id: UUID | None = None
    position: SkyPosition | None = None
    aperture_radius_pix: float = Field(gt=0, le=50, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_target(self):
        if sum(value is not None for value in (self.source_id, self.track_id, self.position)) != 1:
            raise ValueError("Specify exactly one source, track or sky position.")
        orders = [item.order for item in self.inputs]
        ids = [item.observation_id for item in self.inputs]
        if orders != list(range(1, len(self.inputs) + 1)) or len(set(ids)) != len(ids):
            raise ValueError("Inputs must be distinct and ordered consecutively from 1.")
        return self


class IngestRequest(Contract):
    archive_url: str = Field(max_length=2048)

    @field_validator("archive_url")
    @classmethod
    def validate_product(cls, value: str) -> str:
        archive_product_identity(value)
        return value


class AcceptedJob(Contract):
    job_id: UUID
    state: Literal["queued"] = "queued"
    status_url: str


class JobStatus(Contract):
    job_id: UUID
    state: Literal["queued", "running", "retrying", "succeeded", "rejected", "failed"]
    stage: str | None = None
    reason_code: str | None = None
    retryable: bool = False
    output_observation_ids: list[UUID] = Field(default_factory=list)
    output_source_ids: list[UUID] = Field(default_factory=list)
    output_track_ids: list[UUID] = Field(default_factory=list)


class SkyPageQuery(Contract):
    ra_deg: FiniteRA | None = None
    dec_deg: FiniteDec | None = None
    radius_deg: float | None = Field(default=None, gt=0, le=180, allow_inf_nan=False)
    limit: int = Field(default=50, ge=1, le=100)
    offset: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_cone(self):
        fields = (self.ra_deg, self.dec_deg, self.radius_deg)
        if any(value is not None for value in fields) and any(value is None for value in fields):
            raise ValueError("Supply right ascension, declination and radius together.")
        return self


class SourceQuery(SkyPageQuery):
    observation_id: UUID | None = None


class SourceSummary(Contract):
    source_id: UUID
    ra_deg: FiniteRA
    dec_deg: FiniteDec


class SourcePage(Contract):
    sources: list[SourceSummary]
    next_offset: int | None = Field(default=None, ge=0)


class TimedSkyPageQuery(SkyPageQuery):
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_time_range(self):
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("Start must precede end.")
        return self


class ObservationQuery(TimedSkyPageQuery):
    band: str | None = Field(default=None, min_length=1, max_length=64)
    product: str | None = Field(default=None, min_length=1, max_length=64)


class ObservationSummary(Contract):
    observation_id: UUID
    archive_id: str
    observation_time: datetime
    ra_center_deg: FiniteRA
    dec_center_deg: FiniteDec
    band: str
    product: str
    capabilities: list[str] = Field(default_factory=list)


class ObservationPage(Contract):
    observations: list[ObservationSummary]
    next_offset: int | None = Field(default=None, ge=0)


class ProvenanceInput(Contract):
    observation_id: UUID
    archive_id: str
    sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")


class ProvenanceArtifact(Contract):
    """A stored result file of the run; the server's own path is not published."""

    artifact_id: UUID
    artifact_type: str
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{64}$")
    created_at: AwareDatetime


class RunProvenance(Contract):
    run_id: UUID
    inputs: list[ProvenanceInput]
    artifacts: list[ProvenanceArtifact] = Field(default_factory=list)


class CandidateQuery(TimedSkyPageQuery):
    """Time range and cone match a track when any member detection falls inside them."""

    job_id: UUID | None = None
    flag: TrackQualityFlag | None = None
    review_state: str | None = Field(default=None, min_length=1, max_length=64)


class CandidateSummary(Contract):
    track_id: UUID
    position: SkyPosition
    review_state: str
    provisional: bool
    flags: list[str] = Field(default_factory=list)


class CandidatePage(Contract):
    candidates: list[CandidateSummary]
    next_offset: int | None = Field(default=None, ge=0)


class TrackEpoch(Contract):
    """One member detection. Its run is given per epoch: a track may join several runs."""

    observation_id: UUID
    provenance_url: str
    midpoint: AwareDatetime
    position: SkyPosition | None = None
    alternatives: list[SkyPosition] = Field(default_factory=list)


FiniteRate = Annotated[float, Field(allow_inf_nan=False)]


class SpectrumSample(Contract):
    """One measurement. An upper limit keeps its signed flux and carries the limit,
    max(0, flux) + limit_sigma x uncertainty, with its one-sided Gaussian confidence."""

    archive_id: str
    provenance_url: str
    observation_time: AwareDatetime
    status: Literal["measured", "masked", "no_coverage", "upper_limit"]
    wavelength_um: FiniteRate | None = None
    bandwidth_um: FiniteRate | None = None
    flux_ujy: FiniteRate | None = None
    flux_uncertainty_ujy: FiniteRate | None = None
    wavelength_provenance: str | None = None
    response_provenance: str | None = None
    upper_limit_ujy: FiniteRate | None = None
    limit_sigma: FiniteRate | None = None
    limit_confidence: FiniteRate | None = None


class LightCurveSample(SpectrumSample):
    """passband_key is null until an A21 passband group is stored; the detector
    alone does not define a passband (wavelength varies across it)."""

    plane_selector: str
    passband_key: str | None = None
    flux_method: str | None = None


class TrackResidual(Contract):
    """Signed difference-image evidence at one of the track's detections. It supports
    the track but is never one of its epochs; positive means the target is brighter."""

    observation_id: UUID
    artifact_id: UUID
    provenance_url: str
    position: SkyPosition | None = None
    peak_z: FiniteRate
    npix: int = Field(ge=1)
    flags: list[str] = Field(default_factory=list)


class TrackDetail(CandidateSummary):
    epochs: list[TrackEpoch]
    east_rate_arcsec_per_hour: FiniteRate | None = None
    north_rate_arcsec_per_hour: FiniteRate | None = None
    # Only the per-axis variances are stored; the off-diagonal terms are unknown (null).
    rate_covariance: (
        tuple[tuple[FiniteRate, FiniteRate | None], tuple[FiniteRate | None, FiniteRate]] | None
    ) = None
    # Forced photometry that followed this track, in the fixed-source sample fields.
    spectrum: list[SpectrumSample] = Field(default_factory=list)
    light_curve: list[LightCurveSample] = Field(default_factory=list)
    residuals: list[TrackResidual] = Field(default_factory=list)


class SourceSpectrum(Contract):
    source_id: UUID
    samples: list[SpectrumSample]


class SourceLightCurve(Contract):
    source_id: UUID
    points: list[LightCurveSample]


class CandidateReviewRequest(Contract):
    decision: Literal["confirm", "reject", "inconclusive"]
    rationale: str = Field(min_length=1, max_length=4000)

    @field_validator("rationale", mode="before")
    @classmethod
    def strip_rationale(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class CandidateReviewResult(CandidateReviewRequest):
    review_id: UUID
    track_id: UUID
    reviewer: str = Field(min_length=1)
    reviewed_at: AwareDatetime
