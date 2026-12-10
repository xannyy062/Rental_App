"""Data and invariants for listing submissions and immutable versions."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from unicodedata import normalize
from uuid import UUID


class InvalidReferencesError(ValueError):
    """The referenced photos or amenities are not available to the owner."""


class DuplicateAddressError(ValueError):
    """The owner already registered this rental unit."""


class ListingOwnerRequiredError(ValueError):
    """The active owner is required to submit a version."""


class ListingAddressNotFoundError(ValueError):
    """The version target does not belong to the owner."""


@dataclass(frozen=True)
class Address:
    street: str
    building: str
    apartment: str

    @property
    def normalized(self) -> str:
        # Keep the identifier compatible with the legacy seeded units.
        def clean(value: str) -> str:
            return "".join(normalize("NFKC", value).casefold().split())

        return "|".join(("omsk", clean(self.street), clean(self.building), clean(self.apartment)))


@dataclass(frozen=True)
class Submission:
    district: str
    rooms: int
    description: str
    rules: str
    latitude: Decimal | None
    longitude: Decimal | None
    tariffs: tuple[tuple[str, Decimal], ...]
    dates: tuple[tuple[date, date], ...]
    photos: tuple[UUID, ...]
    amenities: tuple[UUID, ...]
