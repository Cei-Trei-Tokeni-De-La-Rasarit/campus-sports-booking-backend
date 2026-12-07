"""Clasa de bază pentru datele primite de API."""

from pydantic import BaseModel, field_validator


class RequestModel(BaseModel):
    """Datele primite de la client; toate schemele de intrare o moștenesc.

    PostgreSQL nu poate păstra caracterul nul (`\\x00`) într-un text și ar da
    eroarea 500, așa că îl respingem aici, pentru toate câmpurile (KAN-135).
    """

    # "*" înseamnă toate câmpurile; mode="before" rulează înaintea celorlalte
    # verificări, pe valoarea trimisă de client.
    @field_validator("*", mode="before")
    @classmethod
    def reject_null_character(cls, value: object) -> object:
        """Respinge textele care conțin caracterul nul."""
        if isinstance(value, str) and "\x00" in value:
            raise ValueError("textul conține un caracter nepermis")
        return value
