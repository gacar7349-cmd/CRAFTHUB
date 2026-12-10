from datetime import date, datetime, timezone
from enum import StrEnum


class AgeGroup(StrEnum):
    CHILD_6_11 = "CHILD_6_11"
    YOUTH_12_15 = "YOUTH_12_15"
    YOUTH_16_17 = "YOUTH_16_17"
    ADULT_18_PLUS = "ADULT_18_PLUS"


MINIMUM_AGE = 6
PARENTAL_CONSENT_AGE = 16


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def age_on(birth_date: date, on: date | None = None) -> int:
    reference = on or today_utc()
    if birth_date > reference:
        raise ValueError("Das Geburtsdatum darf nicht in der Zukunft liegen.")
    return reference.year - birth_date.year - ((reference.month, reference.day) < (birth_date.month, birth_date.day))


def age_group_for(birth_date: date, on: date | None = None) -> AgeGroup:
    age = age_on(birth_date, on)
    if age < MINIMUM_AGE:
        raise ValueError("CraftHub ist erst ab 6 Jahren zugänglich.")
    if age < 12:
        return AgeGroup.CHILD_6_11
    if age < 16:
        return AgeGroup.YOUTH_12_15
    if age < 18:
        return AgeGroup.YOUTH_16_17
    return AgeGroup.ADULT_18_PLUS


def requires_parental_consent(age_group: str) -> bool:
    return age_group in {AgeGroup.CHILD_6_11.value, AgeGroup.YOUTH_12_15.value}


def is_minor_age_group(age_group: str) -> bool:
    return age_group != AgeGroup.ADULT_18_PLUS.value


def is_adult_age_group(age_group: str) -> bool:
    return age_group == AgeGroup.ADULT_18_PLUS.value


def is_child_6_11_age_group(age_group: str) -> bool:
    return age_group == AgeGroup.CHILD_6_11.value


def adult_initiated_contact_forbidden(sender_age_group: str, target_age_group: str) -> bool:
    return is_adult_age_group(sender_age_group) and is_minor_age_group(target_age_group)


def private_contact_forbidden(first_age_group: str, second_age_group: str) -> bool:
    return is_child_6_11_age_group(first_age_group) or is_child_6_11_age_group(second_age_group)


def group_requires_moderation(age_groups: list[str]) -> bool:
    """The current group-chat implementation is not a moderated area."""
    if not age_groups:
        return False
    if any(is_child_6_11_age_group(group) for group in age_groups):
        return True
    return any(is_minor_age_group(group) for group in age_groups) and any(is_adult_age_group(group) for group in age_groups)


def requires_parent_contact_review(first_age_group: str, second_age_group: str) -> bool:
    return requires_parental_consent(first_age_group) != requires_parental_consent(second_age_group)
