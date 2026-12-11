from backend.app.auth.age import AgeGroup
from backend.app.auth.policy import incoming_direct_contact, outgoing_direct_contact


def test_outgoing_contact_requires_parental_consent_for_young_accounts() -> None:
    decision = outgoing_direct_contact(
        AgeGroup.CHILD_6_11.value,
        sender_parental_consent_verified=False,
        target_age_group=AgeGroup.ADULT_18_PLUS.value,
    )

    assert not decision.allowed
    assert decision.denial_code == "PARENTAL_CONSENT_REQUIRED"


def test_outgoing_contact_requires_review_when_supervision_groups_differ() -> None:
    decision = outgoing_direct_contact(
        AgeGroup.YOUTH_12_15.value,
        sender_parental_consent_verified=True,
        target_age_group=AgeGroup.ADULT_18_PLUS.value,
    )

    assert decision.allowed
    assert decision.parent_review_required
    assert decision.target_parent_supervised is False


def test_incoming_contact_rejects_child_to_child_private_contact() -> None:
    decision = incoming_direct_contact(
        AgeGroup.CHILD_6_11.value,
        AgeGroup.YOUTH_12_15.value,
        receiver_parental_consent_verified=True,
    )

    assert not decision.allowed
    assert decision.denial_code == "AGE_RESTRICTED"
