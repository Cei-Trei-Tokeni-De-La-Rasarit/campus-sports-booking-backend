"""Datele primite și trimise de API pentru lista de așteptare.

Câmpurile din cod sunt în engleză, ca în baza de date, iar în JSON apar
numele din specificația OpenAPI, în română (prin alias).
"""

from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field

from app.models.waitlist_entry import WaitlistEntry
from app.schemas.base import RequestModel
from app.schemas.booking import MAX_DB_ID, RulesAcceptance
from app.schemas.time_slot import SlotRead
from app.services.waitlist_offer_service import OFFER_WINDOW


class WaitlistJoin(RequestModel):
    """Datele trimise la înscriere: intervalul așteptat."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    # strict=True: se acceptă doar numere întregi, nu "12", 12.5 sau true.
    slot_id: int = Field(alias="slot_id", ge=1, le=MAX_DB_ID, strict=True)


class WaitlistConfirm(RulesAcceptance):
    """Datele trimise la preluarea intervalului eliberat (KAN-140): ca la o
    rezervare normală, regulamentul sălii trebuie acceptat."""


class WaitlistEntryRead(BaseModel):
    """O înscriere pe lista de așteptare, așa cum este trimisă de API."""

    model_config = ConfigDict(validate_by_name=True, validate_by_alias=True)

    id: int = Field(alias="id")
    user_id: int = Field(alias="utilizator_id")
    slot: SlotRead = Field(alias="slot")
    place: int = Field(alias="pozitie")
    joined_at: datetime = Field(alias="data_inscrierii")
    # Până când poate confirma intervalul eliberat (KAN-63); null cât așteaptă.
    offer_expires_at: datetime | None = Field(alias="oferta_expira_la")

    @classmethod
    def from_model(cls, entry: WaitlistEntry, place: int) -> "WaitlistEntryRead":
        """Construiește răspunsul API din rândul din bază și locul la rând."""
        offer_expires_at = None
        if entry.offered_at is not None:
            offer_expires_at = (entry.offered_at + OFFER_WINDOW).replace(
                tzinfo=timezone.utc
            )
        return cls(
            id=entry.id,
            user_id=entry.user_id,
            slot=SlotRead.from_model(entry.slot),
            place=place,
            # În bază e salvată în UTC, fără fus orar; îl adăugăm la răspuns.
            joined_at=entry.joined_at.replace(tzinfo=timezone.utc),
            offer_expires_at=offer_expires_at,
        )
