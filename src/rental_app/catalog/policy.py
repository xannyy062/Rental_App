"""Catalog moderation rules independent of the persistence mechanism."""

from dataclasses import dataclass


class AlreadyDecidedError(ValueError):
    """The version is no longer available for a moderation decision."""


class ModeratorRequiredError(ValueError):
    """The acting account is not an active moderator."""


@dataclass(frozen=True)
class ReviewState:
    status: str
    latest: bool
    owner_active: bool
    account_hidden: bool
    moderator_hidden: bool

    def visibility_after(self, outcome: str) -> str:
        if self.status != "PENDING_REVIEW" or not self.latest:
            raise AlreadyDecidedError
        visible = (
            outcome == "APPROVED"
            and self.owner_active
            and not (self.account_hidden or self.moderator_hidden)
        )
        return "PUBLISHED" if visible else "HIDDEN"
