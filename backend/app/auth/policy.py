"""Cross-domain safety and contact policy decisions."""

from dataclasses import dataclass

from backend.app.auth.age import (
    private_contact_forbidden,
    requires_parent_contact_review,
    requires_parental_consent,
)


@dataclass(frozen=True)
class ContactDecision:
    """A deterministic result that API routes can translate into responses."""

    allowed: bool
    parent_review_required: bool
    target_parent_supervised: bool
    denial_code: str | None = None


def outgoing_direct_contact(
    sender_age_group: str,
    sender_parental_consent_verified: bool,
    target_age_group: str,
) -> ContactDecision:
    """Evaluate a new friend/chat request initiated by a user."""

    if requires_parental_consent(sender_age_group) and not sender_parental_consent_verified:
        return ContactDecision(False, False, requires_parental_consent(target_age_group), "PARENTAL_CONSENT_REQUIRED")
    if private_contact_forbidden(sender_age_group, target_age_group):
        return ContactDecision(False, False, requires_parental_consent(target_age_group), "AGE_RESTRICTED")
    return ContactDecision(
        allowed=True,
        parent_review_required=requires_parent_contact_review(sender_age_group, target_age_group),
        target_parent_supervised=requires_parental_consent(target_age_group),
    )


def incoming_direct_contact(
    sender_age_group: str,
    receiver_age_group: str,
    receiver_parental_consent_verified: bool,
) -> ContactDecision:
    """Evaluate acceptance of an already-created friend/chat request."""

    if private_contact_forbidden(sender_age_group, receiver_age_group):
        return ContactDecision(False, False, requires_parental_consent(receiver_age_group), "AGE_RESTRICTED")
    if requires_parental_consent(receiver_age_group) and not receiver_parental_consent_verified:
        return ContactDecision(False, False, True, "PARENTAL_CONSENT_REQUIRED")
    return ContactDecision(
        allowed=True,
        parent_review_required=requires_parent_contact_review(sender_age_group, receiver_age_group),
        target_parent_supervised=requires_parental_consent(receiver_age_group),
    )
