from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

CheckStatus = Literal["pass", "flagged", "not_assessed"]
ReviewStatus = Literal["new", "acknowledged", "false_positive"]
Region = Literal["Hong Kong", "Macau"]


class RecognitionCheck(BaseModel):
    category: Literal["signal", "timestamp", "scene"]
    status: CheckStatus
    explanation: str


class ModelReview(BaseModel):
    provider: Literal["primary", "secondary"]
    model: str = Field(min_length=1, max_length=200)
    checks: list[RecognitionCheck]
    error: Literal["unavailable"] | None = None

    @model_validator(mode="after")
    def validate_checks(self):
        categories = sorted(check.category for check in self.checks)
        if (self.error is not None and categories) or (
            self.error is None and categories != ["scene", "signal", "timestamp"]
        ):
            raise ValueError("A successful model review requires all three checks; a failed review has none.")
        return self


class VerificationEvidence(BaseModel):
    policy: Literal["intersection-v1"] = "intersection-v1"
    reviews: list[ModelReview] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def validate_providers(self):
        if {review.provider for review in self.reviews} != {"primary", "secondary"}:
            raise ValueError("Dual evidence requires one primary and one secondary model review.")
        return self


class RecognitionRecord(BaseModel):
    id: UUID
    shop_code: str
    camera_name: str
    region: Region
    filename: str
    uploaded_at: datetime
    captured_at: datetime | None
    width: int
    height: int
    outcome: Literal["flagged", "needs_review"]
    review_status: ReviewStatus
    review_note: str
    reviewed_at: datetime | None
    reviewed_by: str | None = None
    analyzer_version: str
    checks: list[RecognitionCheck]
    verification: VerificationEvidence | None = None


class RecognitionSummary(BaseModel):
    total: int
    flagged: int
    needs_review: int
    unreviewed: int


class RecognitionPage(BaseModel):
    records: list[RecognitionRecord]
    total: int
    page: int
    page_size: int
    summary: RecognitionSummary


class ReviewUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: ReviewStatus
    note: str = Field(default="", max_length=1000)


class ReviewHistoryEntry(BaseModel):
    id: UUID
    reviewed_by: str
    saved_at: datetime
    review_status: ReviewStatus
    review_note: str


class ReviewHistoryPage(BaseModel):
    entries: list[ReviewHistoryEntry]
    total: int
    page: int
    page_size: int
