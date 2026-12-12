"""Datele primite și trimise de API pentru facilități.

Câmpurile din cod sunt în engleză, ca în baza de date, iar în JSON apar
numele din specificația OpenAPI, în română (prin alias).
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.facility import Facility
from app.schemas.base import RequestModel

FacilityStatus = Literal["activa", "mentenanta", "inactiva"]

# Numărul maxim de persoane care pot folosi o facilitate în același timp.
MAX_CAPACITY = 1000

# Lungimea maximă a descrierii unei săli (KAN-145).
MAX_DESCRIPTION_LENGTH = 1000

# Valorile pentru status din API și echivalentul lor din baza de date.
STATUS_TO_DB: dict[str, str] = {
    "activa": "active",
    "mentenanta": "under_maintenance",
    "inactiva": "inactive",
}
STATUS_FROM_DB: dict[str, str] = {
    db_value: api_value for api_value, db_value in STATUS_TO_DB.items()
}


class FacilityData(RequestModel):
    """Datele unei facilități, primite la creare și la editare."""

    # str_strip_whitespace elimină spațiile de la capetele textelor înainte de
    # verificări, așa că un text format doar din spații devine gol și e respins.
    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, str_strip_whitespace=True
    )

    name: str = Field(alias="nume", min_length=1, max_length=100)
    sport: str = Field(alias="sport", min_length=1, max_length=50)
    location: str = Field(alias="locatie", min_length=1, max_length=150)
    # strict=True: se acceptă doar numere întregi, nu "4", 4.0 sau true.
    capacity: int = Field(alias="capacitate", ge=1, le=MAX_CAPACITY, strict=True)
    schedule: str | None = Field(default=None, alias="program", max_length=200)
    # Opțională: o sală fără descriere are null.
    description: str | None = Field(
        default=None, alias="descriere", max_length=MAX_DESCRIPTION_LENGTH
    )
    status: FacilityStatus = Field(default="activa", alias="status")

    @field_validator("schedule", "description")
    @classmethod
    def empty_text_to_none(cls, value: str | None) -> str | None:
        """Un text gol înseamnă că acel câmp nu este completat."""
        return value or None

    def to_db_values(self) -> dict[str, str | int | None]:
        """Întoarce valorile pentru coloanele tabelului facility."""
        values = self.model_dump()
        values["status"] = STATUS_TO_DB[self.status]
        return values


class FacilityRead(BaseModel):
    """O facilitate, așa cum este trimisă de API.

    Nu moștenește limitele din FacilityData: acelea verifică datele primite.
    Un rând din baza de date cu o valoare neobișnuită (de exemplu, capacitatea
    1500 pusă direct în SQL) se trimite așa cum este, în loc să dea eroare 500
    pentru tot catalogul.
    """

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    id: int = Field(alias="id")
    name: str = Field(alias="nume")
    sport: str = Field(alias="sport")
    location: str = Field(alias="locatie")
    capacity: int = Field(alias="capacitate")
    schedule: str | None = Field(default=None, alias="program")
    description: str | None = Field(default=None, alias="descriere")
    status: FacilityStatus = Field(alias="status")

    @classmethod
    def from_model(cls, facility: Facility) -> "FacilityRead":
        """Construiește răspunsul API pornind de la un rând din baza de date."""
        return cls(
            id=facility.id,
            name=facility.name,
            sport=facility.sport,
            location=facility.location,
            capacity=facility.capacity,
            schedule=facility.schedule,
            description=facility.description,
            status=STATUS_FROM_DB[facility.status],
        )


class FacilityFilters(RequestModel):
    """Filtrele pentru catalogul facilităților, primite în adresă (query)."""

    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, str_strip_whitespace=True
    )

    # Un filtru lipsă sau gol înseamnă „fără filtru”.
    search: str | None = Field(default=None, alias="cautare", max_length=100)
    sport: str | None = Field(default=None, alias="sport", max_length=50)
    min_capacity: int | None = Field(
        default=None, alias="capacitate_min", ge=1, le=MAX_CAPACITY
    )
    # true: doar facilitățile care mai au azi cel puțin un interval liber.
    available_today: bool = Field(default=False, alias="disponibile_azi")

    @field_validator("search", "sport")
    @classmethod
    def empty_text_to_none(cls, value: str | None) -> str | None:
        """Un text gol sau doar din spații nu filtrează nimic."""
        return value or None
