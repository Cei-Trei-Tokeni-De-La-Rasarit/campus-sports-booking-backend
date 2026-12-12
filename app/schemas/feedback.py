"""Datele primite și trimise de API pentru feedback (recenziile facilităților)."""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from app.models.app_feedback import AppFeedback
from app.models.feedback import Feedback
from app.schemas.base import RequestModel
from app.schemas.booking import MAX_DB_ID

# Lungimea maximă a unui comentariu (KAN-66).
MAX_COMMENT_LENGTH = 1000


class FeedbackData(RequestModel):
    """Recenzia primită la `POST /feedback`."""

    # str_strip_whitespace: un comentariu format doar din spații devine gol
    # și e respins de min_length.
    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, str_strip_whitespace=True
    )

    # strict=True: se acceptă doar numere întregi, nu "5", 4.5 sau true.
    facility_id: int = Field(alias="facilitate_id", ge=1, le=MAX_DB_ID, strict=True)
    rating: int = Field(alias="nota", ge=1, le=5, strict=True)
    comment: str | None = Field(
        default=None,
        alias="comentariu",
        min_length=1,
        max_length=MAX_COMMENT_LENGTH,
    )


class ReplyData(RequestModel):
    """Răspunsul managerului primit la `PUT /feedback/{id}/raspuns` (KAN-67)."""

    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, str_strip_whitespace=True
    )

    reply: str = Field(
        alias="raspuns_manager", min_length=1, max_length=MAX_COMMENT_LENGTH
    )


class AppFeedbackData(RequestModel):
    """Părerea despre aplicație primită la `POST /feedback/aplicatie` (KAN-148)."""

    # Ca la recenziile sălilor: un comentariu doar din spații e respins.
    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, str_strip_whitespace=True
    )

    rating: int = Field(alias="nota", ge=1, le=5, strict=True)
    comment: str | None = Field(
        default=None,
        alias="comentariu",
        min_length=1,
        max_length=MAX_COMMENT_LENGTH,
    )


class FeedbackRead(BaseModel):
    """O recenzie, așa cum este trimisă de API."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    id: int = Field(alias="id")
    user_id: int = Field(alias="utilizator_id")
    facility_id: int = Field(alias="facilitate_id")
    rating: int = Field(alias="nota")
    comment: str | None = Field(alias="comentariu")
    manager_reply: str | None = Field(alias="raspuns_manager")
    created_at: datetime = Field(alias="data")

    @classmethod
    def from_model(cls, feedback: Feedback) -> "FeedbackRead":
        """Construiește răspunsul API pornind de la un rând din baza de date."""
        return cls(
            id=feedback.id,
            user_id=feedback.user_id,
            facility_id=feedback.facility_id,
            rating=feedback.rating,
            comment=feedback.comment,
            manager_reply=feedback.manager_reply,
            # În bază e salvată în UTC, fără fus orar; îl adăugăm la răspuns.
            created_at=feedback.created_at.replace(tzinfo=timezone.utc),
        )


class FeedbackPublicRead(BaseModel):
    """O recenzie din lista publică a unei săli, fără id-ul autorului."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    id: int = Field(alias="id")
    facility_id: int = Field(alias="facilitate_id")
    rating: int = Field(alias="nota")
    comment: str | None = Field(alias="comentariu")
    manager_reply: str | None = Field(alias="raspuns_manager")
    created_at: datetime = Field(alias="data")

    @classmethod
    def from_model(cls, feedback: Feedback) -> "FeedbackPublicRead":
        """Construiește răspunsul public pornind de la un rând din baza de date."""
        full = FeedbackRead.from_model(feedback)
        return cls(**full.model_dump(exclude={"user_id"}))


class FacilityFeedbackRead(BaseModel):
    """Recenziile unei facilități și nota medie (null dacă nu are recenzii)."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    average_rating: float | None = Field(alias="nota_medie")
    reviews: list[FeedbackPublicRead] = Field(alias="recenzii")


class AppFeedbackRead(BaseModel):
    """O părere despre aplicație, fără autor (KAN-148)."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    id: int = Field(alias="id")
    rating: int = Field(alias="nota")
    comment: str | None = Field(alias="comentariu")
    created_at: datetime = Field(alias="data")

    @classmethod
    def from_model(cls, feedback: AppFeedback) -> "AppFeedbackRead":
        """Construiește răspunsul API pornind de la un rând din baza de date."""
        return cls(
            id=feedback.id,
            rating=feedback.rating,
            comment=feedback.comment,
            # În bază e salvată în UTC, fără fus orar; îl adăugăm la răspuns.
            created_at=feedback.created_at.replace(tzinfo=timezone.utc),
        )


class AppFeedbackSummaryRead(BaseModel):
    """Părerile despre aplicație și nota medie (null dacă nu există păreri)."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    average_rating: float | None = Field(alias="nota_medie")
    opinions: list[AppFeedbackRead] = Field(alias="pareri")
