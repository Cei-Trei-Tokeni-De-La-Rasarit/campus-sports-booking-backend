"""Datele primite și trimise de API pentru mentenanța unei facilități.

Câmpurile din cod sunt în engleză, ca în baza de date, iar în JSON apar
numele din specificația OpenAPI, în română (prin alias).
"""

import re
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.maintenance import Maintenance
from app.schemas.base import RequestModel

# Lungimea maximă a motivului, ca în baza de date.
MAX_REASON_LENGTH = 255

# Data și ora la minut, fără fus orar: „2026-12-10T08:00” sau „...T08:00:00”.
DATETIME_FORMAT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:00)?", re.ASCII)


class MaintenanceData(RequestModel):
    """Datele primite la `POST /facilitati/{id}/mentenanta`."""

    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, str_strip_whitespace=True
    )

    starts_at: datetime = Field(alias="data_start")
    ends_at: datetime = Field(alias="data_sfarsit")
    reason: str = Field(alias="motiv", min_length=1, max_length=MAX_REASON_LENGTH)

    @field_validator("starts_at", "ends_at", mode="before")
    @classmethod
    def date_and_time(cls, value: object) -> object:
        """Data și ora se dau împreună, la minut, în ora României.

        Pydantic ar accepta și numere sau doar data, iar atunci nu s-ar mai
        ști sigur ce perioadă se blochează.
        """
        if not isinstance(value, str) or not DATETIME_FORMAT.fullmatch(value):
            raise ValueError(
                "data și ora trebuie să fie în formatul AAAA-LL-ZZTHH:MM, fără fus orar"
            )
        return value

    @model_validator(mode="after")
    def ends_after_start(self) -> "MaintenanceData":
        """Mentenanța trebuie să se termine după ce începe."""
        if self.ends_at <= self.starts_at:
            raise ValueError("Mentenanța trebuie să se termine după ce începe.")
        return self


class MaintenanceRead(BaseModel):
    """O mentenanță programată, așa cum este trimisă de API."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    id: int = Field(alias="id")
    facility_id: int = Field(alias="facilitate_id")
    starts_at: datetime = Field(alias="data_start")
    ends_at: datetime = Field(alias="data_sfarsit")
    reason: str | None = Field(alias="motiv")
    # Câte rezervări s-au anulat din cauza mentenanței.
    cancelled_bookings: int = Field(alias="rezervari_anulate")

    @classmethod
    def from_model(
        cls, maintenance: Maintenance, cancelled_bookings: int
    ) -> "MaintenanceRead":
        """Construiește răspunsul API pornind de la un rând din baza de date."""
        return cls(
            id=maintenance.id,
            facility_id=maintenance.facility_id,
            starts_at=maintenance.starts_at,
            ends_at=maintenance.ends_at,
            reason=maintenance.reason,
            cancelled_bookings=cancelled_bookings,
        )


class ActiveMaintenanceRead(BaseModel):
    """O mentenanță care nu s-a încheiat, în lista unei facilități (KAN-154)."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    id: int = Field(alias="id")
    facility_id: int = Field(alias="facilitate_id")
    starts_at: datetime = Field(alias="data_start")
    ends_at: datetime = Field(alias="data_sfarsit")
    reason: str | None = Field(alias="motiv")

    @classmethod
    def from_model(cls, maintenance: Maintenance) -> "ActiveMaintenanceRead":
        """Construiește răspunsul API pornind de la un rând din baza de date."""
        return cls(
            id=maintenance.id,
            facility_id=maintenance.facility_id,
            starts_at=maintenance.starts_at,
            ends_at=maintenance.ends_at,
            reason=maintenance.reason,
        )


class MaintenanceCancelled(BaseModel):
    """Răspunsul la ștergerea unei mentenanțe (KAN-154)."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    # Câte intervale au redevenit libere.
    freed_slots: int = Field(alias="intervale_deblocate")
