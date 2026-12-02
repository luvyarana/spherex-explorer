"""Bounded Appendix A requests; science eligibility is checked after validation."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

FiniteRA = Annotated[float, Field(ge=0, lt=360, allow_inf_nan=False)]
FiniteDec = Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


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
    output_source_ids: list[UUID] = Field(default_factory=list)
    output_track_ids: list[UUID] = Field(default_factory=list)
